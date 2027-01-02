# Mnemora: descripción del proyecto

> **Cómo leer este documento.** Mnemora está en etapa de planificación: esto es una descripción, no una especificación técnica. Lo marcado con *(propuesta)* es diseño planteado y todavía no confirmado en detalle. Lo señalado como **Decisión confirmada** está decidido. El resto son afirmaciones vigentes del proyecto.

## 1. Visión general

**Mnemora** es un cerebro agéntico: un sistema de memoria persistente para agentes y entornos de desarrollo de software (*harnesses*). Construye, relaciona, verifica y actualiza conocimiento a lo largo del tiempo, y entrega a cada agente solo la información que necesita.

*(propuesta)* Su identidad en una frase: memoria local para agentes que permite comprobar quién afirmó algo, con qué evidencia y si sigue siendo válido.

No trata la memoria como una colección indiferenciada de párrafos extraídos de conversaciones. Gestiona unidades de información estructuradas, identificables, contextualizadas, relacionadas y susceptibles de verificación y actualización.

Se instala y funciona por sí sola, y puede atender a cualquier agente o harness compatible con su interfaz.

En este documento, **Mnemora** designa el sistema; «memoria», cada unidad de información que gestiona; y «agente», el asistente de IA con el que ya trabaja el usuario, sus subagentes o cualquier otro asistente conectado a Mnemora. El agente no forma parte de Mnemora ni se construye en este proyecto; la única excepción es el agente curador (sección 10.6), que sí forma parte del proyecto.

## 2. Objetivos

Mnemora deberá:

- Conservar conocimiento útil entre tareas y sesiones, guardándolo automáticamente.
- Recuperar información de manera selectiva, sin cargar todo en el contexto del agente.
- Relacionar conocimiento general, estructura del código y, en futuras versiones, documentos.
- Conservar la procedencia, la vigencia y el historial de lo que guarda.
- Distinguir hechos, observaciones, inferencias, hipótesis y recomendaciones.
- Servir a distintos harnesses y agentes mediante una interfaz común.

## 3. Límites del proyecto

Mnemora guarda, relaciona y recupera. No le corresponde:

- Aconsejar al usuario ni tomar decisiones técnicas.
- Coordinar agentes ni dirigir su ejecución.
- Resolver por sí sola contradicciones que requieran criterio: encuentra las memorias candidatas y las deja pendientes de revisión (sección 10.4).
- Generar contenido con un modelo propio: el guardado y el enriquecimiento los hacen el agente del harness y el agente curador, que son clientes externos (secciones 10.1 y 10.6).
- Depender de un cliente concreto: todos usan la misma interfaz.

## 4. Arquitectura y tecnologías previstas

Mnemora utilizará una **arquitectura hexagonal** y una organización **monolítica modular**. El dominio, los casos de uso, los adaptadores y los mecanismos externos se mantendrán separados, de modo que una tecnología pueda sustituirse sin alterar el núcleo.

- **Go:** núcleo, lógica de dominio, almacenamiento, recuperación y comando de terminal.
- **SQLite:** persistencia local y base de la búsqueda híbrida.
- **Embeddings:** localización de memorias por significado, almacenados y consultados en local.
- **Grafos:** representación de entidades, conceptos, símbolos y relaciones.
- **TypeScript:** plugin o extensión que integra Mnemora con Gentle-Shell y con cualquier otro harness que admita uno.

**Decisión confirmada (2026-12-28).** El núcleo de Mnemora, incluido el almacenamiento, la recuperación y el comando de terminal, se escribe en Go. TypeScript se usa para el plugin o la extensión que lo integra con Gentle-Shell y con los harnesses que admitan uno; los harnesses que no admiten extensión se comunican con Mnemora por MCP.

**Decisión confirmada.** Un solo proceso local es el dueño de la base de datos; MCP y el adaptador son clientes ligeros que se comunican con ese proceso a través de la interfaz.

Mnemora será el único componente que lea o escriba su base de datos. Todo cliente usará la interfaz de la sección 12.

La sincronización en la nube, cuando exista, será un adaptador opcional más (sección 13.2).

## 5. Grafos complementarios

1. **Grafo de conocimiento:** hechos, conceptos, entidades y relaciones relevantes para los proyectos y el contexto de trabajo.
2. **Grafo de símbolos y código:** símbolos, dependencias, referencias y relaciones estructurales del código (sección 5.1).
3. **Grafo documental:** previsto para una versión futura. Permitirá incorporar documentos y relacionar su contenido con los otros grafos.

Los tres tendrán responsabilidades diferenciadas y podrán complementarse mediante relaciones y consultas. Preparar el grafo documental no deberá introducir prematuramente la ingesta de documentos.

### 5.1. Grafo de símbolos y código

**Decisión confirmada.** Mnemora construye su propio grafo de símbolos y código y no depende de ninguna herramienta externa. Se construye al final de la primera versión, después del núcleo y de la recuperación (sección 15).

**Decisión confirmada** *(2026-12-31)*. El alcance inicial se limita a:

- Lenguajes: Python, TypeScript y Go.
- Elementos: archivos, clases, funciones, métodos, importaciones y llamadas.
- Cada relación indica si es exacta o inferida, y las referencias que no se resuelven se informan.
- Queda fuera: frameworks, inferencia de tipos y relaciones entre lenguajes.

*(propuesta)* El índice del grafo es propio, está separado del índice de memorias y puede reconstruirse desde el código fuente. Una memoria referencia un símbolo mediante su ruta relativa al repositorio, su nombre cualificado, el commit y la huella del contenido, lo que aporta precisión por símbolo al aviso de estado del código (sección 10.5). Si el grafo no está disponible, el resto del sistema sigue funcionando.

## 6. Características de una memoria

Toda memoria deberá atender las siguientes características:

| Característica | Significado |
|---|---|
| Atomicidad | Representa una idea o un hecho concreto. |
| Contextualidad | Identifica el proyecto, componente o situación a la que pertenece. |
| Trazabilidad | Conserva la procedencia de la información. |
| Temporalidad | Registra cuándo se incorporó y durante qué periodo fue válida. |
| Fiabilidad | Distingue el grado de respaldo del contenido. |
| Relevancia | Permite justificar por qué merece conservarse. |
| Recuperabilidad | Puede localizarse por significado, entidades y relaciones. |
| Actualizabilidad | Puede corregirse o evolucionar sin perder su historial. |
| Consistencia | Permite encontrar memorias candidatas a contradecirse con otras. |
| Accesibilidad controlada | Respeta los permisos y límites de cada proyecto y agente. |
| Compresibilidad | Puede sintetizarse sin perder los datos esenciales. |
| Caducidad | Reconoce cuándo una memoria deja de ser válida o útil. |

Las estrategias de recuperación podrán variar según las necesidades de cada agente.

## 7. Tipos conceptuales de memoria

