# Informe de avance — Mnemora / Quipu

> **Historical snapshot (2026-12-19).** This report predates MVP closure tasks
> T3–T8. Current status: all six phases are implemented on `feat/mvp-closure`;
> the requirement-by-requirement state is in
> [`mvp-closure-matrix.md`](mvp-closure-matrix.md), release contents and limits
> in [`release-notes.md`](release-notes.md), and local validation evidence in
> [`release-evidence.md`](release-evidence.md). Real Pi-session validation (T6)
> remains pending user-run evidence.

Fecha: 2026-12-19. Rama de trabajo: `feat/phase-4-advisor-context-engine`. Máquina objetivo: i5-4200M (Haswell, AVX2 sin VNNI), 2 núcleos / 4 hilos, ~12 GiB RAM.

## 1. Resumen ejecutivo

**Cinco de las seis fases del MVP están terminadas, revisadas y con PR abierto.** La especificación V1.1 define seis fases de implementación (17.4); las fases 0 a 4 están completas y la fase 5 (adaptador de Gentle Shell) queda por decidir. Los cinco PRs están apilados, cada uno con el CI en verde, y esperan el merge en orden.

- **Código:** 407 archivos, ~95.800 líneas añadidas sobre `main`, en 89 commits en la rama de la Fase 4.
- **Pruebas:** 948 en verde en la última ejecución completa, con `ruff` (format y lint), `mypy` estricto, `prettier` y contratos TS al día.
- **Verificación externa:** cada fase fue verificada por un agente independiente sobre un clon limpio; cada bloque de riesgo alto pasó por la revisión nativa antes de publicarse.
- **Pendiente de tí:** revisar y mergear los PRs #1 a #5, en orden. Decidir si arranca la Fase 5.

## 2. Estado por fase

| Fase | Contenido (spec 17.4)                                                                                         | PR          | Tamaño                                  | Estado                      |
| ---- | ------------------------------------------------------------------------------------------------------------- | ----------- | --------------------------------------- | --------------------------- |
| 0    | Fundación: monorepo, FastAPI, SQLite con migraciones, contratos, CI                                           | #1 → `main` | 79 archivos, ~6.500 líneas              | Terminada                   |
| 1    | Memory Foundation: modelo de memoria, fuentes y lineage, Ingestion Gateway, deduplicación, FTS5, recuperación | #2          | 127 archivos, ~12.600 líneas            | Terminada                   |
| 2    | Embedding Foundation: benchmark Granite 97M, ONNX vs OpenVINO, SQLite-Vector, caché exacta, borrado           | #3          | 185 archivos, ~21.900 líneas            | Terminada                   |
| 3    | Code Intelligence Graph: Tree-sitter (5 lenguajes), índice/sync incremental, consultas, `code.explore`, API   | #4          | 323 archivos, ~69.500 líneas            | Terminada                   |
| 4    | Advisor y Context Engine: contexto con RRF, dictamen asistido, veredictos y decisiones, auditoría             | #5          | 407 archivos, ~95.800 líneas acumuladas | Terminada                   |
| 5    | Adaptador de Gentle Shell: extensión Pi, captura del ciclo de vida                                            | —           | —                                       | Sin iniciar (decisión tuya) |

Cada fase tiene su documento de tareas en `odd/tasks/` (specs citadas textualmente, decisiones, tareas con el commit de evidencia) y su espejo en memoria.

## 3. Qué puede hacer el sistema hoy

**Memoria (Fase 1).** Ingesta validada con rechazo de secretos, deduplicación exacta por hash normalizado, idempotencia por clave, estados `CANDIDATE/ACTIVE/UNCERTAIN/DEPRECATED/DELETED` con transiciones legales, lineage completo (items, versiones, fuentes, evidencia, eventos append-only), búsqueda FTS5 con BM25 y filtros por tenant, proyecto y estado, y borrado coherente (FTS + vectores + caché en la misma transacción).

