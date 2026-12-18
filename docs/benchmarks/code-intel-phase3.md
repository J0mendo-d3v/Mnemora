# Phase 3 — Code Intelligence Graph: POC and Benchmark

Date: 2026-12-18 (branch `feat/phase-3-code-intelligence`)

Scope so far: **T1 / S1, S2, S4, S5, S6, S7** POC evidence. T6 extends this file
with the D12 benchmark (indexing time per 1k files, search p50/p95, peak RSS and
`code.explore` payload size).

## POC: pinned grammars, versions and ABI (S1, S4, D2)

Tree-sitter grammars are base dependencies pinned with `==` in `backend/pyproject.toml`
and resolved in `backend/uv.lock`. They ship inside the wheels; nothing is downloaded
during indexing of a private repository (S4). The architecture tests forbid
`tree_sitter*` imports outside `backend/src/mnemora/infra/codeintel/` and require the
grammar adapter to import tree-sitter lazily.

| Package                  | Installed (pinned) | Grammar / language   | Language ABI | Minimum compatible ABI (runtime) |
| ------------------------ | ------------------ | -------------------- | -----------: | -------------------------------: |
| `tree-sitter`            | 0.27.0             | runtime              |           15 |                               13 |
| `tree-sitter-python`     | 0.25.0             | `python`             |           15 |                               13 |
| `tree-sitter-typescript` | 0.23.2             | `typescript`         |           14 |                               13 |
| `tree-sitter-typescript` | 0.23.2             | `tsx`                |           14 |                               13 |
| `tree-sitter-javascript` | 0.25.0             | `javascript`         |           15 |                               13 |
| `tree-sitter-javascript` | 0.25.0             | `jsx` (same grammar) |           15 |                               13 |
| `pathspec`               | 1.1.1              | ignore matching      |            — |                                — |

Runtime ABI window of the installed `tree_sitter` 0.27.0:
`LANGUAGE_VERSION = 15`, `MIN_COMPATIBLE_LANGUAGE_VERSION = 13`. Every grammar ABI
(14 or 15) lies inside that window, so `tree_sitter.Language(capsule)` accepts all of
them.

`backend/tests/test_code_intel_grammars.py` (GREEN):

- asserts the five packages are exactly pinned (`==`) and match the installed
  distribution metadata;
- loads `python`, `typescript`, `tsx`, `javascript` (and `jsx`, which shares the
  JavaScript grammar) through the pinned `tree_sitter` API, asserts the ABI is inside
  the runtime window and that the cached `Language` object is reused;
- parses a tiny snippet per language and asserts a clean tree (`has_error` false), plus
  a broken snippet that reports error nodes.

## POC: fixture corpus parsing (S14, D11)

The committed corpus under `backend/tests/fixtures/code_corpus/` contains
`python_project/` and `typescript_project/` (`.ts`, `.tsx`, `.js`, `.jsx`) with
hand-verified `expected.json` manifests and conventions documented in the corpus
`README.md`. `backend/tests/test_code_intel_corpus.py` validates each manifest
self-consistency (every referenced file exists, spans are inside the file, edges and
unresolved references use only valid kinds/confidences/reasons) and parses every
corpus file with the grammar adapter: the only files reporting syntax-error nodes are
the declared `PARSE_ERROR` and `PARTIAL` files (`app/broken.py`, `app/partial.py`,
`src/broken.ts`, `src/partial.ts`); every other file parses clean.

Secret-looking files (`.env`, `secrets/auth.json`) and the out-of-root symlink are
materialized inside temporary copies by the test fixture builder, never committed.
