# Revisión profunda de Mnemora / Quipu 0.1.0

- **Repositorio:** https://github.com/J0mendo-d3v/Mnemora
- **Código revisado:** el zip entregado, idéntico a `main` en el commit `1b81da9` (22-12-2026)
- **Alcance:** backend Python, migraciones SQL, adaptador Pi, consola web, instalador, CI y documentación
- **Método:** lectura del código, ejecución de sus pruebas y reproducción de los fallos contra la API real con bases temporales

Cada hallazgo indica cómo se comprobó:

- **[R] Reproducido:** ejecuté el caso y observé el fallo.
- **[L] Lectura:** se deduce del código, pero no lo ejecuté.

Las rutas del backend son relativas a `backend/src/mnemora/` y las del adaptador a `integrations/pi-adapter/src/`.

---

## 1. Conclusión

La ingeniería es sólida: tipado estricto, 1.350 pruebas de backend, migraciones con checksum, límites en casi todo y documentación honesta. **El problema está en el producto: las piezas funcionan por separado, pero el ciclo guardar → recuperar → usar no se cierra con la instalación por defecto.**

Hay cuatro fallos que conviene corregir antes que cualquier función nueva:

1. **La memoria se corrompe al guardarla.** Todo pasa a minúsculas y pierde los saltos de línea (C1).
2. **Las preguntas en lenguaje natural casi nunca encuentran nada.** La búsqueda exige que aparezcan todas las palabras (C2).
3. **Lo que guarda el agente queda invisible.** Nace como `CANDIDATE` y ni el adaptador, ni la CLI, ni la web permiten aprobarlo (C3).
4. **El Advisor ignora las restricciones.** Recomendó MongoDB con una memoria activa que decía «never use mongodb» (C4).

Las pruebas no los detectan porque varias dan por bueno el comportamiento defectuoso, y porque la métrica de calidad destacada se mide con una configuración distinta de la que recibe el usuario.

