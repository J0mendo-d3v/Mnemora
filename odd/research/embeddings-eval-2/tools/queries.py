#!/usr/bin/env python3
"""Build queries.jsonl for round 2.

Each entry: (id, lang, kind, split, hard_group, query, expected_ids).
The hard_group records the distractor cluster the query touches, for the
review document; it is not written to queries.jsonl.

Splits: about one third "dev", the rest "test". The "no_answer" group is
split the same way (4 dev, 8 test).

Usage: python3 tools/queries.py   (from odd/research/embeddings-eval-2)
"""
import json
import os

BASE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data"))

QUERIES = [
    # ---------- Spanish paraphrases: what lives where / the index ----------
    ("es-p01", "es", "paraphrase", "dev", "fts-expression",
     "por qué la búsqueda se queda vacía si la frase trae una palabra que no aparece en ninguna nota",
     ["w-018", "w-096"]),
    ("es-p02", "es", "paraphrase", "test", "wal-lock",
     "consejo vigente para que dos procesos no se pisen al escribir en la base",
     ["w-001", "w-003"]),
    ("es-p03", "es", "paraphrase", "test", "wal-lock",
     "valor que tiene ahora el tiempo de espera de bloqueo de SQLite",
     ["w-005"]),
    ("es-p04", "es", "paraphrase", "dev", "secret-path",
     "una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella",
     ["w-006", "w-009", "d-d13"]),
    ("es-p05", "es", "paraphrase", "test", "fts-tokenizer",
     "por qué buscar sin tildes encuentra igualmente las notas escritas con tilde",
     ["w-011", "w-010", "w-014"]),
    ("es-p06", "es", "paraphrase", "test", "delete",
     "qué queda registrado después de un borrado definitivo y qué desaparece para siempre",
     ["w-058", "d-s-049"]),
    ("es-p07", "es", "paraphrase", "dev", "authority",
     "quién calcula el nivel de confianza de una nota y si un asistente puede declarárselo solo",
     ["w-026", "d-s-060"]),
    ("es-p08", "es", "paraphrase", "test", "authority",
     "una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente",
     ["w-050", "w-051", "d-d03"]),
    ("es-p09", "es", "paraphrase", "test", "epistemic",
     "nota antigua cuando se cambia solo añadiendo una prueba nueva",
     ["w-046", "w-195", "d-t80"]),
    ("es-p10", "es", "paraphrase", "dev", "no-answer",
     "por qué no basta con cortar los resultados por parecido cuando una pregunta no tiene respuesta",
     ["w-111", "w-112"]),
    ("es-p11", "es", "paraphrase", "test", "rrf",
     "cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones",
     ["w-115", "w-117"]),
    ("es-p12", "es", "paraphrase", "test", "project-locations",
     "reconocer un directorio que se movió de sitio dentro del mismo proyecto",
     ["w-022", "w-085", "d-c-kind"]),
    ("es-p13", "es", "paraphrase", "dev", "secret-filter",
     "qué se hace con el valor que va después de la palabra token cuando no está claro si es secreto",
     ["w-031"]),
    ("es-p14", "es", "paraphrase", "test", "entities",
     "al corregir una nota, qué pasa con las entidades que tenía en la versión anterior",
     ["w-078", "w-081"]),
    ("es-p15", "es", "paraphrase", "test", "terminal",
     "cómo evitar que el texto de una nota ejecute comandos raros al mostrarse en pantalla",
     ["w-087"]),
    ("es-p16", "es", "paraphrase", "dev", "storage",
     "código que no puede ejecutarse en la máquina donde se instala Mnemora",
     ["w-064", "w-065"]),
    ("es-p17", "es", "paraphrase", "test", "duplicate",
     "cuándo dos notas distintas cuentan como la misma nota repetida",
     ["w-054"]),
    ("es-p18", "es", "paraphrase", "test", "delete",
     "el usuario borra la nota que había sustituido a otra: qué pasa con la sustituida",
     ["w-063"]),
    ("es-p19", "es", "paraphrase", "dev", "cases",
     "avisos que se cierran solos cuando desaparece la causa y avisos que solo cierra el usuario",
     ["w-090", "w-207"]),
    ("es-p20", "es", "paraphrase", "test", "emb-round1",
     "cuánto ocupa y cuánto tarda en la tarjeta cada modelo de vectores probado",
     ["w-100"]),
    ("es-p21", "es", "paraphrase", "test", "storage",
     "por qué cada escritura va metida en una sola transacción",
     ["w-066"]),
    ("es-p22", "es", "paraphrase", "dev", "as-of",
     "cuándo una memoria deja de usarse porque se pasó su fecha límite",
     ["w-048"]),
    ("es-p23", "es", "paraphrase", "test", "potion-runtime",
     "dónde guarda la librería el modelo descargado y cuándo deja de pedirlo por red",
     ["w-103"]),
    ("es-p24", "es", "paraphrase", "test", "mixed-id",
     "cómo comprobar desde fuera si una memoria confirmada tiene un cambio propuesto sin aplicar",
     ["w-186"]),
    ("es-p25", "es", "paraphrase", "test", "idempotency",
     "se cortó la conexión después de guardar y el cliente lo reintenta: pasa dos veces la nota",
     ["w-040", "w-041"]),

    # ---------- English paraphrases ----------
    ("en-p01", "en", "paraphrase", "dev", "fts-expression",
     "what the search sends to the full-text engine so user input cannot inject syntax",
     ["w-017", "w-015"]),
    ("en-p02", "en", "paraphrase", "test", "wal-lock",
     "why concurrent writers hit a lock error even in WAL mode",
     ["w-001", "w-003"]),
    ("en-p03", "en", "paraphrase", "test", "secret-path",
     "a repository folder whose path embeds a credential is refused instead of masked",
     ["w-006", "w-008"]),
    ("en-p04", "en", "paraphrase", "dev", "fts-tokenizer",
     "the tokenizer setting that lets queries ignore written accents",
     ["w-011", "w-010"]),
    ("en-p05", "en", "paraphrase", "test", "delete",
     "why a simple flagged-deletion design was turned down in favour of physical erasure",
     ["w-059"]),
    ("en-p06", "en", "paraphrase", "test", "delete",
     "how the second write after a lost reply stays idempotent without keeping erased text",
     ["w-043", "w-209"]),
    ("en-p07", "en", "paraphrase", "dev", "authority",
     "who is allowed to mark a memory as individually chosen rather than merely reported",
     ["w-029"]),
    ("en-p08", "en", "paraphrase", "test", "epistemic",
     "what makes a memory preliminary and which fields are expected",
     ["w-075", "w-052"]),
    ("en-p09", "en", "paraphrase", "test", "rrf",
     "adding two rankings by their positions instead of blending their scores",
     ["w-115"]),
    ("en-p10", "en", "paraphrase", "dev", "project-locations",
     "stitching a new copy of a repository to the existing workspace only after a human agrees",
     ["w-021", "w-022", "w-025", "w-024"]),
    ("en-p11", "en", "paraphrase", "test", "secret-filter",
     "how the tool behaves after a credential label when it cannot tell an innocent word from a secret",
     ["w-031", "d-d11"]),
    ("en-p12", "en", "paraphrase", "test", "entities",
     "each revision keeps the full set of named things it mentioned, earlier ones untouched",
     ["w-078", "d-d12"]),
    ("en-p13", "en", "paraphrase", "dev", "terminal",
     "why the core returns codes and clients phrase the human messages",
     ["w-088"]),
    ("en-p14", "en", "paraphrase", "test", "storage",
     "what happens to the database file when the process dies mid-write",
     ["w-183", "w-066", "d-c-open"]),
    ("en-p15", "en", "paraphrase", "test", "search-runtime",
     "a project search with an empty project identifier must match nothing rather than everything",
     ["w-070", "w-205"]),
    ("en-p16", "en", "paraphrase", "dev", "delete",
     "a deletion closes every open case of the memory keeping only minimal facts",
     ["w-061", "w-090"]),
    ("en-p17", "en", "paraphrase", "test", "emb-round1",
     "the round-1 corpus was too small and its labels were an AI draft",
     ["w-097"]),
    ("en-p18", "en", "paraphrase", "test", "potion-runtime",
     "why the checksum of the model file stops matching after the first load",
     ["w-102", "w-165"]),
    ("en-p19", "en", "paraphrase", "dev", "yzma-runtime",
     "why the native llama.cpp build must match the Go binding exactly",
     ["w-107"]),
    ("en-p20", "en", "paraphrase", "test", "no-answer",
     "why a dense retriever cannot simply return nothing when the topic is absent",
     ["w-114", "w-113"]),

    # ---------- Identifier queries ----------
    ("id-01", "code", "identifier_exact", "dev", "code-dup",
     "ExactDuplicate", ["w-135", "w-136"]),
    ("id-02", "code", "identifier_exact", "test", "code-search",
     "buildFTSExpression", ["w-015", "w-130"]),
    ("id-03", "code", "identifier_exact", "test", "code-save",
     "SaveMemory", ["w-125", "w-128"]),
    ("id-04", "code", "identifier_exact", "dev", "code-domain",
     "NormalizeTopicKey", ["w-137"]),
    ("id-05", "code", "identifier_exact", "test", "code-domain",
     "EffectiveAuthority", ["w-026", "w-139"]),
    ("id-06", "code", "identifier_exact", "test", "code-delete",
     "DeleteMemory", ["w-152"]),
    ("id-07", "code", "identifier_exact", "test", "code-cases",
     "EvaluateCompleteness", ["w-141", "w-075"]),
    ("id-08", "code", "identifier_exact", "dev", "wal-lock",
     "SQLITE_BUSY", ["w-001", "w-004"]),
    ("id-09", "code", "identifier_exact", "test", "storage",
     "schema_too_new", ["w-067"]),
    ("id-10", "code", "identifier_variant", "test", "code-dup",
     "exact duplicate", ["w-054", "w-135", "w-136", "d-c-exactduplicate", "d-c-duplicatequery"]),
    ("id-11", "code", "identifier_variant", "dev", "code-search",
     "build fts expression", ["w-015", "w-130", "d-c-searchtext"]),
    ("id-12", "code", "identifier_variant", "test", "code-save",
     "normalize content", ["w-127", "w-143", "d-f-348"]),
    ("id-13", "code", "identifier_variant", "test", "code-project",
     "project location by common dir", ["w-148", "w-022", "w-085"]),
    ("id-14", "code", "identifier_variant", "dev", "code-delete",
     "DELETE MEMORY", ["w-152"]),
    ("id-15", "code", "identifier_variant", "test", "code-cases",
     "resolve pending case", ["w-155", "w-156", "w-170"]),
    ("id-16", "code", "identifier_variant", "test", "code-save",
     "memory type valid", ["w-142", "w-140", "w-171"]),
    ("id-17", "code", "identifier_description", "dev", "code-domain",
     "the function that decides the authority of a version from provenance and confirmation",
     ["w-139", "w-026", "d-s-060"]),
    ("id-18", "code", "identifier_description", "test", "code-search",
     "the code that turns a raw query into a safe full-text expression",
     ["w-130", "w-015", "d-c-searchtext", "d-c-textquery"]),
    ("id-19", "code", "identifier_description", "test", "code-delete",
     "the record kept forever after a memory is erased, without its text",
     ["w-058", "w-153", "d-s-049"]),
    ("id-20", "code", "identifier_description", "test", "storage",
     "the check that refuses to open a database written by a newer schema version",
     ["w-067", "d-s-037", "d-t46", "d-c-schemaversion"]),
    ("id-21", "code", "identifier_description", "dev", "code-dup",
     "the lookup that finds an identical memory by normalised content and type",
     ["w-135", "w-054", "d-c-exactduplicate", "d-c-duplicatequery"]),
    ("id-22", "code", "identifier_description", "test", "code-dup",
     "the function that lowercases and strips accents from a topic label",
     ["w-137", "w-073", "d-c-normalizetopickey"]),
    ("id-23", "code", "identifier_description", "test", "code-domain",
     "the check that lists which expected fields a memory still lacks",
     ["w-141", "w-075"]),

    # ---------- Mixed Spanish sentences with an English identifier ----------
    ("mix-01", "mixed", "mixed_identifier", "dev", "code-delete",
     "si delete devuelve physical_cleanup incomplete qué hay que hacer después",
     ["w-062"]),
    ("mix-02", "mixed", "mixed_identifier", "test", "code-search",
     "cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente",
     ["w-015", "w-130", "d-c-textquery"]),
    ("mix-03", "mixed", "mixed_identifier", "test", "code-dup",
     "por qué ExactDuplicate excluye el propio memory_id al actualizar",
     ["w-136", "w-056", "w-135", "d-c-exactduplicate"]),
    ("mix-04", "mixed", "mixed_identifier", "test", "wal-lock",
     "por qué un search devuelve SQLITE_BUSY durante una migración",
     ["w-004"]),
    ("mix-05", "mixed", "mixed_identifier", "dev", "code-save",
     "qué campos devuelve SaveMemory cuando la memoria queda preliminary",
     ["w-125", "w-053"]),
    ("mix-06", "mixed", "mixed_identifier", "test", "code-project",
     "cómo se responde a confirm_project_link si la ruta lleva un secreto",
     ["w-006", "w-009"]),
    ("mix-07", "mixed", "mixed_identifier", "test", "code-secret",
     "dónde vive secretdetect y por qué no se llama secrets",
     ["w-035", "w-146", "w-033"]),
    ("mix-08", "mixed", "mixed_identifier", "test", "search-runtime",
     "qué hace include_proposals cuando todavía no existe ninguna propuesta",
     ["w-071"]),
    ("mix-09", "mixed", "mixed_identifier", "dev", "project-locations",
     "qué es el match_token que devuelve status cuando hay possible_match",
     ["w-185", "w-151"]),
    ("mix-10", "mixed", "mixed_identifier", "test", "topic-key",
     "por qué topic_key no se guarda en deletion_marks",
     ["w-076", "d-s-049"]),
    ("mix-11", "mixed", "mixed_identifier", "test", "cases",
     "qué devuelve curate true en status además de los casos",
     ["w-093", "w-200"]),
    ("mix-12", "mixed", "mixed_identifier", "test", "code-delete",
     "qué borra DeleteMemory de idempotency_keys y qué conserva",
     ["w-209", "w-152"]),
    ("mix-13", "mixed", "mixed_identifier", "test", "yzma-runtime",
     "por qué con yzma el segundo texto fallaba hasta limpiar la caché KV",
     ["w-108"]),
    ("mix-14", "mixed", "mixed_identifier", "test", "rrf",
     "qué constante usa rrf_k en la fusión por rango recíproco",
     ["w-115", "w-116", "w-117"]),
    ("mix-15", "mixed", "mixed_identifier", "test", "code-cases",
     "qué valores acepta resolve en resolution y quién puede usarlo",
     ["w-156", "w-091"]),

    # ---------- No answer (12): nothing in the corpus answers these ----------
    ("na-01", "es", "no_answer", "dev", "-",
     "cómo se configura la replicación de PostgreSQL en Kubernetes", []),
    ("na-02", "en", "no_answer", "test", "-",
     "how to configure PostgreSQL replication on Kubernetes", []),
    ("na-03", "es", "no_answer", "test", "-",
     "cuál es la política de vacaciones del equipo de ventas", []),
    ("na-04", "es", "no_answer", "test", "-",
     "receta de arepas con queso para el desayuno del domingo", []),
    ("na-05", "en", "no_answer", "test", "-",
     "best noise-cancelling headphones for open plan offices", []),
    ("na-06", "es", "no_answer", "dev", "-",
     "cómo renovar el pasaporte en la comisaría del barrio", []),
    ("na-07", "en", "no_answer", "test", "-",
     "how to set up a Tailscale exit node on a Raspberry Pi", []),
    ("na-08", "es", "no_answer", "test", "-",
     "qué planta trepadora aguanta mejor el sol de la tarde en un balcón", []),
    ("na-09", "en", "no_answer", "dev", "-",
     "which programming language is fastest for plotting financial time series", []),
    ("na-10", "es", "no_answer", "test", "-",
     "horario de apertura de la biblioteca municipal en agosto", []),
    ("na-11", "en", "no_answer", "test", "-",
     "how much RAM does the latest iPhone need for video editing", []),
    ("na-12", "es", "no_answer", "dev", "-",
     "cómo se declara una donación de sangre en la comunidad autónoma", []),
]