1. **Memoria de trabajo (temporal):** contexto de una tarea o ejecución actual: actividades en curso, problemas pendientes e información faltante.
2. **Memoria episódica (histórica):** acontecimientos concretos, como implementaciones, pruebas fallidas, errores detectados, recomendaciones y aprobaciones del usuario.
3. **Memoria semántica (conocimiento):** hechos, conceptos y relaciones relativamente estables sobre proyectos, componentes, arquitectura y responsabilidades.
4. **Memoria procedimental (experiencia operativa):** procedimientos para realizar tareas correctamente, como analizar un grafo de código, revisar una arquitectura o verificar una implementación.
5. **Memoria de decisiones:** qué se decidió, quién lo decidió, alternativas evaluadas, fundamentos, restricciones, consecuencias esperadas y vigencia.
6. **Memoria de estado (dinámica):** situación actual de los proyectos: funcionalidades implementadas, tareas pendientes, incidencias, hitos, cambios en curso y cumplimiento de especificaciones.

Estas categorías son conceptuales y no implican seis bases de datos. Una misma decisión puede generar un episodio histórico y modificar el estado actual de un proyecto.

*(propuesta)* El tipo conceptual dice qué es una memoria; el nivel lógico (sección 11.1) dice cómo se recupera. La correspondencia habitual es:

| Tipo conceptual | Nivel lógico habitual (sección 11.1) |
|---|---|
| De trabajo | Fuera de la primera versión: lo gestiona el harness (sección 15). |
| Episódica | Archival Memory. |
| Semántica | Operational Memory, y en Core Memory solo la parte pequeña, estable y fundamental. |
| Procedimental | Operational Memory. |
| De decisiones | Operational Memory si está vigente; Archival Memory si fue reemplazada; las más fundamentales pueden quedar referenciadas desde Core Memory. |
| De estado | Operational Memory. |

## 8. Estructura de una memoria

Cada memoria será un objeto estructurado con, como mínimo, estos campos:

| Campo | Función | Quién lo aporta |
|---|---|---|
| `memory_id` | Identificador único. | Mnemora |
| `memory_type` | Tipo conceptual de memoria (sección 7). | LLM del harness |
| `topic_key` | Clave de tema opcional: etiqueta estable que indica que varias memorias tratan el mismo asunto (decisión confirmada; sección 10.4). Su ausencia no hace que la memoria sea preliminar. | LLM del harness |
| `content` | Contenido. | LLM del harness |
| `retrieval_cue` | Pista de recuperación: frase breve que indica cuándo resulta útil la memoria y alimenta el índice de búsqueda (**decisión confirmada**). | LLM del harness |
| `scope` | Ámbito al que pertenece: proyecto o global, opcionalmente acotado a un componente (secciones 8.1 y 9.2). | Adaptador o cliente |
| `entities` | Personas, proyectos, componentes y conceptos relacionados (sección 8.2). | LLM del harness |
| `source` | Procedencia de la información. | Adaptador; en MCP, el cliente |
| `provenance_level` | Nivel de procedencia: *elegida*, *citada* o *declarada* (sección 9.1). | Adaptador o Mnemora |
| `evidence` | Evidencias que respaldan el contenido. | LLM del harness |
| `authority` | Autoridad de la fuente. Un cliente no puede elevar su propia autoridad. | Mnemora, derivado de `source` y `provenance_level` |
| `confidence` | Confianza en la interpretación o extracción. | LLM del harness |
| `epistemic_status` | Hecho verificado, observación, inferencia, hipótesis o recomendación. | LLM del harness (Mnemora lo valida) |
| `relevance` | Motivo por el que merece conservarse. | LLM del harness |
| `valid_from` | Inicio de vigencia; un hecho puede haber empezado antes de registrarse. | Cliente, si se conoce; si no, Mnemora usa la fecha de `created_at` |
| `valid_until` | Fin de vigencia, cuando corresponda; una memoria caduca solo si tiene fecha de fin (sección 11.4). | Cliente o Mnemora |
| `created_at` | Fecha de incorporación. | Mnemora |
| `status` | Estado actual de la memoria. | Mnemora |
| `actor_kind` | *(propuesta)* Quién originó el registro: persona, agente o Mnemora. | Adaptador o Mnemora; nunca el LLM |
| `person_id` | *(propuesta)* Persona que escribió o confirmó el contenido, cuando la hay. | Adaptador o Mnemora; nunca el LLM |
| `device_id` | *(propuesta)* Dispositivo de origen del registro. | Adaptador o Mnemora; nunca el LLM |
| `relationships` | Relaciones con otras memorias y, en la etapa 5, entre entidades. | Cliente al enlazar o al guardar; Mnemora |
| `supersedes` | Memoria anterior que reemplaza, cuando corresponda (sección 8.2). | Cliente o Mnemora |
| `access_policy` | Quién puede consultar o modificar la memoria; la identificación del cliente está por definir (sección 17). | Usuario o cliente |

*(propuesta)* El reparto de trabajo es este: el LLM del harness aporta unos siete campos —`content`, `retrieval_cue`, `memory_type`, `epistemic_status`, `entities`, `evidence` y `relevance`—; el adaptador y Mnemora completan el resto. La columna «Quién lo aporta» y los campos `actor_kind`, `person_id` y `device_id` son la parte de esta tabla que sigue siendo una propuesta; `provenance_level` y `topic_key` son decisiones confirmadas (secciones 9.1 y 10.4). Ningún cliente puede elevar la autoridad de lo que registra: `authority` la deriva Mnemora de `source` y `provenance_level`, y `epistemic_status` lo valida Mnemora (secciones 9.1 y 9.2). La identificación del cliente y sus permisos queda pendiente (sección 17).

*(propuesta)* La pista de recuperación debe aportar algo más que repetir el contenido, y es distinta de `relevance`, que explica por qué la memoria merece conservarse.

**`authority`** y **`confidence`** son distintos. Una decisión explícita del usuario puede tener alta autoridad sobre su proyecto, pero la inferencia de un agente acerca de esa decisión no hereda dicha autoridad.

El **estado epistémico** describe cuánto respalda la evidencia al contenido; no es lo mismo que el tipo de memoria. Que una memoria sea una decisión es un tipo (sección 7), no un estado epistémico: el grado de confirmación de una decisión lo cubre su nivel de procedencia (sección 9.1).

### 8.1. Ámbito, proyectos e identidad

**Decisión confirmada.** Los proyectos están aislados por defecto; solo se comparte lo que está marcado como global.

*(propuesta)* `scope` toma los valores `project` o `global`, y dentro de un proyecto puede acotarse a un componente; marcar una memoria como global exige la confirmación del usuario (sección 9.2).

*(propuesta)* Los worktrees de Git de un mismo repositorio comparten la memoria del proyecto y se registra el worktree de origen. La regla para carpetas sin Git, movimientos y clones está pendiente (sección 17).

### 8.2. Entidades y relaciones

*(propuesta)* Las entidades las aporta el cliente al guardar una memoria. Los alias se unifican, pero ante la duda no se fusionan automáticamente.

**Decisión confirmada.** Reemplazar una memoria es un tipo de relación: la memoria reemplazada se marca y se enlaza con la nueva (sección 11.4).

*(propuesta)* `supersedes` y `relationships` no son dos mecanismos distintos; `supersedes` se expone como campo propio por comodidad.

## 9. Procedencia, autoridad y evidencia

