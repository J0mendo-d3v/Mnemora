#!/usr/bin/env python3
"""Mechanically derive memories from this repository's own text.

Deterministic and reproducible: the same repository text produces the same
JSONL. Reads only docs/especificacion-nucleo.md, odd/tasks/*.md and the Go
sources under internal/. Writes only under odd/research/embeddings-eval-2/.

Usage: python3 tools/derive.py   (from odd/research/embeddings-eval-2)
"""
import glob
import json
import os
import re
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "memories-derived.jsonl")

ES_MARKERS = re.compile(
    r"\b(que|para|con|una|uno|los|las|del|por|sobre|cuando|entre|sin|desde|"
    r"hasta|según|pero|más|también|se|es|no|al|lo|su|sus|el|la|de)\b", re.I
)


def lang_of(text):
    hits = len(ES_MARKERS.findall(text))
    words = len(text.split())
    if words == 0:
        return "es"
    if hits / words > 0.18 or "ñ" in text or "á" in text or "ó" in text or "í" in text:
        return "es"
    return "en"


def first_sentence(text, limit=150):
    text = " ".join(text.split())
    m = re.search(r"(?<=[.!?])\s", text)
    s = text[: m.start()] if m else text
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0] + "…"
    return s


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def main():
    out = []
    seen = set()

    def add(mid, cue, content, lang, mtype, prov):
        if mid in seen:
            raise SystemExit("duplicate derived id: " + mid)
        seen.add(mid)
        out.append(
            {
                "id": mid,
                "retrieval_cue": " ".join(cue.split()),
                "content": " ".join(content.split()),
                "language": lang,
                "memory_type": mtype,
                "provenance": prov,
            }
        )

    # 1. Decisions D1...D13, D-E2-1...D-E2-11, D-E3-1...D-E3-11 from odd/tasks.
    n = 0
    for path in sorted(glob.glob(os.path.join(ROOT, "odd", "tasks", "*.md"))):
        rel = os.path.relpath(path, ROOT)
        for line in open(path, encoding="utf-8"):
            m = re.match(r"^- (D[-\w]*\d+)\.\s+(.*)$", line.strip())
            if not m:
                continue
            n += 1
            did, text = m.group(1), m.group(2).strip()
            lang = lang_of(text)
            if lang == "es":
                cue = "Decisión %s registrada en %s: %s" % (did, rel, first_sentence(text))
            else:
                cue = "Decision %s recorded in %s: %s" % (did, rel, first_sentence(text))
            add("d-d%02d" % n, cue, text, lang, "decision", "derived")

    # 2. Go doc comments of exported declarations under internal/.
    code_n = 0
    for path in sorted(glob.glob(os.path.join(ROOT, "internal", "**", "*.go"), recursive=True)):
        if path.endswith("_test.go"):
            continue
        rel = os.path.relpath(path, ROOT)
        lines = open(path, encoding="utf-8").read().split("\n")
        i = 0
        while i < len(lines):
            if not lines[i].startswith("//"):
                i += 1
                continue
            j = i
            block = []
            while j < len(lines) and lines[j].startswith("//"):
                t = lines[j][2:].strip()
                if t and not t.startswith("go:") and not t.startswith("Code generated"):
                    block.append(t)
                j += 1
            k = j
            while k < len(lines) and lines[k].strip() == "":
                k += 1
            m = (
                re.match(r"^(func|type|var|const)\s+(?:\([^)]*\)\s*)?([A-Z]\w*)", lines[k])
                if k < len(lines)
                else None
            )
            doc = " ".join(block)
            if m and len(doc) > 40:
                code_n += 1
                kind, name = m.group(1), m.group(2)
                mid = "d-c-%s" % slug(name)
                if mid in seen:
                    mid = "%s-%02d" % (mid, code_n)
                add(
                    mid,
                    "Go doc comment of %s %s in %s: %s" % (kind, name, rel, first_sentence(doc)),
                    doc + " Defined in %s as %s %s." % (rel, kind, name),
                    "en",
                    "semantic",
                    "derived",
                )
            i = j

    # 3. Specification rows of docs/especificacion-nucleo.md: the test rows
    # (T01...T151) and the other contract tables (data model, operations,
    # authority, cases, project identity, glossary), whatever section they sit
    # in. Header rows and dashed separator rows are skipped.
    spec = os.path.join(ROOT, "docs", "especificacion-nucleo.md")
    spec_n = 0
    t_n = 0
    tbl_n = 0
    section = ""
    header_seen = set()
    for line in open(spec, encoding="utf-8"):
        if line.startswith("## "):
            section = line[3:].strip()
            header_seen = set()
            continue
        if not line.startswith("|"):
            continue
        stripped = line.strip()
        if re.match(r"^\|[\s:\-|]+\|$", stripped):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if len(cells) < 2:
            continue
        key = (section, cells[0], cells[1][:40])
        if key in header_seen:
            continue
        header_seen.add(key)
        if cells[0] in ("ID", "Término", "Campo común", "Entidad", "Tabla", "Campo",
                        "Capa", "Puerto", "Dentro del núcleo", "status",
                        "epistemic_status", "provenance_level (origen)", "Desde",
                        "Condición sobre la versión vig", "Acción", "kind", "Regla",
                        "Resultado", "Caso", "Causa (`cause_code`)", "Operación",
                        "Corte"):
            continue
        if re.match(r"^T\d+[a-z]?$", cells[0]) and len(cells) >= 4:
            tid, rule, scenario, expected = cells[0], cells[1], cells[2], cells[3]
            t_n += 1
            add(
                "d-t%s" % tid[1:].lower(),
                "Regla de prueba %s de la especificación: %s" % (tid, first_sentence(scenario, 110)),
                "La prueba %s (%s) cubre: %s Su resultado observable es: %s"
                % (tid, rule, scenario, expected),
                "es",
                "semantic",
                "derived",
            )
            continue
        # A row of a contract table: keep its first two cells as the cue and
        # the whole row as content, in the specification's own words.
        if len(section) == 0 or section.startswith("4. Tres ejes"):
            pass
        tbl_n += 1
        body = " — ".join(c for c in cells if c)
        add(
            "d-s-%03d" % tbl_n,
            "Fila de la tabla de %s en docs/especificacion-nucleo.md: %s" % (section, cells[0]),
            body + " (sección «%s» de docs/especificacion-nucleo.md)" % section,
            lang_of(body),
            "semantic",
            "derived",
        )
        spec_n += 1

    # 4. Test function doc comments (or names) under internal/, so the corpus
    # also carries the vocabulary of the tests.
    test_n = 0
    for path in sorted(glob.glob(os.path.join(ROOT, "internal", "**", "*_test.go"), recursive=True)):
        rel = os.path.relpath(path, ROOT)
        lines = open(path, encoding="utf-8").read().split("\n")
        for idx, line in enumerate(lines):
            m = re.match(r"^func (Test\w+)\(", line)
            if not m:
                continue
            test_n += 1
            name = m.group(1)
            doc = ""
            if idx > 0 and lines[idx - 1].startswith("// "):
                doc = lines[idx - 1][3:].strip()
            add(
                "d-f-%03d" % test_n,
                "Prueba Go %s en %s: %s" % (name, rel, first_sentence(doc or name, 110)),
                "La prueba %s vive en %s. %s" % (name, rel, doc or "Comprueba el comportamiento nombrado por la prueba."),
                lang_of(doc or name),
                "procedural",
                "derived",
            )

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for m in out:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    print(
        "wrote %s: %d memories (decisions=%d, code_docs=%d, spec_rows=%d)"
        % (OUT, len(out), n, code_n, spec_n)
    )


if __name__ == "__main__":
    main()
