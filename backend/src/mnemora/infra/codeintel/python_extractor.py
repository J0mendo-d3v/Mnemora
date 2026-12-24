"""Tree-sitter Python extractor: symbols and syntactic references (S3, S6, S14, D3)."""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from typing import TYPE_CHECKING

from mnemora.code_intel.extraction import (
    ExtractedReference,
    ExtractedSymbol,
    ExtractionError,
    ExtractionResult,
    SourceSpan,
    code_point_column,
    collect_rationale_comments,
)
from mnemora.code_intel.kinds import Language, ReferenceKind, SymbolKind
from mnemora.infra.codeintel.grammars import parse
from mnemora.infra.codeintel.python_support import (
    DYNAMIC_SIMPLE_CALLS,
    module_qualified_name,
)

if TYPE_CHECKING:
    from tree_sitter import Node

_DEFINITION_TYPES = frozenset({"function_definition", "class_definition"})
_SCOPE_BOUNDARIES = frozenset(
    {"function_definition", "class_definition", "decorated_definition", "lambda"}
)
_COMPREHENSIONS = frozenset(
    {
        "list_comprehension",
        "set_comprehension",
        "dictionary_comprehension",
        "generator_expression",
    }
)
_ENUM_BASES = frozenset({"Enum", "IntEnum", "StrEnum"})
_SKIP_EXPRESSION_TYPES = frozenset(
    {
        "type",
        "comment",
        "pattern_list",
        "list_pattern",
        "tuple_pattern",
        "as_pattern_target",
        "list_splat_pattern",
        "dictionary_splat_pattern",
    }
)


@dataclass(frozen=True, slots=True)
class _Scope:
    key: str
    qualified_name: str
    kind: SymbolKind