Mnemora deberá distinguir afirmaciones, recomendaciones, observaciones y evidencias verificadas, y no tratarlas como equivalentes:

- Una decisión explícita del usuario es una decisión con autoridad sobre el proyecto.
- Una propuesta de un agente es una recomendación.
- Una configuración encontrada en un repositorio es una evidencia observada.
- Una prueba ejecutada correctamente es una evidencia de verificación dentro de su alcance.
- Un informe de revisión es una conclusión del agente que lo emite y deberá estar respaldado por sus evidencias.

Un agente no podrá registrar una conclusión propia como decisión del usuario. Para que una decisión del usuario cuente como *citada* o confirmada hará falta la referencia al mensaje o aprobación en que la expresó; sin ella, se guarda como *declarada* y sin confirmar (sección 9.1).

### 9.1. Niveles de procedencia

**Decisión confirmada.** El nivel de procedencia indica cómo llegó la afirmación del usuario hasta la memoria:

| Nivel | Significado |
|---|---|
| *elegida* | El usuario eligió una opción o confirmó expresamente en el diálogo propio de Mnemora o, mientras no exista el adaptador, en su comando de terminal. |
| *citada* | El mensaje original del usuario existe, pero el agente lo interpretó. |
| *declarada* | Solo lo afirma el agente. |

Las reglas que acompañan a estos niveles forman parte de la misma decisión:

- El adaptador captura el mensaje del usuario desde el evento del harness, no a través del LLM.
- Lo que el usuario elige en preguntas hechas por otras herramientas se guarda como *citada* y pendiente de confirmación, porque Gentle-Shell no documenta cómo distinguir la respuesta de una persona de la de otra extensión.
- Por MCP simple, el nivel habitual es *declarada*.
- Capturar la cita prueba lo que el usuario escribió, no que el agente lo haya interpretado correctamente.
- Una entrada originada por el LLM nunca alcanza por sí sola el nivel superior.
- Cuando el usuario confirma una memoria en su versión exacta, su nivel efectivo pasa a *elegida*; la versión guardada conserva su nivel de origen y el historial muestra ambos.

**Decisión confirmada.** Una decisión del usuario solo cuenta como confirmada cuando su respuesta llega por el diálogo propio de Mnemora o, mientras no exista el adaptador, por su comando de terminal. Lo que solo se cita o se declara permanece sin confirmar hasta que el usuario lo apruebe.

### 9.2. Límites de autoridad de los agentes

**Decisión confirmada.** Un agente puede proponer, pero no concederse autoridad:

- «Hecho verificado» solo se acepta con evidencia comprobable; si no la hay, la memoria queda como observación o inferencia.
- Un agente no puede modificar ni reemplazar una decisión confirmada por el usuario: propone el cambio, que queda en `pending` hasta que el usuario lo apruebe. Mientras tanto, la decisión confirmada sigue vigente.
- Un agente no puede marcar una memoria como global por sí solo: lo propone y el usuario lo confirma. Hasta entonces, la memoria permanece en su proyecto.

**Decisión confirmada** *(2027-01-01)*. Una preferencia global siempre necesita la confirmación del usuario, también las de estilo.

Las mismas reglas rigen el borrado definitivo, que ya está reservado al usuario (sección 12).

**Decisión confirmada.** El agente que trabaja con el usuario puede reemplazar directamente una memoria que el usuario no haya confirmado: la anterior se marca y se enlaza con la nueva, y permanece en el historial. El curador solo propone reemplazos, y ninguna decisión confirmada cambia sin el usuario.

**Decisión confirmada.** Mientras no exista el adaptador de Gentle-Shell, el usuario confirma mediante un comando que ejecuta en su propia terminal; el adaptador lo hará más cómodo después. Límite asumido: un agente con acceso a esa terminal podría ejecutarlo. La confirmación solo vale cuando llega por ese comando o por el diálogo propio de Mnemora (sección 9.1).

## 10. Guardado, enriquecimiento y curación

### 10.1. Guardado automático

Las memorias se guardarán sin que el usuario tenga que pedirlo y se enriquecerán durante el desarrollo con nuevas evidencias, relaciones y cambios de estado.

El **LLM del harness** decidirá qué merece conservarse y lo enviará a Mnemora, por lo que esta no necesitará un modelo generativo propio. Mnemora validará los campos y buscará duplicados.

**Decisión confirmada.** El guardado es híbrido: el agente que trabaja con el usuario guarda decisiones y hallazgos a medida que ocurren, y un agente curador (sección 10.6) atiende lo que quedó sin guardar en la cola y enriquece las memorias existentes.

**Decisión confirmada.** Mnemora rechaza una memoria solo si falta el contenido, el ámbito o la procedencia. Si falta algún otro campo esperado, la guarda como preliminar; si está completa, la guarda normalmente. El filtro de secretos se ejecuta antes de guardar nada: reduce el riesgo de guardar un secreto y no lo elimina, porque la detección por patrones puede no detectarlo; si vacía el contenido, la memoria se rechaza por falta de contenido (sección 14). El LLM no debe inventar campos para completarla.

*(propuesta)* Una memoria preliminar usa `status`; aparece en la lista de pendientes hasta que se completa y entonces queda activa. Se entrega etiquetada como preliminar.

*(propuesta)* MCP por sí solo no puede obligar a guardar: el guardado automático solo es fiable con un adaptador específico. Por eso la primera versión incluye un adaptador para Gentle-Shell (sección 15).

### 10.2. Cola durable

*(propuesta)* El adaptador registra los eventos en una cola durable sin bloquear al harness. El LLM aporta los campos que le corresponden (sección 8) y el adaptador y Mnemora completan el resto. Si una escritura termina con resultado incierto, se avisa al usuario de que el resultado es desconocido y se reintenta con el mismo identificador, de modo que no se duplica; nunca se repite a ciegas. Los eventos de la cola no son memorias: son material de apoyo para el agente curador (sección 10.6).

### 10.3. Curación en dos niveles

| Nivel | Responsable | Alcance |
|---|---|---|
| Mecánico | Mnemora | Duplicados exactos, vencimientos, historial, referencias rotas, memorias aisladas y cierre de casos pendientes ya resueltos. |
| Con criterio | Un cliente autorizado o el usuario | Contradicciones, relevancia, clasificación y síntesis. |

Mnemora mantendrá una lista de pendientes con los casos que requieran criterio. Esa lista estará a disposición del usuario y de los clientes autorizados; en ella se registran también las contradicciones reconocidas y las propuestas de cambio sobre decisiones confirmadas por el usuario (secciones 9.2 y 10.4). El agente curador (sección 10.6) es un cliente autorizado más: puede atender las contradicciones entre memorias que el usuario no ha confirmado y completar las memorias preliminares. Las propuestas sobre decisiones confirmadas, el paso a ámbito global y los reemplazos que propone el curador los resuelve solo el usuario (secciones 9.2 y 10.6).

**Decisión confirmada.** La curación mecánica, sin modelo generativo, detecta memorias aisladas y enlaces rotos, y cierra los casos pendientes que ya quedaron resueltos.

