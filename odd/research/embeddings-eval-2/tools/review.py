#!/usr/bin/env python3
"""Generate data/review.md: a Spanish review sheet for every query of round 2.

For each query it shows the text, its split, its group and the cue plus first
line of every memory marked as an answer, with a simple way to mark the
verdict. It also lists the hard distractor groups so the reviewer can see what
the query is competing against.

Usage: python3 tools/review.py   (from odd/research/embeddings-eval-2)
"""
import json
import os

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))

KIND_ES = {
    "paraphrase": "paráfrasis",
    "identifier_exact": "identificador exacto",
    "identifier_variant": "identificador con otro formato o separación",
    "identifier_description": "descripción en lenguaje natural del código",
    "mixed_identifier": "frase mixta español + identificador inglés",
    "no_answer": "sin respuesta",
}
GROUP_ES = {
    "spanish": "español",
    "english": "inglés",
    "identifiers": "identificadores",
    "mixed": "mixtas",
    "no_answer": "sin respuesta",
}
SPLIT_ES = {"dev": "dev (ajuste)", "test": "test (solo informe)"}


def first_line(text, n=120):
    s = " ".join(text.split())
    return s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + "…"


def main():
    memories = {}
    order = []
    for line in open(os.path.join(BASE, "memories.jsonl"), encoding="utf-8"):
        if line.strip():
            m = json.loads(line)
            memories[m["id"]] = m
            order.append(m["id"])
    queries = [json.loads(l) for l in open(os.path.join(BASE, "queries.jsonl"), encoding="utf-8") if l.strip()]
    groups = json.load(open(os.path.join(BASE, "hard-groups.json"), encoding="utf-8"))
    mem_group = {}
    for g, ids in groups.items():
        for i in ids:
            mem_group[i] = g

    out = []
    w = out.append
    w("# Revisión del corpus y las consultas de la ronda 2")
    w("")
    w("Este documento existe para que puedas comprobar en unos 30 minutos si cada")
    w("consulta está bien etiquetada: es decir, si las memorias marcadas como")
    w("respuesta son realmente las que responden a la pregunta, y si falta alguna")
    w("o sobra alguna. Toda cifra de la ronda 2 es provisional hasta que revises")
    w("esto.")
    w("")
    w("- Corpus: `data/memories.jsonl` (%d memorias: %d derivadas de este repositorio y %d escritas a mano)."
      % (len(order), sum(1 for i in order if memories[i]["provenance"] == "derived"),
         sum(1 for i in order if memories[i]["provenance"] == "written")))
    w("- Consultas: `data/queries.jsonl` (%d consultas: %d dev y %d test)."
      % (len(queries), sum(1 for q in queries if q["split"] == "dev"),
         sum(1 for q in queries if q["split"] == "test")))
    w("- Cada consulta tiene: `id`, `lang`, `kind`, `split`, `group` (el grupo de")
    w("  distractores que toca), `query` y `expected` (los ids de TODAS las memorias")
    w("  que la responden).")
    w("")
    w("## Cómo marcar")
    w("")
    w("Para cada consulta hay una línea con tres casillas. Deja una `x` en la que")
    w("corresponda (o sustituye `[ ]` por `[x]`):")
    w("")
    w("- `ok`: las memorias marcadas son correctas y no falta ninguna.")
    w("- `mal`: alguna memoria marcada no responde a la consulta, o falta una que")
    w("  sí responde. En ese caso, anota al lado qué id sobra o falta (los ids están")
    w("  en la lista de abajo, y los puedes buscar en `memories.jsonl`).")
    w("- `ambigua`: la consulta admite varias lecturas y no está claro qué debería")
    w("  responder.")
    w("")
    w("Las consultas `dev` se usan para ajustar los umbrales de la ronda 2 y las")
    w("`test` solo para informar del resultado. Si cambias una etiqueta de `test`,")
    w("anótalo: la medición se repite.")
    w("")
    w("## Resumen para marcar")
    w("")
    w("| id | split | grupo | consulta (recortada) | ok | mal | ambigua | nota |")
    w("|---|---|---|---|---|---|---|---|")
    for q in queries:
        w("| `%s` | %s | %s | %s | [ ] | [ ] | [ ] | |"
          % (q["id"], q["split"], GROUP_ES.get(
              "no_answer" if q["kind"] == "no_answer" else
              ("identifiers" if q["kind"].startswith("identifier") or q["kind"] == "mixed_identifier"
               else ("spanish" if q["lang"] == "es" else "english")), "?"),
             first_line(q["query"], 70).replace("|", "\\|")))
    w("")
    w("## Consultas una a una")
    w("")
    w("En cada una: el texto exacto de la consulta, su grupo y, para cada memoria")
    w("marcada como respuesta, su pista de recuperación (`retrieval_cue`) y la")
    w("primera línea de su contenido (`content`). Las memorias derivadas llevan")
    w("`[derivada]` y las escritas `[escrita]`; su procedencia está también en el")
    w("campo `provenance` de `memories.jsonl`.")
    w("")
    last_split = None
    for q in queries:
        if q["split"] != last_split:
            last_split = q["split"]
            w("---")
            w("")
            w("### Bloque %s" % SPLIT_ES[last_split])
            w("")
        grp = ("no_answer" if q["kind"] == "no_answer" else
               ("identifiers" if q["kind"].startswith("identifier") or q["kind"] == "mixed_identifier"
                else ("spanish" if q["lang"] == "es" else "english")))
        w("#### `%s` — %s · %s · grupo de distractores: `%s`"
          % (q["id"], GROUP_ES[grp], KIND_ES[q["kind"]], q.get("group", "-")))
        w("")
        w("> %s" % q["query"])
        w("")
        if q["expected"]:
            w("Respuestas marcadas (%d):" % len(q["expected"]))
            w("")
            for eid in q["expected"]:
                m = memories[eid]
                prov = "[derivada]" if m["provenance"] == "derived" else "[escrita]"
                w("- `%s` %s **Pista:** %s" % (eid, prov, m["retrieval_cue"]))
                w("  **Contenido:** %s" % first_line(m["content"], 160))
            w("")
            g = q.get("group")
            if g in groups:
                others = [i for i in groups[g] if i not in q["expected"]]
                if others:
                    w("Distractores del mismo tema (NO son respuesta): %s"
                      % ", ".join("`%s`" % i for i in others[:8]))
                    w("")
        else:
            w("Sin respuesta: ninguna memoria del corpus responde a esta consulta.")
            w("")
        w("Marca: `[ ]` ok · `[ ]` mal (sobra/falta: ______) · `[ ]` ambigua")
        w("")

    w("---")
    w("")
    w("## Grupos de distractores duros")
    w("")
    w("Estos grupos reúnen memorias del mismo tema con respuestas distintas o")
    w("casi iguales. Sirven para que encontrar la correcta no sea trivial: una")
    w("consulta del grupo debe distinguir la memoria que responde de sus vecinas.")
    w("")
    w("| grupo | memorias | de qué trata |")
    w("|---|---|---|")
    for g in sorted(groups):
        ids = groups[g]
        sample = memories[ids[0]]["retrieval_cue"]
        w("| `%s` | %d | %s |" % (g, len(ids), first_line(sample, 80).replace("|", "\\|")))
    w("")
    w("## Consultas del usuario")
    w("")
    w("`data/queries-user.jsonl` está vacío a propósito: ahí van tus 10–15")
    w("consultas, escritas como se las harías a tu agente. El campo `expected` se")
    w("deja vacío hasta que tú marques qué memorias responden; el campo `split`")
    w("puede quedar vacío (se tratará como test). La descripción de cada campo")
    w("está en la cabecera del propio fichero.")
    w("")

    path = os.path.join(BASE, "review.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print("wrote %s (%d lines)" % (path, len(out)))


if __name__ == "__main__":
    main()