def main():
    memories = {}
    for line in open(os.path.join(BASE, "memories.jsonl"), encoding="utf-8"):
        if not line.strip():
            continue
        m = json.loads(line)
        memories[m["id"]] = m
    out = []
    ids = set()
    for qid, lang, kind, split, group, text, expected in QUERIES:
        if qid in ids:
            raise SystemExit("duplicate query id: " + qid)
        ids.add(qid)
        for e in expected:
            if e not in memories:
                raise SystemExit("query %s expects unknown memory %s" % (qid, e))
        if kind == "no_answer" and expected:
            raise SystemExit("no_answer query with expected ids: " + qid)
        if kind != "no_answer" and not expected:
            raise SystemExit("answered query without expected ids: " + qid)
        out.append(
            {
                "id": qid,
                "lang": lang,
                "kind": kind,
                "split": split,
                "group": group,
                "query": text,
                "expected": expected,
            }
        )
    path = os.path.join(BASE, "queries.jsonl")
    with open(path, "w", encoding="utf-8") as f:
        for q in out:
            f.write(json.dumps(q, ensure_ascii=False) + "\n")
    from collections import Counter
    print("queries.jsonl: %d queries" % len(out))
    print("split:", dict(Counter(q["split"] for q in out)))
    print("kind:", dict(Counter(q["kind"] for q in out)))
    print("by split and group:")
    c = Counter()
    for q in out:
        g = "no_answer" if q["kind"] == "no_answer" else (
            "identifiers" if q["kind"].startswith("identifier") or q["kind"] == "mixed_identifier"
            else "spanish" if q["lang"] == "es" else "english")
        c[(q["split"], g)] += 1
    for k in sorted(c):
        print("  ", k, c[k])


if __name__ == "__main__":
    main()