*(propuesta)* Además, detecta entidades citadas que no existen y mantiene como máximo un caso abierto por causa; los duplicados exactos son la excepción: un caso por par sin orden de memorias. Un caso mecánico se cierra solo cuando desaparece su causa; los casos que requieren criterio nunca se cierran automáticamente, salvo dos excepciones que dejan registro: cuando un caso de reemplazo absorbe el de confirmación y cuando el usuario borra la memoria. Una memoria aislada es una señal, no un error.

**Decisión confirmada.** La curación conservará el historial: la memoria reemplazada se marca y se enlaza con la nueva mediante la relación `supersedes`, en lugar de borrarse. El borrado definitivo solo se realiza a petición del usuario (secciones 11.4, 12 y 14).

### 10.4. Contradicciones

**Decisión confirmada.** Las contradicciones se señalan y quedan pendientes de revisión; Mnemora no las resuelve sola (secciones 10.3 y 12).

**Decisión confirmada.** Un agente o el usuario puede cerrar una contradicción entre memorias que el usuario no ha confirmado, registrando siempre quién la cerró y por qué. Si hay de por medio una decisión confirmada por el usuario, solo el usuario puede cerrarla (sección 9.2).

*(propuesta)* Sin un modelo generativo propio, Mnemora no decide que dos memorias se contradicen: `save` devuelve memorias candidatas parecidas y el cliente juzga si se contradicen. Toda contradicción reconocida, clara o dudosa, se registra en `pending`, y los casos que afectan a una decisión confirmada por el usuario los resuelve solo el usuario (sección 9.2). Cerrar el caso con `resolve` registra quién lo revisó, qué se decidió y por qué. Ante la duda, no se fusiona.

**Decisión confirmada.** Una memoria puede llevar una clave de tema (`topic_key`), etiqueta estable que indica que varias memorias tratan el mismo asunto. Si ya existe una memoria con esa clave, Mnemora avisa y se la muestra, pero nunca la modifica.

*(propuesta)* `save` guarda la memoria como de costumbre y devuelve las coincidencias de la misma clave en el mismo proyecto y las globales; el agente decide si actualiza, reemplaza, marca una contradicción o conserva ambas. Las decisiones confirmadas por el usuario mantienen su protección (sección 9.2).

### 10.5. Estado del código al guardar

**Decisión confirmada.** Cuando una memoria se apoya en código, Mnemora avisa si el código que la respalda coincide, cambió o no se pudo comprobar.

*(propuesta)* De cada memoria con soporte en código se registran el commit, si había cambios sin confirmar y la huella de los archivos relevantes. Los tres resultados son *coincide*, *cambió* y *sin comprobar*; con información incompleta el resultado es *sin comprobar*, nunca *coincide*. Un cambio significa «revísala», no «es falsa». La comprobación a nivel de archivo funciona desde la etapa del núcleo, sin el grafo de código; la precisión por símbolo llega con el grafo (sección 5.1).

### 10.6. Agente curador

**Decisión confirmada.** El curador forma parte de la primera versión, como etapa 4, después del adaptador de Gentle-Shell (sección 15).

**Decisión confirmada.** Su autonomía: guarda, completa, relaciona y enriquece por sí solo; para reemplazar una memoria, solo propone. Nunca confirma en nombre del usuario, nunca cambia decisiones confirmadas, nunca marca memorias como global y nunca borra.

**Decisión confirmada.** Puede consultar Context7 para documentación actual de bibliotecas, activado proyecto por proyecto y desactivado por defecto.

*(propuesta)* Detalles previstos:

- **Naturaleza:** es un agente LLM externo a Mnemora, un cliente más, opcional y reemplazable; Mnemora sigue sin IA generativa propia y todo lo demás funciona sin él.
- **Cuándo actúa:** en pausas —al cerrar una tarea, antes de una compactación o al retomar—, en lotes y con un límite de uso, no en cada guardado. Los eventos de la cola no son memorias: son material de apoyo.
- **Enriquecimiento:** añade memorias enlazadas; las síntesis nunca reemplazan a sus fuentes.
- **Información externa:** se guarda como conclusión breve con enlace, biblioteca, versión y fecha, no como documentación copiada; como máximo una observación, nunca un hecho verificado; si el proyecto cambia de versión, se marca para revisar. Solo bibliotecas que el proyecto usa.
- **Límites de la consulta externa:** sin terminal, archivos ni navegación libre. El curador construido en este proyecto no llama a Context7 directamente: un componente intermedio, también construido en este proyecto, hace la consulta, deja salir solo el nombre de la biblioteca, la versión y un tema breve, rechaza el resto y la registra en local. Límite asumido: el núcleo de Mnemora no puede verificar lo que envíe otro curador u otro cliente que lo reemplace, y un tema breve podría llevar todavía algo de información. Esto reduce, pero no elimina, el riesgo de texto externo malicioso.
- **Medición:** se mide desde el principio con un conjunto pequeño de preguntas y solo con datos locales; si no mejora, no se activa.

### 10.7. Preferencias del usuario y aprendizaje de errores

**Decisión confirmada** *(2027-01-01)*. Mnemora incorpora a su diseño dos capacidades: guardar las preferencias y el modo de trabajo del usuario, y aprender de los errores para no repetirlos. Los detalles de esta sección son *(propuesta)* salvo los marcados como **Decisión confirmada**.

#### Preferencias y modo de trabajo

*(propuesta)* Una preferencia dice qué se prefiere, cuándo se aplica, por qué y su ámbito (global o de proyecto).

**Decisión confirmada** *(2027-01-01)*. Una preferencia de estilo (tono, longitud y formato de las respuestas, nunca omitir avisos, errores ni información relevante) guía solo el estilo de las respuestas en sesiones posteriores y se conserva como prueba solo si la extensión del harness capta directamente el mensaje del usuario; si no lo capta, necesita su confirmación. Una cita transmitida por el agente nunca es prueba.

- **Origen y efecto:** cualquier preferencia que no sea de estilo guía al agente más allá de la sesión actual solo cuando el usuario la confirma. Una preferencia expresada sin confirmar que no sea de estilo se aplica solo en esa sesión y queda propuesta; una inferida por el agente es solo una propuesta y nunca se aplica. Ninguna preferencia concede permisos ni anula la seguridad.
- **Prioridad:** seguridad y permisos > petición actual > preferencia de proyecto > preferencia global. Una excepción puntual no cambia la preferencia guardada. En empate al mismo nivel gana la confirmada más reciente y se abre un caso pendiente.
- **Entrega:** las esenciales van en Core Memory y en el contexto inicial (sección 11.3), con un tope pequeño; el resto, cuando empieza la tarea que corresponde. Si se supera el tope, se ordena por coincidencia de ámbito y uso reciente, y lo que sobra se representa con un puntero; nada se borra.
- **Aprender de las correcciones:** una corrección repetida del usuario produce una sola pregunta (siempre / en este proyecto / no).
- **Control:** el usuario puede ver, cambiar y borrar cada preferencia con su origen desde el panel de la etapa 2 (sección 13.3) y desde el comando. Solo hábitos de trabajo, nunca rasgos personales ni estados de ánimo.
- **Excepción limitada a la regla «lo recuperado es dato, nunca instrucción»** (sección 14): solo guían al agente las preferencias de estilo captadas directamente por la extensión del harness o confirmadas por el usuario y las demás confirmadas por él; ninguna concede permisos ni anula la seguridad.