**Embeddings (Fase 2).** Granite 97M multilingüe (Apache 2.0, descarga selectiva de 584 MiB con revisión fijada y hashes verificados). Decisión de runtime medida en tu máquina: ONNX Runtime CPU con perfil INT8 por defecto; OpenVINO descartado por no aportar ganancia. Caché exacta por hash de contenido + perfil, independientemente del índice vectorial. SQLite-Vector con búsqueda exacta. Los vectores son invariantes al lote (corrección necesaria: en INT8 el padding cambiaba el resultado). Al borrar una memoria se eliminan sus vectores y las entradas de caché que solo ella alcanzaba, atómicamente.

**Código (Fase 3).** Extracción Tree-sitter de Python, TypeScript, TSX, JavaScript y JSX con ids deterministas y columnas en puntos de código. Resolución estática: nunca se crea una arista por coincidencia de nombre, y lo ambiguo, no resuelto o dinámico queda registrado aparte con candidatos y motivo. Indexador incremental con detección de cambios por hash (no por fecha), re-resolución solo de lo afectado, y garantía de equivalencia con el índice completo probada con pruebas de propiedad. Consultas acotadas y deterministas (búsqueda, símbolo, callers, callees, impacto, dependencias) y `code.explore` con presupuesto garantizado y fragmentos verificados contra el hash del archivo. Seguro: raíces autorizadas, exclusión de `.env`/claves/secrets, symlinks bloqueados (lectura por descriptores con `O_NOFOLLOW`), sin contenido de archivos en la base.

**Advisor y Context Engine (Fase 4).** El Context Engine construye un paquete de contexto acotado (presupuesto de bytes garantizado), con filtros aplicados antes de recuperar, tres canales fusionados con RRF, procedencia y citas, redacción de secretos y degradación independiente de cada canal. El Advisor es **asistido y sin LLM**: genera un dictamen estructurado con los 8 campos de la spec mediante reglas deterministas y explicables; confianza `LOW/MEDIUM/HIGH` (nunca `VERIFIED`), escalado para decisiones de impacto alto, irreversible, legal, de privacidad o seguridad, bloqueo solo recomendado en texto. Veredictos, decisiones del usuario y eventos de auditoría persistidos, con registros que no se pueden modificar ni borrar. Un puerto `DictamenGenerator` está listo para conectar un modelo en el futuro, bajo tu autorización explícita (el perfil lleva `external_models_allowed`, hoy en `false`).

## 4. Números medidos (tu máquina)

| Medida                                               | Resultado                                                                                     |
| ---------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Pruebas backend                                      | 948 pasadas, 0 fallos (~2 min)                                                                |
| Índice de código completo                            | 3,9 s por cada 1.000 archivos, lineal hasta 5.000 (antes de corregirlo: 154 s/1k, cuadrático) |
| Sincronizar 1 archivo cambiado (5.001 archivos)      | 1,7 s                                                                                         |
| Búsqueda de código p50/p95 (1.000 archivos)          | 292 / 426 ms                                                                                  |
| `code.explore` p50 (1.000 archivos)                  | 217 ms; respuesta ≤ 64 KiB por defecto                                                        |
| Búsqueda de memoria BM25 p50                         | ~30 ms                                                                                        |
| Calidad de contexto (50 consultas, modelo INT8 real) | RRF nDCG@10 0,899 vs 0,895 del mejor canal solo; Recall@10 0,97; 0 filtraciones de permisos   |
| Calidad de embeddings                                | Recall@5 0,952, MRR 1,0, nDCG@10 0,980                                                        |
| Búsqueda vectorial exacta                            | 100k vectores: p50 281 ms; 500k: 1,4 s                                                        |
| Evaluar con el Advisor / construir contexto          | 8-28 ms p50 (120 o 5.000 memorias)                                                            |
| Frescura al inicio de cada consulta                  | ~100-420 ms según tamaño (coste documentado; caché opcional disponible)                       |

## 5. Calidad: cómo se construyó