class _PythonExtractorBuilder:
    def __init__(self, source: bytes, relative_path: str, module_name: str) -> None:
        self._source = source
        self._lines = source.split(b"\n")
        self._relative_path = relative_path
        self._module_name = module_name
        self._symbols: list[ExtractedSymbol] = []
        self._references: list[ExtractedReference] = []
        self._module_key = ""
        self._local_keys: set[str] = set()
        self._symbol_index_by_identity: dict[tuple[SymbolKind, str], int] = {}
        self._duplicates_dropped = 0

    def build(self) -> ExtractionResult:
        tree = parse(Language.PYTHON, self._source)
        root = tree.root_node
        module_span = self._module_span()
        module_symbol = self._add_symbol(
            SymbolKind.MODULE,
            self._module_name.split(".")[-1],
            self._module_name,
            module_span,
            signature=None,
            docstring=self._module_docstring(root),
            parent_key=None,
        )
        self._module_key = module_symbol.local_key
        module_scope = _Scope(module_symbol.local_key, self._module_name, SymbolKind.MODULE)
        for child in root.named_children:
            self._process_statement(child, module_scope, frozenset())

        errors = self._collect_errors(root, module_span)
        if errors and len(self._symbols) == 1:
            self._symbols.clear()
            self._references = [
                ref for ref in self._references if ref.source_key != self._module_key
            ]
        symbols = tuple(
            sorted(
                self._symbols,
                key=lambda item: (
                    0 if item.kind is SymbolKind.MODULE else 1,
                    item.span.start_line,
                    item.span.start_column,
                    item.span.end_line,
                    item.span.end_column,
                    item.kind.value,
                    item.qualified_name,
                ),
            )
        )
        references = tuple(
            sorted(
                self._references,
                key=lambda item: (
                    item.span.start_line,
                    item.span.start_column,
                    item.span.end_line,
                    item.span.end_column,
                    item.kind.value,
                    item.target,
                    item.source_key,
                ),
            )
        )
        raw_comments = [
            (self._text(node), self._span(node))
            for node in self._walk_all(root)
            if node.type == "comment"
        ]
        comments = collect_rationale_comments(
            raw_comments, language=Language.PYTHON, symbols=symbols
        )
        return ExtractionResult(
            relative_path=self._relative_path,
            language=Language.PYTHON,
            symbols=symbols,
            references=references,
            errors=errors,
            partial=bool(errors) and bool(symbols),
            duplicates_dropped=self._duplicates_dropped,
            comments=comments,
        )

    # -- node helpers ---------------------------------------------------------

    def _text(self, node: Node) -> str:
        return (node.text or b"").decode("utf-8", errors="replace")

    def _normalized_text(self, node: Node) -> str:
        return " ".join(self._text(node).split())

    def _column(self, row: int, byte_column: int) -> int:
        if row < 0 or row >= len(self._lines):
            return 1
        return code_point_column(self._lines[row], byte_column, first_line=row == 0)

    def _span(self, node: Node) -> SourceSpan:
        start_line = node.start_point.row + 1
        end_line = node.end_point.row + 1
        start_column = self._column(node.start_point.row, node.start_point.column)
        end_column = self._column(node.end_point.row, node.end_point.column)
        if end_line == start_line and end_column <= start_column:
            end_column = start_column + 1
        return SourceSpan(start_line, start_column, end_line, end_column)

    def _module_span(self) -> SourceSpan:
        end_line = max(1, len(self._lines))
        if end_line == 1:
            first = self._lines[0]
            end_column = max(2, code_point_column(first, len(first), first_line=True))
        else:
            last = self._lines[-1]
            end_column = code_point_column(last, len(last))
        return SourceSpan(1, 1, end_line, end_column)

    def _add_symbol(
        self,
        kind: SymbolKind,
        name: str,
        qualified_name: str,
        span: SourceSpan,
        *,
        signature: str | None,
        docstring: str | None,
        parent_key: str | None,
    ) -> ExtractedSymbol:
        identity = (kind, qualified_name)
        existing_index = self._symbol_index_by_identity.get(identity)
        if existing_index is not None:
            self._duplicates_dropped += 1
            existing = self._symbols[existing_index]
            if span.start_line >= existing.span.start_line:
                return existing
            symbol = ExtractedSymbol(
                local_key=existing.local_key,
                kind=kind,
                name=name,
                qualified_name=qualified_name,
                span=span,
                signature=signature,
                docstring=docstring,
                parent_key=parent_key,
            )
            self._symbols[existing_index] = symbol
            return symbol
        local_key = f"{kind.value}:{qualified_name}"
        suffix = 2
        candidate = local_key
        while candidate in self._local_keys:
            candidate = f"{local_key}:{suffix}"
            suffix += 1
        self._local_keys.add(candidate)
        symbol = ExtractedSymbol(
            local_key=candidate,
            kind=kind,
            name=name,
            qualified_name=qualified_name,
            span=span,
            signature=signature,
            docstring=docstring,
            parent_key=parent_key,
        )
        self._symbol_index_by_identity[identity] = len(self._symbols)
        self._symbols.append(symbol)
        return symbol

    def _add_reference(
        self,
        kind: ReferenceKind,
        source_key: str,
        target: str,
        span: SourceSpan,
        evidence: str,
        extra: dict[str, str] | None = None,
    ) -> None:
        target = target.strip()
        if not target:
            return
        cleaned = {key: value for key, value in (extra or {}).items() if value}
        self._references.append(
            ExtractedReference(
                kind=kind,
                source_key=source_key,
                target=target,
                span=span,
                evidence=evidence,
                extra=cleaned,
            )
        )

    def _subtree_has_error(self, node: Node) -> bool:
        return bool(node.has_error)

    def _header_has_error(self, node: Node) -> bool:
        for child in node.named_children:
            if child.type == "block":
                continue
            if self._subtree_has_error(child):
                return True
        return False

    # -- errors ---------------------------------------------------------------

    def _collect_errors(self, root: Node, module_span: SourceSpan) -> tuple[ExtractionError, ...]:
        errors: list[ExtractionError] = []
        seen: set[tuple[str, SourceSpan]] = set()
        for node in self._walk_all(root):
            if not (node.is_error or node.is_missing):
                continue
            span = self._error_span(node, module_span)
            if node.is_missing:
                message = f"missing {node.type}"
            else:
                snippet = self._normalized_text(node)
                message = f"invalid syntax: {snippet[:80]}" if snippet else "invalid syntax"
            key = (message, span)
            if key not in seen:
                seen.add(key)
                errors.append(ExtractionError(message, span))
        if root.has_error and not errors:
            errors.append(ExtractionError("syntax error", module_span))
        errors.sort(
            key=lambda item: (
                item.span.start_line if item.span is not None else 0,
                item.span.start_column if item.span is not None else 0,
                item.message,
            )
        )
        return tuple(errors)

    def _error_span(self, node: Node, fallback: SourceSpan) -> SourceSpan:
        if not node.is_missing and node.end_byte > node.start_byte:
            return self._span(node)
        parent = node.parent
        if parent is not None and parent.end_byte > parent.start_byte:
            return self._span(parent)
        return fallback

    def _walk_all(self, node: Node) -> list[Node]:
        nodes = [node]
        for child in node.children:
            nodes.extend(self._walk_all(child))
        return nodes

    # -- definitions and statements ------------------------------------------

    def _process_block(
        self,
        block: Node | None,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        if block is None:
            return
        for child in block.named_children:
            self._process_statement(child, scope, local_names)

    def _process_statement(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        node_type = node.type
        if node_type == "decorated_definition" or node_type in _DEFINITION_TYPES:
            self._handle_definition(node, scope, local_names)
        elif node_type == "type_alias_statement":
            self._handle_type_alias(node, scope)
        elif node_type in {"import_statement", "import_from_statement"}:
            self._handle_import(node, scope)
        elif node_type == "expression_statement":
            self._handle_expression_statement(node, scope, local_names)
        elif node_type == "for_statement":
            self._handle_control_flow(node, scope, local_names, skip_names={"left"})
        elif node_type in {
            "if_statement",
            "while_statement",
            "try_statement",
            "with_statement",
            "else_clause",
            "elif_clause",
            "except_clause",
            "finally_clause",
            "block",
            "with_item",
            "with_clause",
        }:
            self._handle_control_flow(node, scope, local_names)
        elif node_type in {"comment", "ERROR"}:
            return
        else:
            self._walk_statement_children(node, scope, local_names)

    def _handle_control_flow(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
        *,
        skip_names: set[str] | None = None,
    ) -> None:
        skipped = skip_names or set()
        for child in node.named_children:
            if child.type == "block":
                self._process_block(child, scope, local_names)
                continue
            if child.type in {
                "function_definition",
                "class_definition",
                "decorated_definition",
                "type_alias_statement",
                "expression_statement",
                "import_statement",
                "import_from_statement",
                "for_statement",
                "if_statement",
                "while_statement",
                "try_statement",
                "with_statement",
                "else_clause",
                "elif_clause",
                "except_clause",
                "finally_clause",
            }:
                self._process_statement(child, scope, local_names)
                continue
            if any(self._is_child_named(child, name) for name in skipped):
                continue
            self._walk_expr(child, scope, local_names)

    def _is_child_named(self, node: Node, field_name: str) -> bool:
        parent = node.parent
        if parent is None:
            return False
        mapped = parent.child_by_field_name(field_name)
        return mapped is not None and mapped.id == node.id

    def _walk_statement_children(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        for child in node.named_children:
            if child.type == "block":
                self._process_block(child, scope, local_names)
            elif child.type in {
                "function_definition",
                "class_definition",
                "decorated_definition",
                "type_alias_statement",
                "import_statement",
                "import_from_statement",
            }:
                self._process_statement(child, scope, local_names)
            elif child.type == "type":
                continue
            else:
                self._walk_expr(child, scope, local_names)

    def _handle_expression_statement(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        if not node.named_children:
            return
        inner = node.named_children[0]
        if inner.type == "assignment":
            if scope.kind is SymbolKind.MODULE:
                self._handle_module_assignment(inner, scope)
            right = inner.child_by_field_name("right")
            if right is not None:
                self._walk_expr(right, scope, local_names)
            return
        if inner.type == "augmented_assignment":
            right = inner.child_by_field_name("right")
            if right is not None:
                self._walk_expr(right, scope, local_names)
            return
        if inner.type == "string":
            return
        self._walk_expr(inner, scope, local_names)

    def _handle_module_assignment(self, assignment: Node, scope: _Scope) -> None:
        left = assignment.child_by_field_name("left")
        if left is None or left.type != "identifier":
            return
        name = self._text(left)
        kind = (
            SymbolKind.CONSTANT
            if name.isupper() and any(ch.isalpha() for ch in name)
            else SymbolKind.VARIABLE
        )
        self._add_symbol(
            kind,
            name,
            f"{scope.qualified_name}.{name}",
            self._span(assignment),
            signature=self._normalized_text(assignment),
            docstring=None,
            parent_key=scope.key,
        )

    def _handle_type_alias(self, node: Node, scope: _Scope) -> None:
        if self._header_has_error(node):
            return
        name_node = node.named_children[0] if node.named_children else None
        if name_node is None:
            return
        name = self._normalized_text(name_node)
        if not name:
            return
        self._add_symbol(
            SymbolKind.TYPE_ALIAS,
            name,
            f"{scope.qualified_name}.{name}",
            self._span(node),
            signature=self._normalized_text(node),
            docstring=None,
            parent_key=scope.key,
        )

    def _handle_definition(
        self,
        outer: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        decorators: list[Node] = []
        implementation = outer
        if outer.type == "decorated_definition":
            decorators = [child for child in outer.named_children if child.type == "decorator"]
            candidates = [
                child for child in outer.named_children if child.type in _DEFINITION_TYPES
            ]
            if not candidates:
                return
            implementation = candidates[0]
        if any(self._subtree_has_error(decorator) for decorator in decorators):
            return
        if self._header_has_error(implementation):
            return
        name_node = implementation.child_by_field_name("name")
        if name_node is None:
            return
        name = self._text(name_node)
        body = implementation.child_by_field_name("body")
        span = self._span(outer)
        signature = self._declaration_signature(implementation, body)
        docstring = self._docstring_of_block(body)
        if implementation.type == "function_definition":
            if scope.kind in {SymbolKind.CLASS, SymbolKind.INTERFACE, SymbolKind.ENUM}:
                kind = (
                    SymbolKind.PROPERTY
                    if any(self._is_property_decorator(item) for item in decorators)
                    else SymbolKind.METHOD
                )
            else:
                kind = SymbolKind.FUNCTION
            symbol = self._add_symbol(
                kind,
                name,
                f"{scope.qualified_name}.{name}",
                span,
                signature=signature,
                docstring=docstring,
                parent_key=scope.key,
            )
            child_scope = _Scope(symbol.local_key, symbol.qualified_name, kind)
            child_locals = self._function_local_names(implementation, local_names)
            self._process_block(body, child_scope, child_locals)
            return
        bases = self._class_bases(implementation)
        base_names = [self._normalized_text(base) for base in bases]
        last_parts = {base.rsplit(".", 1)[-1] for base in base_names}
        if "Protocol" in last_parts:
            kind = SymbolKind.INTERFACE
        elif last_parts & _ENUM_BASES:
            kind = SymbolKind.ENUM
        else:
            kind = SymbolKind.CLASS
        symbol = self._add_symbol(
            kind,
            name,
            f"{scope.qualified_name}.{name}",
            span,
            signature=signature,
            docstring=docstring,
            parent_key=scope.key,
        )
        for base, base_name in zip(bases, base_names, strict=True):
            self._add_reference(
                ReferenceKind.EXTENDS,
                symbol.local_key,
                base_name,
                self._span(base),
                "python:class_base",
            )
        child_scope = _Scope(symbol.local_key, symbol.qualified_name, kind)
        self._process_block(body, child_scope, frozenset())

    def _class_bases(self, node: Node) -> list[Node]:
        superclasses = node.child_by_field_name("superclasses")
        if superclasses is None:
            for child in node.named_children:
                if child.type == "argument_list":
                    superclasses = child
                    break
        if superclasses is None:
            return []
        bases: list[Node] = []
        for child in superclasses.named_children:
            if child.type in {"keyword_argument", "comment"}:
                continue
            bases.append(child)
        return bases

    def _decorator_name(self, decorator: Node) -> str:
        for child in decorator.named_children:
            return self._normalized_text(child)
        return ""

    def _is_property_decorator(self, decorator: Node) -> bool:
        name = self._decorator_name(decorator)
        return name == "property" or name.endswith((".setter", ".deleter", ".getter"))

    def _declaration_signature(self, node: Node, body: Node | None) -> str | None:
        limit = body.start_byte if body is not None else node.end_byte
        head_end = limit
        for child in node.children:
            if child.type == ":" and child.end_byte <= limit:
                head_end = child.end_byte
        if not (node.start_byte <= head_end <= node.end_byte):
            head_end = node.end_byte
        comment_ranges: list[tuple[int, int]] = []
        stack = [node]
        while stack:
            current = stack.pop()
            if current.start_byte >= head_end:
                continue
            if current.type == "comment":
                comment_ranges.append((current.start_byte, current.end_byte))
                continue
            stack.extend(current.children)
        pieces: list[bytes] = []
        cursor = node.start_byte
        for start, end in sorted(comment_ranges):
            if start > cursor:
                pieces.append(self._source[cursor:start])
            pieces.append(b" ")
            cursor = max(cursor, end)
        if cursor < head_end:
            pieces.append(self._source[cursor:head_end])
        raw = b"".join(pieces).decode("utf-8", errors="replace")
        signature = " ".join(raw.strip().split())
        signature = signature.rstrip(":").strip()
        return signature or None

    def _docstring_of_block(self, block: Node | None) -> str | None:
        if block is None or not block.named_children:
            return None
        first = block.named_children[0]
        if first.type != "expression_statement" or not first.named_children:
            return None
        string = first.named_children[0]
        if string.type != "string":
            return None
        return self._string_value(string)

    def _module_docstring(self, root: Node) -> str | None:
        if not root.named_children:
            return None
        first = root.named_children[0]
        if first.type != "expression_statement" or not first.named_children:
            return None
        string = first.named_children[0]
        if string.type != "string":
            return None
        return self._string_value(string)

    def _string_value(self, node: Node) -> str:
        raw = self._text(node)
        quote_index = next((i for i, ch in enumerate(raw) if ch in {"'", '"'}), -1)
        if quote_index < 0:
            return raw.strip()
        quote = raw[quote_index : quote_index + 3]
        if quote not in {'"""', "'''"}:
            quote = raw[quote_index]
        content = raw[quote_index + len(quote) :]
        if content.endswith(quote):
            content = content[: -len(quote)]
        return textwrap.dedent(content).strip()

    # -- imports --------------------------------------------------------------

    def _handle_import(self, node: Node, scope: _Scope) -> None:
        span = self._span(node)
        if node.type == "import_statement":
            for child in node.named_children:
                if child.type == "comment":
                    continue
                if child.type == "aliased_import":
                    named = child.named_children[0] if child.named_children else None
                    alias_node = child.named_children[-1] if len(child.named_children) > 1 else None
                    if named is None:
                        continue
                    module_name = self._normalized_text(named)
                    extra: dict[str, str] = {"level": "0", "module": module_name}
                    if alias_node is not None and alias_node is not named:
                        extra["alias"] = self._normalized_text(alias_node)
                    self._add_reference(
                        ReferenceKind.IMPORTS,
                        scope.key,
                        module_name,
                        span,
                        "python:import_statement",
                        extra,
                    )
                elif child.type in {"dotted_name", "identifier"}:
                    module_name = self._normalized_text(child)
                    self._add_reference(
                        ReferenceKind.IMPORTS,
                        scope.key,
                        module_name,
                        span,
                        "python:import_statement",
                        {"level": "0", "module": module_name},
                    )
            return
        named_children = [child for child in node.named_children if child.type != "comment"]
        if not named_children:
            return
        module_node = named_children[0]
        imported_nodes = named_children[1:]
        target_text = self._normalized_text(module_node)
        level = 0
        module_name = target_text
        if module_node.type == "relative_import":
            prefix = next(
                (child for child in module_node.named_children if child.type == "import_prefix"),
                None,
            )
            if prefix is not None:
                level = self._text(prefix).count(".")
            dotted = next(
                (child for child in module_node.named_children if child.type == "dotted_name"),
                None,
            )
            module_name = self._normalized_text(dotted) if dotted is not None else ""
        for imported in imported_nodes:
            imported_name = ""
            alias = ""
            if imported.type == "aliased_import":
                parts = [child for child in imported.named_children if child.type != "comment"]
                if parts:
                    imported_name = self._normalized_text(parts[0])
                if len(parts) > 1:
                    alias = self._normalized_text(parts[-1])
            elif imported.type in {"dotted_name", "identifier"}:
                imported_name = self._normalized_text(imported)
            elif imported.type == "wildcard_import":
                imported_name = "*"
            if not imported_name:
                continue
            extra = {"level": str(level), "imported": imported_name}
            if module_name:
                extra["module"] = module_name
            if alias:
                extra["alias"] = alias
            self._add_reference(
                ReferenceKind.IMPORTS,
                scope.key,
                target_text,
                span,
                "python:import_from_statement",
                extra,
            )

    # -- local names ----------------------------------------------------------

    def _function_local_names(
        self,
        function: Node,
        inherited: frozenset[str],
    ) -> frozenset[str]:
        names = set(inherited)
        parameters = function.child_by_field_name("parameters")
        if parameters is not None:
            self._collect_parameter_names(parameters, names)
        body = function.child_by_field_name("body")
        if body is not None:
            self._collect_bound_names(body, names)
        return frozenset(names)

    def _collect_parameter_names(self, node: Node, names: set[str]) -> None:
        node_type = node.type
        if node_type == "identifier":
            names.add(self._text(node))
            return
        if node_type in {"type", "keyword_separator", "positional_separator", "comment"}:
            return
        if node_type in {"typed_parameter", "typed_default_parameter", "default_parameter"}:
            mapped = node.child_by_field_name("name")
            if mapped is None:
                mapped = next(
                    (
                        child
                        for child in node.named_children
                        if child.type not in {"type", "comment"}
                        and not self._is_child_named(child, "value")
                    ),
                    None,
                )
            if mapped is not None:
                self._collect_parameter_names(mapped, names)
            return
        if node_type in {
            "list_splat_pattern",
            "dictionary_splat_pattern",
            "tuple_pattern",
            "list_pattern",
        }:
            for child in node.named_children:
                self._collect_parameter_names(child, names)
            return
        if node_type == "parameters":
            for child in node.named_children:
                self._collect_parameter_names(child, names)
            return

    def _collect_bound_names(self, node: Node, names: set[str]) -> None:
        node_type = node.type
        if node_type == "type":
            return
        if node_type in _SCOPE_BOUNDARIES:
            return
        if node_type == "assignment":
            self._pattern_names(node.child_by_field_name("left"), names)
            right = node.child_by_field_name("right")
            if right is not None:
                self._collect_bound_names(right, names)
            return
        if node_type == "augmented_assignment":
            self._pattern_names(node.child_by_field_name("left"), names)
            right = node.child_by_field_name("right")
            if right is not None:
                self._collect_bound_names(right, names)
            return
        if node_type == "named_expression":
            self._pattern_names(node.child_by_field_name("left"), names)
            right = node.child_by_field_name("right")
            if right is not None:
                self._collect_bound_names(right, names)
            return
        if node_type == "for_statement":
            self._pattern_names(node.child_by_field_name("left"), names)
        if node_type == "for_in_clause":
            self._pattern_names(node.child_by_field_name("left"), names)
        if node_type == "as_pattern":
            for child in node.named_children:
                if child.type == "as_pattern_target":
                    self._pattern_names(child, names)
                else:
                    self._collect_bound_names(child, names)
            return
        if node_type == "as_pattern_target":
            self._pattern_names(node, names)
            return
        for child in node.named_children:
            self._collect_bound_names(child, names)

    def _pattern_names(self, node: Node | None, names: set[str]) -> None:
        if node is None:
            return
        if node.type == "identifier":
            names.add(self._text(node))
            return
        if node.type in {"attribute", "subscript", "type", "comment"}:
            return
        if node.type == "as_pattern":
            for child in node.named_children:
                if child.type == "as_pattern_target":
                    self._pattern_names(child, names)
            return
        for child in node.named_children:
            self._pattern_names(child, names)

    # -- expressions ----------------------------------------------------------

    def _walk_expr(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        node_type = node.type
        if node_type in _SKIP_EXPRESSION_TYPES:
            return
        if node_type == "identifier":
            name = self._text(node)
            if name in local_names or name in {"self", "cls"}:
                return
            self._add_reference(
                ReferenceKind.REFERENCES,
                scope.key,
                name,
                self._span(node),
                "python:identifier_reference",
            )
            return
        if node_type == "call":
            self._walk_call(node, scope, local_names)
            return
        if node_type == "attribute":
            obj = node.child_by_field_name("object")
            if obj is not None:
                self._walk_expr(obj, scope, local_names)
            return
        if node_type == "keyword_argument":
            value = node.child_by_field_name("value")
            if value is not None:
                self._walk_expr(value, scope, local_names)
            return
        if node_type == "named_expression":
            value = node.child_by_field_name("right")
            if value is not None:
                self._walk_expr(value, scope, local_names)
            return
        if node_type == "as_pattern":
            if node.named_children:
                self._walk_expr(node.named_children[0], scope, local_names)
            return
        if node_type in {"assignment", "augmented_assignment"}:
            right = node.child_by_field_name("right")
            if right is not None:
                self._walk_expr(right, scope, local_names)
            return
        if node_type in _COMPREHENSIONS:
            self._walk_comprehension(node, scope, local_names)
            return
        if node_type in {"for_in_clause", "if_clause"}:
            for child in node.named_children:
                if self._is_child_named(child, "left"):
                    continue
                self._walk_expr(child, scope, local_names)
            return
        if node_type in {"lambda"}:
            body = node.child_by_field_name("body")
            parameters = node.child_by_field_name("parameters")
            names = set(local_names)
            if parameters is not None:
                self._collect_parameter_names(parameters, names)
            if body is not None:
                self._walk_expr(body, scope, frozenset(names))
            return
        for child in node.named_children:
            self._walk_expr(child, scope, local_names)

    def _walk_call(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        function = node.child_by_field_name("function")
        arguments = node.child_by_field_name("arguments")
        if function is not None:
            if function.type in {"identifier", "attribute"}:
                target = self._normalized_text(function)
                extra: dict[str, str] = {}
                if function.type == "identifier" and target in DYNAMIC_SIMPLE_CALLS:
                    extra["dynamic"] = "true"
                elif function.type == "attribute":
                    attribute = function.child_by_field_name("attribute")
                    receiver = function.child_by_field_name("object")
                    if (
                        attribute is not None
                        and self._text(attribute) == "import_module"
                        and receiver is not None
                        and self._text(receiver) == "importlib"
                    ):
                        extra["dynamic"] = "true"
                self._add_reference(
                    ReferenceKind.CALLS,
                    scope.key,
                    target,
                    self._span(node),
                    "python:call_expression",
                    extra,
                )
            else:
                self._walk_expr(function, scope, local_names)
        if arguments is not None:
            self._walk_expr(arguments, scope, local_names)

    def _walk_comprehension(
        self,
        node: Node,
        scope: _Scope,
        local_names: frozenset[str],
    ) -> None:
        names = set(local_names)
        for child in node.named_children:
            if child.type == "for_in_clause":
                self._pattern_names(child.child_by_field_name("left"), names)
        scoped_names = frozenset(names)
        for child in node.named_children:
            if child.type == "for_in_clause":
                right = child.child_by_field_name("right")
                if right is not None:
                    self._walk_expr(right, scope, local_names)
                for clause in child.named_children:
                    if clause is not right:
                        self._walk_expr(clause, scope, scoped_names)
            else:
                self._walk_expr(child, scope, scoped_names)


class PythonExtractor:
    """AST-only Python extractor using the pinned tree-sitter grammar (S3, D3)."""

    def extract(self, source: bytes, relative_path: str) -> ExtractionResult:
        module_name = module_qualified_name(relative_path)
        try:
            builder = _PythonExtractorBuilder(source, relative_path, module_name)
            return builder.build()
        except Exception as exc:  # pragma: no cover - defensive boundary for S14
            return ExtractionResult(
                relative_path=relative_path,
                language=Language.PYTHON,
                errors=(ExtractionError(f"extraction failed: {exc}"),),
            )