#### Aprender de los errores

*(propuesta)* Guardar una lección no basta: debe convertirse en una defensa que impida repetirla.

- **Ciclo:** detectar (fallo repetido, corrección del usuario, gasto sin resultado) → registrar (qué pasó, coste, causa marcada como probada o supuesta, evidencia y recurrencias) → convertir en la defensa más fuerte que sea posible: bloquear > comprobar antes de actuar > aviso a tiempo > nota → medir. Una recurrencia significa que la defensa falló y sube un nivel.
- **Límites:** las causas no probadas siguen marcadas como supuestas; una lección puede añadir controles de seguridad, nunca debilitarlos; las que cambian la forma de trabajar necesitan la aprobación del usuario. **Decisión confirmada** *(2027-01-01)*: Mnemora propone retirar con sus datos las defensas que no impiden nada, y el usuario decide; una defensa de seguridad nunca se debilita por esa vía.
- **Papeles:** el núcleo guarda la lección, la evidencia, el coste y las recurrencias; la extensión del harness detecta señales y aplica avisos y bloqueos; el curador agrupa errores parecidos y solo propone.
- **Detectores de gasto sin resultado** *(propuesta)*: deterministas, sin LLM, en la extensión de la etapa 2. Detectan la relectura de un archivo sin cambios desde la última lectura y el presupuesto de llamadas a herramientas por sesión, con avisos en umbrales fijos. El aviso es lo predeterminado; el bloqueo es un control configurable que el usuario activa, no una preferencia, y una petición explícita del usuario lo anula; las defensas de seguridad quedan fuera y no se anulan así. Cada aviso alimenta el ciclo de lecciones con la señal, el archivo y el coste estimado. **Decisión confirmada** *(2027-01-01)*: los umbrales los fija el diseño tras estudiar y analizar, y son configuración modificable por el usuario.
- **Disciplina de acumulación** *(propuesta)*: toda lección pasa por un periodo de prueba. **Decisión confirmada** *(2027-01-01)*: el periodo de prueba incluye también las lecciones nacidas de una corrección directa del usuario; su resultado es un análisis con porcentaje de éxito para mejorarlas, nunca un descarte automático (el archivo o el cambio los decide el usuario). El archivo es sin borrado, consultable y con su historial. Ante un error parecido se parchea la lección existente, como versión nueva, antes de crear otra; la contradicción entre lecciones abre el mismo caso pendiente que ya existe (sección 10.4). Una lección debe caber en un bloque del contexto inicial; si no cabe, es un documento y no una lección.
- **Test de recuperación determinista** *(propuesta)*: es la autoprueba de la sección 11.5, un solo mecanismo: desde la pista de recuperación de una lección (o de una preferencia), la búsqueda existente debe encontrarla entre los primeros resultados; corre como curación mecánica, sin LLM (sección 10.3). La autopuntuación del modelo sobre su propia nota queda fuera por no ser una medida independiente.

#### Común a ambas

*(propuesta)* Comparten el mismo mecanismo de captura (una corrección del usuario puede producir una preferencia o una lección) y el filtro de secretos se aplica igual. Se miden solo con datos locales, con correcciones repetidas, errores repetidos y tokens gastados sin resultado; nada sale de la máquina. El primer conjunto de prueba previsto son las 14 lecciones del equipo, que aún no están en el repositorio y deben añadirse antes de usarse como conjunto de prueba. Los detectores de gasto sin resultado, la disciplina de acumulación y la autoprueba de la sección 11.5 valen igual para preferencias y lecciones.

**Orden previsto** *(propuesta)*: se especifica en el núcleo después del corte E4, cuando ya existen reemplazos y vigencias; el tipo de memoria `preference` y cómo se representa una lección quedan como cuestiones abiertas (sección 17). La entrega mínima de `context` con las preferencias que guían al agente y su captura van con la extensión de Gentle-Shell (etapa 2), y la agrupación con el curador (etapa 4) (sección 15).

## 11. Persistencia y recuperación

### 11.1. Niveles lógicos

- **Core Memory (acceso inmediato):** información pequeña, estable y fundamental: identidad, responsabilidades, reglas de autoridad, objetivos principales, referencias al contexto activo y, según la propuesta de la sección 10.7, las preferencias del usuario que guían al agente y sean esenciales.
- **Operational Memory (recuperación selectiva):** información frecuente y relevante: arquitectura, especificaciones, decisiones vigentes, procedimientos y estado de componentes.
- **Archival Memory (memoria histórica):** información extensa que no necesita estar siempre disponible: conversaciones anteriores, informes, ejecuciones, cambios históricos, errores resueltos y decisiones reemplazadas.

Core Memory deberá mantenerse deliberadamente pequeña. No se deberá introducir todo el expediente técnico en cada llamada al LLM.

### 11.2. Recuperación híbrida

Mnemora combinará tres vías, todas en local:

- **Significado:** búsqueda por embeddings, para encontrar ideas expresadas con otras palabras.
- **Texto completo:** términos exactos, como nombres de símbolos, archivos o errores.
- **Relaciones:** recorrido de los grafos a partir de las entidades encontradas.

Los resultados deberán respetar el ámbito, la vigencia y la política de acceso de cada memoria antes de llegar a un agente.

*(propuesta)* Detalles de esta versión:

- Primero se devuelve un índice breve y después el detalle de cada memoria. El índice breve muestra la pista de recuperación (`retrieval_cue`) de cada una.
- El filtrado se hace por vigencia, no por antigüedad.
- Los embeddings forman parte de la primera versión. De cada vector se registra el modelo y su versión, porque cambiar de modelo exige reindexar.
- Si los embeddings no están disponibles, la búsqueda por texto debe seguir funcionando.

### 11.3. Contexto inicial

*(propuesta)* La operación `context` entrega el contexto inicial de un ámbito dentro de un presupuesto:

- Límite fijo y topes por sección.
- Las memorias se entregan enteras: nunca se cortan.
- Lo que no cabe se representa con un puntero.
- Los mismos datos producen siempre la misma salida.

Se entrega al inicio de la sesión y después de una compactación. Así se lee la Core Memory.

*(propuesta)* `context` tiene una versión mínima con las preferencias que guían al agente y su tope (sección 10.7), que se entrega con la extensión de la etapa 2; la versión completa llega en la etapa 3.

### 11.4. Vigencia y corrección

*(propuesta)* Conviene separar dos cosas distintas:

- **«Dejó de ser cierto»** es un asunto de vigencia: la memoria se cierra con `valid_until` y se reemplaza.
- **«Se registró mal»** es un asunto de corrección del registro: la memoria se corrige conservando su versión anterior.

`update` corrige o enriquece la misma memoria; `supersede` registra que una memoria nueva reemplaza a otra. Ninguna de las dos puede alterar una decisión confirmada por el usuario sin su aprobación; el reemplazo de memorias no confirmadas se rige por la sección 9.2.