**Desarrollo ODD con delegación total:** cada unidad la escribió un subagente acotado por superficies de edición; yo como coordinador exploré, delegué, verifiqué y commiteé en unidades revisables (código, pruebas y documentación juntos, commits convencionales).

**Revisión nativa por bloques de riesgo.** Cada bloque de riesgo alto (esquemas nuevos, borrado irreversible, seguridad de raíces, autenticación) pasó por la revisión nativa antes de publicarse. En total se aprobaron ~15 candidaturas tras correcciones. Los hallazgos que la revisión y los verificadores encontraron, y que se corrigieron en el momento, incluyen defectos reales que las pruebas no habían pillado:

- Pérdida silenciosa de aristas entre archivos al re-indexar (crítico).
- Claves privadas PEM redactadas a medias: solo la cabecera, dejando el cuerpo (crítico).
- Directorios con barra invertida: 500 con fila de proyecto persistida (crítico).
- `tenant_id` tomado del cliente como autoridad, sin autenticación (crítico).
- Índice de código cuadrático: 6x peor por archivo a escala (medido y corregido).
- Vectores INT8 distintos según el lote (rompía la caché exacta).
- Borrado que no se recuperaba de un índice FTS corrupto; migraciones editadas antes de su primera publicación con checksum fijado por prueba.

**Verificación independiente por fase.** Un agente distinto, sobre un clon limpio y con la máquina sin tocar, repitió las comprobaciones clave: aislamiento, atomicidad, secretos, límites y rendimiento. Su último informe: todos los puntos cumplidos, sin bloqueantes.

## 6. Decisiones de producto que quedaron fijadas (documentadas en los PRs)

- **Advisor sin LLM en la Fase 4:** dictamen determinista; la conexión a un modelo exige tu autorización y configuración de perfil.
- **Autenticación mínima:** tenant fijado por el servidor (`MNEMORA_TENANT_ID`) y token opcional (`MNEMORA_API_TOKEN`, mínimo 16 caracteres). Sin usuarios ni multi-tenant real; eso debe venir del Core en fases posteriores.
- **Embeddings de código pospuestos** (lo permite la spec, ADR-015): FTS5 + grafo estructural bastaron en las mediciones.
- **Estados y fichas diferidas:** cola `MemoryChangeIntent`, tabla de aprobaciones, journal de sesión y almacén de artefactos quedan para después.
- **Tenants y comunidades:** aplazados por la spec; los modelos reservan `tenant_id` y `project_id`.

## 7. Pendientes y siguientes pasos

**En tus manos:**

1. **Mergear los PRs #1 a #5 en orden** (#1 primero). Tras cada merge retargeteo el siguiente contra `main` y compruebo el CI.
2. **Decidir la Fase 5** (adaptador de Gentle Shell: extensión Pi, captura del ciclo de vida, `code.explore` y herramientas `advisor.*` para el agente). Es también donde los mensajes visibles de lo que hace el cerebro ("memoria guardada", "dictamen pendiente") tienen su lugar natural.
3. **Decidir el modelo de autenticación definitivo** si el sistema dejará de ser local de un solo usuario.

**Deuda conocida documentada (ninguna bloqueante):**

- La calibración de RRF resultó insensible a `k` y pesos en el corpus actual; haría falta un corpus más difícil para afinar.
- La comprobación de frescura al inicio de cada consulta es el principal coste de latencia de lectura; hay caché opcional desactivada por defecto.
- Los alias de `tsconfig`, los paquetes de `node_modules` y el despacho dinámico de Python quedan sin resolver, con su motivo registrado.
- Los endpoints de mantenimiento del Curador (promover, deprecar, borrar por HTTP) no existen; el servicio sí lo permite.

**Incidentes resueltos durante el desarrollo** (documentados para no repetirlos): scripts de `node_modules` rotos por un verificador que mutó el workspace (reparados sin red); borrado accidental de la carpeta temporal de la sesión (sin pérdida de código); archivos residuales de verificadores limpiados.