Probé un parche pequeño para C1, C2, C4, A2 y A9. Funciona y está en el [anexo A](#anexo-a-parche-probado).

### Resumen de hallazgos

| Gravedad | Cantidad | Qué significa |
| --- | ---: | --- |
| Crítica | 4 | Rompe el propósito del producto o destruye datos |
| Alta | 11 | Fuga de datos, pérdida silenciosa o función principal inutilizable |
| Media | 17 | Escala, consistencia, privacidad o resultados engañosos |
| Baja | 10 | Bordes, herramientas y mantenimiento |

---

## 2. Estado comprobado

| Comprobación | Resultado |
| --- | --- |
| `pytest` | 1.336 pasan, 13 omitidas, **1 falla** (B1) |
| `ruff check`, `ruff format`, `mypy --strict` | Sin errores |
| Pruebas del adaptador | 281 de 281 |
| `lint`, `format:check`, `typecheck`, `build` y pruebas web | Correctos |
| Contratos OpenAPI y tipos TypeScript | Al día |
| Sesión real en Pi | No comprobada; el proyecto también la declara pendiente (T6) |
| Modelo Granite real | No ejecutado; usé el proveedor falso del proyecto |

### Lo que está bien y conviene conservar

- Arquitectura por puertos y adaptadores, con pruebas que vigilan las dependencias entre módulos.
- Una sola vía de escritura de memoria (Curator), transacciones explícitas y eventos de solo anexado.
- Lectura de repositorios con descriptores y `O_NOFOLLOW`, que evita escapes por enlaces simbólicos.
- El grafo de código no inventa aristas: lo ambiguo se informa aparte con su motivo.
- Adaptador con cola acotada, cortacircuitos y reintentos que no bloquean la sesión.

---

## 3. Hallazgos críticos

### C1. La ingesta destruye el contenido original [R]

**Dónde:** `ingestion/gateway.py:31`, `memory/normalization.py:13`

La normalización para deduplicar (NFKC, minúsculas y espacios colapsados) también se usa como contenido almacenado.

```text
Entrada:  Usar `getUserById(ID)` de src/Api/UserRepo.ts:\n```python\ndef F(x):\n    if x: ...
Guardado: usar `getuserbyid(id)` de src/api/userrepo.ts: ```python def f(x): if x: ...
```

**Impacto**

- Identificadores, rutas en Linux, variables de entorno y URL quedan incorrectos.
- El código Python pierde la indentación, y con ella su significado. «Straße» se guarda como «strasse».
- El agente recibe después datos falsos con apariencia de memoria verificada.
- **No se puede recuperar:** el original no se conserva en ninguna tabla.

**Corrección**

- Guardar `observation.content.strip()` y usar la versión normalizada solo para `content_hash`.
- Decidir si «MAX» y «max» deben seguir siendo duplicados. Para código, recomiendo un hash sensible a mayúsculas.
- Marcar las memorias anteriores como «texto normalizado, original no disponible». Ninguna migración puede restaurarlas.

**Aceptación:** una prueba de ida y vuelta con código, rutas, saltos de línea y Unicode devuelve el mismo texto.

### C2. La búsqueda exige todas las palabras [R]

**Dónde:** `retrieval/query.py:16`; la usan `/v1/memory/search`, el Context Engine y el Advisor

Las palabras se unen con espacios, que en FTS5 significa `AND`. Con la memoria «La base de datos del proyecto es PostgreSQL 16 con pgvector»:

| Consulta | Resultados |
| --- | ---: |
| `PostgreSQL` | 1 |
| `base de datos` | 1 |
| `¿qué base de datos usamos en el proyecto?` | **0** |
| `PostgreSQL migración` | **0** |

Repetí la medición del canal léxico con el corpus del propio proyecto (120 memorias, 50 consultas). La variante actual reproduce sus cifras publicadas:

| Variante | Recall@10 | nDCG@10 | Consultas sin resultados |
| --- | ---: | ---: | ---: |
| `AND` (actual) | 0,32 | 0,529 | 18 de 50 |
| `OR` ordenado por BM25 | **0,75** | **0,769** | **0 de 50** |

En las 18 consultas parafraseadas, la versión actual falla en todas.

**Corrección**

- Usar `OR` con BM25 para memorias y mantener `AND` en la búsqueda de símbolos. Al cambiar ambas, tres pruebas de código empezaron a devolver símbolos de más.
- Quitar palabras vacías en español e inglés, y premiar frase exacta y cobertura de términos.
- Tratar las preguntas largas antes de cortarlas a 256 caracteres; hoy se descarta el resto.

### C3. El ciclo de memoria y el de código no se pueden completar [R]

**Dónde:** `tools/memory.ts`, `commands.ts:282`, `cli.py`, `apps/web`

- El agente guarda con `submit_observation` y la memoria nace `CANDIDATE`.
- La búsqueda devuelve solo `ACTIVE`, y el Context Engine nunca incluye candidatas.
- Los comandos de Pi son `status`, `pending`, `decide` y `snapshot`. Ninguno aprueba memorias.
- La CLI y la web tampoco. La única vía es una petición HTTP manual a `/promote`.

Con el código ocurre lo mismo: `mnemora_code` necesita un proyecto registrado e indexado, y no existe comando para `PUT /code`, `/index` ni `/sync`.

**Impacto:** quien siga el README tendrá una memoria que acepta datos y no devuelve ninguno.

**Corrección**

- Pi: `/mnemora:review`, `/mnemora:promote <id>`, `/mnemora:reject <id>`, `/mnemora:index` y `/mnemora:sync`, con confirmación humana.
- CLI: `mnemora memory list|show|promote|deprecate|delete` y `mnemora code register|index|sync|status`.
- Mostrar en el pie de Pi cuántas candidatas esperan revisión.
- Avisar en `search` cuando haya candidatas que coinciden, sin tratarlas como hechos.

**Aceptación:** una prueba de extremo a extremo guarda, aprueba y recupera una memoria usando solo la interfaz instalada.

### C4. El Advisor ignora las restricciones del proyecto [R]

**Dónde:** `advisor/rules.py:209` (`EVIDENCE_SECTIONS`)

Las memorias con «must», «never», «always», «debe» o «nunca» se clasifican como `CONSTRAINT`, y esa sección no participa en la puntuación.

```text
Memorias activas:
  database: never use mongodb in this project   ← CONSTRAINT, no puntúa
  database: mongodb driver is popular
  database: mongodb tutorial link
  database: postgresql installed

Resultado: recommend alt-1 (mongodb), confianza MEDIUM, sin objeción
```

**Impacto:** cuanto más tajante es una regla, menos pesa. Es lo contrario de lo que promete el Advisor.

**Corrección**

- Mínima: incluir `CONSTRAINT` en `EVIDENCE_SECTIONS`. En mi prueba el resultado pasa a «insufficient evidence».
- Completa: una restricción que se opone a una alternativa debe **vetarla** o forzar `OBJECTION`, no solo restar puntos.

---

## 4. Hallazgos altos

### A1. La búsqueda semántica está apagada en tres sitios [R]

**Dónde:** `context_engine/models.py:61`, `config/settings.py:40`, `tools/context.ts`

Para que funcione hacen falta, a la vez, `semantic=true` en la petición, `semantic=true` en el perfil y `MNEMORA_EMBEDDING_INDEXING_ENABLED=true`. Además:

- El adaptador no envía `channels`, así que `mnemora_context build` **nunca** usa el canal semántico.
- La instalación documentada con `uv tool install` no incluye el extra `embeddings` ni descarga el modelo.
- No hay reindexado: las memorias creadas antes de activar la opción nunca obtienen vector, ni al volver a ingerirlas.

**Consecuencia:** el Recall@10 de 0,97 publicado corresponde a léxico más semántico. Por defecto, la memoria se recupera solo con el canal léxico, cuyo valor publicado es 0,32.

**Corrección:** un único modo `auto` que use el canal semántico si está disponible, `mnemora embeddings install|status|reindex`, y publicar la métrica de la configuración por defecto junto a la óptima.

### A2. Una página web puede leer memorias y código por DNS rebinding [R en servidor]

**Dónde:** `api/app.py:105`

Sin token, la API acepta cualquier cabecera `Host`. Con `Host: evil.example:8000` obtuve `200` al listar memorias, registrar una carpeta, indexarla y **leer fragmentos de su código** con `code/explore`.

El riesgo aceptado F4 solo contempla «otros procesos o usuarios» locales. Un navegador que visite una página maliciosa también llega al loopback. No probé un ataque completo desde un navegador, y algunos navegadores lo mitigan en parte.

**Corrección:** validar `Host` contra loopback, rechazar `Origin` ajenos en mutaciones y generar un token local por defecto en `mnemora setup`, con permisos `0600`.

### A3. La consola web queda abierta a la red local [R]

**Dónde:** `apps/web/package.json:7-9`

`next dev` y `next start` escuchan en todas las interfaces. Al arrancarla, respondió `200` por la IP de red de la máquina. No tiene autenticación y **usa el token del servidor por el visitante**, por lo que anula la protección de la API. `security-review.md` (F4) afirma que la consola escucha en loopback por defecto.

**Corrección:** `next dev -H 127.0.0.1` y `next start -H 127.0.0.1`, y exigir autenticación propia si se expone.

### A4. El filtro de secretos deja pasar formatos comunes [R]

**Dónde:** `ingestion/sanitization.py:8`; las mismas reglas están en `scrub.py`, `redaction.py` y `redact.ts`

Todos estos textos se guardaron con `201`:

| Formato | Motivo |
| --- | --- |
| `DB_PASSWORD=…`, `AWS_SECRET_ACCESS_KEY=…` | `\b` no corta después de `_`, y falta `secret_access_key` |
| `{"password": "…"}` | La comilla rompe el patrón |
| `postgres://usuario:clave@host` | Sin regla |
| `github_pat_…`, `glpat-…`, `AIza…` | Sin regla |
| `token=…`, `contraseña: …` | Sin regla |
| Clave AWS en caracteres Unicode anchos | Se revisa antes de la normalización NFKC, así que no se reconoce |

El filtro tampoco revisa `actor`, `session_id`, `harness` ni `idempotency_key`, ni el `reason` del mantenimiento. Un `reason` con contraseña quedó en `audit_events`, **que no se puede borrar**.

**Corrección**

- Un catálogo único de reglas, generado para Python y TypeScript, basado en uno mantenido como el de gitleaks.
- Aplicarlo antes y después de NFKC, y a todos los campos de texto libre.
- Añadir detección por entropía como aviso, no como bloqueo.

### A5. La memoria global y de usuario no funciona [R]

**Dónde:** `memory/entities.py:16`, `tools/observation.ts:38`

- La herramienta ofrece `USER_MEMORY` y `PERSONAL_GLOBAL_KNOWLEDGE`, pero siempre envía el proyecto actual. El backend exige `*` y responde `422`: **dos de los tres tipos fallan siempre**.
- Si se guarda a mano con `*`, ningún proyecto la recupera, porque los filtros comparan `project_id` exacto.

**Corrección:** enviar `*` para esos tipos y consultar `project_id IN (?, '*')`, mostrando el ámbito de cada resultado.

### A6. Proyectos distintos comparten memoria [R]

**Dónde:** `config.ts:63`

El identificador es el nombre de la carpeta actual:

| Carpeta | `project_id` |
| --- | --- |
| `/home/u/clienteA/backend` | `backend` |
| `/home/u/clienteB/backend` | `backend` |
| `/home/u/repo` y `/home/u/repo/src` | `repo` y `src` |
| `/home/u/日本` y `/home/u/中文` | `project` y `project` |

**Impacto:** se mezclan datos de clientes distintos, y un mismo repositorio se divide según desde dónde se abra Pi.

**Corrección:** derivar el identificador de la raíz de Git más un hash del remoto o de la ruta, guardar un nombre legible aparte y ofrecer una migración explícita.

### A7. `code.explore` descarta los fragmentos de código [R]

**Dónde:** `tools/code.ts:96`

El backend calcula, verifica y presupuesta los fragmentos, pero el adaptador solo le dice al agente cuántos hay:

```text
symbols=2 relations=0 call_paths=0 snippets=2 unresolved=1
- svc.UserRepository [class] svc.py:1
```

**Corrección:** incluir fragmentos, rutas de llamada e impacto dentro de los 16 KiB de salida, y avisar si están desactualizados.

### A8. Las decisiones aceptadas expulsan a las memorias relevantes [R]

**Dónde:** `context_engine/budget.py:36`, `context_engine/sections.py:158`

`DECISION` es una sección protegida y entra aunque no tenga relación con la consulta. Al preguntar por «webhook backoff» con decisiones largas sobre el color de un botón:

| Decisiones aceptadas | Memoria del webhook | Presupuesto usado |
| ---: | --- | --- |
| 0 | Incluida | 1,2 de 32 KiB |
| 20 | Incluida | 23 de 32 KiB |
| 50 | **Expulsada** | 32 de 32 KiB |

Además, el texto que se conserva no sirve: `redis -> recommend alt-1 (score 0.0492)`. No dice qué era `alt-1`, y el motivo humano tampoco aparece.

**Corrección:** exigir relevancia mínima, reservar una cuota por sección (por ejemplo, 20 % para decisiones) y guardar el título de la alternativa junto con el motivo del usuario.

### A9. Reutilizar una clave de idempotencia pierde datos sin avisar [R]

**Dónde:** `curator/service.py:104`

Dos ingestas con la misma clave y contenido distinto: la segunda devuelve `200, duplicate: true` y **su contenido no se guarda**. Las rutas de mantenimiento sí responden `409`.

**Corrección:** comparar el hash de la petición y responder `409` si difiere.

### A10. El borrado definitivo no lo es [R]

**Dónde:** `curator/service.py`, tabla `advisor_verdicts`

- Tras borrar una memoria con consentimiento, su texto **sigue en el dictamen** que la citó y se puede leer con `GET /v1/advisor/verdicts/{id}`. `retention.md` no menciona esta copia.
- Las `evidence_refs` permanecen en `memory_events` (esto sí está documentado).
- Quedaron bytes del texto en el archivo SQLite incluso tras un checkpoint del WAL. La documentación lo advierte y deja `VACUUM` al operador.

**Corrección**

- Guardar en el dictamen referencias en lugar de texto, o redactar los dictámenes afectados dentro de la misma transacción.
- Activar `PRAGMA secure_delete` y la opción `secure-delete` de FTS5.
- Añadir `mnemora memory purge --verify`, que ejecute checkpoint y `VACUUM`.

### A11. El adaptador entrega el token a cualquier servicio del puerto 8000 [R]

**Dónde:** `autostart.ts:119`

Simulé un servicio ajeno que responde `200` a todo. El adaptador lo dio por válido y le envió el token en `/ready`, `/v1/advisor/verdicts` y `/v1/capture/events`, junto con los eventos de la sesión. `mnemora doctor` sí comprueba la identidad del servicio; el adaptador no.

**Corrección:** verificar la forma de `/health` antes de enviar credenciales. Mejor aún, un reto con HMAC o un socket Unix con permisos `0600`.

---

## 5. Hallazgos medios

| ID | Hallazgo | Evidencia | Corrección |
| --- | --- | --- | --- |
| M1 | **La polaridad del Advisor es engañosa.** Cualquier «no», «not» o «sin» convierte el texto en oposición (`rules.py:179`). | [R] «chose postgresql, not mysql» y «works with no problems» restaron puntos a PostgreSQL | Analizar la negación cerca del término o pedir la postura al guardar |
| M2 | **Una sola memoria cuenta varias veces.** Sus referencias suman como apoyo independiente. | [R] Una memoria con dos referencias dio tres apoyos y confianza `MEDIUM` | Contar memorias o fuentes distintas |
| M3 | **Guardar y aprobar se vuelve lento al crecer.** `memory_id` no está indexado en FTS5 (`memory_index.py:36,42`). | [R] De 1 ms con la tabla vacía a 24 ms con 50.000 memorias; el plan hace `SCAN` | Usar el `rowid` de FTS5, como ya hace el índice de código |
| M4 | **Registrar una carpeta bloquea las escrituras** mientras se recorre el disco (`dependencies.py:271`). | [R] Con un recorrido alargado a 7 s, una ingesta simultánea dio `503` a los 5 s | Recorrer antes y abrir la transacción solo para guardar |
| M5 | **Cada consulta de código recorre todo el repositorio**, y `focus_paths` repite el recorrido. | [R] 3.000 archivos: contexto 747 ms; con cinco rutas, 2.167 ms; sin código, 8 ms | Una comprobación por petición y caché activa por defecto |
| M6 | **Un cierre brusco bloquea el indexado 30 minutos** (`indexer.py:937`). | [R] Con un registro `RUNNING` huérfano, `/index` responde `409` | Guardar PID y latido; liberar al arrancar |
| M7 | **Lo obsoleto no se puede volver a aprender** (`transitions.py:27`). | [R] Reingerirlo devuelve `DEPRECATED`; promoverlo, `409` | Permitir `DEPRECATED → CANDIDATE` con motivo |
| M8 | **Leer escribe en la base.** Cada consulta semántica nueva se guarda en `embedding_cache`, sin límite ni limpieza (`embeddings/service.py:76`). | [R] 25 lecturas, 25 filas nuevas. Contradice `context-engine.md` y `advisor.md` | Caché LRU en memoria para consultas |
| M9 | **Los embeddings se calculan con la escritura bloqueada** (`curator/service.py:145`). | [L] | Calcular fuera y abrir la transacción solo para insertar |
| M10 | **Fecha y origen se filtran después del límite semántico.** Puede devolver cero aunque haya coincidencias. | [L] `SqliteSemanticMemoryChannel.search` | Llevar los filtros a la consulta vectorial o ampliar candidatos |
| M11 | **Los registros contienen datos sensibles.** El log de acceso incluye el texto buscado, aunque el README dice que nunca se registra. Un token corto se imprime en el error de arranque. | [R] | Desactivar o filtrar `access_log`; usar `SecretStr` y `hide_input_in_errors` |
| M12 | **`/diagnostics` es público y costoso.** Ejecuta `integrity_check` en cada llamada. | [R] 878 ms con 50.000 memorias, sin token | Protegerlo con token y separar la comprobación profunda |
| M13 | **Tiempo de espera de 2 s para todo**, incluido `evaluate`, que no es idempotente. | [R] corte a los 2 s; [L] el dictamen puede quedar guardado y duplicarse al reintentar | Límites por operación y clave de idempotencia |
| M14 | **«Solo humanos» depende del adaptador.** Un agente con terminal puede llamar a `/promote` o `/decision`, y hereda el token del entorno. | [L] | Credencial separada para acciones humanas o confirmación fuera del agente |
| M15 | **La búsqueda de símbolos no entiende camelCase.** | [R] «Repository» no encuentra `UserRepository`; `getUserById` no encuentra `get_user_by_id` | Indexar también las partes de cada identificador |
| M16 | **Validación floja al ingerir.** | [R] Acepta fechas de 2099, fechas sin zona horaria, campos mal escritos y contenidos de 900 KB | `extra="forbid"`, zona obligatoria, tolerancia de reloj y longitud máxima |
| M17 | **No hay ciclo de vida de los datos.** Captura y auditoría crecen sin límite, y no se puede borrar un proyecto o sesión, exportar ni respaldar. | [L] Los disparadores impiden borrar `capture_events` | Retención configurable, `backup`, `export` y `project delete` |

Otras dos carencias relacionadas:

- **La captura no alimenta nada [L].** Los eventos no llegan al Context Engine ni generan candidatas; solo sirven para el resumen de sesión.
- **La política de carpetas es permisiva [R].** Se aceptan `/home`, `/opt`, `/mnt` y `/tmp` completos. Con la lista de raíces vacía, debería exigirse al menos un repositorio Git o una confirmación.

---

## 6. Hallazgos bajos

| ID | Hallazgo | Evidencia |
| --- | --- | --- |
| B1 | `utc_micros_sql` suma un segundo si la fracción es ≥ 0,9995, porque `strftime` redondea. Es la prueba que falla, con SQLite 3.45.1. Solución: cortar la fracción antes de llamar a `strftime`. | [R] |
| B2 | Un `.gitignore` hijo con `!archivo` no anula al padre, a diferencia de Git. | [R] |
| B3 | En la web, buscar con estado «Todos» devuelve solo `ACTIVE`: no se envía `states` (`memories/page.tsx:131`). | [L] |
| B4 | En la web, el filtro por tipo se aplica después de paginar. Puede dejar páginas vacías sin enlace «Siguiente». | [L] |
| B5 | `mnemora doctor` ignora `MNEMORA_URL` y `MNEMORA_DATABASE_PATH`; revisa siempre el puerto 8000 y la ruta por defecto. | [L] |
| B6 | `install.sh` compara Node con `engines.node`, pero `package.json` no lo declara. La comprobación nunca actúa. | [L] |
| B7 | Las migraciones pendientes se calculan fuera de la transacción. Dos arranques simultáneos podrían chocar. No lo reproduje en 6 rondas de 3 procesos. | [L] |
| B8 | El log del backend se crea sin modo explícito, normalmente `0644`, aunque la documentación lo trata como sensible. | [L] |
| B9 | El extra `embeddings` instala OpenVINO, que el código de producción no importa. | [L] |
| B10 | Los comentarios citan una especificación («S11», «D5», ADR-015) que no está en el repositorio. | [L] |

---

## 7. Pruebas, CI y mantenimiento

### Por qué 1.350 pruebas no detectaron los críticos

- **Fijan el defecto.** `test_ingestion_gateway` y `test_memory_api_get` exigen el texto en minúsculas; `test_context_engine_filters` exige el `AND`.
- **Evalúan otra configuración.** La métrica destacada activa el canal semántico; el usuario recibe el léxico.
- **Prueban capas, no recorridos.** Ninguna sigue el camino instalar → guardar → aprobar → recuperar con las herramientas reales.

### Mejoras de CI

1. Una prueba de recorrido completo por cada función anunciada en el README.
2. `evaluation run --check` con una línea base **de la configuración por defecto**. Hoy CI ejecuta solo `--quick`, sin comparar.
3. `make install-test`, que existe pero CI no lo ejecuta.
4. Auditoría de dependencias y de secretos (ya reconocido como F12).
5. Cobertura con umbral: `pytest-cov` está instalado, pero no se usa.
6. Acciones de GitHub fijadas por SHA y versión fija de `uv` en lugar de `latest`.
7. Matriz con macOS y varias versiones de SQLite; B1 demuestra que importa.

### Mantenimiento

- `indexer.py` (1.629 líneas), `typescript_extractor.py` (1.524), `typescript_resolver.py` (1.442) y `explore.py` (1.083) concentran demasiado. Conviene separar clasificación, cierre de dependencias y persistencia.
- Las reglas de secretos están en cuatro archivos, y `_storage_unavailable_response` se repite en varios routers.
- Publicar una etiqueta `v0.1.0`, y añadir `CHANGELOG.md` y `SECURITY.md`. El repositorio no tiene etiquetas.
- Acortar el README a instalación, primer uso y enlaces; el detalle de la API ya está en `docs/`.

---

## 8. Cómo mejorarlo como producto

Ordenado por valor para quien lo usa.

1. **Revisión rápida de candidatas.** Una bandeja en Pi y en la web para aprobar, editar, fusionar o descartar. Sin ella, exigir aprobación humana equivale a no tener memoria.
2. **Contexto automático y opcional.** Al iniciar sesión, inyectar un paquete pequeño (1–2 KiB) con restricciones y memorias relevantes. Hoy todo depende de que el agente recuerde preguntar.
3. **Consolidación de la captura.** Al cerrar o compactar, proponer candidatas a partir de los eventos, con enlace a su evidencia.
4. **Servidor MCP.** El núcleo ya es HTTP. Una capa MCP lo abriría a Claude Code, OpenCode, Cursor y otros sin un adaptador por herramienta.
5. **Recuperación híbrida por defecto.** Léxico con `OR`, semántico si existe, recencia, confianza y refuerzo por uso. Añadir un corpus más difícil para calibrar RRF.
6. **Versiones reales de memoria.** El esquema las soporta, pero solo se escribe la versión 1. Hacen falta editar, «reemplaza a» y detectar contradicciones.
7. **Advisor más útil.** Vetos por restricción, títulos legibles, motivo humano y aprovechamiento de decisiones rechazadas. Mientras sea coincidencia de palabras, conviene presentarlo como **comparador de evidencia**, no como asesor.
8. **Formato compacto para el agente.** Una memoria de 11 caracteres ocupa 541 bytes de JSON y su evidencia, otros 452. Enviar texto con citas cortas y dejar la procedencia completa bajo demanda.
9. **Más lenguajes.** Kotlin y Java, Go y Rust. Hoy solo hay Python, TypeScript y JavaScript.
10. **Portabilidad.** Exportar e importar en JSONL, respaldo cifrado y restauración comprobada.

---

## 9. Plan de corrección

Esfuerzo: **S** = cambio localizado, **M** = varios módulos, **L** = rediseño parcial.

### Fase 1. Dejar de perder y exponer datos

| Orden | Tarea | Hallazgo | Esfuerzo |
| ---: | --- | --- | --- |
| 1 | Conservar el contenido original | C1 | S |
| 2 | Responder `409` ante claves reutilizadas | A9 | S |
| 3 | Validar `Host` y `Origin` | A2 | S |
| 4 | Consola web en loopback | A3 | S |
| 5 | Verificar la identidad del backend antes de enviar el token | A11 | S |
| 6 | Catálogo único de secretos en todos los campos | A4 | M |
| 7 | Identificador de proyecto estable | A6 | M |

### Fase 2. Cerrar el ciclo principal

| Orden | Tarea | Hallazgo | Esfuerzo |
| ---: | --- | --- | --- |
| 8 | Búsqueda léxica con `OR` y BM25 | C2 | S |
| 9 | Restricciones con veto en el Advisor | C4 | S–M |
| 10 | Comandos para revisar, aprobar e indexar | C3 | M |
| 11 | Memoria global visible desde cada proyecto | A5 | M |
| 12 | Entregar fragmentos de código al agente | A7 | S |
| 13 | Cuotas y relevancia para decisiones | A8 | M |

### Fase 3. Calidad y escala

| Orden | Tarea | Hallazgo | Esfuerzo |
| ---: | --- | --- | --- |
| 14 | Canal semántico automático y reindexado | A1, M8, M9, M10 | M |
| 15 | Borrado completo, incluidos dictámenes | A10 | M |
| 16 | FTS5 por `rowid` | M3 | S |
| 17 | Frescura única por petición y registro sin bloqueo | M4, M5 | M |
| 18 | Recuperación de indexados huérfanos | M6 | S |
| 19 | Retención, respaldo y exportación | M17 | L |

### Fase 4. Producto

Bandeja de revisión, contexto automático, servidor MCP, consolidación de la captura y versiones de memoria.

**Recomendación:** no publicar una versión estable hasta terminar las fases 1 y 2. C1 es urgente, porque cada memoria guardada hoy pierde información para siempre.

---

## Anexo A. Parche probado

Lo apliqué en una copia; tu repositorio no se modificó. Resuelve C1, C2 y A9, y ofrece la versión mínima de C4 y A2 (sin veto ni control de `Origin`).

```diff
--- a/backend/src/mnemora/ingestion/gateway.py
-            content=normalized,
+            content=observation.content.strip(),

--- a/backend/src/mnemora/retrieval/query.py
+def sanitize_query_any(text: str) -> str:
+    """Like `sanitize_query`, but any token may match; BM25 ranks the overlap."""
+    return sanitize_query(text).replace('" "', '" OR "')

--- a/backend/src/mnemora/infra/sqlite/memory_retrieval.py
--- a/backend/src/mnemora/infra/sqlite/context_channels.py
-from mnemora.retrieval.query import sanitize_query
+from mnemora.retrieval.query import sanitize_query_any
-        match = sanitize_query(...)
+        match = sanitize_query_any(...)

--- a/backend/src/mnemora/advisor/rules.py
 EVIDENCE_SECTIONS: tuple[ContextItemKind, ...] = (
+    ContextItemKind.CONSTRAINT,
     ContextItemKind.MEMORY,

--- a/backend/src/mnemora/curator/service.py   (dentro de ingest)
             if replay is not None:
+                stored = repos.items.get(replay.memory_id)
+                if stored is not None and stored.content_hash != request.content_hash:
+                    raise MemoryIdempotencyConflictError(
+                        "idempotency key already used for a different request"
+                    )

--- a/backend/src/mnemora/api/routers/memory.py   (dentro de ingest_memory)
     except MemoryValidationError as exc:
         raise HTTPException(status_code=422, detail=str(exc)) from exc
+    except MemoryIdempotencyConflictError as exc:
+        raise HTTPException(status_code=409, detail=str(exc)) from exc

--- a/backend/src/mnemora/api/app.py
+from starlette.middleware.trustedhost import TrustedHostMiddleware
     app.add_middleware(BodyLimitMiddleware, limits=BODY_LIMITS)
+    if config.api_token is None:
+        app.add_middleware(
+            TrustedHostMiddleware,
+            # "testserver" es el host del cliente de pruebas; hazlo configurable.
+            allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"],
+        )
```

**Resultado:** `ruff` y `mypy` pasan. Además de B1, que ya fallaba, hay cinco pruebas por actualizar:

- Dos de `test_capture_body_limit` construyen peticiones sin cabecera `Host`.
- `test_lexical_channel_pushes_every_filter_into_sql` exige el `AND`.
- `test_ingest_creates_candidate_lineage_and_event` y `test_get_memory_returns_hydrated_current_version` exigen el texto en minúsculas.

## Anexo B. Límites de esta revisión

- Los tiempos se midieron en un contenedor de dos núcleos; sirven para comparar, no como valores absolutos.
- La comparación `AND`/`OR` usa el corpus sintético del proyecto, no memorias reales.
- No audité a fondo la resolución semántica de TypeScript y Python; me apoyé en sus pruebas.
- No repetí la auditoría de vulnerabilidades de dependencias.
- No pude leer en GitHub los issues, las pull requests ni el estado de CI; solo el código y las ramas.