**Decisión confirmada. Cómo cambia una memoria:**

- **Corregir no es borrar:** la memoria reemplazada se marca y se enlaza con la nueva (sección 10.3).
- **Cada memoria tiene un periodo de vigencia y puede caducar**, solo si tiene fecha de fin (`valid_until`), nunca por antigüedad ni por tipo.
- **Las contradicciones se señalan y quedan pendientes de revisión**; Mnemora no las resuelve sola (secciones 10.4 y 12).
- **Solo el usuario puede pedir el borrado definitivo** (secciones 12 y 14).
- **Las memorias son trazables:** ninguna se borra sin la autorización del usuario; aun así se conserva registro del borrado con sus datos esenciales (secciones 12 y 14).

*(propuesta)* Los datos esenciales que se conservan del borrado son: identificador, tipo, ámbito y proyecto, fechas, procedencia, enlaces a la memoria que reemplazó o que la reemplazó, quién autorizó el borrado y un motivo de la lista fija (`incorrect`, `sensitive_data`, `no_longer_useful`, `duplicate`, `other`), nunca texto libre (decisión confirmada del usuario, 2027-01-01). Nunca el contenido, porque el borrado definitivo debe hacerlo irrecuperable.

### 11.5. Medición de la recuperación

**Decisión confirmada.** La recuperación se mide de dos formas: una autoprueba por memoria y un registro local de lo que entregó cada búsqueda.

*(propuesta)* La autoprueba es el test de recuperación determinista de la sección 10.7: busca cada memoria por sus términos clave y anota su posición; demuestra que se puede encontrar, no que sea correcta o vigente, y complementa al conjunto fijo de preguntas (sección 15). El registro de entregas es local: que una memoria figure como entregada no significa que fuera útil, pasa por el filtro de secretos y queda incluido en el borrado definitivo (sección 14). Nada de esto sale de la máquina.

**Decisión confirmada.** Analizar el uso para descubrir carencias (búsquedas sin resultado, memorias nunca recuperadas, propuestas rechazadas a menudo, contradicciones recurrentes) queda para una versión posterior a la primera, y el diseño debe permitir añadirlo. No cambia la autoprueba ni el registro de entregas de la etapa 5.

*(propuesta)* Ese análisis correría solo en la máquina del usuario, sobre el registro local de entregas, y cualquier envío sería un resumen de cifras que el usuario ve y aprueba. Ahora no se recoge nada más.

## 12. Interfaz común

La interfaz pertenece a Mnemora, tendrá versiones y será la única vía de acceso para cualquier cliente. Contemplará, como mínimo, estas operaciones:

| Operación | Función |
|---|---|
| `status` | Informa de la versión de la interfaz y las capacidades disponibles. |
| `save` | Guarda una memoria nueva y devuelve las memorias candidatas a contradecirla. |
| `search` | Recupera memorias mediante la búsqueda híbrida. |
| `context` | Entrega el contexto inicial de un ámbito dentro de un presupuesto (sección 11.3); versión mínima con las preferencias que guían al agente en la etapa 2, completa en la etapa 3. |
| `get` | Devuelve una memoria con sus evidencias y relaciones. |
| `history` | Devuelve la evolución de una memoria. |
| `link` | Relaciona memorias en la primera versión y puede marcar que dos memorias se contradicen; las relaciones entre entidades llegan con las relaciones, en la etapa 5, si hacen falta. |
| `update` | Corrige o enriquece una memoria conservando su versión anterior; no altera una decisión confirmada por el usuario sin aprobación (sección 9.2). |
| `supersede` | Reemplaza una memoria por otra. El agente que trabaja con el usuario puede reemplazar una memoria no confirmada; el curador solo propone reemplazos, y ninguna decisión confirmada cambia sin el usuario (sección 9.2). |
| `resolve` | Cierra un caso pendiente de contradicción y registra quién lo revisó, qué se decidió y por qué; uno de los desenlaces posibles es *disuelta*, cuando no había conflicto real sino contextos distintos. |
| `pending` | Lista todos los casos abiertos: los que requieren curación con criterio (contradicciones reconocidas y propuestas que esperan aprobación del usuario) y los mecánicos (secciones 9.2, 10.3 y 10.4). |
| `delete` | Borra definitivamente una memoria. Solo el usuario puede pedir el borrado definitivo (sección 11.4); se ejecuta con confirmación capturada por un cliente de confianza (sección 9.2); conserva registro del borrado con sus datos esenciales, nunca el contenido (sección 11.4); su tratamiento en clientes MCP simples está pendiente (sección 17). |

*(propuesta)* Las operaciones `context` y `resolve`, el desenlace *disuelta* y la devolución de memorias candidatas en `save`, corresponden al diseño propuesto. Las reglas de `update`, `supersede` y `delete` recogidas en la tabla son decisiones confirmadas (secciones 9.2 y 11.4).

Un cambio incompatible exigirá una nueva versión mayor de la interfaz.

## 13. Integración con harnesses

La integración no modificará el código fuente de ningún harness. Habrá dos vías:

- **Adaptador específico:** plugin o extensión escrito en TypeScript, para harnesses que admitan extensiones. El primero será **Gentle-Shell**, sin modificar su código ni el de Pi.
- **MCP (Model Context Protocol):** para los harnesses que no admitan extensión.

**Decisión confirmada** *(2026-12-30)*. Primero la extensión del harness con sus hooks; MCP queda diferido hasta después de ella. El comando `mnemora`, con salida JSON, es la pieza universal que usan todos los clientes.

**Decisión confirmada.** TypeScript se usa para el plugin o la extensión que integra Mnemora con Gentle-Shell y con cualquier otro harness que admita uno; los harnesses que no admiten extensión se comunican con el núcleo por MCP.

Aparte de esas dos vías, el agente curador (sección 10.6) es un cliente más de la interfaz.

**Decisión confirmada.** La interacción con el usuario dentro de Gentle-Shell tendrá tres piezas: una entrada de estado en la barra lateral, dentro de su sección de integraciones existente, con el estado, el número de pendientes y la última consulta; un panel propio, abierto con un comando, con las consultas de la sesión y los casos pendientes de confirmar o rechazar; y una línea compacta en la conversación por cada operación: guardar, buscar y consulta externa. La interfaz estará en español y en inglés, a elección.

*(propuesta)* Detalles previstos en la sección 13.3.

### 13.1. Importación única y sustitución de Engram

**Decisión confirmada.** El contenido de Engram se importa una sola vez y Engram se sustituye. No se pretende que ambos sistemas sigan activos a la vez, porque eso duplicaría herramientas y provocaría escrituras dobles. Las memorias importadas quedan marcadas como no verificadas.

*(propuesta)* Ese mecanismo se concreta así: las memorias importadas entran con nivel de procedencia *declarada*, conservan Engram como su `source` y no se tratan como «hecho verificado» ni como decisiones confirmadas del usuario hasta que se revisen o se aprueben.

*(propuesta)* La importación se realiza antes de que el adaptador entre en uso, como parte de la sustitución (sección 15).

