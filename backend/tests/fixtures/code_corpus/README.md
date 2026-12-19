# Code intelligence fixture corpus (S14, D11)

Synthetic projects used by the code-intelligence tests (`python_project/` and
`typescript_project/`). They are small on purpose and every expectation is
hand-verified in each project's `expected.json`. The extractors and resolvers from
T2/T3 must reproduce these manifests.

## Conventions (contract for manifests)

- **Module symbol**: every successfully parsed source file has one `module` symbol
  at line 1. Its `qualified_name` is the Python dotted module path (`app.models`;
  `app/__init__.py` -> `app`; a leading `src/` package prefix is stripped) or, for
  TS/JS, the repository-relative path without its extension (`src/lib/format`).
- **Qualified names**: `<module qualified name>.<scope chain joined with .>`, for
  example `app.models.User.greet` or `src/service.UserService.save`.
- **Symbol kinds**: Python `Enum` subclasses -> `enum`; `Protocol` classes ->
  `interface`; `@property` -> `property`; PEP 695 `type X = ...` -> `type_alias`;
  module-level `UPPER_CASE = ...` -> `constant`, other module-level assignments ->
  `variable`; functions -> `function`; class methods (including `__init__`) ->
  `method`. TS/JS: `interface` -> `interface`; `type X = ...` -> `type_alias`;
  `enum` -> `enum`; `const` -> `constant`; class fields and getters -> `property`;
  class methods and `constructor` -> `method`; interface method signatures ->
  `method`; interface property signatures -> `property`; functions -> `function`.
  Enum members, function-local variables and parameters are not symbols in V1 (D3).
- **Spans**: 1-based lines/columns; a decorated Python symbol starts at its first
  decorator line.
- **Exported declarations (TS/JS)**: every `export` declaration emits an `EXPORTS`
  edge from the module to the exported symbol; `export * from './m'` emits an
  `EXPORTS` edge to module `m`; `export { a as b } from './m'` emits an `EXPORTS`
  edge to `m.a`. Export-from statements do not emit `IMPORTS` edges.
- **Imports**: any import statement emits one `IMPORTS` edge from the importing
  module to the imported module. Python has no explicit `EXPORTS` statements, so
  Python manifests contain no `EXPORTS` edges; package `__init__` re-exports are
  modelled through import bindings during resolution.
- **Calls**: calls to a class (`User(...)`, `new User(...)`) are `CALLS` edges to the
  class symbol (`INSTANTIATES` is not implemented in V1, D3). Member calls on
  `self`/`this` use the enclosing class and its bases. `getattr(...)`,
  `importlib.import_module(...)` and dynamic `import(...)` are extracted as `CALLS`
  references and resolved as `UNSUPPORTED_DYNAMIC` / `dynamic_dispatch`.
- **References**: identifier value references that are not call targets, imports,
  type annotations or attribute/member names emit `REFERENCES`. Identifier values
  used as call arguments do emit `REFERENCES` (for example `print(LIMIT)`).
- **Confidence**: `RESOLVED_EXACT` for a single definition reached without
  indirection (same module/scope, direct/relative/aliased import binding,
  same-class `self`/`this` call, direct base class). `RESOLVED_STATIC` for a single
  deterministic definition reached through indirection (package or barrel
  re-exports, `export * from`, inherited-member lookup).
- **Unresolved identity**: `unresolved_refs` entries are unique by
  `(kind, source, name, confidence, reason)`; repeated call sites collapse to one
  entry. `name` is the reference target as written (module specifier or callee
  text, e.g. `self.notify`, `console.log`, `axios.get`, `import`). `candidates`
  lists qualified names of the ambiguous candidates.
- **Manifest identity**: `symbols` are unique by `(kind, qualified_name, file)`,
  `resolved_edges` by `(kind, source, target)`.

## Files created only in temporary copies

The committed corpus never contains real secrets or outbound symlinks. Test fixture
builders copy a project into `tmp_path` and materialize the remaining S14 items
there:

- `.env` and `secrets/auth.json` (secret-looking files matched by the D5 secret
  rules; creating them in the repository is blocked by the agent safety policy).
- a symlink pointing outside the project root (`outside-link`).

The `skipped` entries of `expected.json` cover both committed ignored locations
(`.venv/`, `node_modules/`) and the materialized secret files, so manifest
self-consistency is validated against a materialized copy.

## Scenario files

Files used by created/modified/moved/deleted scenarios (tests apply the scenarios to
temporary copies) are `python_project/app/extra.py`,
`python_project/app/version.py`, `typescript_project/src/extra.ts`.
