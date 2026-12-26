"""Tree-sitter TypeScript/TSX/JavaScript/JSX extractor (S3, S6, S7, D1, D9).

Extraction is AST-only and deterministic: it never executes repository code and
never reads the filesystem. The tree-sitter import stays lazy through
`mnemora.infra.codeintel.grammars`.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from mnemora.code_intel import (
    ExtractedReference,
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
    Language,
    ReferenceKind,
    SourceSpan,
    SymbolKind,
    collect_rationale_comments,
    language_for_path,
)
from mnemora.code_intel.extraction import code_point_column
from mnemora.infra.codeintel.grammars import parse
from mnemora.infra.codeintel.typescript_support import (
    encode_bindings,
    module_name,
    module_qualified_name,
)

if TYPE_CHECKING:
    from tree_sitter import Node

SUPPORTED_LANGUAGES = frozenset(
    {
        Language.TYPESCRIPT,
        Language.TSX,
        Language.JAVASCRIPT,
        Language.JSX,
    }
)

DECLARATION_TYPES = frozenset(
    {
        "class_declaration",
        "abstract_class_declaration",
        "function_declaration",
        "function_signature",
        "generator_function_declaration",
        "interface_declaration",
        "type_alias_declaration",
        "enum_declaration",
        "lexical_declaration",
        "variable_declaration",
    }
)

_IDENTIFIER_VALUE_TYPES = frozenset({"identifier", "shorthand_property_identifier"})

MAX_SIGNATURE_LENGTH = 200

_SKIP_SUBTREE_TYPES = frozenset(
    {
        "comment",
        "type_annotation",
        "type_arguments",
        "type_parameters",
        "type_identifier",
        "predefined_type",
        "generic_type",
        "union_type",
        "intersection_type",
        "object_type",
        "array_type",
        "tuple_type",
        "function_type",
        "literal_type",
        "conditional_type",
        "mapped_type",
        "index_type_query",
        "existential_type",
        "property_signature",
        "method_signature",
        "call_signature",
        "index_signature",
        "construct_signature",
        "import_statement",
        "export_statement",
        "property_identifier",
        "private_property_identifier",
        "statement_identifier",
        "number",
        "string",
        "regex",
        "true",
        "false",
        "null",
        "this",
        "super",
        "empty_statement",
        "terminator",
        ";",
    }
)


class _ExtractionBuilder:
    """Collects symbols and references for a single file in source order."""

    def __init__(self, source: bytes, relative_path: str) -> None:
        self.source = source
        self.relative_path = relative_path
        detected_language = language_for_path(relative_path)
        if detected_language is None:
            raise ValueError(f"unsupported source path {relative_path!r}")
        self.language: Language = detected_language
        self.module_qualified = module_qualified_name(relative_path)
        self.module_key = self._key(SymbolKind.MODULE, self.module_qualified)
        self.symbols: list[ExtractedSymbol] = []
        self.references: list[ExtractedReference] = []
        self.errors: list[ExtractionError] = []
        self.duplicates_dropped = 0
        self.unsupported_constructs = 0
        self._lines = source.split(b"\n")
        self._symbol_index: dict[str, int] = {}
        self._top_level_names: set[str] = set()

    def _key(self, kind: SymbolKind, qualified_name: str) -> str:
        return f"{kind.value}:{qualified_name}"

    def _text(self, node: Node) -> str:
        return self.source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    def _column(self, row: int, byte_column: int) -> int:
        if row < 0 or row >= len(self._lines):
            return 1
        return code_point_column(self._lines[row], byte_column, first_line=row == 0)

    def _span(self, node: Node) -> SourceSpan:
        start_row, start_col = node.start_point
        end_row, end_col = node.end_point
        start_line = int(start_row) + 1
        end_line = int(end_row) + 1
        start_column = self._column(int(start_row), int(start_col))
        end_column = self._column(int(end_row), int(end_col))
        if end_line < start_line:
            end_line = start_line
            end_column = start_column + 1
        if end_line == start_line and end_column <= start_column:
            end_column = start_column + 1
        return SourceSpan(start_line, start_column, end_line, end_column)

    def _module_span(self, root: Node) -> SourceSpan:
        span = self._span(root)
        if span.start_line == 1:
            return span
        return SourceSpan(1, 1, span.end_line, span.end_column)

    def _at_line_one(self) -> SourceSpan:
        return SourceSpan(1, 1, 1, 2)

    def _first_child_of_type(self, node: Node, *types: str) -> Node | None:
        for child in node.named_children:
            if child.type in types:
                return child
        return None

    def _first_identifier(self, node: Node) -> Node | None:
        for child in node.named_children:
            if child.type in ("identifier", "type_identifier"):
                return child
        return None

    def _string_value(self, node: Node) -> str:
        for child in node.named_children:
            if child.type == "string_fragment":
                return self._text(child)
        text = self._text(node)
        if len(text) >= 2 and text[0] in "'\"`" and text[-1] == text[0]:
            return text[1:-1]
        return text

    def _find_body(self, node: Node, body_types: frozenset[str]) -> Node | None:
        body = node.child_by_field_name("body")
        if body is not None:
            return body
        for child in node.named_children:
            if child.type in body_types:
                return child
        return None

    def _field_value(self, node: Node) -> Node | None:
        value = node.child_by_field_name("value")
        if value is not None:
            return value
        named = list(node.named_children)
        identifier = next(
            (child for child in named if child.type in ("property_identifier", "identifier")),
            None,
        )
        candidates = [
            child
            for child in named
            if child is not identifier
            and child.type
            not in (
                "property_identifier",
                "identifier",
                "type_annotation",
                "accessibility_modifier",
            )
        ]
        return candidates[-1] if candidates else None

    def _value_body(self, value: Node | None) -> Node | None:
        if value is None:
            return None
        if value.type not in (
            "arrow_function",
            "function_expression",
            "function_declaration",
            "function_signature",
            "generator_function",
            "generator_function_declaration",
            "class",
            "class_declaration",
            "abstract_class_declaration",
        ):
            return None
        body = value.child_by_field_name("body")
        if body is not None:
            return body
        for child in value.named_children:
            if child.type in ("statement_block", "class_body"):
                return child
        return None

    def _clean_signature(self, raw: str) -> str | None:
        cleaned = re.sub(r"\s+", " ", raw).strip()
        cleaned = cleaned.rstrip("{").strip().rstrip(";").strip()
        return cleaned or None

    def _signature(self, node: Node, body_types: frozenset[str]) -> str | None:
        body: Node | None = None
        if node.type in ("lexical_declaration", "variable_declaration"):
            declarators = [
                child for child in node.named_children if child.type == "variable_declarator"
            ]
            if len(declarators) == 1:
                _, value_node = self._declarator_parts(declarators[0])
                body = self._value_body(value_node)
        elif node.type in (
            "variable_declarator",
            "public_field_definition",
            "field_definition",
        ):
            body = self._value_body(self._field_value(node))
        else:
            body = self._find_body(node, body_types)
        if body is not None:
            raw = self.source[node.start_byte : body.start_byte].decode("utf-8", errors="replace")
            return self._clean_signature(raw)
        raw = self.source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
        cleaned = self._clean_signature(raw)
        if cleaned is not None and len(cleaned) > MAX_SIGNATURE_LENGTH:
            cleaned = cleaned[:MAX_SIGNATURE_LENGTH].rstrip()
        return cleaned or None

    @staticmethod
    def _union_span(first: SourceSpan, second: SourceSpan) -> SourceSpan:
        if (second.end_line, second.end_column) > (first.end_line, first.end_column):
            return SourceSpan(
                first.start_line, first.start_column, second.end_line, second.end_column
            )
        return first

    def _docstring(self, anchor: Node) -> str | None:
        prev = anchor.prev_sibling
        while prev is not None and prev.type == "comment":
            text = self._text(prev).strip()
            if text.startswith("/**"):
                return self._clean_docstring(text)
            return None
        return None

    @staticmethod
    def _clean_docstring(text: str) -> str:
        inner = text[3:-2] if text.endswith("*/") else text[3:]
        lines: list[str] = []
        for line in inner.splitlines():
            stripped = line.strip()
            if stripped.startswith("*"):
                stripped = stripped[1:]
                if stripped.startswith(" "):
                    stripped = stripped[1:]
            lines.append(stripped.rstrip())
        while lines and not lines[0]:
            lines.pop(0)
        while lines and not lines[-1]:
            lines.pop()
        return "\n".join(lines)

    def _qualified_name_for_key(self, key: str) -> str:
        index = self._symbol_index.get(key)
        if index is None:
            return self.module_qualified
        return self.symbols[index].qualified_name

    def _add_symbol(
        self,
        *,
        kind: SymbolKind,
        name: str,
        parent_key: str | None,
        parent_qualified: str,
        node: Node,
        span_node: Node | None = None,
        signature_node: Node | None = None,
        doc_anchor: Node | None = None,
        body_types: frozenset[str] = frozenset(),
        exported: bool = False,
    ) -> ExtractedSymbol:
        qualified = f"{parent_qualified}.{name}" if parent_qualified else name
        local_key = self._key(kind, qualified)
        span = self._span(span_node if span_node is not None else node)
        existing_index = self._symbol_index.get(local_key)
        if existing_index is not None:
            existing = self.symbols[existing_index]
            self.duplicates_dropped += 1
            if kind in (
                SymbolKind.FUNCTION,
                SymbolKind.METHOD,
                SymbolKind.INTERFACE,
                SymbolKind.CLASS,
            ):
                updated = replace(
                    existing,
                    span=self._union_span(existing.span, span),
                    exported=existing.exported or exported,
                )
                self.symbols[existing_index] = updated
                return updated
            return existing
        signature_node = signature_node if signature_node is not None else node
        symbol = ExtractedSymbol(
            local_key=local_key,
            kind=kind,
            name=name,
            qualified_name=qualified,
            span=span,
            signature=self._signature(signature_node, body_types),
            docstring=self._docstring(doc_anchor if doc_anchor is not None else node),
            parent_key=parent_key,
            exported=exported,
        )
        self._symbol_index[local_key] = len(self.symbols)
        self.symbols.append(symbol)
        if parent_key == self.module_key:
            self._top_level_names.add(name)
        return symbol

    def _add_reference(
        self,
        *,
        kind: ReferenceKind,
        source_key: str,
        target: str,
        node: Node,
        evidence: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        if not target:
            return
        self.references.append(
            ExtractedReference(
                kind=kind,
                source_key=source_key,
                target=target,
                span=self._span(node),
                evidence=evidence,
                extra=extra or {},
            )
        )

    def finish(self, root: Node) -> ExtractionResult:
        symbols = self.symbols
        references = self.references
        if not symbols:
            symbols = [
                ExtractedSymbol(
                    local_key=f"{SymbolKind.MODULE.value}:{self.module_qualified}",
                    kind=SymbolKind.MODULE,
                    name=module_name(self.relative_path),
                    qualified_name=self.module_qualified,
                    span=self._module_span(root),
                    parent_key=None,
                )
            ]
        if self.errors and len(symbols) == 1:
            return ExtractionResult(
                relative_path=self.relative_path,
                language=self.language,
                errors=tuple(self.errors),
                duplicates_dropped=self.duplicates_dropped,
                unsupported_constructs=self.unsupported_constructs,
            )
        ordered_symbols = tuple(symbols)
        ordered_references = tuple(
            sorted(
                references,
                key=lambda ref: (
                    ref.span.start_line,
                    ref.span.start_column,
                    ref.span.end_line,
                    ref.span.end_column,
                    ref.kind.value,
                    ref.source_key,
                    ref.target,
                    ref.evidence,
                    tuple(sorted(ref.extra.items())),
                ),
            )
        )
        raw_comments: list[tuple[str, SourceSpan]] = []
        stack: list[Node] = [root]
        while stack:
            current = stack.pop()
            if current.type == "comment":
                raw_comments.append((self._text(current), self._span(current)))
            stack.extend(reversed(current.children))
        comments = collect_rationale_comments(
            raw_comments, language=self.language, symbols=ordered_symbols
        )
        return ExtractionResult(
            relative_path=self.relative_path,
            language=self.language,
            symbols=ordered_symbols,
            references=ordered_references,
            errors=tuple(self.errors),
            partial=bool(self.errors) and bool(ordered_symbols),
            duplicates_dropped=self.duplicates_dropped,
            unsupported_constructs=self.unsupported_constructs,
            comments=comments,
        )

    def _first_error(self, node: Node) -> Node | None:
        stack: list[Node] = [node]
        while stack:
            current = stack.pop()
            if current.type == "ERROR" or current.is_missing:
                return current
            children = list(current.children)
            stack.extend(reversed(children))
        return None

    def _declared_names_in_node(self, node: Node) -> set[str]:
        names: set[str] = set()
        if node.type in (
            "function_declaration",
            "function_signature",
            "generator_function_declaration",
            "class_declaration",
            "abstract_class_declaration",
            "interface_declaration",
            "type_alias_declaration",
            "enum_declaration",
        ):
            ident = self._first_identifier(node)
            if ident is not None:
                names.add(self._text(ident))
            return names
        if node.type in ("lexical_declaration", "variable_declaration"):
            for declarator in node.named_children:
                if declarator.type != "variable_declarator":
                    continue
                name_node, _ = self._declarator_parts(declarator)
                if name_node is not None:
                    names.update(self._binding_names(name_node))
            return names
        if node.type == "export_statement":
            for child in node.named_children:
                names.update(self._declared_names_in_node(child))
        return names

    def run(self, root: Node) -> ExtractionResult:
        module_span = self._module_span(root) if self.source else self._at_line_one()
        self.symbols.append(
            ExtractedSymbol(
                local_key=self.module_key,
                kind=SymbolKind.MODULE,
                name=module_name(self.relative_path),
                qualified_name=self.module_qualified,
                span=module_span,
                parent_key=None,
            )
        )
        for child in root.named_children:
            if child.type != "comment":
                self._top_level_names.update(self._declared_names_in_node(child))
        if root.has_error:
            error_node = self._first_error(root)
            span = self._span(error_node) if error_node is not None else module_span
            self.errors.append(ExtractionError("typescript syntax error", span))
        for child in root.named_children:
            if child.type == "comment":
                continue
            try:
                self._visit_top_level(child)
            except (ValueError, TypeError, AttributeError) as exc:
                self.errors.append(
                    ExtractionError(
                        f"typescript extraction error: {type(exc).__name__}",
                        self._span(child),
                    )
                )
        return self.finish(root)

    def _visit_top_level(self, node: Node) -> None:
        if node.type == "import_statement":
            self._handle_import(node)
            return
        if node.type == "export_statement":
            self._handle_export(node)
            return
        if node.type == "internal_module":
            self._handle_namespace(node)
            return
        if node.type == "expression_statement":
            namespace_node = self._first_child_of_type(node, "internal_module")
            if namespace_node is not None:
                self._handle_namespace(namespace_node)
                return
        if node.type in DECLARATION_TYPES:
            if not node.has_error:
                self._handle_declaration(node, exported=False, span_node=node, doc_anchor=node)
            return
        self._walk_value(node, self.module_key, frozenset(), None)

    def _handle_namespace(self, node: Node, span_node: Node | None = None) -> None:
        del node, span_node
        self.unsupported_constructs += 1

    def _handle_import(self, node: Node) -> None:
        string_node = self._first_child_of_type(node, "string")
        if string_node is None:
            return
        specifier = self._string_value(string_node)
        if not specifier:
            return
        type_only = any(child.type == "type" for child in node.children)
        bindings: list[tuple[str, str, str]] = []
        clause = self._first_child_of_type(node, "import_clause")
        if clause is not None:
            for child in clause.named_children:
                if child.type == "identifier":
                    bindings.append(("default", self._text(child), "default"))
                elif child.type == "namespace_import":
                    ident = self._first_identifier(child)
                    if ident is not None:
                        bindings.append(("*", self._text(ident), "namespace"))
                elif child.type == "named_imports":
                    for spec in child.named_children:
                        if spec.type != "import_specifier":
                            continue
                        idents = [
                            item
                            for item in spec.named_children
                            if item.type in ("identifier", "type_identifier")
                        ]
                        if not idents:
                            continue
                        imported = self._text(idents[0])
                        local = self._text(idents[-1])
                        bindings.append((imported, local, "named"))
        if not bindings:
            import_form = "side_effect"
        elif all(binding[2] == "named" for binding in bindings):
            import_form = "named"
        elif all(binding[2] == "default" for binding in bindings):
            import_form = "default"
        elif all(binding[2] == "namespace" for binding in bindings):
            import_form = "namespace"
        else:
            import_form = "mixed"
        extra = {
            "import_form": import_form,
            "type_only": "true" if type_only else "false",
            "bindings": encode_bindings(bindings),
        }
        self._add_reference(
            kind=ReferenceKind.IMPORTS,
            source_key=self.module_key,
            target=specifier,
            node=node,
            evidence="typescript:import_statement",
            extra=extra,
        )

    def _handle_export(self, node: Node) -> None:
        is_default = any(child.type == "default" for child in node.children)
        declaration = next(
            (child for child in node.named_children if child.type in DECLARATION_TYPES),
            None,
        )
        if declaration is not None:
            if declaration.has_error:
                return
            self._handle_declaration(
                declaration,
                exported=True,
                span_node=node,
                doc_anchor=node,
                force_default=is_default,
            )
            return
        namespace_node = self._first_child_of_type(node, "internal_module")
        if namespace_node is not None:
            self._handle_namespace(namespace_node, node)
            return
        string_node = self._first_child_of_type(node, "string")
        specifier = self._string_value(string_node) if string_node is not None else ""
        has_star = any(child.type == "*" for child in node.children)
        if has_star and specifier:
            self._add_reference(
                kind=ReferenceKind.EXPORTS,
                source_key=self.module_key,
                target=specifier,
                node=node,
                evidence="typescript:export_statement",
                extra={"export_form": "star", "export_name": "*"},
            )
            return
        clause = self._first_child_of_type(node, "export_clause")
        if clause is not None:
            for spec in clause.named_children:
                if spec.type != "export_specifier":
                    continue
                idents = [
                    item
                    for item in spec.named_children
                    if item.type in ("identifier", "type_identifier")
                ]
                if not idents:
                    continue
                imported_name = self._text(idents[0])
                export_name = self._text(idents[-1])
                if specifier:
                    self._add_reference(
                        kind=ReferenceKind.EXPORTS,
                        source_key=self.module_key,
                        target=specifier,
                        node=node,
                        evidence="typescript:export_statement",
                        extra={
                            "export_form": "named_from",
                            "imported_name": imported_name,
                            "export_name": export_name,
                        },
                    )
                else:
                    self._add_reference(
                        kind=ReferenceKind.EXPORTS,
                        source_key=self.module_key,
                        target=imported_name,
                        node=node,
                        evidence="typescript:export_statement",
                        extra={"export_form": "named_local", "export_name": export_name},
                    )
            return
        if is_default:
            self._handle_default_export(node)

    def _default_wrapper_target(self, node: Node) -> str | None:
        current: Node | None = node
        while current is not None and current.type == "call_expression":
            arguments = current.child_by_field_name("arguments")
            if arguments is None:
                arguments = self._first_child_of_type(current, "arguments")
            if arguments is not None:
                for argument in arguments.named_children:
                    if argument.type != "identifier":
                        continue
                    name = self._text(argument)
                    if name in self._top_level_names:
                        return name
            function = current.child_by_field_name("function")
            if function is None:
                named = [child for child in current.named_children if child.type != "arguments"]
                function = named[0] if named else None
            if function is not None and function.type == "call_expression":
                current = function
                continue
            return None
        return None

    def _handle_default_export(self, node: Node) -> None:
        value = node.child_by_field_name("value")
        if value is None:
            named = [child for child in node.named_children if child.type != "comment"]
            value = named[0] if named else None
        if value is None:
            return
        if value.type == "identifier":
            self._add_reference(
                kind=ReferenceKind.EXPORTS,
                source_key=self.module_key,
                target=self._text(value),
                node=node,
                evidence="typescript:export_statement",
                extra={"export_form": "default_local", "export_name": "default"},
            )
            return
        if value.type == "call_expression":
            target = self._default_wrapper_target(value)
            if target is not None:
                self._add_reference(
                    kind=ReferenceKind.EXPORTS,
                    source_key=self.module_key,
                    target=target,
                    node=node,
                    evidence="typescript:export_statement",
                    extra={
                        "export_form": "default_local",
                        "export_name": "default",
                        "wrapped": "true",
                    },
                )
                self._walk_value(value, self.module_key, frozenset(), None)
                return
        symbol = self._add_symbol(
            kind=SymbolKind.CONSTANT,
            name="default",
            parent_key=self.module_key,
            parent_qualified=self.module_qualified,
            node=value,
            span_node=node,
            doc_anchor=node,
            exported=True,
        )
        self._emit_declaration_export(symbol, "default", node, True)
        self._walk_value(value, symbol.local_key, frozenset(), None)

    def _handle_declaration(
        self,
        node: Node,
        *,
        exported: bool,
        span_node: Node,
        doc_anchor: Node,
        force_default: bool = False,
    ) -> None:
        if node.type in ("class_declaration", "abstract_class_declaration"):
            self._handle_class(node, exported, span_node, doc_anchor, force_default)
            return
        if node.type == "interface_declaration":
            self._handle_interface(node, exported, span_node, doc_anchor, force_default)
            return
        if node.type in (
            "function_declaration",
            "function_signature",
            "generator_function_declaration",
        ):
            name_node = self._first_identifier(node)
            name = self._text(name_node) if name_node is not None else "default"
            symbol = self._add_symbol(
                kind=SymbolKind.FUNCTION,
                name=name,
                parent_key=self.module_key,
                parent_qualified=self.module_qualified,
                node=node,
                span_node=span_node,
                doc_anchor=doc_anchor,
                body_types=frozenset({"statement_block"}),
                exported=exported,
            )
            self._emit_declaration_export(symbol, name, node, force_default)
            self._walk_function_body(node, symbol.local_key, None)
            return
        if node.type == "type_alias_declaration":
            name_node = self._first_identifier(node)
            if name_node is None:
                return
            name = self._text(name_node)
            symbol = self._add_symbol(
                kind=SymbolKind.TYPE_ALIAS,
                name=name,
                parent_key=self.module_key,
                parent_qualified=self.module_qualified,
                node=node,
                span_node=span_node,
                doc_anchor=doc_anchor,
                exported=exported,
            )
            self._emit_declaration_export(symbol, name, node, force_default)
            return
        if node.type == "enum_declaration":
            name_node = self._first_identifier(node)
            if name_node is None:
                return
            name = self._text(name_node)
            symbol = self._add_symbol(
                kind=SymbolKind.ENUM,
                name=name,
                parent_key=self.module_key,
                parent_qualified=self.module_qualified,
                node=node,
                span_node=span_node,
                doc_anchor=doc_anchor,
                body_types=frozenset({"enum_body"}),
                exported=exported,
            )
            self._emit_declaration_export(symbol, name, node, force_default)
            return
        if node.type in ("lexical_declaration", "variable_declaration"):
            is_const = any(child.type == "const" for child in node.children)
            kind = SymbolKind.CONSTANT if is_const else SymbolKind.VARIABLE
            declarators = [
                child for child in node.named_children if child.type == "variable_declarator"
            ]
            single_declarator = len(declarators) == 1
            for declarator in declarators:
                if declarator.has_error:
                    continue
                name_node, value_node = self._declarator_parts(declarator)
                if name_node is None:
                    continue
                for binding_node in self._binding_nodes(name_node):
                    name = self._text(binding_node)
                    symbol = self._add_symbol(
                        kind=kind,
                        name=name,
                        parent_key=self.module_key,
                        parent_qualified=self.module_qualified,
                        node=node,
                        span_node=span_node,
                        signature_node=node if single_declarator else declarator,
                        doc_anchor=doc_anchor,
                        exported=exported,
                    )
                    self._emit_declaration_export(symbol, name, node, force_default)
                    if value_node is not None:
                        self._walk_value(value_node, symbol.local_key, frozenset(), None)

    def _emit_declaration_export(
        self, symbol: ExtractedSymbol, name: str, node: Node, force_default: bool
    ) -> None:
        if not symbol.exported:
            return
        self._add_reference(
            kind=ReferenceKind.EXPORTS,
            source_key=self.module_key,
            target=name,
            node=node,
            evidence="typescript:export_statement",
            extra={
                "export_form": "default_declaration" if force_default else "declaration",
                "export_name": "default" if force_default else name,
                "symbol_key": symbol.local_key,
            },
        )

    def _handle_class(
        self,
        node: Node,
        exported: bool,
        span_node: Node,
        doc_anchor: Node,
        force_default: bool,
    ) -> None:
        name_node = self._first_identifier(node)
        name = self._text(name_node) if name_node is not None else "default"
        symbol = self._add_symbol(
            kind=SymbolKind.CLASS,
            name=name,
            parent_key=self.module_key,
            parent_qualified=self.module_qualified,
            node=node,
            span_node=span_node,
            doc_anchor=doc_anchor,
            body_types=frozenset({"class_body"}),
            exported=exported,
        )
        self._emit_declaration_export(symbol, name, node, force_default)
        self._emit_class_heritage(node, symbol)
        body = self._first_child_of_type(node, "class_body")
        if body is None:
            return
        for member in body.named_children:
            if member.type == "comment" or member.has_error:
                continue
            if member.type in ("method_definition", "method_signature"):
                member_name_node = self._first_child_of_type(
                    member, "property_identifier", "identifier", "string"
                )
                if member_name_node is None:
                    continue
                member_name = (
                    self._string_value(member_name_node)
                    if member_name_node.type == "string"
                    else self._text(member_name_node)
                )
                is_property_accessor = any(
                    child.type in ("get", "set") for child in member.children
                )
                member_kind = SymbolKind.PROPERTY if is_property_accessor else SymbolKind.METHOD
                member_symbol = self._add_symbol(
                    kind=member_kind,
                    name=member_name,
                    parent_key=symbol.local_key,
                    parent_qualified=symbol.qualified_name,
                    node=member,
                    span_node=member,
                    doc_anchor=member,
                    body_types=frozenset({"statement_block"}),
                )
                if member.type == "method_definition":
                    self._walk_function_body(member, member_symbol.local_key, symbol.local_key)
            elif member.type in ("public_field_definition", "field_definition"):
                field_name_node = self._first_child_of_type(
                    member, "property_identifier", "identifier"
                )
                if field_name_node is None:
                    continue
                field_name = self._text(field_name_node)
                field_symbol = self._add_symbol(
                    kind=SymbolKind.PROPERTY,
                    name=field_name,
                    parent_key=symbol.local_key,
                    parent_qualified=symbol.qualified_name,
                    node=member,
                    span_node=member,
                    doc_anchor=member,
                )
                value_node = member.child_by_field_name("value")
                if value_node is None:
                    candidates = [
                        child
                        for child in member.named_children
                        if child.type
                        not in (
                            "property_identifier",
                            "identifier",
                            "type_annotation",
                            "accessibility_modifier",
                        )
                    ]
                    value_node = candidates[-1] if candidates else None
                if value_node is not None:
                    self._walk_value(
                        value_node, field_symbol.local_key, frozenset(), symbol.local_key
                    )

    def _handle_interface(
        self,
        node: Node,
        exported: bool,
        span_node: Node,
        doc_anchor: Node,
        force_default: bool,
    ) -> None:
        name_node = self._first_identifier(node)
        if name_node is None:
            return
        name = self._text(name_node)
        symbol = self._add_symbol(
            kind=SymbolKind.INTERFACE,
            name=name,
            parent_key=self.module_key,
            parent_qualified=self.module_qualified,
            node=node,
            span_node=span_node,
            doc_anchor=doc_anchor,
            body_types=frozenset({"interface_body"}),
            exported=exported,
        )
        self._emit_declaration_export(symbol, name, node, force_default)
        extends_clause = self._first_child_of_type(node, "extends_type_clause")
        if extends_clause is not None:
            for expr in extends_clause.named_children:
                target = self._type_target_text(expr)
                if target:
                    self._add_reference(
                        kind=ReferenceKind.EXTENDS,
                        source_key=symbol.local_key,
                        target=target,
                        node=expr,
                        evidence="typescript:extends_type_clause",
                    )
        body = self._first_child_of_type(node, "interface_body")
        if body is None:
            return
        for member in body.named_children:
            if member.type == "property_signature":
                member_name_node = self._first_child_of_type(
                    member, "property_identifier", "identifier", "string"
                )
                if member_name_node is None:
                    continue
                kind = SymbolKind.PROPERTY
            elif member.type == "method_signature":
                member_name_node = self._first_child_of_type(
                    member, "property_identifier", "identifier", "string"
                )
                if member_name_node is None:
                    continue
                kind = SymbolKind.METHOD
            else:
                continue
            member_name = (
                self._string_value(member_name_node)
                if member_name_node.type == "string"
                else self._text(member_name_node)
            )
            self._add_symbol(
                kind=kind,
                name=member_name,
                parent_key=symbol.local_key,
                parent_qualified=symbol.qualified_name,
                node=member,
                span_node=member,
                doc_anchor=member,
            )

    def _emit_class_heritage(self, node: Node, symbol: ExtractedSymbol) -> None:
        heritage = self._first_child_of_type(node, "class_heritage")
        if heritage is None:
            return
        for clause in heritage.named_children:
            if clause.type == "extends_clause":
                kind = ReferenceKind.EXTENDS
                evidence = "typescript:extends_clause"
            elif clause.type == "implements_clause":
                kind = ReferenceKind.IMPLEMENTS
                evidence = "typescript:implements_clause"
            else:
                continue
            for expr in clause.named_children:
                target = self._type_target_text(expr)
                if target:
                    self._add_reference(
                        kind=kind,
                        source_key=symbol.local_key,
                        target=target,
                        node=expr,
                        evidence=evidence,
                    )

    def _type_target_text(self, node: Node) -> str:
        if node.type in ("extends", "implements", "type_arguments", "comment"):
            return ""
        if node.type == "generic_type":
            inner = self._first_identifier(node)
            return self._text(inner) if inner is not None else ""
        if node.type in (
            "identifier",
            "type_identifier",
            "nested_type_identifier",
            "member_expression",
        ):
            text = self._text(node).strip()
            return "" if text in (",",) else text
        if node.type in ("extends_type_clause",):
            return ""
        text = self._text(node).strip()
        if "," in text or not text:
            return ""
        return text.split("<", 1)[0].strip()

    def _declarator_parts(self, declarator: Node) -> tuple[Node | None, Node | None]:
        name_node = declarator.child_by_field_name("name")
        value_node = declarator.child_by_field_name("value")
        named = list(declarator.named_children)
        if name_node is None and named:
            name_node = named[0]
        if value_node is None:
            candidates = [
                child
                for child in named
                if child is not name_node and child.type != "type_annotation"
            ]
            value_node = candidates[-1] if candidates else None
        return name_node, value_node

    def _binding_nodes(self, node: Node) -> list[Node]:
        kind = node.type
        if kind in ("comment", "type_annotation"):
            return []
        if kind in (
            "identifier",
            "shorthand_property_identifier_pattern",
            "shorthand_property_identifier",
        ):
            return [node]
        if kind == "pair":
            value = node.child_by_field_name("value")
            if value is None and node.named_children:
                value = node.named_children[-1]
            return self._binding_nodes(value) if value is not None else []
        if kind == "object_pattern":
            result: list[Node] = []
            for child in node.named_children:
                if child.type == "object_assignment_pattern":
                    if child.named_children:
                        result.extend(self._binding_nodes(child.named_children[0]))
                else:
                    result.extend(self._binding_nodes(child))
            return result
        if kind == "assignment_pattern":
            left = node.child_by_field_name("left")
            if left is None and node.named_children:
                left = node.named_children[0]
            return self._binding_nodes(left) if left is not None else []
        if kind == "rest_pattern":
            if node.named_children:
                return self._binding_nodes(node.named_children[-1])
            return []
        if kind in (
            "array_pattern",
            "required_parameter",
            "optional_parameter",
            "formal_parameters",
        ):
            result = []
            for child in node.named_children:
                if child.type == "type_annotation":
                    continue
                result.extend(self._binding_nodes(child))
            return result
        return []

    def _binding_names(self, node: Node) -> set[str]:
        return {self._text(item) for item in self._binding_nodes(node)}

    def _param_names(self, node: Node | None) -> frozenset[str]:
        if node is None:
            return frozenset()
        return frozenset(self._binding_names(node))

    def _collect_local_names(self, node: Node | None) -> frozenset[str]:
        if node is None:
            return frozenset()
        names: set[str] = set()
        stack: list[Node] = [node]
        while stack:
            current = stack.pop()
            kind = current.type
            if kind in (
                "comment",
                "type_annotation",
                "type_arguments",
                "type_parameters",
                "function_expression",
                "arrow_function",
                "method_definition",
                "class_declaration",
                "abstract_class_declaration",
                "interface_declaration",
                "type_alias_declaration",
                "enum_declaration",
            ):
                continue
            if kind in ("function_declaration", "generator_function_declaration"):
                ident = self._first_identifier(current)
                if ident is not None:
                    names.add(self._text(ident))
                continue
            if kind == "variable_declarator":
                name_node, _ = self._declarator_parts(current)
                if name_node is not None:
                    names.update(self._binding_names(name_node))
                continue
            if kind == "catch_clause":
                param = current.child_by_field_name("parameter")
                if param is None:
                    param = next(
                        (
                            child
                            for child in current.named_children
                            if child.type
                            in (
                                "identifier",
                                "object_pattern",
                                "array_pattern",
                                "rest_pattern",
                            )
                        ),
                        None,
                    )
                if param is not None:
                    names.update(self._binding_names(param))
                param_id = param.id if param is not None else None
                for child in reversed(current.named_children):
                    if child.id != param_id:
                        stack.append(child)
                continue
            for child in reversed(current.named_children):
                stack.append(child)
        return frozenset(names)

    def _walk_function_body(self, node: Node, source_key: str, class_key: str | None) -> None:
        formal = self._first_child_of_type(node, "formal_parameters")
        params = self._param_names(formal)
        body = node.child_by_field_name("body")
        if body is None:
            body = self._first_child_of_type(node, "statement_block")
        if body is None:
            return
        locals_set = params | self._collect_local_names(body)
        self._walk_value(body, source_key, locals_set, class_key)

    def _nested_function_body(
        self, node: Node, locals_set: frozenset[str]
    ) -> tuple[Node | None, frozenset[str]]:
        formal = self._first_child_of_type(node, "formal_parameters")
        params = self._param_names(formal)
        body = node.child_by_field_name("body")
        if body is None:
            candidate = self._first_child_of_type(node, "statement_block")
            if candidate is not None:
                body = candidate
            else:
                named = [
                    child
                    for child in node.named_children
                    if child.type
                    not in (
                        "identifier",
                        "formal_parameters",
                        "type_annotation",
                        "type_parameters",
                    )
                ]
                body = named[-1] if named else None
        if body is None:
            return None, locals_set
        nested_locals = locals_set | params | self._collect_local_names(body)
        return body, nested_locals

    def _walk_value(
        self,
        node: Node,
        source_key: str,
        locals_set: frozenset[str],
        class_key: str | None,
    ) -> None:
        stack: list[tuple[Node, str, frozenset[str], str | None]] = [
            (node, source_key, locals_set, class_key)
        ]
        while stack:
            current, current_source, current_locals, current_class = stack.pop()
            if current.is_missing:
                continue
            kind = current.type
            if kind in _SKIP_SUBTREE_TYPES:
                continue
            if kind == "call_expression":
                self._push_call_children(
                    current, current_source, current_locals, current_class, stack
                )
                continue
            if kind == "new_expression":
                self._push_new_children(
                    current, current_source, current_locals, current_class, stack
                )
                continue
            if kind == "member_expression":
                obj = current.child_by_field_name("object")
                if obj is None and current.named_children:
                    obj = current.named_children[0]
                if obj is not None:
                    stack.append((obj, current_source, current_locals, current_class))
                continue
            if kind in _IDENTIFIER_VALUE_TYPES:
                name = self._text(current)
                if name and name not in current_locals:
                    self._add_reference(
                        kind=ReferenceKind.REFERENCES,
                        source_key=current_source,
                        target=name,
                        node=current,
                        evidence="typescript:identifier",
                        extra={"context": "value"},
                    )
                continue
            if kind in ("lexical_declaration", "variable_declaration"):
                values: list[Node] = []
                for declarator in current.named_children:
                    if declarator.type != "variable_declarator":
                        continue
                    _, value_node = self._declarator_parts(declarator)
                    if value_node is not None:
                        values.append(value_node)
                for value in reversed(values):
                    stack.append((value, current_source, current_locals, current_class))
                continue
            if kind in ("function_declaration", "generator_function_declaration"):
                name_node = self._first_identifier(current)
                name = self._text(name_node) if name_node is not None else ""
                nested_source = current_source
                if name:
                    symbol = self._add_symbol(
                        kind=SymbolKind.FUNCTION,
                        name=name,
                        parent_key=current_source,
                        parent_qualified=self._qualified_name_for_key(current_source),
                        node=current,
                        span_node=current,
                        doc_anchor=current,
                        body_types=frozenset({"statement_block"}),
                    )
                    nested_source = symbol.local_key
                body, nested_locals = self._nested_function_body(current, current_locals)
                if body is not None:
                    stack.append((body, nested_source, nested_locals, current_class))
                continue
            if kind in (
                "function_expression",
                "arrow_function",
                "generator_function",
                "method_definition",
            ):
                body, nested_locals = self._nested_function_body(current, current_locals)
                if body is not None:
                    stack.append((body, current_source, nested_locals, current_class))
                continue
            if kind in ("class_declaration", "abstract_class_declaration"):
                continue
            if kind == "class":
                class_body = current.child_by_field_name("body")
                if class_body is None:
                    class_body = self._first_child_of_type(current, "class_body")
                if class_body is not None:
                    for member in reversed(class_body.named_children):
                        stack.append((member, current_source, current_locals, current_class))
                continue
            if kind.startswith("jsx"):
                self._push_jsx_children(
                    current, current_source, current_locals, current_class, stack
                )
                continue
            for child in reversed(current.named_children):
                stack.append((child, current_source, current_locals, current_class))

    def _contains_call(self, node: Node) -> bool:
        stack: list[Node] = [node]
        while stack:
            current = stack.pop()
            if current.type in ("call_expression", "new_expression"):
                return True
            stack.extend(reversed(current.named_children))
        return False

    def _member_chain_text(self, node: Node) -> str | None:
        parts: list[str] = []
        current: Node | None = node
        while current is not None and current.type == "member_expression":
            prop = current.child_by_field_name("property")
            if prop is None and current.named_children:
                prop = current.named_children[-1]
            obj = current.child_by_field_name("object")
            if obj is None and current.named_children:
                obj = current.named_children[0]
            if prop is None or obj is None:
                return None
            parts.append(self._text(prop))
            current = obj
        if current is None:
            return None
        if current.type in ("identifier", "this", "super"):
            parts.append(self._text(current))
            return ".".join(reversed(parts))
        return None

    def _push_call_children(
        self,
        node: Node,
        source_key: str,
        locals_set: frozenset[str],
        class_key: str | None,
        stack: list[tuple[Node, str, frozenset[str], str | None]],
    ) -> None:
        function = node.child_by_field_name("function")
        if function is None:
            named = [c for c in node.named_children if c.type != "arguments"]
            function = named[0] if named else None
        arguments = node.child_by_field_name("arguments")
        if arguments is None:
            arguments = self._first_child_of_type(node, "arguments")
        if function is None:
            if arguments is not None:
                stack.append((arguments, source_key, locals_set, class_key))
            return
        if function.type == "import":
            extra = {"dynamic": "true"}
            if arguments is not None:
                string_node = self._first_child_of_type(arguments, "string")
                if string_node is not None:
                    specifier = self._string_value(string_node)
                    if specifier:
                        extra["specifier"] = specifier
            self._add_reference(
                kind=ReferenceKind.CALLS,
                source_key=source_key,
                target="import",
                node=node,
                evidence="typescript:dynamic_import",
                extra=extra,
            )
            if arguments is not None:
                stack.append((arguments, source_key, locals_set, class_key))
            return
        target = ""
        if function.type == "identifier":
            target = self._text(function)
            extra = {"callee_kind": "identifier"}
            if target in locals_set:
                extra["local"] = "true"
            self._add_reference(
                kind=ReferenceKind.CALLS,
                source_key=source_key,
                target=target,
                node=node,
                evidence="typescript:call_expression",
                extra=extra,
            )
        elif function.type == "member_expression":
            chain = self._member_chain_text(function)
            target = chain if chain is not None else self._text(function).strip()
            self._add_reference(
                kind=ReferenceKind.CALLS,
                source_key=source_key,
                target=target,
                node=node,
                evidence="typescript:member_call",
                extra={"callee_kind": "member"},
            )
            obj = function.child_by_field_name("object")
            if obj is None and function.named_children:
                obj = function.named_children[0]
            if arguments is not None:
                stack.append((arguments, source_key, locals_set, class_key))
            if obj is not None and self._contains_call(obj):
                stack.append((obj, source_key, locals_set, class_key))
            return
        elif self._member_chain_text(function) is not None:
            target = self._member_chain_text(function) or ""
            self._add_reference(
                kind=ReferenceKind.CALLS,
                source_key=source_key,
                target=target,
                node=node,
                evidence="typescript:call_expression",
                extra={"callee_kind": "expression"},
            )
        else:
            if arguments is not None:
                stack.append((arguments, source_key, locals_set, class_key))
            stack.append((function, source_key, locals_set, class_key))
            return
        if arguments is not None:
            stack.append((arguments, source_key, locals_set, class_key))

    def _push_new_children(
        self,
        node: Node,
        source_key: str,
        locals_set: frozenset[str],
        class_key: str | None,
        stack: list[tuple[Node, str, frozenset[str], str | None]],
    ) -> None:
        constructor = node.child_by_field_name("constructor")
        if constructor is None:
            for child in node.named_children:
                if child.type not in ("arguments", "type_arguments"):
                    constructor = child
                    break
        arguments = node.child_by_field_name("arguments")
        if arguments is None:
            arguments = self._first_child_of_type(node, "arguments")
        if constructor is not None:
            if constructor.type == "member_expression":
                chain = self._member_chain_text(constructor)
                target = chain if chain is not None else self._text(constructor).strip()
            else:
                target = self._text(constructor).strip()
            if target:
                self._add_reference(
                    kind=ReferenceKind.CALLS,
                    source_key=source_key,
                    target=target,
                    node=node,
                    evidence="typescript:new_expression",
                    extra={"callee_kind": "new"},
                )
            if constructor.type not in ("identifier", "member_expression"):
                if arguments is not None:
                    stack.append((arguments, source_key, locals_set, class_key))
                stack.append((constructor, source_key, locals_set, class_key))
                return
        if arguments is not None:
            stack.append((arguments, source_key, locals_set, class_key))

    def _push_jsx_children(
        self,
        node: Node,
        source_key: str,
        locals_set: frozenset[str],
        class_key: str | None,
        stack: list[tuple[Node, str, frozenset[str], str | None]],
    ) -> None:
        kind = node.type
        name_node: Node | None = None
        if kind in ("jsx_opening_element", "jsx_self_closing_element", "jsx_closing_element"):
            name_node = node.child_by_field_name("name")
            if name_node is None and node.named_children:
                first = node.named_children[0]
                if first.type in (
                    "identifier",
                    "member_expression",
                    "jsx_identifier",
                    "nested_identifier",
                ):
                    name_node = first
        name_id = name_node.id if name_node is not None else None
        for child in reversed(node.named_children):
            if child.id == name_id:
                continue
            stack.append((child, source_key, locals_set, class_key))


def _is_identifier_byte(value: int) -> bool:
    return (65 <= value <= 90) or (97 <= value <= 122) or (48 <= value <= 57) or value in (95, 36)


def _mask_ambiguous_import_types(source: bytes) -> bytes:
    """Replace the `import` keyword of `typeof import('literal')` type queries.

    `tree-sitter-typescript` 0.23.2 misparses an expression-position type argument
    holding an import type query (`f<typeof import('x')>()`) as a relational
    expression plus an `ERROR (formal_parameters)` node. Replacing only the six
    bytes of the `import` keyword with an identifier of the same length keeps every
    byte offset valid, so the retried tree can still be read against the original
    source. String literals, template strings and comments are skipped: their text
    is never rewritten.
    """
    out = bytearray(source)
    index = 0
    length = len(source)
    while index < length:
        byte = source[index]
        if byte == 47 and index + 1 < length and source[index + 1] == 47:
            newline = source.find(b"\n", index + 2)
            index = length if newline == -1 else newline + 1
            continue
        if byte == 47 and index + 1 < length and source[index + 1] == 42:
            end = source.find(b"*/", index + 2)
            index = length if end == -1 else end + 2
            continue
        if byte in (39, 34):
            quote = byte
            index += 1
            while index < length:
                if source[index] == 92:
                    index += 2
                    continue
                if source[index] == quote:
                    index += 1
                    break
                index += 1
            continue
        if byte == 96:
            index += 1
            while index < length:
                if source[index] == 92:
                    index += 2
                    continue
                if source[index] == 96:
                    index += 1
                    break
                index += 1
            continue
        if (
            source.startswith(b"typeof", index)
            and (index == 0 or not _is_identifier_byte(source[index - 1]))
            and (index + 6 >= length or not _is_identifier_byte(source[index + 6]))
        ):
            import_start = index + 6
            while import_start < length and source[import_start] in b" \t\r\n":
                import_start += 1
            if source.startswith(b"import", import_start) and (
                import_start + 6 >= length or not _is_identifier_byte(source[import_start + 6])
            ):
                open_paren = import_start + 6
                while open_paren < length and source[open_paren] in b" \t\r\n":
                    open_paren += 1
                if open_paren < length and source[open_paren] == 40:
                    literal_start = open_paren + 1
                    while literal_start < length and source[literal_start] in b" \t\r\n":
                        literal_start += 1
                    if literal_start < length and source[literal_start] in (39, 34):
                        quote = source[literal_start]
                        cursor = literal_start + 1
                        closed = False
                        while cursor < length:
                            if source[cursor] == 92:
                                cursor += 2
                                continue
                            if source[cursor] in (10, 13):
                                break
                            if source[cursor] == quote:
                                closed = True
                                cursor += 1
                                break
                            cursor += 1
                        if closed:
                            close_paren = cursor
                            while close_paren < length and source[close_paren] in b" \t\r\n":
                                close_paren += 1
                            if close_paren < length and source[close_paren] == 41:
                                previous = index - 1
                                while previous >= 0 and source[previous] in b" \t\r\n":
                                    previous -= 1
                                if previous >= 0 and source[previous] == 60:
                                    out[import_start : import_start + 6] = b"aaaaaa"
                                    index = close_paren + 1
                                    continue
        index += 1
    return bytes(out)


class TypeScriptExtractor:
    """`LanguageExtractor` adapter for TypeScript, TSX, JavaScript and JSX."""

    VERSION = "2"

    def extract(self, source: bytes, relative_path: str) -> ExtractionResult:
        language = language_for_path(relative_path)
        if language is None:
            raise ValueError(f"unsupported source path {relative_path!r}")
        if language not in SUPPORTED_LANGUAGES:
            raise ValueError(f"unsupported language for TypeScript extractor: {language.value}")
        builder = _ExtractionBuilder(source, relative_path)
        try:
            tree = parse(language, source)
            if tree.root_node.has_error:
                masked = _mask_ambiguous_import_types(source)
                if masked != source:
                    retried = parse(language, masked)
                    if not retried.root_node.has_error:
                        tree = retried
        except Exception as exc:
            span = SourceSpan(1, 1, 1, 2)
            return ExtractionResult(
                relative_path=relative_path,
                language=language,
                errors=(ExtractionError(f"typescript parse error: {exc}", span),),
            )
        try:
            return builder.run(tree.root_node)
        except Exception as exc:
            span = SourceSpan(1, 1, 1, 2)
            builder.errors.append(
                ExtractionError(f"typescript extraction error: {type(exc).__name__}", span)
            )
            return builder.finish(tree.root_node)