### 13.2. Sincronización en la nube

**Decisión confirmada.** Mnemora podrá sincronizar, de forma opcional, la memoria entre los dispositivos del propio usuario. Se construye después de la primera versión. El contenido se cifra en el dispositivo del usuario antes de subirlo, de modo que el servidor no puede leerlo. Como más adelante podrán añadirse otras personas, el diseño registra desde el inicio qué persona escribió o confirmó cada cosa. Todavía no es una función para varias personas.

*(propuesta)* Detalles previstos:

- **Proveedor:** Supabase como primero, detrás de un adaptador reemplazable que el núcleo no conoce.
- **Activación:** desactivada por defecto y activada proyecto por proyecto.
- **Funcionamiento:** la base local sigue siendo la principal y todo funciona sin conexión; la búsqueda sigue siendo local y los embeddings se recalculan en local.
- **Identidad y orden:** cada cambio tiene un identificador único para que los reintentos no dupliquen, y hay una sola regla de ordenación.
- **Borrado:** las marcas de borrado sin contenido (conservan los datos esenciales del borrado, sección 11.4) siempre prevalecen sobre cambios más antiguos de un dispositivo desconectado.
- **Autoridad:** lo que el usuario confirma en cualquiera de sus dispositivos se sincroniza con prueba verificable de su origen; ni el servidor ni un agente, en ningún dispositivo, pueden fabricar una confirmación.
- **Clave:** hace falta una clave de recuperación, porque perderla vuelve irrecuperable la copia en la nube.
- **Copias del proveedor:** sus copias de seguridad pueden conservar durante un tiempo datos ya borrados, aunque cifrados.
- **Metadatos:** el servidor sigue viendo algunos metadatos, por definir (sección 17).

*(propuesta)* En la primera versión el núcleo prepara solo lo que sería costoso cambiar después: identificadores únicos globales, versión por registro, dispositivo y persona de origen, y marcas de borrado sin contenido con sus datos esenciales (sección 11.4). No habrá cola, claves ni conexión en la primera versión.

### 13.3. Interacción con el usuario en Gentle-Shell

*(propuesta)* Qué se muestra según el momento:

| Momento | Qué se muestra | ¿Interrumpe? |
|---|---|---|
| Guardados | Una línea compacta por guardado. | No |
| Búsquedas | Una línea compacta con el resultado. | No |
| El curador consulta Context7 | Una línea con la consulta; al abrirla, qué salió de la máquina: biblioteca, versión y tema, emitidos por el componente intermedio que hace la consulta (sección 10.6). | No |
| Algo que confirmar | Los casos agrupados, para confirmar o rechazar. | Sí, agrupado y en una pausa |
| Secreto oculto | Aviso de que el secreto se ocultó y se conservó el resto (sección 14). | No |
| No se pudo guardar o no hay respuesta | Aviso de fallo, dicho una sola vez y nunca presentado como éxito. | No |

- **Estados:** *activa*, *guardando*, *con avisos* y *sin conexión*, siempre con texto y no solo con color.
- **Comando del panel:** `/mnemora` es un nombre provisional; el definitivo está pendiente (sección 17).
- **Consultas:** elegir una consulta muestra las memorias entregadas, su procedencia y su vigencia.
- **Preferencias:** el panel permite ver, cambiar y borrar cada preferencia con su origen (sección 10.7).
- **Registro en pantalla:** la lista de consultas de la sesión vive solo durante la sesión, desde la etapa 2; el registro persistente de entregas (sección 11.5) llega con la evaluación, en la etapa 5. Las consultas mostradas pasan por el filtro de secretos.
- **Límites:** una extensión de terceros no puede añadir su propia sección a la barra lateral por medios públicos; la barra lateral solo se muestra en terminales anchos; otros clientes MCP no muestran estos avisos; mientras Engram siga activo aparecerían los dos, por lo que se sustituye antes (sección 13.1).
- **Por etapas:** la etapa 2 trae los avisos, la barra lateral, el panel y el reporte de errores y carencias; la etapa 4 añade la actividad del curador.

### 13.4. Reporte de errores y carencias

**Decisión confirmada.** Desde la etapa 2 el usuario puede reportar fallas y carencias de Mnemora («falla» / «falta»), siempre con su permiso y viendo el texto exacto que se publicaría.

*(propuesta)* Detalles previstos:

- Se inicia por un fallo de Mnemora o por un comando.
- El reporte se arma solo con datos permitidos (versión, sistema, operación, código de error), nunca con contenido real filtrado después; no incluye memorias, consultas, rutas ni nombres de proyecto.
- El texto que añade el usuario pasa por el filtro de secretos y se le muestra antes de enviarlo.
- Primero busca un reporte igual.
- El usuario elige publicarlo en el repositorio público del proyecto, guardarlo en su máquina o descartarlo; si la publicación termina con resultado incierto, no se repite a ciegas.
- Un agente puede preparar un reporte, pero nunca publicarlo por sí solo. Los fallos de otras herramientas no se reportan como de Mnemora.

## 14. Seguridad

*(propuesta)* Reglas previstas:

**Decisión confirmada.** Cuando el filtro detecta un secreto, oculta el secreto y conserva el resto de la memoria; solo la rechaza si no queda nada útil.

**Decisión confirmada** *(2026-12-29)*. Ante la duda, el filtro oculta: tras un nombre de credencial con asignación oculta casi todo el valor, aceptando que a veces tape una palabra inocente y que el resto de la memoria se conserve.

- **Filtro de secretos:** se ejecuta antes de escribir nada, incluida la cola. Reduce el riesgo de guardar un secreto; no lo elimina: la detección por patrones puede no detectarlo y puede marcar texto inocente.
- **Contenido recuperado:** se entrega como dato, con su procedencia, nunca como instrucción. Esto reduce, pero no elimina, el riesgo de instrucciones maliciosas almacenadas. Única excepción, limitada *(propuesta)*: guían al agente las preferencias de estilo (tono, longitud y formato de las respuestas, nunca omitir avisos, errores ni información relevante) captadas directamente por la extensión del harness o confirmadas por el usuario, y las demás confirmadas por él (sección 10.7); ninguna concede permisos ni anula la seguridad.
- **Borrado definitivo:** cubre las versiones de la memoria, sus embeddings, el índice de texto, la cola, el registro local de entregas y las copias bajo control de Mnemora, incluidas las de la nube; del borrado solo se conservan sus datos esenciales, nunca el contenido (sección 11.4); las copias del proveedor pueden conservar datos ya borrados durante un tiempo (sección 13.2).
- **Telemetría:** ninguna por defecto; el registro local de entregas (sección 11.5) no sale de la máquina. La sincronización en la nube (sección 13.2) es una elección explícita del usuario y no cuenta como telemetría. Las consultas del agente curador a Context7 son otra elección explícita, por proyecto (sección 10.6); según la propuesta de esa sección, un componente intermedio deja salir solo el nombre de la biblioteca, la versión y un tema breve, rechaza el resto y registra la consulta en local. Límite asumido: el núcleo no puede verificar lo que envíe otro curador u otro cliente que lo reemplace, y un tema breve podría llevar todavía algo de información. Publicar un reporte de errores o carencias (sección 13.4) es también una acción explícita del usuario, que ve antes el texto exacto y decide si lo publica, lo guarda o lo descarta.

## 15. Primera versión

**Decisión confirmada.** Orden de construcción:

1. Núcleo: memorias, historial, procedencia, pista de recuperación, clave de tema, estado del código a nivel de archivo, filtro de secretos, búsqueda por texto, curación mecánica, memorias preliminares, límites de autoridad de los agentes, confirmación del usuario por comando y preparación para la sincronización (secciones 9.2 y 13.2). El comando `mnemora` con salida JSON es la pieza universal. **Decisión confirmada** *(2027-01-01)*: el comando `mnemora` ofrece `save`, `search` y `get` con salida JSON al final del núcleo (corte E7), antes de la extensión.
2. Extensión de Gentle-Shell con sus hooks: guardado automático, avisos en la conversación, barra lateral, panel, reporte de errores y carencias y la versión mínima de `context` con las preferencias que guían al agente (secciones 13, 13.3 y 13.4).
3. MCP y la versión completa del contexto inicial.
4. Agente curador (sección 10.6), con el componente intermedio que hace y registra las consultas externas, y cuya actividad se añade a la interacción de la etapa 2 (sección 13.3).
5. Embeddings, relaciones y evaluación, con la autoprueba y el registro de entregas (sección 11.5).
6. Grafo de código (decisión confirmada, sección 5.1).

**Decisión confirmada** *(2026-12-30, solo sobre el intercambio de los pasos 2 y 3; el resto del orden no cambia)*. Primero la extensión del harness con sus hooks; MCP queda diferido hasta después de ella. El comando `mnemora`, con salida JSON, es la pieza universal que usan todos los clientes.

*(propuesta)* Las preferencias del usuario y el aprendizaje de errores (sección 10.7) no alteran ese orden: se especifican en el núcleo después del corte E4, su entrega mínima de `context` y su captura van con la extensión de la etapa 2, y su agrupación con el curador de la etapa 4.

**Decisión confirmada.** El contenido de Engram se importa una sola vez y Engram se sustituye; lo importado queda marcado como no verificado (sección 13.1).

*(propuesta)* La importación se hace antes de que el adaptador entre en uso, como parte de la sustitución.

Quedan fuera de la primera versión:

- La memoria de trabajo (contexto de tarea), porque el harness ya la gestiona.
- El grafo documental y la ingesta documental.
- La sincronización en la nube (sección 13.2): solo se prepara en el núcleo lo indicado en esa sección.
- El análisis de uso para descubrir carencias (búsquedas sin resultado, memorias nunca recuperadas, propuestas rechazadas a menudo, contradicciones recurrentes), que queda para una versión posterior; el diseño debe permitir añadirlo.
- Las extensiones para Claude Code y Antigravity (decisión confirmada *(2027-01-01)*). Llegan después de la primera versión y de la primera extensión de harness (Gentle-Shell), que valida el contrato; no hay orden entre las dos. Son clientes ligeros sobre los mismos casos de uso y sobre el comando `mnemora` (o MCP donde el harness lo admita), sin reglas de negocio propias; la entrada del agente nunca concede autoridad del usuario, y confirmar una decisión sigue en la vía de confianza propia de Mnemora. Antes de especificar cada una hay que comprobar, como cuestiones abiertas y sin dar por supuestas capacidades de ninguno de los dos productos: qué eventos y hooks expone su ciclo de vida, cómo se distingue la respuesta de una persona de la de un agente, y cómo se empaqueta y distribuye.

**Criterio de éxito (propuesta):** al retomar un proyecto en una sesión nueva, el agente explica qué se decidió, por qué y en qué estado quedó, cita la procedencia y no presenta como vigentes decisiones reemplazadas.

*(propuesta)* Para hacerlo medible se usará un conjunto fijo de preguntas sobre un proyecto real, en español y en inglés, con cero decisiones reemplazadas presentadas como vigentes; también se medirán las filtraciones entre proyectos equivocados y los aciertos de recuperación. Los umbrales numéricos quedan pendientes (sección 17). La autoprueba y el registro de entregas (sección 11.5) complementan a ese conjunto de preguntas.

## 16. Principios de diseño

- **Memoria estructurada:** lo persistido será identificable, contextualizado, trazable y actualizable.
- **Evidencia antes que afirmación:** las conclusiones se distinguirán de las observaciones.
- **Contexto selectivo:** se recuperará lo pertinente en lugar de cargar toda la memoria.
- **Independencia:** Mnemora no dependerá de un cliente ni de un harness concreto.
- **Aislamiento por defecto:** los proyectos no se mezclan; solo se comparte lo marcado como global (decisión confirmada, sección 8.1).
- **Historial conservado:** corregir no equivale a borrar.
- **Local primero, nube opcional:** todo funciona en local; la sincronización se activa solo si el usuario la elige (sección 13.2).
- **Evolución incremental:** se podrán añadir capacidades, como la ingesta documental, sin comprometer las primeras versiones.

## 17. Decisiones pendientes

- Modelo de embeddings local, que funcione bien en español y con código, y cómo calcular los embeddings en local desde Go.
- Protocolo de comunicación entre los clientes y el núcleo.
- Identificación de clientes y permisos.
- Casos límite de la identidad de proyecto: carpetas sin Git, movimientos y clones.
- Biblioteca de análisis de código para el grafo de símbolos, y su licencia.
- Umbrales de evaluación.
- Plazo de conservación del registro local de entregas.
- Qué cuenta como evidencia comprobable para aceptar «hecho verificado».
- Aprobación del usuario y borrado definitivo en clientes MCP simples.
- Gestión y recuperación de la clave de la sincronización.
- Metadatos visibles para el servidor de sincronización.
- Plan del proveedor de sincronización.
- Gestión de conflictos entre dispositivos.
- Reglas para el trabajo de varias personas sobre la misma memoria.
- Plazo de conservación de los eventos en la cola.
- Modelo y límite de uso del agente curador.
- Cómo se conocen las versiones de las bibliotecas del proyecto.
- Nombre exacto del comando del panel en Gentle-Shell.
- Idioma de la interfaz por defecto.
- Dónde se publican los reportes de errores y carencias y cuál es su formato exacto.
- Tipo de memoria `preference` y representación de una lección aprendida de los errores (sección 10.7).
- Tope y contenido exacto de las preferencias esenciales que van en el contexto inicial (secciones 10.7 y 11.3).
- Cómo juzgar si una declaración del usuario es clara (sección 10.7).
- Qué cuenta exactamente como evento para el periodo de prueba y cómo se calcula el porcentaje de éxito (sección 10.7).
- Los umbrales concretos de los detectores de gasto sin resultado, a fijar tras el análisis con las 14 lecciones del equipo, que aún no están en el repositorio y deben añadirse antes de usarse (sección 10.7).

Este documento consolida la visión y los principios definidos hasta el momento. No es todavía una especificación técnica definitiva: los esquemas de datos, los contratos detallados y el despliegue se definirán en etapas posteriores.
