# Revisión de etiquetas de la ronda 2 de embeddings — paquete para un revisor externo

Eres un revisor independiente de un benchmark de recuperación semántica para Mnemora,
un sistema de memoria personal. Las etiquetas de este benchmark las redactó otro modelo
de IA; tu trabajo es juzgarlas con criterio propio y marcar los errores.

## Qué hay que juzgar

Para cada consulta (95 en total) hay una lista `expected` de ids de memorias que, según
el redactor, responden a la consulta. Tu veredicto por consulta:

- `ok` — las memorias marcadas responden de verdad la consulta y no falta ninguna obvia.
- `mal` — alguna marcada NO responde, o falta una del catálogo que sí la responde.
  Anota QUÉ id sobra o falta.
- `ambigua` — la consulta admite varias lecturas y no está claro qué debería responder.

Criterios: una memoria "responde" si su contenido contiene la información que la
consulta pide, con sus mismas palabras o con paráfrasis razonable. No exijas literalidad:
las consultas de tipo `paráfrasis` están escritas con otras palabras a propósito.
Un contenido NO responde si solo lo menciona de pasada o trata otro aspecto.
Las consultas `sin respuesta` NO deben tener ninguna memoria que las responda: marca
`mal` si encuentras alguna en el catálogo que sí la responda.
Ante la duda razonable, usa `ambigua` con tu lectura, no inventes una respuesta.

## Formato de salida OBLIGATORIO (así es como se procesa)

Al final responde SOLO con este bloque, una línea por consulta, sin omitir ninguna:

```
RESULTADOS
<id> | ok
<id> | mal | sobra: <id(s)> / falta: <id(s)> / nota breve
<id> | ambigua | <lectura en una línea>
FIN
```

## Catálogo compacto de memorias (id | idioma | tipo | pista de recuperación recortada)

- d-d01 | en | decision | Decision D1 recorded in odd/tasks/core-save-and-trace.md: Inputs of later slices are never silently ignored: E1 rejects them with `invalid_input` naming the fie
- d-d02 | en | decision | Decision D2 recorded in odd/tasks/core-save-and-trace.md: Outputs of later slices (`candidates`, `topic_matches`, contradictions, cases, code state) are absent 
- d-d03 | en | decision | Decision D3 recorded in odd/tasks/core-save-and-trace.md: `epistemic_status='verified_fact'` cannot be proved in E1, so by the specification it is stored as `in
- d-d04 | en | decision | Decision D4 recorded in odd/tasks/core-save-and-trace.md: `provenance_level` `selected` or `cited` is refused in E1 with `forbidden` for every caller; everythin
- d-d05 | en | decision | Decision D5 recorded in odd/tasks/core-save-and-trace.md: A memory of type `decision` is stored with `decision_confirmation='pending'` and no case; E3 must open
- d-d06 | en | decision | Decision D6 recorded in odd/tasks/core-save-and-trace.md: Unit tests in T2, T3 and T4 prove the adapter; T5 and T6 must cover the same specification tests again
- d-d07 | en | decision | Decision D7 recorded in odd/tasks/core-save-and-trace.md: A `save` that names an entity which already exists in the same uniqueness key reuses it; T52b refers t
- d-d08 | en | decision | Decision D8 recorded in odd/tasks/core-save-and-trace.md: The trusted client is an entry point of the core, not a port the core calls.
- d-d09 | en | decision | Decision D9 recorded in odd/tasks/core-save-and-trace.md: A project has one or more locations in `project_locations` (`project_id`, `kind`, `path`, optional `gi
- d-d10 | en | decision | Decision D10 recorded in odd/tasks/core-save-and-trace.md: The secret detector lives in `internal/adapter/secretdetect` (package `secretdetect`), not in a direc
- d-d11 | en | decision | Decision D11 recorded in odd/tasks/core-save-and-trace.md: Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is hi
- d-d12 | en | decision | Decision D12 recorded in odd/tasks/core-save-and-trace.md: The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`, `ver
- d-d13 | en | decision | Decision D13 recorded in odd/tasks/core-save-and-trace.md: A path is identity, so it is never stored or compared masked.
- d-d14 | es | decision | Decisión D-E2-1 registrada en odd/tasks/e2-find.md: T33 se parte: en E2 el duplicado exacto devuelve `duplicate_of` y no crea memoria; «añade la evidencia a la 
- d-d15 | es | decision | Decisión D-E2-2 registrada en odd/tasks/e2-find.md: `as_of` es entrada de E4: en E2, `search` con `as_of` se rechaza con `invalid_input` nombrando el campo y di
- d-d16 | es | decision | Decisión D-E2-3 registrada en odd/tasks/e2-find.md: El índice FTS5 se alimenta del texto ya pasado por el filtro de secretos: el valor oculto jamás entra al índ
- d-d17 | es | decision | Decisión D-E2-4 registrada en odd/tasks/e2-find.md: `include_proposals` se acepta en E2 (T74) aunque no existan propuestas; por ahora no cambia el resultado y s
- d-d18 | es | decision | Decisión D-E2-5 registrada en odd/tasks/e2-find.md: El tokenizador se decide por pruebas (T41, T42): `unicode61` con `remove_diacritics 2` como base; la separac
- d-d19 | es | decision | Decisión D-E2-6 registrada en odd/tasks/e2-find.md: Driver ya fijado en E1: `modernc.org/sqlite` v1.64.0 (sin cgo); comprobar en E2T1 que FTS5 está disponible e
- d-d20 | es | decision | Decisión D-E2-7 registrada en odd/tasks/e2-find.md: Convenio de E1 vigente: código, tests y commits en inglés; documentos del proyecto en español; `gofmt`, `go 
- d-d21 | es | decision | Decisión D-E2-8 registrada en odd/tasks/e2-find.md: Revisión nativa del candidato de almacenamiento (linaje `review-b7935aad3b709f57`, aprobada): el corte E2T1 
- d-d22 | es | decision | Decisión D-E2-9 registrada en odd/tasks/e2-find.md: Corrección de la revisión (commit 8351c02): la rama `ScopeFilterProject` de `searchText` liga `m.project_id`
- d-d23 | es | decision | Decisión D-E2-10 registrada en odd/tasks/e2-find.md: Límite honesto del duplicado en `update`: el caso mecánico `duplicate` de §13 necesita el sistema de casos 
- d-d24 | es | decision | Decisión D-E2-11 registrada en odd/tasks/e2-find.md: Disposición de revisiones de E2: E2T1 revisada y aprobada (linaje `review-b7935aad3b709f57`).
- d-d25 | es | decision | Decisión D-E3-1 registrada en odd/tasks/e3-authority.md: La migración v2→v3 abre un caso `approval` / `unconfirmed_decision` por cada decisión `active` con `dec
- d-d26 | es | decision | Decisión D-E3-2 registrada en odd/tasks/e3-authority.md: Al aprobar `global_scope`, los vínculos de la versión vigente pasan a verse como entidades globales sin
- d-d27 | es | decision | Decisión D-E3-3 registrada en odd/tasks/e3-authority.md: La vía de confianza sigue siendo un punto de entrada del núcleo y no un puerto (D8 de E1).
- d-d28 | es | decision | Decisión D-E3-4 registrada en odd/tasks/e3-authority.md: El mensaje o la elección que respalda un `cited` se guarda como evidencia `report` con origen `trusted_
- d-d29 | es | decision | Decisión D-E3-5 registrada en odd/tasks/e3-authority.md: T33b: la parte de T33 aplazada en D-E2-1 (sumar evidencia a la memoria existente al guardar un duplicad
- d-d30 | es | decision | Decisión D-E3-6 registrada en odd/tasks/e3-authority.md: T16b se reparte: la evidencia en E3T2 y la carga de un caso (`proposed_change`, `reason`) en E3T4 y E3T
- d-d31 | es | decision | Decisión D-E3-7 registrada en odd/tasks/e3-authority.md: Siguen fuera de E3: el caso mecánico `duplicate` (E6), `supersede`, `as_of` y las propuestas de reempla
- d-d32 | es | decision | Decisión D-E3-8 registrada en odd/tasks/e3-authority.md: Las tareas con zona delicada (base de datos, autoridad, secretos) llevan revisión independiente antes d
- d-d33 | es | decision | Decisión D-E3-9 registrada en odd/tasks/e3-authority.md: Convenio vigente de E1 y E2: código, pruebas y commits en inglés; documentos en español; prueba primero
- d-d34 | es | decision | Decisión D-E3-10 registrada en odd/tasks/e3-authority.md: Trabajo en paralelo pedido por el usuario (L2), por etapas y con cada escritor en su propio worktree y
- d-d35 | es | decision | Decisión D-E3-11 registrada en odd/tasks/e3-authority.md: Una ruta con un secreto se rechaza con `invalid_input` sobre `path` y nunca se guarda tapada (D13 de E
- d-c-inspector | en | semantic | Go doc comment of type Inspector in internal/adapter/git/inspector.go: Inspector asks the local git binary about a path.
- d-c-newinspector | en | semantic | Go doc comment of func NewInspector in internal/adapter/git/inspector.go: NewInspector locates git and fixes the per-command timeout.
- d-c-commondir | en | semantic | Go doc comment of func CommonDir in internal/adapter/git/inspector.go: CommonDir returns the absolute, symlink-resolved Git common directory of the repository c
- d-c-worktreeroot | en | semantic | Go doc comment of func WorktreeRoot in internal/adapter/git/inspector.go: WorktreeRoot returns the absolute root of the worktree containing path, or not_found w
- d-c-mainworktreeroot | en | semantic | Go doc comment of func MainWorktreeRoot in internal/adapter/git/inspector.go: MainWorktreeRoot returns the main worktree of the repository containing path.
- d-c-remotehint | en | semantic | Go doc comment of func RemoteHint in internal/adapter/git/inspector.go: RemoteHint returns the normalised origin hint of the repository at path, empty when ther
- d-c-assignmentlabels | en | semantic | Go doc comment of func AssignmentLabels in internal/adapter/secretdetect/detector.go: AssignmentLabels returns the lowercase labels of a credential assignment t
- d-c-passwordlabelsuffixes | en | semantic | Go doc comment of func PasswordLabelSuffixes in internal/adapter/secretdetect/detector.go: PasswordLabelSuffixes returns the labels recognised at the end of a c
- d-c-detector | en | semantic | Go doc comment of type Detector in internal/adapter/secretdetect/detector.go: Detector finds secrets with compiled rules.
- d-c-new | en | semantic | Go doc comment of func New in internal/adapter/secretdetect/detector.go: New builds the detector of the five secret classes of §7.
- d-c-find | en | semantic | Go doc comment of func Find in internal/adapter/secretdetect/detector.go: Find returns the ordered, non-overlapping matches of text.
- d-c-getcase | en | semantic | Go doc comment of func GetCase in internal/adapter/sqlite/cases.go: GetCase reads one case by id.
- d-c-listopencases | en | semantic | Go doc comment of func ListOpenCases in internal/adapter/sqlite/cases.go: ListOpenCases returns the open cases ordered by creation time and id.
- d-c-closecase | en | semantic | Go doc comment of func CloseCase in internal/adapter/sqlite/cases.go: CloseCase closes one open case.
- d-c-listrelations | en | semantic | Go doc comment of func ListRelations in internal/adapter/sqlite/cases.go: ListRelations returns the relations touching memoryID visible from projectID: both mem
- d-c-listevidence | en | semantic | Go doc comment of func ListEvidence in internal/adapter/sqlite/cases.go: ListEvidence returns the evidence of memoryID visible from projectID: the memory must b
- d-c-versionconfirmed | en | semantic | Go doc comment of func VersionConfirmed in internal/adapter/sqlite/cases.go: VersionConfirmed implements ConfirmationRepository.
- d-c-exactduplicate | en | semantic | Go doc comment of func ExactDuplicate in internal/adapter/sqlite/search.go: ExactDuplicate implements the exact-duplicate lookup of §11 (S1).
- d-c-topicmatches | en | semantic | Go doc comment of func TopicMatches in internal/adapter/sqlite/search.go: TopicMatches returns the memories valid at the query instant that share the normalised
- d-c-searchtext | en | semantic | Go doc comment of func SearchText in internal/adapter/sqlite/search.go: SearchText runs the full-text search of §12 with the filters applied before ordering.
- d-c-similarcandidates | en | semantic | Go doc comment of func SimilarCandidates in internal/adapter/sqlite/search.go: SimilarCandidates returns the similar memories of §11: the same text lookup restr
- d-c-schemaversion | en | semantic | Go doc comment of const SchemaVersion in internal/adapter/sqlite/store.go: SchemaVersion is the newest schema this adapter opens, migrates to and reports to sta
- d-c-options | en | semantic | Go doc comment of type Options in internal/adapter/sqlite/store.go: Options are the explicit settings of an open store.
- d-c-store | en | semantic | Go doc comment of type Store in internal/adapter/sqlite/store.go: Store is the SQLite implementation of port.MemoryStore.
- d-c-open | en | semantic | Go doc comment of func Open in internal/adapter/sqlite/store.go: Open opens or initialises the database at path.
- d-c-close | en | semantic | Go doc comment of func Close in internal/adapter/sqlite/store.go: Close releases both pools.
- d-c-withintx | en | semantic | Go doc comment of func WithinTx in internal/adapter/sqlite/store.go: WithinTx runs fn in one atomic write transaction.
- d-c-withinreadtx | en | semantic | Go doc comment of func WithinReadTx in internal/adapter/sqlite/store.go: WithinReadTx runs fn in a read-only transaction.
- d-c-projectlocationbypath | en | semantic | Go doc comment of func ProjectLocationByPath in internal/adapter/sqlite/tx.go: ProjectLocationByPath returns the most recent location row whose path matches, wh
- d-c-clock | en | semantic | Go doc comment of type Clock in internal/adapter/system/system.go: Clock is the real UTC clock of the system.
- d-c-now | en | semantic | Go doc comment of func Now in internal/adapter/system/system.go: Now returns the current instant in UTC (§2: every stored date is UTC).
- d-c-idgenerator | en | semantic | Go doc comment of type IDGenerator in internal/adapter/system/system.go: IDGenerator produces RFC 9562 UUIDv7 identifiers with crypto/rand and a process-wide mo
- d-c-newid | en | semantic | Go doc comment of func NewID in internal/adapter/system/system.go: NewID returns a fresh UUIDv7 as canonical text.
- d-c-language | en | semantic | Go doc comment of type Language in internal/adapter/terminal/terminal.go: Language selects the interface texts of §15.
- d-c-neutralize | en | semantic | Go doc comment of func Neutralize in internal/adapter/terminal/terminal.go: Neutralize returns text that is safe to display as data: no control character of the
- d-c-writetext | en | semantic | Go doc comment of func WriteText in internal/adapter/terminal/terminal.go: WriteText writes the neutralized text to w.
- d-c-errortext | en | semantic | Go doc comment of func ErrorText in internal/adapter/terminal/terminal.go: ErrorText returns the interface text for a stable core error code (§15, T142).
- d-c-casekindtext | en | semantic | Go doc comment of func CaseKindText in internal/adapter/terminal/terminal.go: CaseKindText returns the text for a pending_cases.kind code.
- d-c-causecodetext | en | semantic | Go doc comment of func CauseCodeText in internal/adapter/terminal/terminal.go: CauseCodeText returns the text for a pending_cases.cause_code code.
- d-c-resolutiontext | en | semantic | Go doc comment of func ResolutionText in internal/adapter/terminal/terminal.go: ResolutionText returns the text for a pending_cases.resolution code.
- d-c-confirmationtext | en | semantic | Go doc comment of func ConfirmationText in internal/adapter/terminal/terminal.go: ConfirmationText returns the text for a user_confirmations.action code or a co
- d-c-proposalstatetext | en | semantic | Go doc comment of func ProposalStateText in internal/adapter/terminal/terminal.go: ProposalStateText returns the text for a proposal_state code.
- d-c-dependencies | en | semantic | Go doc comment of type Dependencies in internal/app/entry.go: Dependencies is what every use case needs.
- d-c-agententry | en | semantic | Go doc comment of type AgentEntry in internal/app/entry.go: AgentEntry is the entry point an agent calls.
- d-c-status | en | semantic | Go doc comment of func Status in internal/app/entry.go: Status runs the status use case for an agent.
- d-c-save | en | semantic | Go doc comment of func Save in internal/app/entry.go: Save runs the save use case for an agent.
- d-c-search | en | semantic | Go doc comment of func Search in internal/app/entry.go: Search runs the search use case for an agent.
- d-c-history | en | semantic | Go doc comment of func History in internal/app/entry.go: History runs the history use case for an agent.
- d-c-update | en | semantic | Go doc comment of func Update in internal/app/entry.go: Update runs the update use case for an agent.
- d-c-trustedcliententry | en | semantic | Go doc comment of type TrustedClientEntry in internal/app/entry.go: TrustedClientEntry is the entry point of the trusted local client (§16): the only one that c
- d-c-status-51 | en | semantic | Go doc comment of func Status in internal/app/entry.go: Status runs the status use case for the trusted client.
- d-c-save-52 | en | semantic | Go doc comment of func Save in internal/app/entry.go: Save runs the save use case for the trusted client.
- d-c-get | en | semantic | Go doc comment of func Get in internal/app/entry.go: Get runs the get use case for the trusted client.
- d-c-search-54 | en | semantic | Go doc comment of func Search in internal/app/entry.go: Search runs the search use case for the trusted client.
- d-c-history-55 | en | semantic | Go doc comment of func History in internal/app/entry.go: History runs the history use case for the trusted client.
- d-c-update-56 | en | semantic | Go doc comment of func Update in internal/app/entry.go: Update runs the update use case for the trusted client.
- d-c-getrequest | en | semantic | Go doc comment of type GetRequest in internal/app/get.go: GetRequest is the input of get (§15).
- d-c-getresult | en | semantic | Go doc comment of type GetResult in internal/app/get.go: GetResult is the current state of a memory with its current version.
- d-c-historyrequest | en | semantic | Go doc comment of type HistoryRequest in internal/app/get.go: HistoryRequest is the input of history (§15).
- d-c-versionentry | en | semantic | Go doc comment of type VersionEntry in internal/app/get.go: VersionEntry is one immutable version as history shows it: its number, date, actor, origin provenanc
- d-c-historyresult | en | semantic | Go doc comment of type HistoryResult in internal/app/get.go: HistoryResult is every version of a memory in ascending order.
- d-c-resolvedpath | en | semantic | Go doc comment of type ResolvedPath in internal/app/project.go: ResolvedPath is what Git tells us about a folder: whether it is inside a repository, its common 
- d-c-kind | en | semantic | Go doc comment of func Kind in internal/app/project.go: Kind reports how the folder is identified: by its Git common directory when it belongs to a repository, 
- d-c-inspect | en | semantic | Go doc comment of func Inspect in internal/app/project.go: Inspect resolves a folder into the facts a project location is built from.
- d-c-entityinput | en | semantic | Go doc comment of type EntityInput in internal/app/save.go: EntityInput is one entity named by a write.
- d-c-relationshipinput | en | semantic | Go doc comment of type RelationshipInput in internal/app/save.go: RelationshipInput belongs to later slices: a non-empty list is rejected with invalid_input nam
- d-c-saverequest | en | semantic | Go doc comment of type SaveRequest in internal/app/save.go: SaveRequest is the input of save (§15).
- d-c-saveresult | en | semantic | Go doc comment of type SaveResult in internal/app/save.go: SaveResult is the answer of save (§15).
- d-c-searchrequest | en | semantic | Go doc comment of type SearchRequest in internal/app/search.go: SearchRequest is the input of search (§15, §12).
- d-c-searchresultentry | en | semantic | Go doc comment of type SearchResultEntry in internal/app/search.go: SearchResultEntry is one entry of the brief index of §12: the fields a search returns for a 
- d-c-searchresult | en | semantic | Go doc comment of type SearchResult in internal/app/search.go: SearchResult is the answer of search: the brief index in relevance order.
- d-c-marker | en | semantic | Go doc comment of type Marker in internal/app/secretfilter/filter.go: Marker reports that a field held a secret of a kind.
- d-c-result | en | semantic | Go doc comment of type Result in internal/app/secretfilter/filter.go: Result is the outcome of filtering a write's text fields.
- d-c-contentfield | en | semantic | Go doc comment of const ContentField in internal/app/secretfilter/filter.go: ContentField is the field whose usefulness decides a secret_rejected write.
- d-c-filter | en | semantic | Go doc comment of func Filter in internal/app/secretfilter/filter.go: Filter replaces every secret the detector finds in the named text fields.
- d-c-assignmentlabels-76 | en | semantic | Go doc comment of func AssignmentLabels in internal/app/secretfilter/filter.go: AssignmentLabels returns a copy of the labels this package treats as a bare cred
- d-c-passwordlabelsuffixes-77 | en | semantic | Go doc comment of func PasswordLabelSuffixes in internal/app/secretfilter/filter.go: PasswordLabelSuffixes returns a copy of the credential labels this package 
- d-c-interfaceversion | en | semantic | Go doc comment of const InterfaceVersion in internal/app/status.go: InterfaceVersion is the version of the common interface this core speaks (§12, §15).
- d-c-capabilities | en | semantic | Go doc comment of var Capabilities in internal/app/status.go: Capabilities lists the operations that exist in this slice, in the order of §15.
- d-c-projectstate | en | semantic | Go doc comment of type ProjectState in internal/app/status.go: ProjectState is the answer status gives for a path (§8).
- d-c-candidatereason | en | semantic | Go doc comment of type CandidateReason in internal/app/status.go: CandidateReason says why a possible match was offered.
- d-c-candidate | en | semantic | Go doc comment of type Candidate in internal/app/status.go: Candidate is an existing project offered for confirmation.
- d-c-statusrequest | en | semantic | Go doc comment of type StatusRequest in internal/app/status.go: StatusRequest is the input of status.
- d-c-confirmprojectlinkrequest | en | semantic | Go doc comment of type ConfirmProjectLinkRequest in internal/app/status.go: ConfirmProjectLinkRequest confirms that Path belongs to the project the match token 
- d-c-projectresult | en | semantic | Go doc comment of type ProjectResult in internal/app/status.go: ProjectResult is what status answers for a path.
- d-c-optionaltime | en | semantic | Go doc comment of type OptionalTime in internal/app/update.go: OptionalTime is the new value of an optional timestamp in update: Present false leaves it as it i
- d-c-updaterequest | en | semantic | Go doc comment of type UpdateRequest in internal/app/update.go: UpdateRequest is the input of update (§15).
- d-c-updateresult | en | semantic | Go doc comment of type UpdateResult in internal/app/update.go: UpdateResult is the answer of update (§15).
- d-c-actorkind | en | semantic | Go doc comment of type ActorKind in internal/domain/actor.go: ActorKind says who acts: a person, an agent or Mnemora itself.
- d-c-actor | en | semantic | Go doc comment of type Actor in internal/domain/actor.go: Actor identifies who performed an operation.
- d-c-validate | en | semantic | Go doc comment of func Validate in internal/domain/actor.go: Validate checks the mandatory fields of the actor's kind.
- d-c-casekind | en | semantic | Go doc comment of type CaseKind in internal/domain/case.go: CaseKind is the kind of a pending case (§3): a decision of criterion (approval, contradiction, succe
- d-c-casecause | en | semantic | Go doc comment of type CaseCause in internal/domain/case.go: CaseCause is the cause_code of a pending case.
- d-c-validfor | en | semantic | Go doc comment of func ValidFor in internal/domain/case.go: ValidFor reports whether the cause belongs to the case kind.
- d-c-casestatus | en | semantic | Go doc comment of type CaseStatus in internal/domain/case.go: CaseStatus is the lifecycle of a pending case: it is opened once and closed once; a case is never 
- d-c-caseresolution | en | semantic | Go doc comment of type CaseResolution in internal/domain/case.go: CaseResolution is how a closed case was resolved.
- d-c-validfor-97 | en | semantic | Go doc comment of func ValidFor in internal/domain/case.go: ValidFor reports whether the resolution may close a case of the given kind.
- d-c-relationtype | en | semantic | Go doc comment of type RelationType in internal/domain/case.go: RelationType is the kind of a relation between two memories (§3).
- d-c-evidenceorigin | en | semantic | Go doc comment of type EvidenceOrigin in internal/domain/case.go: EvidenceOrigin says who captured an evidence row.
- d-c-allowsorigin | en | semantic | Go doc comment of func AllowsOrigin in internal/domain/case.go: AllowsOrigin reports whether the core may store evidence of this kind with the given origin (§6)
- d-c-completeness | en | semantic | Go doc comment of type Completeness in internal/domain/completeness.go: Completeness is the outcome of checking the fields a complete memory needs.
- d-c-evaluatecompleteness | en | semantic | Go doc comment of func EvaluateCompleteness in internal/domain/completeness.go: EvaluateCompleteness checks one version against the expected fields of §15: memo
- d-c-initialdecisionconfirmation | en | semantic | Go doc comment of func InitialDecisionConfirmation in internal/domain/decision.go: InitialDecisionConfirmation returns what decision_confirmation a memory of th
- d-c-entity | en | semantic | Go doc comment of type Entity in internal/domain/entity.go: Entity is a person, project, component or concept related to a memory.
- d-c-newentity | en | semantic | Go doc comment of func NewEntity in internal/domain/entity.go: NewEntity validates the parts and stores the name normalised for the uniqueness key (project_id, 
- d-c-withid | en | semantic | Go doc comment of func WithID in internal/domain/entity.go: WithID returns a copy with the identity assigned by the store, leaving the original entity unchanged
- d-c-iszero | en | semantic | Go doc comment of func IsZero in internal/domain/entity.go: IsZero reports whether this is the zero value, which is not a valid entity.
- d-c-validate-108 | en | semantic | Go doc comment of func Validate in internal/domain/entity.go: Validate re-checks a value that may have come from outside the constructor, for example a zero val
- d-c-normalizename | en | semantic | Go doc comment of func NormalizeName in internal/domain/entity.go: NormalizeName is the normalisation an entity needs for its uniqueness key: Unicode NFC, trim 
- d-c-lowerepistemicstatus | en | semantic | Go doc comment of func LowerEpistemicStatus in internal/domain/epistemic.go: LowerEpistemicStatus applies §6: verified_fact needs verifiable evidence for that e
- d-c-code | en | semantic | Go doc comment of type Code in internal/domain/errors.go: Code is a stable error code of the core (§15).
- d-c-error | en | semantic | Go doc comment of type Error in internal/domain/errors.go: Error is the typed error of the core: a stable code, the input field it refers to and data a client c
- d-c-admitabsent | en | semantic | Go doc comment of func AdmitAbsent in internal/domain/errors.go: AdmitAbsent refuses a value for a field E1 does not accept yet (decision D1).
- d-c-newerror | en | semantic | Go doc comment of func NewError in internal/domain/errors.go: NewError builds a typed error.
- d-c-error-115 | en | semantic | Go doc comment of func Error in internal/domain/errors.go: Error returns only the code and the field.
- d-c-is | en | semantic | Go doc comment of func Is in internal/domain/errors.go: Is makes matching by code possible via errors.Is: a sentinel has no field or data and matches any Error 
- d-c-iscode | en | semantic | Go doc comment of func IsCode in internal/domain/errors.go: IsCode reports whether err is, or wraps, a typed error with code.
- d-c-normalizecontent | en | semantic | Go doc comment of func NormalizeContent in internal/domain/normalization.go: NormalizeContent is the content normalisation of §11: trim the ends, join repeated 
- d-c-normalizetopickey | en | semantic | Go doc comment of func NormalizeTopicKey in internal/domain/normalization.go: NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, 
- d-c-validatetopickeyfilter | en | semantic | Go doc comment of func ValidateTopicKeyFilter in internal/domain/normalization.go: ValidateTopicKeyFilter refuses an explicitly supplied topic_key that normalis
- d-c-admitprovenancelevel | en | semantic | Go doc comment of func AdmitProvenanceLevel in internal/domain/provenance.go: AdmitProvenanceLevel applies the E1 rule of §15 and §14: an absent level defaults 
- d-c-id | en | semantic | Go doc comment of type ID in internal/domain/value.go: ID is a UUIDv7 identifier generated by Mnemora; never supplied by a client.
- d-c-isempty | en | semantic | Go doc comment of func IsEmpty in internal/domain/value.go: IsEmpty reports whether the identifier carries no value; whitespace-only counts as empty so a blank 
- d-c-status-124 | en | semantic | Go doc comment of type Status in internal/domain/value.go: Status is the lifecycle state of a memory.
- d-c-provenancelevel | en | semantic | Go doc comment of type ProvenanceLevel in internal/domain/value.go: ProvenanceLevel is the origin level of a memory version.
- d-c-decisionconfirmation | en | semantic | Go doc comment of type DecisionConfirmation in internal/domain/value.go: DecisionConfirmation is the confirmation state of a decision memory.
- d-c-proposalstate | en | semantic | Go doc comment of type ProposalState in internal/domain/value.go: ProposalState is the state of a replacement proposal (§5).
- d-c-authority | en | semantic | Go doc comment of type Authority in internal/domain/value.go: Authority is computed from the effective provenance level and the confirmations of the user on the
- d-c-confidence | en | semantic | Go doc comment of type Confidence in internal/domain/value.go: Confidence is the confidence in the interpretation or extraction of a memory.
- d-c-evidencekind | en | semantic | Go doc comment of type EvidenceKind in internal/domain/value.go: EvidenceKind names the class of an evidence row (§3, §6).
- d-c-evidence | en | semantic | Go doc comment of type Evidence in internal/domain/version.go: Evidence is one piece of support for a memory version.
- d-c-newevidence | en | semantic | Go doc comment of func NewEvidence in internal/domain/version.go: NewEvidence validates the fields of an evidence row.
- d-c-versioninput | en | semantic | Go doc comment of type VersionInput in internal/domain/version.go: VersionInput is the plain data a use case supplies to build an immutable version.
- d-c-memoryversion | en | semantic | Go doc comment of type MemoryVersion in internal/domain/version.go: MemoryVersion is one immutable version of a memory (§3).
- d-c-newversion | en | semantic | Go doc comment of func NewVersion in internal/domain/version.go: NewVersion validates the parts of an immutable version and returns a detached copy.
- d-c-iszero-136 | en | semantic | Go doc comment of func IsZero in internal/domain/version.go: IsZero reports whether this is the zero value, which is not a valid version.
- d-c-validate-137 | en | semantic | Go doc comment of func Validate in internal/domain/version.go: Validate re-checks a value that may have come from outside the constructor, for example a zero va
- d-c-confidence-138 | en | semantic | Go doc comment of func Confidence in internal/domain/version.go: Confidence returns a copy of the pointer, so changing the result does not change the version.
- d-c-validuntil | en | semantic | Go doc comment of func ValidUntil in internal/domain/version.go: ValidUntil returns a copy of the pointer, so changing the result does not change the version.
- d-c-entities | en | semantic | Go doc comment of func Entities in internal/domain/version.go: Entities returns a fresh slice; mutating it does not change the version.
- d-c-evidence-141 | en | semantic | Go doc comment of func Evidence in internal/domain/version.go: Evidence returns a fresh slice; mutating it does not change the version.
- d-c-effectiveprovenance | en | semantic | Go doc comment of func EffectiveProvenance in internal/domain/version.go: EffectiveProvenance is the level returned for this version, given whether the user con
- d-c-authority-143 | en | semantic | Go doc comment of func Authority in internal/domain/version.go: Authority derives authority from the version's origin level and the confirmation of the user on 
- d-c-iscurrentat | en | semantic | Go doc comment of func IsCurrentAt in internal/domain/version.go: IsCurrentAt reports whether the validity interval contains at: valid_from less than or equal t
- d-c-caserecord | en | semantic | Go doc comment of type CaseRecord in internal/port/cases.go: CaseRecord is the `pending_cases` row of §3.
- d-c-validate-146 | en | semantic | Go doc comment of func Validate in internal/port/cases.go: Validate checks the invariants of a pending case: the closed value sets of §3, the cause and resoluti
- d-c-caseclosure | en | semantic | Go doc comment of type CaseClosure in internal/port/cases.go: CaseClosure is the input of closing one open case (§3).
- d-c-validate-148 | en | semantic | Go doc comment of func Validate in internal/port/cases.go: Validate checks the closure input.
- d-c-caserepository | en | semantic | Go doc comment of type CaseRepository in internal/port/cases.go: CaseRepository reads and writes the pending_cases rows of §3.
- d-c-relationrecord | en | semantic | Go doc comment of type RelationRecord in internal/port/cases.go: RelationRecord is one immutable `relations` row of §3.
- d-c-validate-151 | en | semantic | Go doc comment of func Validate in internal/port/cases.go: Validate checks the invariants of a relation: a known type, two distinct memories and a non-empty rea
- d-c-relationrepository | en | semantic | Go doc comment of type RelationRepository in internal/port/cases.go: RelationRepository writes and reads the relations rows of §3.
- d-c-evidencerecord | en | semantic | Go doc comment of type EvidenceRecord in internal/port/cases.go: EvidenceRecord is one immutable `evidence` row of §3.
- d-c-validate-154 | en | semantic | Go doc comment of func Validate in internal/port/cases.go: Validate checks the invariants of an evidence row: a known kind and origin that the core allows for t
- d-c-evidencerepository | en | semantic | Go doc comment of type EvidenceRepository in internal/port/cases.go: EvidenceRepository writes and reads the evidence rows of §3.
- d-c-memorystore | en | semantic | Go doc comment of type MemoryStore in internal/port/ports.go: MemoryStore owns the transactional unit of work of the store.
- d-c-memorytx | en | semantic | Go doc comment of type MemoryTx in internal/port/ports.go: MemoryTx is the transactional view of the store.
- d-c-memoryrepository | en | semantic | Go doc comment of type MemoryRepository in internal/port/ports.go: MemoryRepository reads and writes the mutable `memories` row of §3.
- d-c-memoryrecord | en | semantic | Go doc comment of type MemoryRecord in internal/port/ports.go: MemoryRecord is the mutable row `memories` of §3.
- d-c-versionrepository | en | semantic | Go doc comment of type VersionRepository in internal/port/ports.go: VersionRepository reads and writes the immutable `memory_versions` row of §3.
- d-c-entitykey | en | semantic | Go doc comment of type EntityKey in internal/port/ports.go: EntityKey is the uniqueness key of `entities` in §3.
- d-c-entityrepository | en | semantic | Go doc comment of type EntityRepository in internal/port/ports.go: EntityRepository finds, inserts and links the entities of a memory.
- d-c-memoryentitylink | en | semantic | Go doc comment of type MemoryEntityLink in internal/port/ports.go: MemoryEntityLink is one `memory_entities` row of §3: an entity belonging to the complete set 
- d-c-projectrecord | en | semantic | Go doc comment of type ProjectRecord in internal/port/ports.go: ProjectRecord is the `projects` row of §3: identity and common fields only.
- d-c-projectkind | en | semantic | Go doc comment of type ProjectKind in internal/port/ports.go: ProjectKind is the way a project location is identified (§8).
- d-c-projectlocationrecord | en | semantic | Go doc comment of type ProjectLocationRecord in internal/port/ports.go: ProjectLocationRecord is one `project_locations` row of §3 (decision D9).
- d-c-key | en | semantic | Go doc comment of func Key in internal/port/ports.go: Key is the uniqueness key of a location: its Git common directory for a Git location, its path for one wit
- d-c-validate-168 | en | semantic | Go doc comment of func Validate in internal/port/ports.go: Validate checks the invariants of a location: a Git location needs an absolute path and a common dire
- d-c-projectrepository | en | semantic | Go doc comment of type ProjectRepository in internal/port/ports.go: ProjectRepository finds projects and their locations, inserts a project with its first locat
- d-c-confirmationrecord | en | semantic | Go doc comment of type ConfirmationRecord in internal/port/ports.go: ConfirmationRecord is the `user_confirmations` row of §3.
- d-c-validate-171 | en | semantic | Go doc comment of func Validate in internal/port/ports.go: Validate checks the invariants of a confirmation: it names a known action, a person and a device, and
- d-c-confirmationaction | en | semantic | Go doc comment of type ConfirmationAction in internal/port/ports.go: ConfirmationAction is the action of a user confirmation (§3).
- d-c-confirmationrepository | en | semantic | Go doc comment of type ConfirmationRepository in internal/port/ports.go: ConfirmationRepository writes and reads user confirmations.
- d-c-idempotencyrecord | en | semantic | Go doc comment of type IdempotencyRecord in internal/port/ports.go: IdempotencyRecord is the `idempotency_keys` row of §3: the key, the operation, the fingerpri
- d-c-idempotencyrepository | en | semantic | Go doc comment of type IdempotencyRepository in internal/port/ports.go: IdempotencyRepository finds and stores idempotency keys.
- d-c-scopefilter | en | semantic | Go doc comment of type ScopeFilter in internal/port/ports.go: ScopeFilter chooses which scopes a text search covers (§15).
- d-c-briefentry | en | semantic | Go doc comment of type BriefEntry in internal/port/ports.go: BriefEntry is the brief index of §12: what a text search, a candidate lookup or a topic match retur
- d-c-duplicatequery | en | semantic | Go doc comment of type DuplicateQuery in internal/port/ports.go: DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, 
- d-c-topicquery | en | semantic | Go doc comment of type TopicQuery in internal/port/ports.go: TopicQuery finds the currently valid memories sharing a normalised topic_key: those of ProjectID pl
- d-c-textquery | en | semantic | Go doc comment of type TextQuery in internal/port/ports.go: TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
- d-c-searchrepository | en | semantic | Go doc comment of type SearchRepository in internal/port/ports.go: SearchRepository reads memories for the E2 lookup operations: exact duplicate, shared topic, 
- d-c-clock-182 | en | semantic | Go doc comment of type Clock in internal/port/ports.go: Clock returns the current instant in UTC.
- d-c-idgenerator-183 | en | semantic | Go doc comment of type IDGenerator in internal/port/ports.go: IDGenerator produces a fresh UUIDv7 identifier, orderable by time and unique without coordination.
- d-c-secretclass | en | semantic | Go doc comment of type SecretClass in internal/port/ports.go: SecretClass names one class of secret the filter recognises.
- d-c-secretmatch | en | semantic | Go doc comment of type SecretMatch in internal/port/ports.go: SecretMatch is one detected secret occurrence.
- d-c-secretdetector | en | semantic | Go doc comment of type SecretDetector in internal/port/ports.go: SecretDetector finds secrets in free text before a write.
- d-c-repositoryinspector | en | semantic | Go doc comment of type RepositoryInspector in internal/port/ports.go: RepositoryInspector reads Git facts for a path.
- d-s-001 | en | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Usuario
- d-s-002 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Agente
- d-s-003 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Mnemora
- d-s-004 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Cliente
- d-s-005 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Cliente de confianza
- d-s-006 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Harness
- d-s-007 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Memoria
- d-s-008 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Caso pendiente
- d-s-009 | es | semantic | Fila de la tabla de Glosario en docs/especificacion-nucleo.md: Decisión confirmada
- d-s-010 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Memorias, versiones e historial
- d-s-011 | en | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Procedencia y autoridad
- d-s-012 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Pista de recuperación y búsqueda por texto
- d-s-013 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Estado del código a nivel de archivo
- d-s-014 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Filtro de secretos
- d-s-015 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Curación mecánica y casos pendientes
- d-s-016 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Memorias preliminares y límites de autoridad
- d-s-017 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Borrado definitivo con eliminación física
- d-s-018 | es | semantic | Fila de la tabla de Alcance de la etapa 1 en docs/especificacion-nucleo.md: Comando de terminal (casos pendientes, vínculos y borrado desde E5)
- d-s-019 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: Dominio
- d-s-020 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: Casos de uso
- d-s-021 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: Puertos
- d-s-022 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: Adaptador SQLite
- d-s-023 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `MemoryStore`
- d-s-024 | en | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `TextIndex`
- d-s-025 | en | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `Clock`
- d-s-026 | en | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `IdGenerator`
- d-s-027 | es | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `SecretDetector`
- d-s-028 | en | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `RepositoryInspector`
- d-s-029 | en | semantic | Fila de la tabla de 1. Capas y puertos (C1) en docs/especificacion-nucleo.md: `TrustedClientPort`
- d-s-030 | en | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `id`
- d-s-031 | es | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `version`
- d-s-032 | en | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `actor_kind`
- d-s-033 | es | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `person_id`
- d-s-034 | es | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `agent_id`
- d-s-035 | es | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `device_id`
- d-s-036 | en | semantic | Fila de la tabla de 2. Identidad y campos comunes (C2) en docs/especificacion-nucleo.md: `created_at`
- d-s-037 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `metadata`
- d-s-038 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `projects`
- d-s-039 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `project_locations`
- d-s-040 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `memories`
- d-s-041 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `memory_versions`
- d-s-042 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `evidence`
- d-s-043 | en | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `entities`
- d-s-044 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `entity_aliases`
- d-s-045 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `memory_entities`
- d-s-046 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `relations`
- d-s-047 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `pending_cases`
- d-s-048 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `user_confirmations`
- d-s-049 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `deletion_marks`
- d-s-050 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `idempotency_keys`
- d-s-051 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `code_state_files`
- d-s-052 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `text_index` (FTS5)
- d-s-053 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `topic_key`
- d-s-054 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `scope_component`
- d-s-055 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `memory_type`
- d-s-056 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `scope`
- d-s-057 | en | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `proposal_state`
- d-s-058 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `decision_confirmation`
- d-s-059 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `status`
- d-s-060 | es | semantic | Fila de la tabla de 3. Modelo de datos (C3) en docs/especificacion-nucleo.md: `authority`
- d-s-061 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `status`
- d-s-062 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `preliminary`
- d-s-063 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `active`
- d-s-064 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `superseded`
- d-s-065 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `expired`
- d-s-066 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `epistemic_status`
- d-s-067 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `verified_fact`
- d-s-068 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `observation`
- d-s-069 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `inference`
- d-s-070 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `hypothesis`
- d-s-071 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `recommendation`
- d-s-072 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `provenance_level` (origen)
- d-s-073 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `selected`
- d-s-074 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `cited`
- d-s-075 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `declared`
- d-s-076 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: (nueva)
- d-s-077 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: (nueva)
- d-s-078 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `preliminary`
- d-s-079 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `active`, `preliminary`
- d-s-080 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `active`, `preliminary`
- d-s-081 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `expired`
- d-s-082 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `superseded`
- d-s-083 | en | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: `superseded`
- d-s-084 | es | semantic | Fila de la tabla de 4. Tres ejes separados (C4) en docs/especificacion-nucleo.md: cualquier estado
- d-s-085 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Condición sobre la versión vigente
- d-s-086 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Confirmación del usuario sobre esa versión exacta (nivel efectivo `selected
- d-s-087 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Nivel de origen `cited` sin confirmación sobre esa versión
- d-s-088 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Nivel de origen `declared` sin confirmación sobre esa versión
- d-s-089 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Crear memoria en su proyecto
- d-s-090 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Crear memoria global
- d-s-091 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Modificar memoria no confirmada
- d-s-092 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Modificar decisión confirmada
- d-s-093 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Reemplazar memoria no confirmada (`supersede`)
- d-s-094 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Reemplazar decisión confirmada (`supersede`)
- d-s-095 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Proponer un reemplazo voluntario (`propose_only: true`, diferido a la etapa
- d-s-096 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Marcar una contradicción (`link` con `relation_type='contradicts'` o `relat
- d-s-097 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `contradiction` entre memorias no confirmadas
- d-s-098 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `contradiction` en el que participa una decisión confirmada
- d-s-099 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Llevar a `global` por `save` o `update`
- d-s-100 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Registrar `verified_fact`
- d-s-101 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Añadir evidencia
- d-s-102 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Leer señales y ejecutar curación mecánica (`status` con `curate: true`)
- d-s-103 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Enlazar memorias (`link`)
- d-s-104 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Resolver caso `approval` o `succession`
- d-s-105 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Cerrar caso mecánico
- d-s-106 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Confirmar vínculo de proyecto, reubicación o duplicado
- d-s-107 | es | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Limpieza física (`status` con `cleanup: true`)
- d-s-108 | en | semantic | Fila de la tabla de 5. Autoridad y propuestas (C5) en docs/especificacion-nucleo.md: Borrado definitivo
- d-s-109 | es | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `kind`
- d-s-110 | es | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `command_result`
- d-s-111 | es | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `file_excerpt`
- d-s-112 | es | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `url`
- d-s-113 | en | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `report`
- d-s-114 | es | semantic | Fila de la tabla de 6. Evidencia comprobable (C6) en docs/especificacion-nucleo.md: `uncaptured_command`
- d-s-115 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Identificador
- d-s-116 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Ubicaciones *(propuesta)*
- d-s-117 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Repositorio Git
- d-s-118 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Remoto
- d-s-119 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Clon
- d-s-120 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Carpeta sin Git
- d-s-121 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Proyecto movido
- d-s-122 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Remoto cambiado *(propuesta)*
- d-s-123 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Resolución
- d-s-124 | es | semantic | Fila de la tabla de 8. Identidad de proyecto (C8) en docs/especificacion-nucleo.md: Ruta con secreto *(propuesta)*
- d-s-125 | es | semantic | Fila de la tabla de 9. Estado del código a nivel de archivo (C9) en docs/especificacion-nucleo.md: `match`
- d-s-126 | es | semantic | Fila de la tabla de 9. Estado del código a nivel de archivo (C9) en docs/especificacion-nucleo.md: `changed`
- d-s-127 | es | semantic | Fila de la tabla de 9. Estado del código a nivel de archivo (C9) en docs/especificacion-nucleo.md: `unchecked`
- d-s-128 | en | semantic | Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Duplicado exacto
- d-s-129 | es | semantic | Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Duplicado exacto encontrado
- d-s-130 | es | semantic | Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Confirmación del usuario sobre un duplicado exacto
- d-s-131 | es | semantic | Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Añadir evidencia a una memoria existente
- d-s-132 | es | semantic | Fila de la tabla de 11. Duplicados y candidatos (C11) en docs/especificacion-nucleo.md: Memoria parecida según la búsqueda por texto
- d-s-133 | es | semantic | Fila de la tabla de 13. Curación mecánica (C13) en docs/especificacion-nucleo.md: `duplicate`
- d-s-134 | es | semantic | Fila de la tabla de 13. Curación mecánica (C13) en docs/especificacion-nucleo.md: `broken_reference`
- d-s-135 | es | semantic | Fila de la tabla de 13. Curación mecánica (C13) en docs/especificacion-nucleo.md: `entity_missing`
- d-s-136 | es | semantic | Fila de la tabla de 13. Curación mecánica (C13) en docs/especificacion-nucleo.md: `incomplete_memory`
- d-s-137 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `status`
- d-s-138 | en | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `save`
- d-s-139 | en | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `search`
- d-s-140 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `get`
- d-s-141 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `history`
- d-s-142 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `link`
- d-s-143 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `update`
- d-s-144 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `supersede`
- d-s-145 | en | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `pending`
- d-s-146 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `resolve`
- d-s-147 | es | semantic | Fila de la tabla de 15. Contrato de operaciones (C15) en docs/especificacion-nucleo.md: `delete`
- d-s-148 | en | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E1 Guardar y trazar
- d-s-149 | en | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E2 Encontrar
- d-s-150 | es | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E3 Autoridad
- d-s-151 | en | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E4 Cambiar
- d-s-152 | en | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E5 Borrar
- d-s-153 | es | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: E6 Mantener
- d-s-154 | es | semantic | Fila de la tabla de Plan de entregas en docs/especificacion-nucleo.md: Diferido
- d-t01 | es | semantic | Regla de prueba T01 de la especificación: `save` completo válido
- d-t02 | es | semantic | Regla de prueba T02 de la especificación: Reintento de `save` con la misma `idempotency_key`
- d-t03 | es | semantic | Regla de prueba T03 de la especificación: Misma clave con distinto contenido
- d-t04 | es | semantic | Regla de prueba T04 de la especificación: `update` con `expected_version` vieja tras otra escritura
- d-t05 | es | semantic | Regla de prueba T05 de la especificación: Agente intenta `supersede` sobre decisión confirmada
- d-t06 | es | semantic | Regla de prueba T06 de la especificación: Propuesta sobre versión 1, la memoria pasa a versión 2 y el usuario aprueba
- d-t07 | es | semantic | Regla de prueba T07 de la especificación: Agente guarda con `scope='global'`
- d-t08 | es | semantic | Regla de prueba T08 de la especificación: Usuario guarda directamente con `scope='global'` por `TrustedClientPort`
- d-t09 | es | semantic | Regla de prueba T09 de la especificación: Cliente envía `authority` en `save`
- d-t10 | es | semantic | Regla de prueba T10 de la especificación: Agente envía `provenance_level='selected'` o `'cited'`
- d-t11 | es | semantic | Regla de prueba T11 de la especificación: `save` sin `content`, sin `scope` o sin `source`
- d-t12 | es | semantic | Regla de prueba T12 de la especificación: `save` sin `retrieval_cue`
- d-t12b | es | semantic | Regla de prueba T12b de la especificación: `search` sobre la memoria preliminar
- d-t12c | es | semantic | Regla de prueba T12c de la especificación: Curación de una memoria preliminar
- d-t13 | es | semantic | Regla de prueba T13 de la especificación: `update` completa los campos ausentes
- d-t14 | es | semantic | Regla de prueba T14 de la especificación: Secreto en `content`
- d-t14b | es | semantic | Regla de prueba T14b de la especificación: Secreto en `content` y búsqueda
- d-t15 | es | semantic | Regla de prueba T15 de la especificación: Secreto en `retrieval_cue`, `relevance`, `source`, `scope_component`, entidad o alias
- d-t16 | es | semantic | Regla de prueba T16 de la especificación: Secreto en ruta de proyecto
- d-t16b | es | semantic | Regla de prueba T16b de la especificación: Secreto en extracto o comando de evidencia, o en carga de caso pendiente
- d-t17 | es | semantic | Regla de prueba T17 de la especificación: `content` contiene solo un secreto
- d-t18 | es | semantic | Regla de prueba T18 de la especificación: `verified_fact` con evidencia `url` o `report`
- d-t19 | es | semantic | Regla de prueba T19 de la especificación: `verified_fact` sin ninguna evidencia
- d-t20 | es | semantic | Regla de prueba T20 de la especificación: `verified_fact` con `command_result` capturado por `TrustedClientPort`
- d-t21 | es | semantic | Regla de prueba T21 de la especificación: `command_result` enviado por agente, `report` o `uncaptured_command`
- d-t22 | es | semantic | Regla de prueba T22 de la especificación: `file_excerpt` con huella que no coincide o `excerpt` ausente
- d-t23 | es | semantic | Regla de prueba T23 de la especificación: Usuario confirma una decisión sobre un hecho técnico
- d-t24 | es | semantic | Regla de prueba T24 de la especificación: Dos proyectos distintos con la misma carpeta de nombre
- d-t25 | es | semantic | Regla de prueba T25 de la especificación: Dos worktrees del mismo repositorio
- d-t26 | es | semantic | Regla de prueba T26 de la especificación: Ruta de un clon de un proyecto conocido
- d-t27 | es | semantic | Regla de prueba T27 de la especificación: Carpeta sin Git
- d-t27b | es | semantic | Regla de prueba T27b de la especificación: Proyecto movido
- d-t28 | es | semantic | Regla de prueba T28 de la especificación: Archivo relevante sin cambios
- d-t29 | es | semantic | Regla de prueba T29 de la especificación: Archivo relevante modificado
- d-t30 | es | semantic | Regla de prueba T30 de la especificación: Falta huella o archivo, o falta acceso a la huella
- d-t31 | es | semantic | Regla de prueba T31 de la especificación: Decisión antigua con `valid_until` futuro
- d-t32 | es | semantic | Regla de prueba T32 de la especificación: Memoria con `valid_until` pasado, sin ejecutar curación
- d-t32b | es | semantic | Regla de prueba T32b de la especificación: Memoria con `valid_until` pasado, consulta `as_of` y `get`
- d-t32c | es | semantic | Regla de prueba T32c de la especificación: `status` con `curate: true` tras vencer
- d-t33 | es | semantic | Regla de prueba T33 de la especificación: Duplicado exacto con evidencia nueva
- d-t34 | es | semantic | Regla de prueba T34 de la especificación: Memoria parecida por texto
- d-t35 | es | semantic | Regla de prueba T35 de la especificación: Memoria vigente sin entidades ni relaciones
- d-t36 | es | semantic | Regla de prueba T36 de la especificación: Referencia rota y segunda ejecución de curación
- d-t37 | es | semantic | Regla de prueba T37 de la especificación: Entidad inexistente y caso de contradicción
- d-t38 | es | semantic | Regla de prueba T38 de la especificación: Agente llama a `delete`
- d-t38b | es | semantic | Regla de prueba T38b de la especificación: Usuario llama a `delete` sin confirmación capturada o con un actor no reconocido como cliente de confianza
- d-t39 | es | semantic | Regla de prueba T39 de la especificación: Usuario borra memoria con historial y evidencia
- d-t39b | es | semantic | Regla de prueba T39b de la especificación: Usuario borra una memoria con una contradicción abierta
- d-t39c | es | semantic | Regla de prueba T39c de la especificación: `delete` con `reason` que contiene un secreto
- d-t40 | es | semantic | Regla de prueba T40 de la especificación: Borrar la memoria que reemplazaba a otra
- d-t41 | es | semantic | Regla de prueba T41 de la especificación: Búsqueda con acentos y sin ellos («sesión» / «sesion») en español y en inglés
- d-t42 | es | semantic | Regla de prueba T42 de la especificación: Búsqueda de identificador de código
- d-t43 | es | semantic | Regla de prueba T43 de la especificación: Búsqueda con memoria de otro proyecto y memoria global
- d-t44 | es | semantic | Regla de prueba T44 de la especificación: Resultado de `search`
- d-t45 | es | semantic | Regla de prueba T45 de la especificación: Decisión citada sin aprobar
- d-t46 | es | semantic | Regla de prueba T46 de la especificación: Base con `schema_version` mayor que la soportada
- d-t47 | es | semantic | Regla de prueba T47 de la especificación: `update` sobre memoria existente
- d-t48 | es | semantic | Regla de prueba T48 de la especificación: Reintento de `delete` con la misma clave
- d-t49 | es | semantic | Regla de prueba T49 de la especificación: Agente intenta cerrar caso `approval`
- d-t49b | es | semantic | Regla de prueba T49b de la especificación: Agente intenta cerrar caso mecánico
- d-t50 | es | semantic | Regla de prueba T50 de la especificación: Agente actualiza el contenido de una memoria `cited`
- d-t51 | es | semantic | Regla de prueba T51 de la especificación: Agente intenta cambiar `memory_type`, `valid_until` o `epistemic_status` de una decisión confirmada
- d-t52 | es | semantic | Regla de prueba T52 de la especificación: Agente intenta `update` con `scope='global'`
- d-t52b | es | semantic | Regla de prueba T52b de la especificación: Se crea dos veces la misma entidad en el mismo proyecto, ámbito, tipo y nombre normalizado
- d-t53 | es | semantic | Regla de prueba T53 de la especificación: `update` de `verified_fact` sin evidencia comprobable para la versión nueva
- d-t54 | es | semantic | Regla de prueba T54 de la especificación: Confirmación del usuario sobre la versión 1 y luego `update` del usuario por `TrustedClientPort`
- d-t54b | es | semantic | Regla de prueba T54b de la especificación: `update` de una memoria confirmada por un actor que no es el usuario (un agente)
- d-t55 | es | semantic | Regla de prueba T55 de la especificación: Mismo contenido en dos proyectos distintos
- d-t56 | es | semantic | Regla de prueba T56 de la especificación: Mismo contenido, mismo proyecto, distinto `scope_component`
- d-t57 | es | semantic | Regla de prueba T57 de la especificación: Mismo contenido que una memoria vencida
- d-t57b | es | semantic | Regla de prueba T57b de la especificación: Mismo contenido que una memoria reemplazada
- d-t58 | es | semantic | Regla de prueba T58 de la especificación: Usuario guarda por `TrustedClientPort` un contenido que es duplicado exacto de una memoria existente
- d-t59 | es | semantic | Regla de prueba T59 de la especificación: Comprobación con otro commit y la misma huella
- d-t60 | es | semantic | Regla de prueba T60 de la especificación: Borrado de memoria que comparte entidad, alias y casos con otra memoria
- d-t61 | es | semantic | Regla de prueba T61 de la especificación: Registro de actuación de usuario y agente en `save` y `update`
- d-t61b | es | semantic | Regla de prueba T61b de la especificación: Toda confirmación del usuario
- d-t61c | es | semantic | Regla de prueba T61c de la especificación: Mnemora ejecuta curación o refleja vencimiento
- d-t62 | es | semantic | Regla de prueba T62 de la especificación: Cliente intenta fijar `origin='trusted_client'` en un `command_result` por la vía de agente
- d-t63 | es | semantic | Regla de prueba T63 de la especificación: `supersede` y consulta `as_of` antes y después del inicio de la nueva
- d-t64 | es | semantic | Regla de prueba T64 de la especificación: Propuesta de reemplazo pendiente de aprobación
- d-t65 | es | semantic | Regla de prueba T65 de la especificación: Aprobación y rechazo de una propuesta de reemplazo
- d-t66 | es | semantic | Regla de prueba T66 de la especificación: `save` sin `confidence` con `entities` y `evidence` vacíos
- d-t67 | es | semantic | Regla de prueba T67 de la especificación: Secreto en `source` de una memoria y en ruta de proyecto
- d-t68 | es | semantic | Regla de prueba T68 de la especificación: Tras `delete`, búsqueda de un texto único de la memoria en el archivo SQLite y en `-wal` y `-shm`
- d-t69 | es | semantic | Regla de prueba T69 de la especificación: Limpieza física no completable en el primer intento
- d-t70 | es | semantic | Regla de prueba T70 de la especificación: Caso `approval` abierto y una escritura posterior
- d-t70b | es | semantic | Regla de prueba T70b de la especificación: Memoria `preliminary` con campos ausentes
- d-t71 | es | semantic | Regla de prueba T71 de la especificación: El comando de terminal lista los casos pendientes y el usuario confirma una propuesta
- d-t72 | es | semantic | Regla de prueba T72 de la especificación: El usuario rechaza un caso en el comando de terminal
- d-t73 | es | semantic | Regla de prueba T73 de la especificación: El comando de terminal intenta confirmar como agente
- d-t73b | es | semantic | Regla de prueba T73b de la especificación: El comando de terminal intenta cerrar un caso mecánico
- d-t74 | es | semantic | Regla de prueba T74 de la especificación: Búsqueda por defecto de una memoria normal guardada con `save`
- d-t75 | es | semantic | Regla de prueba T75 de la especificación: Agente guarda una memoria de tipo `decision` con `provenance_level='declared'`
- d-t76 | es | semantic | Regla de prueba T76 de la especificación: El usuario aprueba la decisión propuesta del caso anterior
- d-t77 | es | semantic | Regla de prueba T77 de la especificación: El usuario rechaza una decisión no confirmada
- d-t78 | es | semantic | Regla de prueba T78 de la especificación: Agente hace `supersede` de una memoria no confirmada por otra del mismo proyecto
- d-t79 | es | semantic | Regla de prueba T79 de la especificación: `supersede` con una memoria de otro proyecto como reemplazo
- d-t80 | es | semantic | Regla de prueba T80 de la especificación: Agente añade evidencia a una decisión confirmada
- d-t81 | es | semantic | Regla de prueba T81 de la especificación: Caso pendiente cuyo contenido propuesto incluye caracteres de control y secuencias de escape de terminal
- d-t82 | es | semantic | Regla de prueba T82 de la especificación: Usuario borra una memoria referenciada por filas de `idempotency_keys` de otras operaciones
- d-t83 | es | semantic | Regla de prueba T83 de la especificación: Agente ejecuta `save` e `history`
- d-t84 | es | semantic | Regla de prueba T84 de la especificación: Agente ejecuta `status` con `curate: true`
- d-t84b | es | semantic | Regla de prueba T84b de la especificación: Agente ejecuta `status` con `cleanup: true`
- d-t84c | es | semantic | Regla de prueba T84c de la especificación: Agente ejecuta `confirm_project_link`
- d-t85 | es | semantic | Regla de prueba T85 de la especificación: Cliente llama a `link` con `relation_type='contradicts'` y motivo entre dos memorias no confirmadas
- d-t86 | es | semantic | Regla de prueba T86 de la especificación: Cliente marca la misma contradicción dos veces, en orden inverso, o por `relationships` en `save`
- d-t87 | es | semantic | Regla de prueba T87 de la especificación: `link` `contradicts` sin motivo
- d-t88 | es | semantic | Regla de prueba T88 de la especificación: Agente resuelve una contradicción entre memorias no confirmadas con `dissolved` y motivo
- d-t89 | es | semantic | Regla de prueba T89 de la especificación: Agente intenta resolver una contradicción en la que participa una decisión confirmada
- d-t90 | es | semantic | Regla de prueba T90 de la especificación: `resolve` de una contradicción sin motivo
- d-t91 | es | semantic | Regla de prueba T91 de la especificación: Se reemplaza una de las dos memorias de una contradicción abierta y luego el usuario resuelve con `replaced`…
- d-t92 | es | semantic | Regla de prueba T92 de la especificación: `delete` de una memoria con contradicción abierta y motivo del caso
- d-t93 | es | semantic | Regla de prueba T93 de la especificación: Agente hace `supersede` de una decisión confirmada con el contenido de una memoria nueva
- d-t94 | es | semantic | Regla de prueba T94 de la especificación: Agente hace `supersede` de una decisión confirmada con una `replacement_id` cuyo caso `unconfirmed_decision`…
- d-t95 | es | semantic | Regla de prueba T95 de la especificación: El usuario aprueba el reemplazo pendiente
- d-t96 | es | semantic | Regla de prueba T96 de la especificación: El usuario rechaza el reemplazo pendiente
- d-t97 | es | semantic | Regla de prueba T97 de la especificación: La decisión confirmada cambia de versión antes de aprobar el reemplazo
- d-t98 | es | semantic | Regla de prueba T98 de la especificación: Borrado de una memoria que había reemplazado a otra
- d-t99 | es | semantic | Regla de prueba T99 de la especificación: Escritura rechazada por `secret_rejected`, `invalid_input`, `forbidden` o `version_conflict` y luego…
- d-t100 | es | semantic | Regla de prueba T100 de la especificación: Agente propone `global_scope` y el usuario aprueba el caso
- d-t101 | es | semantic | Regla de prueba T101 de la especificación: Aprobar `global_scope` cuando ya existe una memoria global con el mismo contenido normalizado, tipo y…
- d-t101b | es | semantic | Regla de prueba T101b de la especificación: Curación tras aprobar un `global_scope` que duplica una memoria global
- d-t102 | es | semantic | Regla de prueba T102 de la especificación: `update` de una memoria hasta igualar contenido normalizado, tipo y componente de otra vigente del mismo…
- d-t103 | es | semantic | Regla de prueba T103 de la especificación: `save` sin `valid_from`
- d-t104 | es | semantic | Regla de prueba T104 de la especificación: Agente envía `provenance_level='selected'` o `'cited'` en `update`
- d-t105 | es | semantic | Regla de prueba T105 de la especificación: Expiración, reemplazo, propuesta rechazada y agente intentan eliminar memorias
- d-t105b | es | semantic | Regla de prueba T105b de la especificación: Curación, duplicado y marca de preliminar
- d-t106 | es | semantic | Regla de prueba T106 de la especificación: `delete` autorizado y luego cualquier operación de esta etapa intenta eliminar el registro de borrado
- d-t107 | es | semantic | Regla de prueba T107 de la especificación: `link` `contradicts` entre una memoria de proyecto y una memoria global
- d-t108 | es | semantic | Regla de prueba T108 de la especificación: `supersede` entre una memoria de proyecto y una global
- d-t109 | es | semantic | Regla de prueba T109 de la especificación: Dos agentes proponen a la vez un mismo cambio de una decisión confirmada
- d-t109b | es | semantic | Regla de prueba T109b de la especificación: Dos agentes proponen a la vez un reemplazo de una decisión confirmada
- d-t110 | es | semantic | Regla de prueba T110 de la especificación: Se resuelve con `agent` una contradicción en la que participó una decisión confirmada y esa decisión fue…
- d-t111 | es | semantic | Regla de prueba T111 de la especificación: `supersede` con `replacement_id` que tiene un caso `contradiction` abierto además del `unconfirmed_decision`
- d-t112 | es | semantic | Regla de prueba T112 de la especificación: `save` con `topic_key` que ya existe en una memoria vigente del mismo proyecto
- d-t113 | es | semantic | Regla de prueba T113 de la especificación: `save` con `topic_key` que solo existe en otro proyecto
- d-t114 | es | semantic | Regla de prueba T114 de la especificación: `save` con `topic_key` que coincide con una decisión confirmada
- d-t115 | es | semantic | Regla de prueba T115 de la especificación: `topic_key` erróneo o inexistente
- d-t116 | es | semantic | Regla de prueba T116 de la especificación: `save` sin `topic_key`
- d-t117 | es | semantic | Regla de prueba T117 de la especificación: Dos memorias vigentes del mismo proyecto con la misma `topic_key`
- d-t118 | es | semantic | Regla de prueba T118 de la especificación: Normalización de `topic_key` («Base de Datos / Motor» y «base-de-datos/motor»)
- d-t119 | es | semantic | Regla de prueba T119 de la especificación: `topic_key` con un secreto
- d-t120 | es | semantic | Regla de prueba T120 de la especificación: `search` con filtro `topic_key` y lectura del índice breve
- d-t121 | es | semantic | Regla de prueba T121 de la especificación: `delete` de una memoria con `topic_key`
- d-t122 | es | semantic | Regla de prueba T122 de la especificación: `update` cambia `topic_key` de una memoria
- d-t123 | es | semantic | Regla de prueba T123 de la especificación: Agente cambia solo `scope_component` o `topic_key` de una memoria `cited` no confirmada
- d-t124 | es | semantic | Regla de prueba T124 de la especificación: Agente cambia el contenido de una memoria `cited` no confirmada
- d-t125 | es | semantic | Regla de prueba T125 de la especificación: Cambio de `scope_component` en una memoria `cited` no confirmada y luego en `history`
- d-t126 | es | semantic | Regla de prueba T126 de la especificación: Cambio de `scope` por aprobación de `global_scope`
- d-t127 | es | semantic | Regla de prueba T127 de la especificación: Agente intenta cambiar `topic_key` o `scope_component` de una decisión confirmada
- d-t128 | es | semantic | Regla de prueba T128 de la especificación: Evidencia `url` con `source_name`, `source_version` y `retrieved_at` y `verified_fact` pedido
- d-t129 | es | semantic | Regla de prueba T129 de la especificación: Evidencia `url` con un extracto que contiene un secreto
- d-t130 | es | semantic | Regla de prueba T130 de la especificación: `supersede` con `propose_only: true` sobre una memoria no confirmada
- d-t131 | es | semantic | Regla de prueba T131 de la especificación: El usuario aprueba una propuesta voluntaria
- d-t132 | es | semantic | Regla de prueba T132 de la especificación: El usuario rechaza una propuesta voluntaria
- d-t133 | es | semantic | Regla de prueba T133 de la especificación: Segundo `supersede` con `propose_only: true` sobre la misma memoria con una propuesta abierta
- d-t134 | es | semantic | Regla de prueba T134 de la especificación: Agente reemplaza directamente una memoria no confirmada con una propuesta voluntaria abierta
- d-t136 | es | semantic | Regla de prueba T136 de la especificación: Tras T134, la propuesta abierta se resuelve con `expected_version` viejo
- d-t137 | es | semantic | Regla de prueba T137 de la especificación: Agente cambia solo `topic_key` o `scope_component` de una memoria `selected` que no es decisión confirmada
- d-t138 | es | semantic | Regla de prueba T138 de la especificación: Aprobar una propuesta de reemplazo cuyo objetivo ya fue reemplazado, con `expected_version` igual a la…
- d-t139 | es | semantic | Regla de prueba T139 de la especificación: `supersede` con `propose_only: true` sobre una decisión confirmada
- d-t140 | es | semantic | Regla de prueba T140 de la especificación: `update` que cambia `topic_key`
- d-t141 | es | semantic | Regla de prueba T141 de la especificación: Cliente de confianza guarda una elección hecha en la pregunta de otra herramienta
- d-t142 | es | semantic | Regla de prueba T142 de la especificación: Error devuelto por una operación del núcleo
- d-t143 | es | semantic | Regla de prueba T143 de la especificación: Usuario resuelve un caso `succession` con `approved`
- d-t144 | es | semantic | Regla de prueba T144 de la especificación: Usuario resuelve un caso `succession` con `rejected`
- d-t145 | es | semantic | Regla de prueba T145 de la especificación: Candidata de un reemplazo propuesto en `pending_approval`
- d-t146 | es | semantic | Regla de prueba T146 de la especificación: Absorción de un caso `unconfirmed_decision` por un caso de reemplazo
- d-t146b | es | semantic | Regla de prueba T146b de la especificación: Cierre de un caso por borrado de la memoria
- d-t147 | es | semantic | Regla de prueba T147 de la especificación: Decisión en `preliminary` que un agente completa con `update`
- d-t148 | es | semantic | Regla de prueba T148 de la especificación: `link` `contradicts` o cualquier relación con una memoria de otro proyecto
- d-t149 | es | semantic | Regla de prueba T149 de la especificación: Comando de terminal ejecuta un borrado en el corte E5
- d-t150 | es | semantic | Regla de prueba T150 de la especificación: Reintento de `delete` con la misma clave y petición distinta
- d-t151 | es | semantic | Regla de prueba T151 de la especificación: `supersede` creado en un proyecto y después la memoria nueva pasa a `global`
- d-f-001 | en | procedural | Prueba Go TestCommonDirAndWorktreeRoots en internal/adapter/git/inspector_test.go: TestCommonDirAndWorktreeRoots
- d-f-002 | en | procedural | Prueba Go TestBareRepositoryHasNoWorktree en internal/adapter/git/inspector_test.go: TestBareRepositoryHasNoWorktree
- d-f-003 | en | procedural | Prueba Go TestNotARepositoryIsNotFound en internal/adapter/git/inspector_test.go: TestNotARepositoryIsNotFound
- d-f-004 | en | procedural | Prueba Go TestPathsAreResolvedAndNeverOptions en internal/adapter/git/inspector_test.go: TestPathsAreResolvedAndNeverOptions
- d-f-005 | en | procedural | Prueba Go TestFailuresOtherThanNotARepositoryAreDistinct en internal/adapter/git/inspector_test.go: TestFailuresOtherThanNotARepositoryAreDistinct
- d-f-006 | en | procedural | Prueba Go TestControlledEnvironmentAndArguments en internal/adapter/git/inspector_test.go: TestControlledEnvironmentAndArguments
- d-f-007 | en | procedural | Prueba Go TestUntrustedRepositoryConfigRunsNothing en internal/adapter/git/inspector_test.go: TestUntrustedRepositoryConfigRunsNothing
- d-f-008 | en | procedural | Prueba Go TestRemoteHintNormalisation en internal/adapter/git/inspector_test.go: TestRemoteHintNormalisation
- d-f-009 | en | procedural | Prueba Go TestRemoteHintErrorsNeverCarryCredentials en internal/adapter/git/inspector_test.go: TestRemoteHintErrorsNeverCarryCredentials
- d-f-010 | en | procedural | Prueba Go TestBrokenRepositoryIsNotReportedAsPlainFolder en internal/adapter/git/inspector_test.go: not_found or the folder would be registered as a new project
- d-f-011 | en | procedural | Prueba Go TestSubmoduleReturnsWorkingFolderAndOwnCommonDir en internal/adapter/git/inspector_test.go: TestSubmoduleReturnsWorkingFolderAndOwnCommonDir
- d-f-012 | en | procedural | Prueba Go TestFindDetectsEachSecretClass en internal/adapter/secretdetect/detector_test.go: TestFindDetectsEachSecretClass
- d-f-013 | en | procedural | Prueba Go TestFindLeavesInnocentMemoriesAlone en internal/adapter/secretdetect/detector_test.go: TestFindLeavesInnocentMemoriesAlone
- d-f-014 | en | procedural | Prueba Go TestFindMultipleSecretsInOrder en internal/adapter/secretdetect/detector_test.go: TestFindMultipleSecretsInOrder
- d-f-015 | en | procedural | Prueba Go TestFindSecretAtStartAndEndAndAroundAccentsAndEmoji en internal/adapter/secretdetect/detector_test.go: TestFindSecretAtStartAndEndAndAroundAccentsAndE
- d-f-016 | en | procedural | Prueba Go TestFindMultiLineText en internal/adapter/secretdetect/detector_test.go: TestFindMultiLineText
- d-f-017 | en | procedural | Prueba Go TestFindEmptyText en internal/adapter/secretdetect/detector_test.go: TestFindEmptyText
- d-f-018 | en | procedural | Prueba Go TestFindMergesOverlappingRulesIntoTheUnion en internal/adapter/secretdetect/detector_test.go: TestFindMergesOverlappingRulesIntoTheUnion
- d-f-019 | en | procedural | Prueba Go TestFindHandlesVeryLongInputWithoutSkipping en internal/adapter/secretdetect/detector_test.go: TestFindHandlesVeryLongInputWithoutSkipping
- d-f-020 | en | procedural | Prueba Go TestMatchesNeverFormatSecretValues en internal/adapter/secretdetect/detector_test.go: TestMatchesNeverFormatSecretValues
- d-f-021 | en | procedural | Prueba Go TestFindDetectsCommonRealWorldFormats en internal/adapter/secretdetect/detector_test.go: TestFindDetectsCommonRealWorldFormats
- d-f-022 | en | procedural | Prueba Go TestFindKeepsTypesProseAndCodeUntouched en internal/adapter/secretdetect/detector_test.go: TestFindKeepsTypesProseAndCodeUntouched
- d-f-023 | en | procedural | Prueba Go TestFindCoversLabelledValuesOfAnyLength en internal/adapter/secretdetect/detector_test.go: TestFindCoversLabelledValuesOfAnyLength
- d-f-024 | en | procedural | Prueba Go TestFindCoversLongLabelEndingInKnownLabel en internal/adapter/secretdetect/detector_test.go: TestFindCoversLongLabelEndingInKnownLabel
- d-f-025 | en | procedural | Prueba Go TestFindDetectsClosingRoundFormats en internal/adapter/secretdetect/detector_test.go: TestFindDetectsClosingRoundFormats
- d-f-026 | en | procedural | Prueba Go TestFindRoundsFalsePositives en internal/adapter/secretdetect/detector_test.go: TestFindRoundsFalsePositives
- d-f-027 | en | procedural | Prueba Go TestFindDetectsDottedValueWithDigitFirstPart en internal/adapter/secretdetect/detector_test.go: TestFindDetectsDottedValueWithDigitFirstPart
- d-f-028 | en | procedural | Prueba Go TestFindReviewDefects en internal/adapter/secretdetect/detector_test.go: TestFindReviewDefects
- d-f-029 | en | procedural | Prueba Go TestFindRuleFixes en internal/adapter/secretdetect/detector_test.go: TestFindRuleFixes
- d-f-030 | en | procedural | Prueba Go TestFindContextProperty en internal/adapter/secretdetect/detector_test.go: wrapper survives intact.
- d-f-031 | en | procedural | Prueba Go TestFindHidesLabelledValuesOnDoubt en internal/adapter/secretdetect/detector_test.go: unless it is in a short closed list of innocent shapes.
- d-f-032 | en | procedural | Prueba Go TestFindLabelEndings en internal/adapter/secretdetect/detector_test.go: English and Spanish, singular and plural.
- d-f-033 | en | procedural | Prueba Go TestFindClaveRule en internal/adapter/secretdetect/detector_test.go: only with `=`, a quoted value, or a value with a digit or a symbol.
- d-f-034 | en | procedural | Prueba Go TestFindMixedProseHidesFirstWord en internal/adapter/secretdetect/detector_test.go: word.
- d-f-035 | en | procedural | Prueba Go TestFindProseRules en internal/adapter/secretdetect/detector_test.go: TestFindProseRules covers rule 3.
- d-f-036 | en | procedural | Prueba Go TestFindQuotedLiteralIsNeverCode en internal/adapter/secretdetect/detector_test.go: TestFindQuotedLiteralIsNeverCode covers the quoted-literal rule.
- d-f-037 | en | procedural | Prueba Go TestFindClosedListLeftAlone en internal/adapter/secretdetect/detector_test.go: TestFindClosedListLeftAlone covers the closed list of innocent shapes.
- d-f-038 | en | procedural | Prueba Go TestFindGeneratedContextProperty en internal/adapter/secretdetect/detector_test.go: the value survives and the surrounding text is kept.
- d-f-039 | en | procedural | Prueba Go TestFindLeavesCodeShapesAlone en internal/adapter/secretdetect/detector_test.go: verb, and `:` prose of letters-only words for ambiguous labels.
- d-f-040 | en | procedural | Prueba Go TestFindQuotedValuesKeepHideOnDoubt en internal/adapter/secretdetect/detector_test.go: never enters the code shapes 2 to 5.
- d-f-041 | en | procedural | Prueba Go TestFindCodeShapesCompleteWord en internal/adapter/secretdetect/detector_test.go: whether it is code, and keyword and type exemptions match a complete
- d-f-042 | en | procedural | Prueba Go TestFindMarkdownCodeSpansAndEmphasis en internal/adapter/secretdetect/detector_test.go: three `*`, `_`, `~` or backticks stays.
- d-f-043 | en | procedural | Prueba Go TestFindParenthesesAndNonASCIILabels en internal/adapter/secretdetect/detector_test.go: parenthesis, and XML or option labels with non-ASCII letters.
- d-f-044 | en | procedural | Prueba Go TestFindPassphrasesWithSpaces en internal/adapter/secretdetect/detector_test.go: spans (plain, emphasised label, table cell), quoted strings and XML e
- d-f-045 | en | procedural | Prueba Go TestFindReviewFixes en internal/adapter/secretdetect/detector_test.go: TestFindReviewFixes
- d-f-046 | en | procedural | Prueba Go TestFindClosingFixes en internal/adapter/secretdetect/detector_test.go: identical to its own label, curl --user, and the gaps left documented.
- d-f-047 | en | procedural | Prueba Go TestFindCostGrowsLinearly en internal/adapter/secretdetect/perf_test.go: number of attempts so a busy machine never turns linear work into a failure.
- d-f-048 | en | procedural | Prueba Go TestCaseInsertGetListAndClose en internal/adapter/sqlite/cases_test.go: TestCaseInsertGetListAndClose
- d-f-049 | en | procedural | Prueba Go TestCaseClosedByDeletionKeepsOnlyEssentialData en internal/adapter/sqlite/cases_test.go: TestCaseClosedByDeletionKeepsOnlyEssentialData
- d-f-050 | en | procedural | Prueba Go TestContradictionCaseClosesByDeletion en internal/adapter/sqlite/cases_test.go: only ids, kind, cause_code, dates and actor.
- d-f-051 | en | procedural | Prueba Go TestEveryKindClosesByDeletion en internal/adapter/sqlite/cases_test.go: validation trap of its own.
- d-f-052 | en | procedural | Prueba Go TestCaseUniquenessAndFindOpenCase en internal/adapter/sqlite/cases_test.go: TestCaseUniquenessAndFindOpenCase
- d-f-053 | en | procedural | Prueba Go TestCaseSchemaConstraintsInTheDatabase en internal/adapter/sqlite/cases_test.go: the contradiction rules and the closure fields, not only the port.
- d-f-054 | en | procedural | Prueba Go TestCasesRelationsAndEvidenceNeverLeakAcrossProjects en internal/adapter/sqlite/cases_test.go: evidence; a case that belongs to no project is invisibl
- d-f-055 | en | procedural | Prueba Go TestRelationInsertListAndConstraints en internal/adapter/sqlite/cases_test.go: TestRelationInsertListAndConstraints
- d-f-056 | en | procedural | Prueba Go TestEvidenceInsertListAndConstraints en internal/adapter/sqlite/cases_test.go: TestEvidenceInsertListAndConstraints
- d-f-057 | en | procedural | Prueba Go TestEvidenceAndRelationsDeletionIsGuarded en internal/adapter/sqlite/cases_test.go: window; an ordinary DELETE is refused.
- d-f-058 | en | procedural | Prueba Go TestVersionConfirmationIsExactAndOnlyForVersionActions en internal/adapter/sqlite/cases_test.go: TestVersionConfirmationIsExactAndOnlyForVersionAction
- d-f-059 | en | procedural | Prueba Go TestSchemaMigratesFromV2ToV3AndOpensPendingDecisionCases en internal/adapter/sqlite/cases_test.go: get none; every stored row survives.
- d-f-060 | en | procedural | Prueba Go TestSchemaMigratesFromV1ToV3ThroughV2 en internal/adapter/sqlite/cases_test.go: survive.
- d-f-061 | en | procedural | Prueba Go TestFailedV3MigrationLeavesFileUnchanged en internal/adapter/sqlite/cases_test.go: transaction, schema_version stays 2 and every v2 row is intact.
- d-f-062 | en | procedural | Prueba Go TestGlobalMemoryRowsAreVisibleFromAnyProject en internal/adapter/sqlite/cases_test.go: reached from a project that does not own it.
- d-f-063 | en | procedural | Prueba Go TestMissingCaseAndClosedCaseLookup en internal/adapter/sqlite/cases_test.go: TestMissingCaseAndClosedCaseLookup
- d-f-064 | en | procedural | Prueba Go TestCaseFieldListsAndEvidenceOptionalsRoundTrip en internal/adapter/sqlite/cases_test.go: round trips; the JSON list columns survive empty and non-emp
- d-f-065 | en | procedural | Prueba Go TestMemoryRecordRoundTrip en internal/adapter/sqlite/memory_test.go: TestMemoryRecordRoundTrip
- d-f-066 | en | procedural | Prueba Go TestMemoryRecordRoundTripWithOptionalFieldsAbsent en internal/adapter/sqlite/memory_test.go: TestMemoryRecordRoundTripWithOptionalFieldsAbsent
- d-f-067 | en | procedural | Prueba Go TestPutMemoryBoundaries en internal/adapter/sqlite/memory_test.go: TestPutMemoryBoundaries
- d-f-068 | en | procedural | Prueba Go TestPutMemoryRefusesDuplicateIdentity en internal/adapter/sqlite/memory_test.go: TestPutMemoryRefusesDuplicateIdentity
- d-f-069 | en | procedural | Prueba Go TestCurrentMemoryNotFound en internal/adapter/sqlite/memory_test.go: TestCurrentMemoryNotFound
- d-f-070 | en | procedural | Prueba Go TestUpdateMemory en internal/adapter/sqlite/memory_test.go: TestUpdateMemory
- d-f-071 | en | procedural | Prueba Go TestUpdateMemoryNeverLowersVersion en internal/adapter/sqlite/memory_test.go: TestUpdateMemoryNeverLowersVersion
- d-f-072 | en | procedural | Prueba Go TestUpdateMemoryBoundaries en internal/adapter/sqlite/memory_test.go: TestUpdateMemoryBoundaries
- d-f-073 | en | procedural | Prueba Go TestVersionRoundTripAllFields en internal/adapter/sqlite/memory_test.go: TestVersionRoundTripAllFields
- d-f-074 | en | procedural | Prueba Go TestVersionOptionalFieldsAndActorKindsRoundTrip en internal/adapter/sqlite/memory_test.go: TestVersionOptionalFieldsAndActorKindsRoundTrip
- d-f-075 | en | procedural | Prueba Go TestVersionBoundariesAndErrors en internal/adapter/sqlite/memory_test.go: TestVersionBoundariesAndErrors
- d-f-076 | en | procedural | Prueba Go TestVersionOrderAndCurrentVersion en internal/adapter/sqlite/memory_test.go: TestVersionOrderAndCurrentVersion
- d-f-077 | en | procedural | Prueba Go TestTimestampsRoundTripWithNanosecondsAndOrder en internal/adapter/sqlite/memory_test.go: Timestamps round trip with nanoseconds and their text order 
- d-f-078 | en | procedural | Prueba Go TestOpenCreatesFileWith0600 en internal/adapter/sqlite/open_test.go: TestOpenCreatesFileWith0600
- d-f-079 | en | procedural | Prueba Go TestOpenRejectsBadPathAndOptions en internal/adapter/sqlite/open_test.go: TestOpenRejectsBadPathAndOptions
- d-f-080 | en | procedural | Prueba Go TestPragmasAreSetOnEveryConnection en internal/adapter/sqlite/open_test.go: secure_delete.
- d-f-081 | en | procedural | Prueba Go TestDriverSupportsFTS5SecureDeleteCheckpointAndVacuum en internal/adapter/sqlite/open_test.go: reclaiming free pages.
- d-f-082 | en | procedural | Prueba Go TestSchemaTooNewLeavesFileUnchanged en internal/adapter/sqlite/open_test.go: and the file is not touched: same bytes, no -wal or -shm left behind.
- d-f-083 | en | procedural | Prueba Go TestOlderSchemaMigratesInOneTransaction en internal/adapter/sqlite/open_test.go: TestOlderSchemaMigratesInOneTransaction
- d-f-084 | en | procedural | Prueba Go TestRefusesForeignAndCorruptFilesWithoutOverwriting en internal/adapter/sqlite/open_test.go: TestRefusesForeignAndCorruptFilesWithoutOverwriting
- d-f-085 | en | procedural | Prueba Go TestSchemaTablesAreStrictAndOnlyE1ToE3TablesExist en internal/adapter/sqlite/open_test.go: E3 need, with no table of a later slice.
- d-f-086 | en | procedural | Prueba Go TestSchemaTooNewWithNonEmptyWALLeavesFilesUnchanged en internal/adapter/sqlite/open_test.go: uncheckpointed frames: the database file and the WAL stay
- d-f-087 | en | procedural | Prueba Go TestOpenCompletesInterruptedCreation en internal/adapter/sqlite/open_test.go: file with no content holds nothing to lose, so Open completes its creati
- d-f-088 | en | procedural | Prueba Go TestOpenRefusesEmptyDatabaseWithForeignApplicationID en internal/adapter/sqlite/open_test.go: application_id is not ours and is refused untouched.
- d-f-089 | en | procedural | Prueba Go TestOpenRequiresApplicationID en internal/adapter/sqlite/open_test.go: our tables.
- d-f-090 | en | procedural | Prueba Go TestConcurrentOpensOfNewPathAllSucceed en internal/adapter/sqlite/open_test.go: initialisation.
- d-f-091 | en | procedural | Prueba Go TestOpenFromSecondProcessWhileFirstWrites en internal/adapter/sqlite/open_test.go: exist, or it may report a false corruption.
- d-f-092 | en | procedural | Prueba Go TestProbeHelperProcess en internal/adapter/sqlite/open_test.go: TestProbeHelperProcess opens the database from a second process.
- d-f-093 | en | procedural | Prueba Go TestOpenRemovesCommittedDeletionAuthorisation en internal/adapter/sqlite/open_test.go: when found, so the immutability triggers cannot stay disabled.
- d-f-094 | en | procedural | Prueba Go TestConcurrentOpensFromChildProcessesAllSucceed en internal/adapter/sqlite/open_test.go: every one succeeds with a single initialisation.
- d-f-095 | en | procedural | Prueba Go TestOpenHelperProcess en internal/adapter/sqlite/open_test.go: TestOpenHelperProcess opens the path named by MNEMORA_OPEN_PATH.
- d-f-096 | en | procedural | Prueba Go TestOpenAfterChildKilledDuringCreation en internal/adapter/sqlite/open_test.go: committed (a SQLite file with an empty sqlite_schema).
- d-f-097 | en | procedural | Prueba Go TestCreationKillHelperProcess en internal/adapter/sqlite/open_test.go: by MNEMORA_KILL_STEP so its parent can kill it there.
- d-f-098 | en | procedural | Prueba Go TestOpenSecondProcessWhileFirstHoldsFreshStore en internal/adapter/sqlite/open_test.go: the schema.
- d-f-099 | en | procedural | Prueba Go TestProbeReadsWALWhileAnotherConnectionWrites en internal/adapter/sqlite/open_test.go: or empty database).
- d-f-100 | en | procedural | Prueba Go TestProbeWithZeroLengthWALAndSharedMemory en internal/adapter/sqlite/open_test.go: database.
- d-f-101 | en | procedural | Prueba Go TestOpenTakesNoWriteLockWhenNothingToDo en internal/adapter/sqlite/open_test.go: at once while another connection holds a write transaction open.
- d-f-102 | en | procedural | Prueba Go TestProbeSeesOneSnapshotWhenAnotherOpenCommitsDuringIt en internal/adapter/sqlite/open_test.go: one consistent database, not application_id 0 with tab
- d-f-103 | en | procedural | Prueba Go TestInsertProjectAndReadBack en internal/adapter/sqlite/projects_test.go: TestInsertProjectAndReadBack
- d-f-104 | en | procedural | Prueba Go TestInsertProjectWithoutGitAndWithDefaults en internal/adapter/sqlite/projects_test.go: TestInsertProjectWithoutGitAndWithDefaults
- d-f-105 | en | procedural | Prueba Go TestInsertProjectBoundaries en internal/adapter/sqlite/projects_test.go: TestInsertProjectBoundaries
- d-f-106 | en | procedural | Prueba Go TestProjectByIDNotFound en internal/adapter/sqlite/projects_test.go: TestProjectByIDNotFound
- d-f-107 | en | procedural | Prueba Go TestProjectLocationsEmptyForUnknownProject en internal/adapter/sqlite/projects_test.go: TestProjectLocationsEmptyForUnknownProject
- d-f-108 | en | procedural | Prueba Go TestCommonDirSharedOnlyWithinProject en internal/adapter/sqlite/projects_test.go: different project claiming the same common directory is refused.
- d-f-109 | en | procedural | Prueba Go TestPathUniqueOnlyAmongPathLocations en internal/adapter/sqlite/projects_test.go: TestPathUniqueOnlyAmongPathLocations
- d-f-110 | en | procedural | Prueba Go TestProjectLocationByPathMostRecentWhateverKind en internal/adapter/sqlite/projects_test.go: kind, and breaks equal created_at by insertion order.
- d-f-111 | en | procedural | Prueba Go TestProjectLocationByCommonDirMostRecent en internal/adapter/sqlite/projects_test.go: directory, with a deterministic tie-break on insertion order.
- d-f-112 | en | procedural | Prueba Go TestProjectLocationsOrderedOldestFirst en internal/adapter/sqlite/projects_test.go: TestProjectLocationsOrderedOldestFirst
- d-f-113 | en | procedural | Prueba Go TestProjectLocationsByRemoteHintOldestFirst en internal/adapter/sqlite/projects_test.go: TestProjectLocationsByRemoteHintOldestFirst
- d-f-114 | en | procedural | Prueba Go TestAddProjectLocation en internal/adapter/sqlite/projects_test.go: TestAddProjectLocation
- d-f-115 | en | procedural | Prueba Go TestPutConfirmationAndReadBack en internal/adapter/sqlite/projects_test.go: TestPutConfirmationAndReadBack
- d-f-116 | en | procedural | Prueba Go TestPutConfirmationWithMemoryAndOrdering en internal/adapter/sqlite/projects_test.go: TestPutConfirmationWithMemoryAndOrdering
- d-f-117 | en | procedural | Prueba Go TestPutConfirmationBoundaries en internal/adapter/sqlite/projects_test.go: TestPutConfirmationBoundaries
- d-f-118 | en | procedural | Prueba Go TestEntityRepository en internal/adapter/sqlite/projects_test.go: TestEntityRepository
- d-f-119 | en | procedural | Prueba Go TestEntityRepositoryBoundaries en internal/adapter/sqlite/projects_test.go: TestEntityRepositoryBoundaries
- d-f-120 | en | procedural | Prueba Go TestEntitiesOfVersionIsCompleteSetPerVersion en internal/adapter/sqlite/projects_test.go: older version keeps it.
- d-f-121 | en | procedural | Prueba Go TestLinkEntityBoundaries en internal/adapter/sqlite/projects_test.go: TestLinkEntityBoundaries
- d-f-122 | en | procedural | Prueba Go TestIdempotencyRepository en internal/adapter/sqlite/projects_test.go: TestIdempotencyRepository
- d-f-123 | en | procedural | Prueba Go TestIdempotencyRepositoryBoundaries en internal/adapter/sqlite/projects_test.go: TestIdempotencyRepositoryBoundaries
- d-f-124 | en | procedural | Prueba Go TestLinkEntityDoesNotTurnRealErrorsIntoNotFound en internal/adapter/sqlite/projects_test.go: reported as a missing version or entity.
- d-f-125 | en | procedural | Prueba Go TestDatabaseRefusesUpdatesAndDeletesOnImmutableTables en internal/adapter/sqlite/schema_test.go: DELETE on memory_versions, project_locations and user
- d-f-126 | en | procedural | Prueba Go TestAuthorisedDeletionWindowLetsE5RemoveRows en internal/adapter/sqlite/schema_test.go: transaction (§14).
- d-f-127 | en | procedural | Prueba Go TestErrorsNeverCarryStoredContent en internal/adapter/sqlite/schema_test.go: failure is wrapped with context and never carries stored content.
- d-f-128 | en | procedural | Prueba Go TestReadPoolAlsoCarriesEveryPragma en internal/adapter/sqlite/schema_test.go: Both pools carry every deliberate pragma on more than one connection.
- d-f-129 | en | procedural | Prueba Go TestReopenExistingDatabaseKeepsRowsAndCleansWAL en internal/adapter/sqlite/schema_test.go: or -shm behind once it is closed.
- d-f-130 | en | procedural | Prueba Go TestDurabilityAfterAbruptProcessKill en internal/adapter/sqlite/schema_test.go: acknowledged present, and no partial transaction.
- d-f-131 | en | procedural | Prueba Go TestDurabilityHelperProcess en internal/adapter/sqlite/schema_test.go: TestDurabilityHelperProcess is the child of TestDurabilityAfterAbruptProcessKil
- d-f-132 | en | procedural | Prueba Go TestSchemaMigratesFromE1ToE2 en internal/adapter/sqlite/schema_v2_test.go: populated with the text that was already stored.
- d-f-133 | en | procedural | Prueba Go TestSchemaVersionNewerThanE2IsRefused en internal/adapter/sqlite/schema_v2_test.go: with schema_too_new after the bump, and the file is not touched.
- d-f-134 | en | procedural | Prueba Go TestAuthorisedVersionDeletionRemovesItsIndexRow en internal/adapter/sqlite/schema_v2_test.go: leaves nothing searchable behind (§14, T39).
- d-f-135 | en | procedural | Prueba Go TestFTS5ProbeWithTokenizer en internal/adapter/sqlite/search_probe_test.go: index on top of it.
- d-f-136 | en | procedural | Prueba Go TestExactDuplicateFindsSameProjectSibling en internal/adapter/sqlite/search_test.go: TestExactDuplicateFindsSameProjectSibling
- d-f-137 | en | procedural | Prueba Go TestExactDuplicateNeedsSameScopeComponent en internal/adapter/sqlite/search_test.go: duplicate.
- d-f-138 | en | procedural | Prueba Go TestExactDuplicateNeverCrossesProject en internal/adapter/sqlite/search_test.go: other project is never revealed.
- d-f-139 | en | procedural | Prueba Go TestExactDuplicateIgnoresExpiredAndSuperseded en internal/adapter/sqlite/search_test.go: computed at the query instant.
- d-f-140 | en | procedural | Prueba Go TestExactDuplicateGlobalMatchesGlobalOnly en internal/adapter/sqlite/search_test.go: global one.
- d-f-141 | en | procedural | Prueba Go TestExactDuplicateHonoursExcludeMemoryID en internal/adapter/sqlite/search_test.go: (R3-update-self-duplicate, §11, §13).
- d-f-142 | en | procedural | Prueba Go TestTopicMatchesSameProjectPlusGlobals en internal/adapter/sqlite/search_test.go: TestTopicMatchesSameProjectPlusGlobals
- d-f-143 | en | procedural | Prueba Go TestTopicMatchesEmptyKeyMatchesNothing en internal/adapter/sqlite/search_test.go: TestTopicMatchesEmptyKeyMatchesNothing
- d-f-144 | en | procedural | Prueba Go TestSearchTextMatchesAccentsAndIdentifiers en internal/adapter/sqlite/search_test.go: TestSearchTextMatchesAccentsAndIdentifiers
- d-f-145 | en | procedural | Prueba Go TestSearchTextFilters en internal/adapter/sqlite/search_test.go: topic_key and limit.
- d-f-146 | en | procedural | Prueba Go TestSearchTextReturnsProposalFields en internal/adapter/sqlite/search_test.go: TestSearchTextReturnsProposalFields
- d-f-147 | en | procedural | Prueba Go TestSearchTextNeverMatchesAStoredSecretValue en internal/adapter/sqlite/search_test.go: enters it (D-E2-3, T14b).
- d-f-148 | en | procedural | Prueba Go TestSearchTextFindsRetrievalCueAndCurrentVersionOnly en internal/adapter/sqlite/search_test.go: TestSearchTextFindsRetrievalCueAndCurrentVersionOnly
- d-f-149 | en | procedural | Prueba Go TestSearchTextValidatesInput en internal/adapter/sqlite/search_test.go: TestSearchTextValidatesInput
- d-f-150 | es | procedural | Prueba Go TestExactDuplicateValidatesMemoryType en internal/adapter/sqlite/search_test.go: a silent no-duplicate answer.
- d-f-151 | en | procedural | Prueba Go TestSimilarCandidatesStayInProjectOrGlobalAndValid en internal/adapter/sqlite/search_test.go: TestSimilarCandidatesStayInProjectOrGlobalAndValid
- d-f-152 | en | procedural | Prueba Go TestSearchTextBuildsASafeExpression en internal/adapter/sqlite/search_test.go: raw query, and a query holding quotes or FTS syntax never breaks the qu
- d-f-153 | en | procedural | Prueba Go TestSearchTextMultiTokenQueryIsConjunctionNotPhrase en internal/adapter/sqlite/search_test.go: would fail here.
- d-f-154 | en | procedural | Prueba Go TestSearchRejectsDegenerateTopicKeyFilter en internal/adapter/sqlite/search_test.go: silently ignored; an absent or whitespace-only key still means no
- d-f-155 | en | procedural | Prueba Go TestTopicMatchesRejectsDegenerateTopicKey en internal/adapter/sqlite/search_test.go: TestTopicMatchesRejectsDegenerateTopicKey
- d-f-156 | en | procedural | Prueba Go TestWithinTxCommitsAllWrites en internal/adapter/sqlite/tx_test.go: TestWithinTxCommitsAllWrites
- d-f-157 | en | procedural | Prueba Go TestWithinTxRollsBackOnError en internal/adapter/sqlite/tx_test.go: TestWithinTxRollsBackOnError
- d-f-158 | en | procedural | Prueba Go TestWithinTxRollsBackOnPanicAndRePanics en internal/adapter/sqlite/tx_test.go: TestWithinTxRollsBackOnPanicAndRePanics
- d-f-159 | en | procedural | Prueba Go TestWithinTxRollsBackOnCancelledContext en internal/adapter/sqlite/tx_test.go: TestWithinTxRollsBackOnCancelledContext
- d-f-160 | en | procedural | Prueba Go TestUsingTransactionAfterItEndedFailsClearly en internal/adapter/sqlite/tx_test.go: TestUsingTransactionAfterItEndedFailsClearly
- d-f-161 | en | procedural | Prueba Go TestWithinReadTxCannotWrite en internal/adapter/sqlite/tx_test.go: connection and the store reports the refusal instead of pretending success.
- d-f-162 | en | procedural | Prueba Go TestWithinReadTxSeesOneSnapshotWhileWriterCommits en internal/adapter/sqlite/tx_test.go: A read transaction sees one consistent snapshot while a write
- d-f-163 | en | procedural | Prueba Go TestWithinTxTakesWriteLockFromStart en internal/adapter/sqlite/tx_test.go: while a reader still can.
- d-f-164 | en | procedural | Prueba Go TestConcurrentWritersDoNotLoseUpdatesOrReportLocked en internal/adapter/sqlite/tx_test.go: TestConcurrentWritersDoNotLoseUpdatesOrReportLocked
- d-f-165 | en | procedural | Prueba Go TestConcurrentWritersNoBusyReachesCaller en internal/adapter/sqlite/tx_test.go: TestConcurrentWritersNoBusyReachesCaller
- d-f-166 | en | procedural | Prueba Go TestClockReturnsUTCNow en internal/adapter/system/system_test.go: TestClockReturnsUTCNow
- d-f-167 | en | procedural | Prueba Go TestClockZeroValueIsUsable en internal/adapter/system/system_test.go: TestClockZeroValueIsUsable
- d-f-168 | en | procedural | Prueba Go TestIDGeneratorProducesUUIDv7Text en internal/adapter/system/system_test.go: TestIDGeneratorProducesUUIDv7Text
- d-f-169 | en | procedural | Prueba Go TestIDGeneratorIsMonotonicInTheSameMillisecond en internal/adapter/system/system_test.go: generator advances its counter instead of reusing the time.
- d-f-170 | en | procedural | Prueba Go TestIDGeneratorStaysMonotonicWhenClockGoesBack en internal/adapter/system/system_test.go: keeps the last timestamp and advances the counter.
- d-f-171 | en | procedural | Prueba Go TestIDGeneratorConcurrentUseIsUniqueAndSafe en internal/adapter/system/system_test.go: The generator is safe for concurrent use and never repeats an i
- d-f-172 | en | procedural | Prueba Go TestIDGeneratorClampsBeforeEpoch en internal/adapter/system/system_test.go: it instead of producing a negative timestamp that wraps the 48-bit field.
- d-f-173 | en | procedural | Prueba Go TestIDGeneratorImplementsPort en internal/adapter/system/system_test.go: TestIDGeneratorImplementsPort
- d-f-174 | en | procedural | Prueba Go TestCatalogueCoversDomainErrorCodes en internal/adapter/terminal/messages_test.go: Every error code that exists in internal/domain has a text in both 
- d-f-175 | en | procedural | Prueba Go TestCatalogueCoversListedCodes en internal/adapter/terminal/messages_test.go: generic fallback.
- d-f-176 | en | procedural | Prueba Go TestSpanishAndEnglishDifferForEveryKnownCode en internal/adapter/terminal/messages_test.go: Spanish and English must differ for every known code.
- d-f-177 | en | procedural | Prueba Go TestUnknownCodeYieldsSafeGenericTextIncludingNeutralizedCode en internal/adapter/terminal/messages_test.go: TestUnknownCodeYieldsSafeGenericTextInclud
- d-f-178 | en | procedural | Prueba Go TestUnknownLanguageFallsBackToSpanishText en internal/adapter/terminal/messages_test.go: TestUnknownLanguageFallsBackToSpanishText
- d-f-179 | en | procedural | Prueba Go TestErrorTextTranslatesCodeToProse en internal/adapter/terminal/messages_test.go: English prose, never the code itself.
- d-f-180 | en | procedural | Prueba Go TestSpanishTextsAreNeutralAndProfessional en internal/adapter/terminal/messages_test.go: Spanish texts are neutral and professional: no exclamation ma
- d-f-181 | en | procedural | Prueba Go TestNeutralizeEscapesCSIOSCAndEscape en internal/adapter/terminal/neutralize_test.go: TestNeutralizeEscapesCSIOSCAndEscape
- d-f-182 | en | procedural | Prueba Go TestNeutralizeEscapesC0C1AndDEL en internal/adapter/terminal/neutralize_test.go: TestNeutralizeEscapesC0C1AndDEL
- d-f-183 | en | procedural | Prueba Go TestNeutralizeNewlineTabCarriageReturnAndLineSeparators en internal/adapter/terminal/neutralize_test.go: TestNeutralizeNewlineTabCarriageReturnAndLine
- d-f-184 | en | procedural | Prueba Go TestNeutralizeEscapesInvalidUTF8 en internal/adapter/terminal/neutralize_test.go: TestNeutralizeEscapesInvalidUTF8
- d-f-185 | en | procedural | Prueba Go TestNeutralizeEscapesBidiControls en internal/adapter/terminal/neutralize_test.go: TestNeutralizeEscapesBidiControls
- d-f-186 | en | procedural | Prueba Go TestNeutralizeEscapesSupplementaryFormatControls en internal/adapter/terminal/neutralize_test.go: as \u e004 followed by "1").
- d-f-187 | en | procedural | Prueba Go TestNeutralizeRoundTripsToOriginalBytes en internal/adapter/terminal/neutralize_test.go: TestNeutralizeRoundTripsToOriginalBytes
- d-f-188 | en | procedural | Prueba Go TestNeutralizeKeepsReadableText en internal/adapter/terminal/neutralize_test.go: TestNeutralizeKeepsReadableText
- d-f-189 | en | procedural | Prueba Go TestNeutralizeDisambiguatesLiteralEscapeLikeText en internal/adapter/terminal/neutralize_test.go: TestNeutralizeDisambiguatesLiteralEscapeLikeText
- d-f-190 | en | procedural | Prueba Go TestWriteTextWritesNeutralizedTextOnly en internal/adapter/terminal/neutralize_test.go: TestWriteTextWritesNeutralizedTextOnly
- d-f-191 | en | procedural | Prueba Go TestFilterWithTheRealDetectorMarksEachOfTheFiveClasses en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorMarksEachOfTheFiveCla
- d-f-192 | en | procedural | Prueba Go TestFilterWithTheRealDetectorSeveralFieldsAtOnce en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorSeveralFieldsAtOnce
- d-f-193 | en | procedural | Prueba Go TestFilterWithTheRealDetectorContentOnlySecretIsRejected en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorContentOnlySecretIs
- d-f-194 | en | procedural | Prueba Go TestFilterWithTheRealDetectorSecretNextToUsefulText en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorSecretNextToUsefulText
- d-f-195 | en | procedural | Prueba Go TestFilterWithTheRealDetectorIsIdempotent en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorIsIdempotent
- d-f-196 | en | procedural | Prueba Go TestFilterWithTheRealDetectorNeverFormatsASecretValue en internal/app/secretfilter/filter_test.go: TestFilterWithTheRealDetectorNeverFormatsASecretVal
- d-f-197 | en | procedural | Prueba Go TestFilterReplacesMatchesWithTypedMarkersAndKeepsTheRest en internal/app/secretfilter/filter_test.go: TestFilterReplacesMatchesWithTypedMarkersAndKeep
- d-f-198 | en | procedural | Prueba Go TestFilterReportsOneMarkerPerFieldAndClass en internal/app/secretfilter/filter_test.go: TestFilterReportsOneMarkerPerFieldAndClass
- d-f-199 | en | procedural | Prueba Go TestFilterDoesNotMutateItsInput en internal/app/secretfilter/filter_test.go: TestFilterDoesNotMutateItsInput
- d-f-200 | en | procedural | Prueba Go TestFilterIsIdempotent en internal/app/secretfilter/filter_test.go: TestFilterIsIdempotent
- d-f-201 | en | procedural | Prueba Go TestFilterLeavesAlreadyTypedMarkersAlone en internal/app/secretfilter/filter_test.go: TestFilterLeavesAlreadyTypedMarkersAlone
- d-f-202 | en | procedural | Prueba Go TestFilterLeavesATypedMarkerAloneWithTheRealDetector en internal/app/secretfilter/filter_test.go: TestFilterLeavesATypedMarkerAloneWithTheRealDetector
- d-f-203 | en | procedural | Prueba Go TestFilterUsefulRefersToContentOnly en internal/app/secretfilter/filter_test.go: TestFilterUsefulRefersToContentOnly
- d-f-204 | en | procedural | Prueba Go TestFilterSaysWhetherSomethingUsefulRemainsPerField en internal/app/secretfilter/filter_test.go: TestFilterSaysWhetherSomethingUsefulRemainsPerField
- d-f-205 | en | procedural | Prueba Go TestFilterHandlesEmptyMultiLineAndAccents en internal/app/secretfilter/filter_test.go: TestFilterHandlesEmptyMultiLineAndAccents
- d-f-206 | en | procedural | Prueba Go TestResultNeverFormatsASecretValue en internal/app/secretfilter/filter_test.go: TestResultNeverFormatsASecretValue
- d-f-207 | en | procedural | Prueba Go TestFilterAssignmentLabelsMatchTheDetector en internal/app/secretfilter/filter_test.go: TestFilterAssignmentLabelsMatchTheDetector
- d-f-208 | en | procedural | Prueba Go TestFilterMarksCompoundLabelsEndToEnd en internal/app/secretfilter/filter_test.go: TestFilterMarksCompoundLabelsEndToEnd
- d-f-209 | en | procedural | Prueba Go TestFilterCompoundLabelsAreNotUsefulContent en internal/app/secretfilter/filter_test.go: TestFilterCompoundLabelsAreNotUsefulContent
- d-f-210 | en | procedural | Prueba Go TestFilterHidesTheWholeValueIncludingSymbolTails en internal/app/secretfilter/filter_test.go: TestFilterHidesTheWholeValueIncludingSymbolTails
- d-f-211 | en | procedural | Prueba Go TestFilterWithRealDetectorLeavesProseUntouched en internal/app/secretfilter/filter_test.go: TestFilterWithRealDetectorLeavesProseUntouched
- d-f-212 | en | procedural | Prueba Go TestFilterHidesLongLabelledValuesWhole en internal/app/secretfilter/filter_test.go: TestFilterHidesLongLabelledValuesWhole
- d-f-213 | en | procedural | Prueba Go TestFilterMarksClosingRoundFormatsEndToEnd en internal/app/secretfilter/filter_test.go: TestFilterMarksClosingRoundFormatsEndToEnd
- d-f-214 | en | procedural | Prueba Go TestFilterKeepsCodeAndInnocentLabelsUntouchedWithTheRealDetector en internal/app/secretfilter/filter_test.go: TestFilterKeepsCodeAndInnocentLabelsUnto
- d-f-215 | en | procedural | Prueba Go TestStatusReportsVersionsAndCapabilities en internal/app/status_test.go: TestStatusReportsVersionsAndCapabilities
- d-f-216 | en | procedural | Prueba Go TestStatusReportsStoreSchemaVersion en internal/app/status_test.go: TestStatusReportsStoreSchemaVersion
- d-f-217 | en | procedural | Prueba Go TestStatusRejectsOutOfScopeInputs en internal/app/status_test.go: TestStatusRejectsOutOfScopeInputs
- d-f-218 | en | procedural | Prueba Go TestFolderWithoutGitIsRegisteredByAbsolutePath en internal/app/status_test.go: TestFolderWithoutGitIsRegisteredByAbsolutePath
- d-f-219 | en | procedural | Prueba Go TestSameFolderNameIsNotIdentity en internal/app/status_test.go: TestSameFolderNameIsNotIdentity
- d-f-220 | en | procedural | Prueba Go TestWorktreesShareProject en internal/app/status_test.go: TestWorktreesShareProject
- d-f-221 | en | procedural | Prueba Go TestFolderInsideRepositoryBelongsToRepository en internal/app/status_test.go: TestFolderInsideRepositoryBelongsToRepository
- d-f-222 | en | procedural | Prueba Go TestCloneIsPossibleMatchUntilPersonConfirms en internal/app/status_test.go: TestCloneIsPossibleMatchUntilPersonConfirms
- d-f-223 | en | procedural | Prueba Go TestMovedProjectIsConfirmedByPerson en internal/app/status_test.go: TestMovedProjectIsConfirmedByPerson
- d-f-224 | en | procedural | Prueba Go TestMovedGitRepositoryIsPossibleMatch en internal/app/status_test.go: TestMovedGitRepositoryIsPossibleMatch
- d-f-225 | en | procedural | Prueba Go TestChangedRemoteIsPossibleMatch en internal/app/status_test.go: TestChangedRemoteIsPossibleMatch
- d-f-226 | en | procedural | Prueba Go TestMatchTokenRejections en internal/app/status_test.go: TestMatchTokenRejections
- d-f-227 | en | procedural | Prueba Go TestChangedStateBetweenStatusAndConfirmIsVersionConflict en internal/app/status_test.go: TestChangedStateBetweenStatusAndConfirmIsVersionConflict
- d-f-228 | en | procedural | Prueba Go TestConfirmValidationAndIdempotency en internal/app/status_test.go: TestConfirmValidationAndIdempotency
- d-f-229 | en | procedural | Prueba Go TestRemovedFolderIsNotAnErrorForExistingProject en internal/app/status_test.go: TestRemovedFolderIsNotAnErrorForExistingProject
- d-f-230 | en | procedural | Prueba Go TestInspectorFailureIsNotReportedAsNotARepository en internal/app/status_test.go: TestInspectorFailureIsNotReportedAsNotARepository
- d-f-231 | en | procedural | Prueba Go TestEntryPointsFixActorKind en internal/app/status_test.go: TestEntryPointsFixActorKind
- d-f-232 | en | procedural | Prueba Go TestAgentEntryForbidsConfirmProjectLink en internal/app/status_test.go: TestAgentEntryForbidsConfirmProjectLink
- d-f-233 | en | procedural | Prueba Go TestMatchTokenSurvivesProcessChange en internal/app/status_test.go: two independently built Dependencies over the same store agree.
- d-f-234 | en | procedural | Prueba Go TestFolderWithoutGitThatGetsGitIsPossibleMatch en internal/app/status_test.go: TestFolderWithoutGitThatGetsGitIsPossibleMatch
- d-f-235 | en | procedural | Prueba Go TestGitLocationThatLosesItsRepositoryIsPossibleMatch en internal/app/status_test.go: TestGitLocationThatLosesItsRepositoryIsPossibleMatch
- d-f-236 | en | procedural | Prueba Go TestSeveralCandidatesAreAllOfferedAndTokenBindsTheList en internal/app/status_test.go: TestSeveralCandidatesAreAllOfferedAndTokenBindsTheList
- d-f-237 | en | procedural | Prueba Go TestEntryPointsClearTheOtherIdentity en internal/app/status_test.go: TestEntryPointsClearTheOtherIdentity
- d-f-238 | en | procedural | Prueba Go TestIdempotencyInsertFailureRollsBackTheWrite en internal/app/status_test.go: TestIdempotencyInsertFailureRollsBackTheWrite
- d-f-239 | en | procedural | Prueba Go TestSubmoduleIsItsOwnProjectWithRealWorkingFolder en internal/app/status_test.go: folder, never one inside .git/modules.
- d-f-240 | en | procedural | Prueba Go TestBrokenRepositoryIsNotOfferedAsNew en internal/app/status_test.go: offer it as new, or a first save would start a second project.
- d-f-241 | en | procedural | Prueba Go TestT5D13SecretInPathIsRefusedAndNeverMasked en internal/app/t5_d13_test.go: nothing is written.
- d-f-242 | en | procedural | Prueba Go TestT5T67SecretInSourceIsMarkedAndSecretPathIsRefused en internal/app/t5_d13_test.go: error.
- d-f-243 | en | procedural | Prueba Go TestT5SaveWithProjectIDOrPath en internal/app/t5_project_test.go: project and its first location in the same transaction.
- d-f-244 | en | procedural | Prueba Go TestT5SaveOnPossibleMatchWritesNothingAndReturnsCandidates en internal/app/t5_project_test.go: carries the candidates and the match token, so a person
- d-f-245 | en | procedural | Prueba Go TestT5SaveAppendsLocationWhenEmptyRemoteHintGainsOne en internal/app/t5_project_test.go: in the same transaction, without asking.
- d-f-246 | en | procedural | Prueba Go TestT5WorktreeIsRecordedAndSharesProject en internal/app/t5_project_test.go: worktree it came from.
- d-f-247 | en | procedural | Prueba Go TestT5ProjectIdentityCasesAgainstSQLite en internal/app/t5_project_test.go: and a folder without Git is registered by its absolute path.
- d-f-248 | en | procedural | Prueba Go TestT5CloneAndMovedFolderConfirmedByPersonAgainstSQLite en internal/app/t5_project_test.go: and both the old and the new folder keep resolving to the 
- d-f-249 | en | procedural | Prueba Go TestT5ConcurrentFirstSavesInNewFolderGiveOneProject en internal/app/t5_project_test.go: Two concurrent first saves in a new folder give one project.
- d-f-250 | en | procedural | Prueba Go TestT5ConcurrentSavesWithSameKeyGiveOneMemoryAndSameResult en internal/app/t5_project_test.go: Two concurrent saves with the same key give one memory 
- d-f-251 | en | procedural | Prueba Go TestT5GetReturnsCurrentMemoryAndWritesNothing en internal/app/t5_read_test.go: never writes and an unknown id is not_found.
- d-f-252 | en | procedural | Prueba Go TestT5HistoryReturnsVersionsActorsAndChangedFields en internal/app/t5_read_test.go: provenance level and the fields that changed; it never writes.
- d-f-253 | en | procedural | Prueba Go TestT5HistoryOrdersVersionsAndReportsChangedFields en internal/app/t5_read_test.go: inserted straight through the store because update belongs to T6.
- d-f-254 | en | procedural | Prueba Go TestT5ReopeningTheStoreReturnsTheSameData en internal/app/t5_read_test.go: history survive a close and a fresh open.
- d-f-255 | en | procedural | Prueba Go TestT5FailureAtEachWriteStepLeavesNothing en internal/app/t5_read_test.go: injected (the clean path is covered against the real SQLite store above).
- d-f-256 | en | procedural | Prueba Go TestT5RejectedWritesLeaveTheSQLiteStoreUnchanged en internal/app/t5_read_test.go: leaves the store exactly as it was.
- d-f-257 | en | procedural | Prueba Go TestT5EntityLosingItsMeaningIsInvalidInput en internal/app/t5_read_test.go: stored: it is invalid_input and nothing is written.
- d-f-258 | en | procedural | Prueba Go TestT5SaveCompleteIsActiveWithProvenanceAndAuthority en internal/app/t5_save_test.go: and computed authority recorded (S2, S7, S12).
- d-f-259 | en | procedural | Prueba Go TestT5SaveRejectsMissingContentScopeOrSource en internal/app/t5_save_test.go: and writes nothing (S11).
- d-f-260 | en | procedural | Prueba Go TestT5SaveRejectsAuthorityAsInput en internal/app/t5_save_test.go: T09: authority as input is invalid_input and writes nothing (S7, S12).
- d-f-261 | en | procedural | Prueba Go TestT5SaveRejectsLaterSliceInputsNamingTheField en internal/app/t5_save_test.go: naming the field and saying it is not available yet (S11, S12).
- d-f-262 | en | procedural | Prueba Go TestT5SaveRefusesSelectedAndCitedProvenance en internal/app/t5_save_test.go: only declared (or absent) is accepted (S11, S14).
- d-f-263 | en | procedural | Prueba Go TestT5SavePreliminaryAndMissingFields en internal/app/t5_save_test.go: of the expected fields and the optional confidence follow §15 (S6, S11).
- d-f-264 | en | procedural | Prueba Go TestT5SaveWithoutConfidenceReportsEmptyEntitiesAndEvidence en internal/app/t5_save_test.go: missing_fields empty and empty_fields reports entities and
- d-f-265 | en | procedural | Prueba Go TestT5SaveDefaultsValidFromToCreatedAt en internal/app/t5_save_test.go: (S10).
- d-f-266 | en | procedural | Prueba Go TestT5SaveIdempotency en internal/app/t5_save_test.go: request with the same key without writing (S11, S12).
- d-f-267 | en | procedural | Prueba Go TestT5RejectedWriteStoresNoKeyAndRetries en internal/app/t5_save_test.go: evaluated again; and the stored fingerprint never hashes a secret value.
- d-f-268 | en | procedural | Prueba Go TestT5FingerprintIsComputedOverFilteredRequest en internal/app/t5_save_test.go: first result rather than idempotency_conflict.
- d-f-269 | en | procedural | Prueba Go TestT5SecretInContentIsMarkedAndOnlySecretIsRejected en internal/app/t5_save_test.go: left is secret_rejected (S8).
- d-f-270 | en | procedural | Prueba Go TestT5SecretFilterCoversEveryFreeTextField en internal/app/t5_save_test.go: relevance, source, scope_component and entity name and kind (S8).
- d-f-271 | en | procedural | Prueba Go TestT5FieldThatLosesItsMeaningCountsAsMissing en internal/app/t5_save_test.go: counts as missing, so the memory is preliminary (S6, S8).
- d-f-272 | en | procedural | Prueba Go TestT5SecretInIdempotencyKeyIsInvalidInput en internal/app/t5_save_test.go: and the key is not stored.
- d-f-273 | en | procedural | Prueba Go TestT5EntitiesAreReusedCreatedOnceAndLinked en internal/app/t5_save_test.go: second memory about the same entity reuses it.
- d-f-274 | en | procedural | Prueba Go TestT5EntitiesBelongToVersionOne en internal/app/t5_save_test.go: links them.
- d-f-275 | en | procedural | Prueba Go TestT5SaveDecisionConfirmation en internal/app/t5_save_test.go: case in E1; a non-decision is not_applicable (D2 keeps cases absent).
- d-f-276 | en | procedural | Prueba Go TestT5SaveVerifiedFactIsLoweredInE1 en internal/app/t5_save_test.go: is stored as inference and the answer declares the lowering.
- d-f-277 | en | procedural | Prueba Go TestT6UpdateEntitiesOnlyCreatesVersionWithChangedEntities en internal/app/t6_trace_test.go: entity set.
- d-f-278 | en | procedural | Prueba Go TestT6UpdateChangedFieldsTable en internal/app/t6_trace_test.go: and scope_component are compared too, so no change is invisible.
- d-f-279 | en | procedural | Prueba Go TestT6HistoryNamesProvenanceAndTopicKeyWhenVersionsDiffer en internal/app/t6_trace_test.go: comparison covers every versioned field.
- d-f-280 | en | procedural | Prueba Go TestT6UpdateCompletesPreliminaryMemory en internal/app/t6_update_test.go: memory makes it active and empties missing_fields; the result reports it.
- d-f-281 | en | procedural | Prueba Go TestT6UpdateKeepsPreviousVersionUnchanged en internal/app/t6_update_test.go: history shows both versions with their changed fields.
- d-f-282 | en | procedural | Prueba Go TestT6UpdateExpectedVersionConflict en internal/app/t6_update_test.go: the current number in the data, nothing written and no key stored.
- d-f-283 | en | procedural | Prueba Go TestT99UpdateRetryAfterVersionConflictWithSameKeyIsEvaluatedAfresh en internal/app/t6_update_test.go: rejected attempt stored no key and changed nothi
- d-f-284 | en | procedural | Prueba Go TestT6ConcurrentUpdatesWithSameExpectedVersionOneWins en internal/app/t6_update_test.go: Two concurrent updates with the same expected version: exactl
- d-f-285 | en | procedural | Prueba Go TestT6UpdateAbsentKeepsAndPointersClear en internal/app/t6_update_test.go: cleared with pointers; content and source cannot be cleared.
- d-f-286 | en | procedural | Prueba Go TestT6UpdateWithNothingChangedReturnsUnchangedVersion en internal/app/t6_update_test.go: stored so the retry answers the same.
- d-f-287 | en | procedural | Prueba Go TestT6UpdateEntitySetOfEachVersion en internal/app/t6_update_test.go: untouched.
- d-f-288 | en | procedural | Prueba Go TestT6UpdateComputesAuthorityAndDecisionConfirmation en internal/app/t6_update_test.go: memory that stops being a decision becomes not_applicable.
- d-f-289 | en | procedural | Prueba Go TestT6UpdateFiltersAndRejectsSecrets en internal/app/t6_update_test.go: secret_rejected, and a field that loses its meaning counts as absent.
- d-f-290 | en | procedural | Prueba Go TestT6UpdateRejectsOutOfScopeInputs en internal/app/t6_update_test.go: forbidden; a missing key or memory is refused.
- d-f-291 | en | procedural | Prueba Go TestT6UpdateFailureAtEachWriteStepLeavesNothing en internal/app/t6_update_test.go: failure is injected through the port over the real SQLite store.
- d-f-292 | en | procedural | Prueba Go TestT7SecretValueNeverEntersTheTextIndex en internal/app/t7_index_test.go: search for its value.
- d-f-293 | en | procedural | Prueba Go TestT7StoredNormalizedContentFollowsTheSpecification en internal/app/t7_index_test.go: collapsed whitespace, lowercase and NFC (S1).
- d-f-294 | en | procedural | Prueba Go TestT7TopicKeyNormalizationReachesStorage en internal/app/t7_index_test.go: other spelling finds it (T118).
- d-f-295 | en | procedural | Prueba Go TestT12bSearchReturnsBriefIndexAndPreliminaryLabel en internal/app/t7_search_test.go: The kernel returns data, never prose.
- d-f-296 | en | procedural | Prueba Go TestT31T32SearchComputesValidityAtQueryTime en internal/app/t7_search_test.go: time.
- d-f-297 | en | procedural | Prueba Go TestSearchExcludesSupersededAndFiltersByStatus en internal/app/t7_search_test.go: returned; a status_filter narrows the result.
- d-f-298 | en | procedural | Prueba Go TestT43SearchIsolatesProjectsAndAppliesScopeFilter en internal/app/t7_search_test.go: according to scope_filter.
- d-f-299 | en | procedural | Prueba Go TestT41T42SearchMatchesAccentsInBothLanguagesAndCodeIdentifiers en internal/app/t7_search_test.go: through its use case; T42: an exact code identifier
- d-f-300 | en | procedural | Prueba Go TestT74IncludeProposalsIsAcceptedAndInert en internal/app/t7_search_test.go: appears without it, and asking for proposals still returns the same memor
- d-f-301 | en | procedural | Prueba Go TestT120SearchFiltersByTopicKeyAndShowsIt en internal/app/t7_search_test.go: the brief index shows the key.
- d-f-302 | en | procedural | Prueba Go TestSearchLimitSemantics en internal/app/t7_search_test.go: invalid_input on limit.
- d-f-303 | en | procedural | Prueba Go TestSearchValidatesInputsAndActor en internal/app/t7_search_test.go: enforced the same way as the other use cases.
- d-f-304 | en | procedural | Prueba Go TestT14bSearchNeverRevealsASecretValue en internal/app/t7_search_test.go: value cannot be found by searching for it; the other words still find it.
- d-f-305 | en | procedural | Prueba Go TestT33SaveExactDuplicateAnswersDuplicateOfAndWritesNoMemory en internal/app/t8_duplicates_topic_test.go: part of T33 arrives with E3.
- d-f-306 | en | procedural | Prueba Go TestT57SaveIsNotDuplicateOfAnExpiredMemory en internal/app/t8_duplicates_topic_test.go: and the expired memory is left untouched.
- d-f-307 | en | procedural | Prueba Go TestT33SaveIsNotDuplicateAcrossTypeComponentOrProject en internal/app/t8_duplicates_topic_test.go: reveals the other project's memory (S1).
- d-f-308 | en | procedural | Prueba Go TestT34SaveSimilarMemoryIsReturnedAsCandidateAndNeverMerged en internal/app/t8_duplicates_topic_test.go: entry of §12 and is never merged (S6).
- d-f-309 | en | procedural | Prueba Go TestT34CandidatesStayInProjectOrGlobal en internal/app/t8_duplicates_topic_test.go: project's similar memory is never revealed.
- d-f-310 | en | procedural | Prueba Go TestT112SaveWithExistingTopicKeyReturnsTopicMatches en internal/app/t8_duplicates_topic_test.go: memory and it is not modified (S2).
- d-f-311 | en | procedural | Prueba Go TestT113SaveWithTopicKeyOfAnotherProjectRevealsNothing en internal/app/t8_duplicates_topic_test.go: topic_matches and reveals nothing of that project 
- d-f-312 | en | procedural | Prueba Go TestT115TopicKeyThatMatchesNothingOrIsDegenerate en internal/app/t8_duplicates_topic_test.go: topic_key and writes nothing (D-E2-8c).
- d-f-313 | en | procedural | Prueba Go TestT116SaveWithoutTopicKeyIsActiveWithNoTopicMatches en internal/app/t8_duplicates_topic_test.go: preliminary and opens no case or signal (S2).
- d-f-314 | en | procedural | Prueba Go TestT119TopicKeySecretIsMarkedAndNeverStored en internal/app/t8_duplicates_topic_test.go: reports field and kind, and the value is never stored (S2, §
- d-f-315 | en | procedural | Prueba Go TestT122UpdateChangesTopicKeyWithNewVersionAndHistory en internal/app/t8_duplicates_topic_test.go: current key (S2).
- d-f-316 | en | procedural | Prueba Go TestT140UpdateChangingTopicKeyReturnsTopicMatches en internal/app/t8_duplicates_topic_test.go: the new key (S2).
- d-f-317 | en | procedural | Prueba Go TestUpdateThatMakesAMemoryExactDuplicateSurfacesDuplicateOf en internal/app/t8_duplicates_topic_test.go: create a duplicate (the mechanical duplicate 
- d-f-318 | en | procedural | Prueba Go TestUpdateTopicKeyIsFilteredAndValidated en internal/app/t8_duplicates_topic_test.go: degenerate key is invalid_input, and an update refused for it wr
- d-f-319 | en | procedural | Prueba Go TestUpdateContentVaryingOnlyCaseAndWhitespaceIsNotItsOwnDuplicate en internal/app/t8_update_self_duplicate_test.go: and the update still writes its ne
- d-f-320 | en | procedural | Prueba Go TestUpdateReportsTheOtherExactDuplicateNeverItself en internal/app/t8_update_self_duplicate_test.go: the memory being updated, whichever id is smaller
- d-f-321 | en | procedural | Prueba Go TestActorRejectsMissingMandatoryField en internal/domain/actor_test.go: TestActorRejectsMissingMandatoryField
- d-f-322 | en | procedural | Prueba Go TestActorAcceptsEachKindWithItsMandatoryFields en internal/domain/actor_test.go: TestActorAcceptsEachKindWithItsMandatoryFields
- d-f-323 | en | procedural | Prueba Go TestAdmitAbsentLaterInputs en internal/domain/admission_test.go: cannot justify.
- d-f-324 | en | procedural | Prueba Go TestAdmitAbsentLaterInputsRejectsNonEmpty en internal/domain/admission_test.go: TestAdmitAbsentLaterInputsRejectsNonEmpty
- d-f-325 | en | procedural | Prueba Go TestEffectiveProvenanceAndAuthorityForEveryRow en internal/domain/authority_test.go: version, never accepted as input.
- d-f-326 | en | procedural | Prueba Go TestCaseAndRelationVocabularyLiterals en internal/domain/cases_test.go: value cannot slip in.
- d-f-327 | en | procedural | Prueba Go TestCaseCauseAndResolutionBelongToTheirKind en internal/domain/cases_test.go: A cause belongs to exactly one case kind, and so does a resolution (§3).
- d-f-328 | en | procedural | Prueba Go TestEvidenceKindOriginPairs en internal/domain/cases_test.go: The origin a core assigns depends on the evidence kind (§6, D-E3-4).
- d-f-329 | en | procedural | Prueba Go TestCompletenessMissingFields en internal/domain/completeness_test.go: TestCompletenessMissingFields
- d-f-330 | en | procedural | Prueba Go TestCompletenessResultSlicesAreIndependent en internal/domain/completeness_test.go: TestCompletenessResultSlicesAreIndependent
- d-f-331 | en | procedural | Prueba Go TestInitialDecisionConfirmation en internal/domain/decision_test.go: TestInitialDecisionConfirmation
- d-f-332 | en | procedural | Prueba Go TestNormalizeNameForEntityUniqueness en internal/domain/entity_test.go: TestNormalizeNameForEntityUniqueness
- d-f-333 | es | procedural | Prueba Go TestNormalizeNameAppliesUnicodeNFC en internal/domain/entity_test.go: key, otherwise two typings of "sesión" make two entities.
- d-f-334 | en | procedural | Prueba Go TestNewEntityBuildsNormalizedValue en internal/domain/entity_test.go: TestNewEntityBuildsNormalizedValue
- d-f-335 | en | procedural | Prueba Go TestNewEntityCreationInstantIsUTC en internal/domain/entity_test.go: zones who name the same instant build the same value.
- d-f-336 | en | procedural | Prueba Go TestNewEntityRejectsMissingParts en internal/domain/entity_test.go: TestNewEntityRejectsMissingParts
- d-f-337 | en | procedural | Prueba Go TestZeroEntityIsRecognisableAndRefused en internal/domain/entity_test.go: TestZeroEntityIsRecognisableAndRefused
- d-f-338 | en | procedural | Prueba Go TestEntityValidateRechecksProjectAndCreatedAt en internal/domain/entity_test.go: that did not come from NewEntity.
- d-f-339 | en | procedural | Prueba Go TestEntityWithIDReturnsCopy en internal/domain/entity_test.go: TestEntityWithIDReturnsCopy
- d-f-340 | en | procedural | Prueba Go TestLowerEpistemicStatus en internal/domain/epistemic_test.go: lowered and the response declares it in epistemic_status_lowered.
- d-f-341 | en | procedural | Prueba Go TestErrorCarriesStableCodeFieldAndData en internal/domain/errors_test.go: carries nothing a client could show to a user without translating it first.
- d-f-342 | en | procedural | Prueba Go TestErrorDataTravelsWithTheError en internal/domain/errors_test.go: TestErrorDataTravelsWithTheError
- d-f-343 | en | procedural | Prueba Go TestErrorIsWrappedAndMatchedByCodeAndSentinel en internal/domain/errors_test.go: TestErrorIsWrappedAndMatchedByCodeAndSentinel
- d-f-344 | en | procedural | Prueba Go TestEveryCodeHasItsSpecificationLiteral en internal/domain/errors_test.go: The string values are the stable contract clients identify errors by (§15).
- d-f-345 | en | procedural | Prueba Go TestDomainImportsOnlyAllowedPurePackages en internal/domain/imports_test.go: test locks the explicit allow list so a new import cannot slip in.
- d-f-346 | en | procedural | Prueba Go TestPortImportsNoAdapter en internal/domain/imports_test.go: import an adapter, so the dependency points inward.
- d-f-347 | en | procedural | Prueba Go TestNormalizeContent en internal/domain/normalization_test.go: stay the same word while "sesion" is a different content.
- d-f-348 | es | procedural | Prueba Go TestNormalizeContentAppliesUnicodeNFC en internal/domain/normalization_test.go: same value, otherwise two typings of "sesión" would not be exact dupli
- d-f-349 | en | procedural | Prueba Go TestNormalizeTopicKey en internal/domain/normalization_test.go: normalise to the same key.
- d-f-350 | en | procedural | Prueba Go TestNewVersionNormalizesTopicKey en internal/domain/normalization_test.go: TestNewVersionNormalizesTopicKey
- d-f-351 | en | procedural | Prueba Go TestNewVersionWithoutTopicKeyHasNone en internal/domain/normalization_test.go: TestNewVersionWithoutTopicKeyHasNone
- d-f-352 | en | procedural | Prueba Go TestAdmitProvenanceLevelInE1 en internal/domain/provenance_test.go: are refused for every caller.
- d-f-353 | en | procedural | Prueba Go TestValidityAtTheBoundaryInstant en internal/domain/validity_test.go: TestValidityAtTheBoundaryInstant
- d-f-354 | en | procedural | Prueba Go TestValidityWithoutValidUntilIsOpenEnded en internal/domain/validity_test.go: TestValidityWithoutValidUntilIsOpenEnded
- d-f-355 | en | procedural | Prueba Go TestVocabularyLiteralsOfTheSpecification en internal/domain/value_test.go: the document and an unknown value cannot slip in.
- d-f-356 | en | procedural | Prueba Go TestValidAcceptsOnlyKnownValues en internal/domain/value_test.go: TestValidAcceptsOnlyKnownValues
- d-f-357 | en | procedural | Prueba Go TestNewVersionRejectsMissingRequiredParts en internal/domain/version_test.go: TestNewVersionRejectsMissingRequiredParts
- d-f-358 | en | procedural | Prueba Go TestNewVersionDefaultsAndNormalisation en internal/domain/version_test.go: TestNewVersionDefaultsAndNormalisation
- d-f-359 | en | procedural | Prueba Go TestVersionCopiesEveryInput en internal/domain/version_test.go: TestVersionCopiesEveryInput
- d-f-360 | en | procedural | Prueba Go TestNothingObtainedFromAccessorsChangesTheValue en internal/domain/version_test.go: TestNothingObtainedFromAccessorsChangesTheValue
- d-f-361 | en | procedural | Prueba Go TestZeroVersionIsRecognisableAndRefused en internal/domain/version_test.go: TestZeroVersionIsRecognisableAndRefused
- d-f-362 | en | procedural | Prueba Go TestVersionDerivedValues en internal/domain/version_test.go: TestVersionDerivedValues
- d-f-363 | en | procedural | Prueba Go TestCaseRecordValidate en internal/port/cases_test.go: TestCaseRecordValidate
- d-f-364 | en | procedural | Prueba Go TestCaseClosureValidate en internal/port/cases_test.go: TestCaseClosureValidate
- d-f-365 | en | procedural | Prueba Go TestRelationRecordValidate en internal/port/cases_test.go: TestRelationRecordValidate
- d-f-366 | en | procedural | Prueba Go TestEvidenceRecordValidate en internal/port/cases_test.go: TestEvidenceRecordValidate
- d-f-367 | en | procedural | Prueba Go TestPortsSatisfiedByDomainTypesOnly en internal/port/ports_test.go: TestPortsSatisfiedByDomainTypesOnly
- d-f-368 | en | procedural | Prueba Go TestSecretClassLiteralsOfTheSpecification en internal/port/ports_test.go: match the specification.
- d-f-369 | en | procedural | Prueba Go TestSecretMatchOffsetsAreBytesAndNeverOverlap en internal/port/ports_test.go: overlap, so a caller can replace them in one pass.
- d-f-370 | en | procedural | Prueba Go TestPortDeclaresNoTrustedClientPort en internal/port/ports_test.go: calls: no port may declare TrustedClientPort (decision D8).
- d-f-371 | en | procedural | Prueba Go TestProjectLocationKeyDistinguishesGitAndPath en internal/port/ports_test.go: Git common directory is shared only by locations of the same project (D9
- d-f-372 | en | procedural | Prueba Go TestProjectLocationRecordValidation en internal/port/ports_test.go: one, and both require an absolute path (D9).
- d-f-373 | en | procedural | Prueba Go TestConfirmProjectLinkRequiresProjectAndLocation en internal/port/ports_test.go: location row being confirmed, so the trace says which folder was conf
- d-f-374 | en | procedural | Prueba Go TestMemoryEntityLinkNamesTheVersion en internal/port/ports_test.go: link names the version itself, not the version that added it.
- w-001 | es | decision | Por qué la búsqueda devuelve SQLITE_BUSY si hay otra escritura abierta
- w-002 | es | observation | Subimos busytimeout a cinco segundos y ya no falla
- w-003 | en | decision | How the adapter avoids concurrent write contention
- w-004 | es | observation | Error SQLITE_BUSY al ejecutar search durante la migración
- w-005 | es | state | Valor vigente de busy_timeout en el adaptador sqlite
- w-006 | es | decision | Qué hacer si una ruta de proyecto contiene un secreto
- w-007 | es | decision | Decisión anterior: enmascarar el secreto dentro de la ruta guardada
- w-008 | en | observation | Test with a fake key inside the folder path is refused
- w-009 | es | procedural | Cómo comprobar a mano que una ruta con secreto se rechaza
- w-010 | es | decision | Tokenizador elegido para el índice de texto
- w-011 | en | semantic | Why the FTS5 tokenizer strips accents
- w-012 | es | observation | Prueba con tokenizador trigram descartada
- w-013 | en | decision | Splitting identifiers into tokens inside the FTS query
- w-014 | es | semantic | Cómo se tratan guiones y barras en la búsqueda de texto
- w-015 | es | decision | Cómo se construye la expresión MATCH que se pasa a FTS5
- w-016 | es | decision | Descarte de exigir adyacencia entre tokens de la consulta
- w-017 | en | semantic | What happens when a query contains quotes or FTS operators
- w-018 | es | observation | Una consulta en lenguaje natural con una palabra que no está da cero resultados
- w-019 | en | decision | The research OR baseline is not the product query shape
- w-020 | es | decision | Cómo se guarda la identidad de un proyecto en varias carpetas
- w-021 | es | decision | Decisión descartada: fusionar automáticamente dos clones del mismo remoto
- w-022 | en | semantic | Matching a moved directory to its earlier project
- w-023 | es | observation | Un remoto cambiado no resuelve en silencio
- w-024 | en | semantic | Why projects no longer stores path or git_common_dir columns
- w-025 | es | procedural | Cómo confirmar un vínculo de proyecto desde la terminal
- w-026 | es | semantic | De qué depende la autoridad de una versión de memoria
- w-027 | en | decision | Rejected proposal to pass authority as a save field
- w-028 | es | observation | Una decisión guardada por un agente queda no confirmada
- w-029 | en | semantic | What selected provenance means and who can produce it
- w-030 | es | decision | El cliente de confianza es una entrada del núcleo, no un puerto
- w-031 | es | decision | Regla vigente cuando no está claro si un valor es un secreto
- w-032 | es | decision | Decisión retirada: heurísticas de certeza para decidir si parece secreto
- w-033 | en | semantic | Which secret classes the detector labels
- w-034 | es | observation | Una memoria rechazada por secret_rejected no guarda clave de idempotencia
- w-035 | en | decision | Why the detector package is called secretdetect and not secrets
- w-036 | es | decision | Qué texto entra en el índice FTS5 cuando hay secretos
- w-037 | es | decision | Decisión descartada: indexar el texto original y filtrar al mostrar
- w-038 | en | semantic | Which columns memory_search indexes and which are unindexed
- w-039 | es | observation | El resultado breve de search no incluye el contenido
- w-040 | es | decision | Qué pasa si se repite save con la misma idempotency_key
- w-041 | es | observation | Comprobación de que un reintento tras error de red no duplica
- w-042 | en | semantic | Why rejected writes do not store an idempotency key
- w-043 | es | decision | Clave de idempotencia en delete y qué guarda
- w-044 | es | decision | Por qué search rechaza as_of en E2
- w-045 | es | decision | Decisión descartada: aceptar as_of en E2 y devolver la vigencia actual
- w-046 | en | semantic | Which fields create a new version on update
- w-047 | es | observation | Una versión antigua sigue visible en history aunque la memoria avance
- w-048 | es | semantic | Cuándo una memoria deja de estar vigente sin supersede
- w-049 | en | decision | expected_version is required on update, supersede and delete
- w-050 | es | decision | Qué se guarda cuando alguien declara verified_fact en E1
- w-051 | es | decision | Decisión descartada: guardar verified_fact sin rebajarlo
- w-052 | en | semantic | Allowed values of confidence and what happens when it is missing
- w-053 | es | observation | La respuesta de save informa missing_fields y empty_fields por separado
- w-054 | es | semantic | Qué condición tiene que darse para considerar duplicado exacto
- w-055 | es | decision | Un save duplicado devuelve duplicate_of y no crea memoria
- w-056 | en | observation | An update that produces its own duplicate report
- w-057 | es | decision | El caso mecánico de duplicado no abre caso en E2
- w-058 | es | decision | Qué guarda el registro de borrado y qué no guarda nunca
- w-059 | es | decision | Alternativa rechazada: borrado lógico que conserva el contenido
- w-060 | en | semantic | How delete makes the erased content unrecoverable on disk
- w-061 | en | decision | Who may erase a memory and what an agent gets
- w-062 | es | observation | physical_cleanup incomplete y su reintento
- w-063 | es | semantic | Qué pasa con la memoria anterior si se borra su reemplazo aprobado
- w-064 | es | decision | Driver de SQLite elegido y por qué
- w-065 | es | decision | Alternativa descartada: mattn/go-sqlite3 con cgo
- w-066 | en | semantic | Why every write runs inside one transaction
- w-067 | es | observation | La versión del esquema se comprueba al abrir la base
- w-068 | es | observation | Las restricciones renombradas en las migraciones de memoria_versions
- w-069 | es | decision | Filtros que se aplican antes de ordenar y cuáles no se pueden saltar
- w-070 | en | semantic | How the scope filter keeps a project search from leaking another project
- w-071 | es | decision | include_proposals se acepta aunque no haya propuestas en E2
- w-072 | es | semantic | Cómo se comporta SimilarCandidates frente a propuestas
- w-073 | es | semantic | Normalización de topic_key y su rechazo cuando queda vacío
- w-074 | es | semantic | Qué significa que dos memorias compartan topic_key
- w-075 | en | semantic | What completeness means for a preliminary memory
- w-076 | es | observation | topic_key no se guarda en deletion_marks
- w-077 | es | procedural | Cómo comprobar si dos memorias vigentes comparten tema
- w-078 | es | decision | Qué conjunto de entidades conserva cada versión
- w-079 | en | semantic | How entity names are normalised before uniqueness checks
- w-080 | es | observation | Una entidad global aprobada se ve sin reescribir memory_entities
- w-081 | es | semantic | EntityRepository.LinkEntity exige el número de versión
- w-082 | en | semantic | How the git adapter runs commands safely
- w-083 | es | semantic | Qué devuelve RemoteHint y qué credenciales no guarda
- w-084 | es | observation | Un repositorio bare no tiene worktree principal
- w-085 | es | procedural | Cómo saber si una carpeta es un worktree o un clon distinto
- w-086 | es | decision | Qué comandos de terminal existen en la etapa 1 y quién puede usarlos
- w-087 | es | semantic | Cómo se neutralizan los caracteres de control al mostrar contenido
- w-088 | en | decision | Texts live in clients, error codes in the core
- w-089 | es | observation | Un agente con acceso a esa terminal puede ejecutar el comando
- w-090 | es | semantic | Diferencia entre caso de criterio y caso mecánico
- w-091 | en | semantic | How a contradiction case is opened and who may resolve it
- w-092 | es | observation | Cómo se cerró el fallo de un caso de contradicción al borrar su memoria
- w-093 | es | semantic | Qué señales devuelve status con curate true
- w-094 | es | decision | Qué texto se vectoriza por memoria en la evaluación de modelos
- w-095 | es | decision | Alternativa descartada: vectorizar solo la pista de recuperación
- w-096 | en | observation | Why the round-1 FTS5 baseline showed zero on paraphrases
- w-097 | es | observation | Por qué el corpus de 60 memorias no discrimina entre modelos
- w-098 | es | observation | La causa de que Potion sea cien veces más lento que Blink está sin explicar
- w-099 | es | observation | Peticiones de tamaño y tiempo aceptadas para un modelo de embeddings
- w-100 | en | observation | What the round-1 size and speed table measured
- w-101 | es | decision | Por qué Qwen3 no se usó con pooling mean
- w-102 | en | semantic | How go-potion stores a model file after the first load
- w-103 | en | decision | Where go-potion caches downloaded models
- w-104 | es | semantic | Qué modelos carga go-potion v0.2.1
- w-105 | es | observation | Cómo se carga un modelo fuera de la lista de go-potion
- w-106 | en | semantic | What go-potion requires from tokenizer.json and the tensor layout
- w-107 | en | observation | A newer llama.cpp build crashed llama_init_from_model with a segfault
- w-108 | en | observation | Second batch rejected unless the KV cache is cleared
- w-109 | es | observation | Qué añade yzma a la instalación de Mnemora
- w-110 | es | semantic | Cómo se aplica la instrucción de consulta de Qwen3
- w-111 | en | observation | No single cosine cut-off separates unanswered queries in round 1
- w-112 | es | decision | Alternativa descartada: cortar resultados con coseno mayor que 0.35
- w-113 | es | observation | FTS5 devolvió cero resultados en las tres consultas sin respuesta de la ronda 1
- w-114 | en | semantic | Why FTS5 naturally returns empty on an absent topic
- w-115 | en | semantic | How reciprocal rank fusion combines two ranked lists
- w-116 | es | decision | Alternativa descartada: fusionar por puntuación normalizada
- w-117 | es | observation | La fusión RRF con la línea base de conjunción no ayudaba a las paráfrasis
- w-118 | es | decision | Idioma del código, de las pruebas y de los documentos
- w-119 | es | decision | Formato y verificaciones obligatorias antes de integrar
- w-120 | es | decision | Secretos de prueba construidos en tiempo de ejecución
- w-121 | en | semantic | Why git is never invoked through a shell
- w-122 | es | observation | La especificación se aprobó en la rama feat/core-save-and-trace
- w-123 | es | decision | Nunca hay más de dos escritores a la vez en el trabajo en paralelo
- w-124 | en | semantic | Why the specification is authoritative over decisions in tasks
- w-125 | mixed | semantic | Qué hace SaveMemory y qué devuelve
- w-126 | es | observation | save rechaza con invalid_input si falta content, scope o source
- w-127 | en | semantic | What NormalizeContent does to memory content before duplicate checks
- w-128 | mixed | procedural | Cómo guardar una memoria desde un agente y ver el resultado
- w-129 | es | semantic | Qué hace el filtro de secretos con la respuesta de save
- w-130 | mixed | semantic | Cómo funciona buildFTSExpression dentro de internal/adapter/sqlite/search.go
- w-131 | es | semantic | Qué devuelve SearchText y cómo filtra
- w-132 | mixed | observation | La rama ScopeFilterProject de searchText necesitaba ligar m.project_id
- w-133 | en | semantic | What SearchResultEntry contains
- w-134 | mixed | procedural | Cómo probar que la búsqueda no filtra después del ranking
- w-135 | mixed | semantic | Qué hace ExactDuplicate en el adaptador SQLite
- w-136 | en | observation | ExactDuplicate did not validate MemoryType before E2T3
- w-137 | mixed | semantic | Qué hace NormalizeTopicKey y cuándo search devuelve invalid_input
- w-138 | es | observation | El duplicado se comprueba contra la versión vigente en el instante actual
- w-139 | mixed | semantic | Qué hace EffectiveAuthority en el dominio
- w-140 | en | semantic | What ValidateVersionInput rejects
- w-141 | mixed | semantic | Qué devuelve EvaluateCompleteness y qué campos espera
- w-142 | es | observation | Un memory_type desconocido es invalid_input y no un valor libre
- w-143 | mixed | semantic | Qué hace NormalizeContent y dónde se usa
- w-144 | mixed | semantic | Qué hace detector.go en internal/adapter/secretdetect
- w-145 | en | semantic | What acceptsAttachedValue, acceptsProseValue and acceptsXMLValue decide
- w-146 | mixed | observation | Por qué el paquete se llama secretdetect y no secrets
- w-147 | es | procedural | Cómo añadir una clase nueva al detector de secretos
- w-148 | mixed | semantic | Qué hace ProjectLocationByCommonDir
- w-149 | mixed | semantic | Qué hace AddProjectLocation y qué guarda en user_confirmations
- w-150 | en | observation | Why RelinkProject was removed
- w-151 | es | semantic | Qué devuelve status con path
- w-152 | mixed | semantic | Qué hace DeleteMemory en una sola transacción
- w-153 | en | semantic | What deletion_marks never stores
- w-154 | es | observation | La limpieza física usa secure_delete, truncado del WAL y VACUUM
- w-155 | mixed | semantic | Qué devuelve pending y qué campos lleva cada caso
- w-156 | en | semantic | What resolve accepts and which resolution values exist
- w-157 | mixed | observation | Un caso de contradicción no podía cerrarse al borrar su memoria
- w-158 | es | observation | Un save con relaciones no vacías devolvía invalid_input y el test esperaba otra cosa
- w-159 | en | observation | The search for a topic_key that normalises to empty returned all rows
- w-160 | es | observation | Una búsqueda de proyecto con ProjectID vacío devolvía memorias de otros proyectos
- w-161 | en | observation | update could report a memory as a duplicate of itself
- w-162 | es | observation | El índice de texto se alimentaba con el contenido antes del filtro de secretos
- w-163 | en | observation | A contradiction case could not be closed when its memory was deleted
- w-164 | es | observation | Una versión antigua con valid_until igual a valid_from se aceptaba
- w-165 | en | observation | go-potion rewrote the model file and the published SHA-256 stopped matching
- w-166 | es | observation | La prueba de duplicado de save no guardaba la clave de idempotencia
- w-167 | en | observation | An update with expected_version older than the current one wrote a new version
- w-168 | es | observation | Un caso mecánico abierto impedía abrir otro de la misma causa
- w-169 | en | observation | Search returned a superseded memory as a candidate for similarity
- w-170 | es | procedural | Cómo revisar los casos pendientes desde la terminal
- w-171 | en | procedural | How to add a new memory type value
- w-172 | es | procedural | Cómo se ejecutan las pruebas del módulo del harness de embeddings
- w-173 | en | procedural | How to verify the published hashes of a downloaded model
- w-174 | es | procedural | Cómo confirmar un duplicado exacto de una decisión
- w-175 | en | procedural | How to run a single specification test through the use cases
- w-176 | es | observation | La revisión independiente se reserva para las zonas delicadas
- w-177 | es | observation | E2 se cerró con 30 pruebas de la especificación cubiertas
- w-178 | en | observation | E3 runs in five parallel stages with at most two writers
- w-179 | es | observation | La auditoría de pruebas de E1 y E2 dio 42 de 49 cubiertas
- w-180 | en | observation | The review of E3T8a left five test warnings carried to E3T8b
- w-181 | es | observation | La revisión de E3T1 dejó dos avisos sin bloquear
- w-182 | mixed | observation | Cuando save devuelve duplicate_of conviene mirar la versión vigente
- w-183 | mixed | semantic | Qué pasa con el WAL si el proceso muere a mitad de una escritura
- w-184 | mixed | observation | El campo scope_component vive en la versión y su espejo en memories
- w-185 | mixed | semantic | Qué es el match_token que devuelve status con possible_match
- w-186 | mixed | procedural | Cómo comprobar si una memoria tiene una propuesta abierta
- w-187 | mixed | observation | El índice memory_search se limpia cuando delete borra una memoria
- w-188 | mixed | semantic | Qué significa preliminary en una memoria de tipo decision
- w-189 | mixed | observation | El busy_timeout del adaptador y el timeout de git son distintos
- w-190 | mixed | semantic | Qué hace el puerto RepositoryInspector
- w-191 | mixed | procedural | Cómo borrar una memoria con delete desde la terminal
- w-192 | es | observation | Al probar la migración con una base real tardó más de lo esperado
- w-193 | en | observation | Running go test ./... with the race detector is slower but clean
- w-194 | es | observation | Un agente intentó pasar scope global y quedó en project con un caso abierto
- w-195 | en | observation | Adding evidence to an existing memory does not create a version
- w-196 | es | observation | Las pruebas usan una base SQLite real en t.TempDir
- w-197 | en | observation | A failed save with secret_rejected left no idempotency key behind
- w-198 | es | observation | El caso de uso search tiene límite por omisión 20 y máximo 100
- w-199 | en | observation | Search does not return a content field, so a client must call get
- w-200 | es | observation | Un topic_key compartido por varias memorias vigentes es una señal, no un caso
- w-201 | en | observation | Why the specification has both a port and a trusted entry point
- w-202 | es | observation | Los textos de error no se guardan en el núcleo
- w-203 | en | observation | The entity normalisation dependency is only allowed for NFC
- w-204 | es | observation | Un clon con el mismo remoto no se vincula hasta que alguien confirma
- w-205 | en | observation | Why an empty project id must return zero rows and not all rows
- w-206 | es | observation | La propuesta de reemplazo de una memoria borrada nunca da validez a la anterior
- w-207 | en | observation | A mechanical case closes itself only when the cause is gone
- w-208 | es | observation | El motivo de una contradicción pasa el filtro de secretos
- w-209 | en | observation | Idempotency keys of other operations are deleted with the memory
- w-210 | es | observation | Las pruebas de aislamiento de proyecto se añadieron tras la revisión de E2T1
- w-211 | en | observation | The harness module is separate so the repository build is unaffected

## Detalle por consulta

### es-p01 — paráfrasis — dev — grupo: fts-expression — idioma: es
CONSULTA: por qué la búsqueda se queda vacía si la frase trae una palabra que no aparece en ninguna nota
ESPERADAS POR EL REDACTOR:
- w-018 [es/observation] contenido:
    Con la conjunción de tokens, cualquier paráfrasis que incluya una palabra ausente de la memoria
    exige todos los términos y devuelve lista vacía. Es la causa del recall 0.00 de la línea base en
    paráfrasis de la ronda 1.
- w-096 [en/observation] contenido:
    Mnemora's FTS5 query is a conjunction of every quoted token, so a natural-language paraphrase with
    one absent word returns nothing: recall@5 was 0.00 in Spanish and 0.00 in English. Criterion (a)
    therefore passed trivially and round 2 adds fair OR-bm25 baselines.

### es-p02 — paráfrasis — test — grupo: wal-lock — idioma: es
CONSULTA: consejo vigente para que dos procesos no se pisen al escribir en la base
ESPERADAS POR EL REDACTOR:
- w-001 [es/decision] contenido:
    El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura
    mantiene el lock más que el timeout, la búsqueda por texto falla con SQLITE_BUSY. Decisión: un solo
    proceso dueño de la base y transacciones cortas; nunca subir el timeout para tapar el error.
- w-003 [en/decision] contenido:
    SQLite WAL keeps readers from blocking writers, but two writers still serialize. The adapter keeps
    busy_timeout at 1000 ms and expects a single owning process; transacciones cortas keep the lock
    window under the timeout. An earlier experiment with a 5 s timeout was reverted.

### es-p03 — paráfrasis — test — grupo: wal-lock — idioma: es
CONSULTA: valor que tiene ahora el tiempo de espera de bloqueo de SQLite
ESPERADAS POR EL REDACTOR:
- w-005 [es/state] contenido:
    busy_timeout = 1000 ms, journal_mode = WAL, foreign_keys = on. Cualquier otro valor en una propuesta
    debe justificarse y probarse con la prueba de aislamiento de escrituras.

### es-p04 — paráfrasis — dev — grupo: secret-path — idioma: es
CONSULTA: una carpeta de trabajo cuyo nombre incluye una clave: qué hace Mnemora con ella
ESPERADAS POR EL REDACTOR:
- w-006 [es/decision] contenido:
    Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la
    ruta resuelta, en el common dir de Git o en el remoto normalizado, save/status/confirm_project_link
    rechazan con invalid_input sobre path y los marcadores en secret_markers, sin escribir nada.
- w-009 [es/procedural] contenido:
    Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer
    invalid_input sobre path, secret_markers con la clase detectada y ningún texto con el valor. La base
    queda sin filas nuevas.
- d-d13 [en/decision] contenido:
    A path is identity, so it is never stored or compared masked. If the filter finds a secret in the
    resolved path, the Git common directory, the normalised remote hint or the worktree path, `save`
    with that path, `status` with it and `confirm_project_link` refuse with `invalid_input` on `path`
    and the markers in `secret_markers` of the data, never the value; nothing is written. Masking a path
    would resolve two unrelated folders with different secrets to the same project.

### es-p05 — paráfrasis — test — grupo: fts-tokenizer — idioma: es
CONSULTA: por qué buscar sin tildes encuentra igualmente las notas escritas con tilde
ESPERADAS POR EL REDACTOR:
- w-011 [en/semantic] contenido:
    unicode61 remove_diacritics 2 removes diacritics up to level 2, so 'memoria descripcion' matches
    'memoría descripción' without a normalized column. It handles both Spanish and English through the
    same index.
- w-010 [es/decision] contenido:
    El tokenizador base del índice FTS5 es unicode61 con remove_diacritics 2: encuentra en español e
    inglés sin distinguir acentos. La separación de identificadores está evaluada en E2T2 y no se activó
    en ese corte.
- w-014 [es/semantic] contenido:
    unicode61 separa por guiones, barras y guiones bajos: 'topic-key' y 'topic_key' producen los tokens
    'topic' y 'key'. Los tokens se citan siempre para que la sintaxis de FTS no se rompa.

### es-p06 — paráfrasis — test — grupo: delete — idioma: es
CONSULTA: qué queda registrado después de un borrado definitivo y qué desaparece para siempre
ESPERADAS POR EL REDACTOR:
- w-058 [es/decision] contenido:
    deletion_marks conserva memory_id, tipo, ámbito, proyecto, fechas, autoridad, versión y motivo
    opcional. Nunca guarda contenido, retrieval_cue, evidencia, entidades, topic_key ni huellas: el
    borrado definitivo debe hacerlos irrecuperables.
- d-s-049 [es/semantic] contenido:
    `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`,
    `created_at`, `created_by_actor_kind`, `created_by_person_id`, `created_by_agent_id`,
    `created_by_device_id`, `last_status`, `provenance_level`, `authority`, `version_count`,
    `valid_from`, `valid_until`, `replaced_memory_ids`, `replacing_memory_ids`, `deleted_at`,
    `deleted_by_person_id`, `deleted_by_device_id`, `reason` opcional — **Registro permanente de
    borrado.** Sin contenido, pista de recuperación, texto de evidencia, nombres de entidades ni
    huellas: el borrado definitivo debe hacerlos irrecuperables (§14). El `reason` opcional pasa el
    filtro de secretos y no debe repetir el contenido. Una sola marca por memoria. Impide reutilizar el
    identificador. Ninguna operación de esta etapa la elimina. (sección «3. Modelo de datos (C3)» de
    docs/especificacion-nucleo.md)

### es-p07 — paráfrasis — dev — grupo: authority — idioma: es
CONSULTA: quién calcula el nivel de confianza de una nota y si un asistente puede declarárselo solo
ESPERADAS POR EL REDACTOR:
- w-026 [es/semantic] contenido:
    authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una
    decisión confirmada por el usuario y el ámbito. Un agente nunca puede subirse la autoridad; la
    calcula el núcleo en SaveVersion.
- d-s-060 [es/semantic] contenido:
    `authority` — Derivado — Se calcula de la versión y sus confirmaciones (§5); no se almacena como
    entrada (sección «3. Modelo de datos (C3)» de docs/especificacion-nucleo.md)

### es-p08 — paráfrasis — test — grupo: authority — idioma: es
CONSULTA: una nota que dice ser un hecho comprobado pero no trae prueba: qué se guarda realmente
ESPERADAS POR EL REDACTOR:
- w-050 [es/decision] contenido:
    D3: verified_fact no se puede probar en E1, así que por especificación se guarda como inference y la
    respuesta lo informa en epistemic_status_lowered. El valor declarado no se pierde en silencio.
- w-051 [es/decision] contenido:
    Alternativa considerada: aceptar verified_fact tal cual en E1. Se rechazó porque ninguna prueba de
    procedencia existe todavía en E1; se rebaja a inference y se informa epistemic_status_lowered.
- d-d03 [en/decision] contenido:
    `epistemic_status='verified_fact'` cannot be proved in E1, so by the specification it is stored as
    `inference` and reported in `epistemic_status_lowered`.

### es-p09 — paráfrasis — test — grupo: epistemic — idioma: es
CONSULTA: nota antigua cuando se cambia solo añadiendo una prueba nueva
ESPERADAS POR EL REDACTOR:
- w-046 [en/semantic] contenido:
    update inserts a new version and advances current_version when content, retrieval_cue, relevance,
    memory_type, source, epistemic_status, provenance_level, valid_from, valid_until, topic_key or
    scope_component change. Adding evidence, entities or relationships does not create a version.
- w-195 [en/observation] contenido:
    Evidence rows carry added_at_version equal to the current version; current_version and the
    confirmation of that version do not change. That is why T33b can add evidence to a duplicate without
    a new version.
- d-t80 [es/semantic] contenido:
    La prueba T80 (C5, C6) cubre: Agente añade evidencia a una decisión confirmada Su resultado
    observable es: Sin versión nueva (`current_version` igual); la confirmación de la versión se
    conserva; `verified_fact` reevaluado según §6; `authority` igual

### es-p10 — paráfrasis — dev — grupo: no-answer — idioma: es
CONSULTA: por qué no basta con cortar los resultados por parecido cuando una pregunta no tiene respuesta
ESPERADAS POR EL REDACTOR:
- w-111 [en/observation] contenido:
    Every round-1 model scored some no-answer query above its lowest answered top score: potion 0.389,
    blink 0.293, qwen3 0.363. So a plain similarity threshold cannot decide that nothing is relevant;
    the decision has to come from ranking and fusion.
- w-112 [es/decision] contenido:
    Se propuso devolver vacío cuando el mejor coseno fuera menor que 0.35. Se rechazó tras la ronda 1:
    hay consultas respondidas con coseno 0.207 y consultas sin respuesta con 0.389 en el mismo modelo,
    así que el umbral no separa.

### es-p11 — paráfrasis — test — grupo: rrf — idioma: es
CONSULTA: cómo se combinan dos listas ordenadas de resultados sin usar sus puntuaciones
ESPERADAS POR EL REDACTOR:
- w-115 [en/semantic] contenido:
    RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id.
    In the round-1 harness the routes were the FTS5 baseline and the model alone; round 2 fuses a model
    with the OR-bm25 baseline.
- w-117 [es/observation] contenido:
    En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba
    pasar el ranking del modelo. Con una línea base OR justa la fusión sí puede aportar coincidencias
    léxicas en identificadores.

### es-p12 — paráfrasis — test — grupo: project-locations — idioma: es
CONSULTA: reconocer un directorio que se movió de sitio dentro del mismo proyecto
ESPERADAS POR EL REDACTOR:
- w-022 [en/semantic] contenido:
    A directory moved on disk is detected because its git common dir still points at the same place.
    Mnemora matches the location by ProjectLocationByCommonDir and keeps the memories of the project,
    even though the path changed.
- w-085 [es/procedural] contenido:
    CommonDir apunta al directorio común de Git; dos carpetas con el mismo CommonDir son el mismo
    repositorio (worktrees o carpeta movida). Un clon nuevo tiene otro CommonDir y se empareja por
    remote_hint como possible_match.
- d-c-kind [en/semantic] contenido:
    Kind reports how the folder is identified: by its Git common directory when it belongs to a
    repository, by its absolute path otherwise (§8). Defined in internal/app/project.go as func Kind.

### es-p13 — paráfrasis — dev — grupo: secret-filter — idioma: es
CONSULTA: qué se hace con el valor que va después de la palabra token cuando no está claro si es secreto
ESPERADAS POR EL REDACTOR:
- w-031 [es/decision] contenido:
    D11, ocultar ante la duda: tras una etiqueta de credencial con asignación se oculta el valor entero
    salvo que esté en una lista corta de formas inocentes. Puede taparse una palabra inocente; se
    prefiere a guardar un secreto.

### es-p14 — paráfrasis — test — grupo: entities — idioma: es
CONSULTA: al corregir una nota, qué pasa con las entidades que tenía en la versión anterior
ESPERADAS POR EL REDACTOR:
- w-078 [es/decision] contenido:
    D12: memory_entities es memory_id, version_number, entity_id y guarda el conjunto completo de cada
    versión. Al insertar una versión nueva se inserta su conjunto entero y solo se enlazan las que
    permanecen; las versiones anteriores conservan el suyo intacto.
- w-081 [es/semantic] contenido:
    LinkEntity y EntitiesOfVersion reciben el número de versión: una entidad enlazada a la versión 1 no
    aparece en la versión 2 salvo que se enlace también. EvaluateCompleteness mira el conjunto completo
    de la versión.

### es-p15 — paráfrasis — test — grupo: terminal — idioma: es
CONSULTA: cómo evitar que el texto de una nota ejecute comandos raros al mostrarse en pantalla
ESPERADAS POR EL REDACTOR:
- w-087 [es/semantic] contenido:
    Antes de mostrar contenido en la terminal, los caracteres de control se escapan o sustituyen por su
    representación visible para que una memoria no pueda alterar la terminal ni escribir secuencias de
    control. Se prueba en neutralize_test.go.

### es-p16 — paráfrasis — dev — grupo: storage — idioma: es
CONSULTA: código que no puede ejecutarse en la máquina donde se instala Mnemora
ESPERADAS POR EL REDACTOR:
- w-064 [es/decision] contenido:
    El driver es modernc.org/sqlite v1.64.0, puro Go sin cgo, con FTS5 disponible. Se eligió frente a
    otros tras comprobar licencia, FTS5 y los pragmas necesarios; el módulo de Mnemora no usa cgo en
    ninguna parte.
- w-065 [es/decision] contenido:
    Se descartó el driver con cgo porque Mnemora se distribuye como un único binario Go sin cgo y sin
    compilador C en la instalación. modernc.org/sqlite cubre FTS5 y los pragmas, y está fijado en
    go.mod.

### es-p17 — paráfrasis — test — grupo: duplicate — idioma: es
CONSULTA: cuándo dos notas distintas cuentan como la misma nota repetida
ESPERADAS POR EL REDACTOR:
- w-054 [es/semantic] contenido:
    Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del
    mismo proyecto o entre memorias globales, y solo contra memorias vigentes en el instante actual. La
    búsqueda no lee nunca otra memoria de otro proyecto.

### es-p18 — paráfrasis — test — grupo: delete — idioma: es
CONSULTA: el usuario borra la nota que había sustituido a otra: qué pasa con la sustituida
ESPERADAS POR EL REDACTOR:
- w-063 [es/semantic] contenido:
    Si la memoria borrada era el reemplazo aplicado de otra que sigue superseded, la anterior no vuelve
    a ser vigente y se abre un caso succession deletion_succession que solo el usuario resuelve:
    approved la restaura, rejected la deja superseded.

### es-p19 — paráfrasis — dev — grupo: cases — idioma: es
CONSULTA: avisos que se cierran solos cuando desaparece la causa y avisos que solo cierra el usuario
ESPERADAS POR EL REDACTOR:
- w-090 [es/semantic] contenido:
    Los casos de criterio (contradiction, approval, succession) nunca se cierran solos salvo dos
    excepciones registradas; los mecánicos (duplicate, broken_reference, entity_missing,
    incomplete_memory) se cierran solos con resolution cause_gone y actor_kind mnemora.
- w-207 [en/observation] contenido:
    Resolution cause_gone with actor_kind mnemora; a client cannot resolve a mechanical case. Criterion
    cases (contradiction, approval, succession) never close automatically except the two logged
    exceptions.

### es-p20 — paráfrasis — test — grupo: emb-round1 — idioma: es
CONSULTA: cuánto ocupa y cuánto tarda en la tarjeta cada modelo de vectores probado
ESPERADAS POR EL REDACTOR:
- w-100 [en/observation] contenido:
    On the i5-4200M CPU: blink-multilingual-64M 268 MB, load 0.95 s, RSS 140 MB, p50 0.07 ms; potion-
    multilingual-128M 531 MB, load 1.2 s, RSS 181 MB, p50 6.9 ms; Qwen3-Embedding-0.6B Q8_0 639 MB, RSS
    956 MB, p50 1080 ms, p95 1425 ms.

### es-p21 — paráfrasis — test — grupo: storage — idioma: es
CONSULTA: por qué cada escritura va metida en una sola transacción
ESPERADAS POR EL REDACTOR:
- w-066 [en/semantic] contenido:
    Each write operation occupies one atomic transaction: all rows or none. A rejected write leaves the
    store unchanged, which tests assert by reading back the memory count and version after
    invalid_input, version_conflict or secret_rejected.

### es-p22 — paráfrasis — dev — grupo: as-of — idioma: es
CONSULTA: cuándo una memoria deja de usarse porque se pasó su fecha límite
ESPERADAS POR EL REDACTOR:
- w-048 [es/semantic] contenido:
    Mientras no exista supersede, una memoria deja de estar vigente por valid_until: el filtro de
    búsqueda y duplicado exige valid_from <= ahora y valid_until nulo o posterior. La caducidad no abre
    caso; es un reflejo de valid_until.

### es-p23 — paráfrasis — test — grupo: potion-runtime — idioma: es
CONSULTA: dónde guarda la librería el modelo descargado y cuándo deja de pedirlo por red
ESPERADAS POR EL REDACTOR:
- w-103 [en/decision] contenido:
    go-potion downloads model.safetensors and tokenizer.json from huggingface.co on first use into
    GO_POTION_HOME or the per-user cache directory under go-potion. Once cached, New performs no network
    I/O; the harness sets GO_POTION_HOME to the scratch cache.

### es-p24 — paráfrasis — test — grupo: mixed-id — idioma: es
CONSULTA: cómo comprobar desde fuera si una memoria confirmada tiene un cambio propuesto sin aplicar
ESPERADAS POR EL REDACTOR:
- w-186 [mixed/procedural] contenido:
    get sobre el memory_id muestra pending_proposal y el proposal_for_memory_id cuando la memoria
    confirmada tiene una propuesta abierta; pending lista el caso approval con su propuesta. search
    también marca la bandera PendingProposal.

### es-p25 — paráfrasis — test — grupo: idempotency — idioma: es
CONSULTA: se cortó la conexión después de guardar y el cliente lo reintenta: pasa dos veces la nota
ESPERADAS POR EL REDACTOR:
- w-040 [es/decision] contenido:
    Reintentar con la misma clave devuelve el resultado original sin escribir otra memoria. Con la misma
    clave y distinto contenido, save devuelve idempotency_conflict y el almacén queda sin cambios.
- w-041 [es/observation] contenido:
    Tras un fallo de red después de enviar save, el cliente repite la misma clave. La prueba T02 observa
    una sola memoria y el mismo memory_id; el núcleo no necesita un estado de resultado incierto.

### en-p01 — paráfrasis — dev — grupo: fts-expression — idioma: en
CONSULTA: what the search sends to the full-text engine so user input cannot inject syntax
ESPERADAS POR EL REDACTOR:
- w-017 [en/semantic] contenido:
    A raw query with quotes, asterisks or NEAR never reaches the MATCH expression: every token is
    wrapped in double quotes, so FTS5 treats the whole input as plain tokens. A query with no tokens
    returns an empty result.
- w-015 [es/decision] contenido:
    buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y
    los une con espacios. FTS5 lee eso como una conjunción de tokens, no como frase ni como sintaxis del
    usuario.

### en-p02 — paráfrasis — test — grupo: wal-lock — idioma: en
CONSULTA: why concurrent writers hit a lock error even in WAL mode
ESPERADAS POR EL REDACTOR:
- w-001 [es/decision] contenido:
    El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura
    mantiene el lock más que el timeout, la búsqueda por texto falla con SQLITE_BUSY. Decisión: un solo
    proceso dueño de la base y transacciones cortas; nunca subir el timeout para tapar el error.
- w-003 [en/decision] contenido:
    SQLite WAL keeps readers from blocking writers, but two writers still serialize. The adapter keeps
    busy_timeout at 1000 ms and expects a single owning process; transacciones cortas keep the lock
    window under the timeout. An earlier experiment with a 5 s timeout was reverted.

### en-p03 — paráfrasis — test — grupo: secret-path — idioma: en
CONSULTA: a repository folder whose path embeds a credential is refused instead of masked
ESPERADAS POR EL REDACTOR:
- w-006 [es/decision] contenido:
    Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la
    ruta resuelta, en el common dir de Git o en el remoto normalizado, save/status/confirm_project_link
    rechazan con invalid_input sobre path y los marcadores en secret_markers, sin escribir nada.
- w-008 [en/observation] contenido:
    internal/app/t5_d13_test.go builds a path containing a fake credential at run time; save refuses it
    with invalid_input on path, and the error carries secret_markers but never the value. T16 and T67
    were corrected to say refuse, not mask.

### en-p04 — paráfrasis — dev — grupo: fts-tokenizer — idioma: en
CONSULTA: the tokenizer setting that lets queries ignore written accents
ESPERADAS POR EL REDACTOR:
- w-011 [en/semantic] contenido:
    unicode61 remove_diacritics 2 removes diacritics up to level 2, so 'memoria descripcion' matches
    'memoría descripción' without a normalized column. It handles both Spanish and English through the
    same index.
- w-010 [es/decision] contenido:
    El tokenizador base del índice FTS5 es unicode61 con remove_diacritics 2: encuentra en español e
    inglés sin distinguir acentos. La separación de identificadores está evaluada en E2T2 y no se activó
    en ese corte.

### en-p05 — paráfrasis — test — grupo: delete — idioma: en
CONSULTA: why a simple flagged-deletion design was turned down in favour of physical erasure
ESPERADAS POR EL REDACTOR:
- w-059 [es/decision] contenido:
    Se propuso marcar la memoria como borrada y mantener el texto para auditoría. Se rechazó: la
    especificación exige eliminación física y que el contenido no quede recuperable del archivo SQLite
    ni del WAL.

### en-p06 — paráfrasis — test — grupo: delete — idioma: en
CONSULTA: how the second write after a lost reply stays idempotent without keeping erased text
ESPERADAS POR EL REDACTOR:
- w-043 [es/decision] contenido:
    delete conserva solo la clave de su propia operación con el resultado mínimo (conteos y estado),
    para que el reintento sea idempotente; no guarda contenido, ni huella de la petición, ni pistas
    sobre la memoria borrada.
- w-209 [en/observation] contenido:
    delete removes idempotency_keys rows of other operations that reference the memory, and the index
    rows; the key of delete itself is kept in minimal form so a retry is idempotent.

### en-p07 — paráfrasis — dev — grupo: authority — idioma: en
CONSULTA: who is allowed to mark a memory as individually chosen rather than merely reported
ESPERADAS POR EL REDACTOR:
- w-029 [en/semantic] contenido:
    provenance_level selected is produced only through the TrustedClientPort, when the user confirms in
    Mnemora's own dialog. An agent sending selected receives forbidden; a choice made in another tool's
    question is stored as cited with its evidence.

### en-p08 — paráfrasis — test — grupo: epistemic — idioma: en
CONSULTA: what makes a memory preliminary and which fields are expected
ESPERADAS POR EL REDACTOR:
- w-075 [en/semantic] contenido:
    A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing
    fields. Expected fields are memory_type, retrieval_cue, epistemic_status and relevance. confidence
    is not expected: if absent, the memory is not preliminary.
- w-052 [en/semantic] contenido:
    confidence is low, medium or high; any other value is invalid_input on confidence. It is not an
    expected field of save: if absent the memory is not preliminary. missing_fields and empty_fields
    list what was expected and left out.

### en-p09 — paráfrasis — test — grupo: rrf — idioma: en
CONSULTA: adding two rankings by their positions instead of blending their scores
ESPERADAS POR EL REDACTOR:
- w-115 [en/semantic] contenido:
    RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id.
    In the round-1 harness the routes were the FTS5 baseline and the model alone; round 2 fuses a model
    with the OR-bm25 baseline.

### en-p10 — paráfrasis — dev — grupo: project-locations — idioma: en
CONSULTA: stitching a new copy of a repository to the existing workspace only after a human agrees
ESPERADAS POR EL REDACTOR:
- w-021 [es/decision] contenido:
    Se consideró fusionar dos clones del mismo repositorio comparando el remoto, pero se rechazó: un
    clon nuevo se muestra como possible_match hasta que una persona confirma el vínculo con
    confirm_project_link.
- w-022 [en/semantic] contenido:
    A directory moved on disk is detected because its git common dir still points at the same place.
    Mnemora matches the location by ProjectLocationByCommonDir and keeps the memories of the project,
    even though the path changed.
- w-025 [es/procedural] contenido:
    El comando de terminal llama a status con path para obtener match_token y después confirma por
    TrustedClientPort con confirm_project_link e idempotency_key. Solo person puede confirmar; el
    registro queda en user_confirmations con project_id y location_id.
- w-024 [en/semantic] contenido:
    After D9 a project is keyed by id only; each folder lives in project_locations with kind path or
    git. RelinkProject was dropped because adding a location replaces relinking.

### en-p11 — paráfrasis — test — grupo: secret-filter — idioma: en
CONSULTA: how the tool behaves after a credential label when it cannot tell an innocent word from a secret
ESPERADAS POR EL REDACTOR:
- w-031 [es/decision] contenido:
    D11, ocultar ante la duda: tras una etiqueta de credencial con asignación se oculta el valor entero
    salvo que esté en una lista corta de formas inocentes. Puede taparse una palabra inocente; se
    prefiere a guardar un secreto.
- d-d11 [en/decision] contenido:
    Hide on doubt (user decision 2026-12-29): after a credential label with an assignment the value is
    hidden whole unless it is in a short closed list of innocent shapes; an innocent word may be hidden
    and the rest of the memory is kept. The certainty heuristics that decided whether a value looks like
    a secret are removed.

### en-p12 — paráfrasis — test — grupo: entities — idioma: en
CONSULTA: each revision keeps the full set of named things it mentioned, earlier ones untouched
ESPERADAS POR EL REDACTOR:
- w-078 [es/decision] contenido:
    D12: memory_entities es memory_id, version_number, entity_id y guarda el conjunto completo de cada
    versión. Al insertar una versión nueva se inserta su conjunto entero y solo se enlazan las que
    permanecen; las versiones anteriores conservan el suyo intacto.
- d-d12 [en/decision] contenido:
    The entities of a memory are the complete set of EACH version: `memory_entities` is `memory_id`,
    `version_number`, `entity_id`. Inserting a new version inserts its whole entity set, linking only
    the entities that stay; the earlier versions keep their own sets untouched.
    `EntityRepository.LinkEntity` and `EntitiesOfVersion` take the version number, and
    `EvaluateCompleteness` sees the version's complete set.

### en-p13 — paráfrasis — dev — grupo: terminal — idioma: en
CONSULTA: why the core returns codes and clients phrase the human messages
ESPERADAS POR EL REDACTOR:
- w-088 [en/decision] contenido:
    The core returns stable error codes and data, never sentences; the terminal command and other
    clients supply the Spanish or English text. Errors are identified by codes such as invalid_input,
    secret_rejected, version_conflict, not_found, forbidden, idempotency_conflict, schema_too_new and
    proposal_exists.

### en-p14 — paráfrasis — test — grupo: storage — idioma: en
CONSULTA: what happens to the database file when the process dies mid-write
ESPERADAS POR EL REDACTOR:
- w-183 [mixed/semantic] contenido:
    SQLite recupera el WAL al abrir la base; una transacción incompleta se descarta y el esquema queda
    en la versión anterior. Por eso las migraciones corren dentro de una transacción y schema_too_new se
    comprueba antes de escribir.
- w-066 [en/semantic] contenido:
    Each write operation occupies one atomic transaction: all rows or none. A rejected write leaves the
    store unchanged, which tests assert by reading back the memory count and version after
    invalid_input, version_conflict or secret_rejected.
- d-c-open [en/semantic] contenido:
    Open opens or initialises the database at path. It creates the file with mode 0600 only when it does
    not exist and refuses a missing parent directory instead of creating it. An existing file is probed
    read-only before the write pool opens: a file that is not a Mnemora database, a corrupt one or one
    with a newer schema_version is refused without writing to it. A file with no content (empty, or a
    valid SQLite database with an empty sqlite_schema and application_id 0) is an interrupted creation,
    and Open completes it. Defined in internal/adapter/sqlite/store.go as func Open.

### en-p15 — paráfrasis — test — grupo: search-runtime — idioma: en
CONSULTA: a project search with an empty project identifier must match nothing rather than everything
ESPERADAS POR EL REDACTOR:
- w-070 [en/semantic] contenido:
    ScopeFilterProject binds scope='project' AND m.project_id = ?, so an empty project id returns zero
    rows instead of all. ScopeFilterGlobal returns only global rows; Both allows global rows or the
    caller's project. E2T1 fixed a leak in the project branch.
- w-205 [en/observation] contenido:
    A project-scoped search with an empty ProjectID is a programming error; returning all project rows
    would leak other projects' memories. The SQL branch binds both scope and project_id so an empty id
    matches nothing.

### en-p16 — paráfrasis — dev — grupo: delete — idioma: en
CONSULTA: a deletion closes every open case of the memory keeping only minimal facts
ESPERADAS POR EL REDACTOR:
- w-061 [en/decision] contenido:
    Only a person through a trusted client with captured confirmation may call delete. An agent calling
    delete receives forbidden. Every case of the memory is closed with resolution memory_deleted and
    only ids, dates, kind, cause_code and actor are kept.
- w-090 [es/semantic] contenido:
    Los casos de criterio (contradiction, approval, succession) nunca se cierran solos salvo dos
    excepciones registradas; los mecánicos (duplicate, broken_reference, entity_missing,
    incomplete_memory) se cierran solos con resolution cause_gone y actor_kind mnemora.

### en-p17 — paráfrasis — test — grupo: emb-round1 — idioma: en
CONSULTA: the round-1 corpus was too small and its labels were an AI draft
ESPERADAS POR EL REDACTOR:
- w-097 [es/observation] contenido:
    Con 60 memorias, una selección aleatoria de 5 acierta el 8% de las veces y un acierto mueve el
    recall 0.10. Las diferencias de 0.885, 0.923 y 0.885 entre los tres modelos caben dentro de una sola
    consulta; round 2 amplía el corpus a unas 800 memorias.

### en-p18 — paráfrasis — test — grupo: potion-runtime — idioma: en
CONSULTA: why the checksum of the model file stops matching after the first load
ESPERADAS POR EL REDACTOR:
- w-102 [en/semantic] contenido:
    go-potion's alignSafetensors pads the JSON header of model.safetensors so the embeddings tensor
    starts on a cache line boundary, rewriting the file on first load. The published SHA-256 no longer
    matches after that load, so integrity must be checked before the first load.
- w-165 [en/observation] contenido:
    Cause: alignSafetensors pads the safetensors header on first load so the embeddings tensor is
    aligned. The file hash changes after the first load; integrity must be verified before loading, as
    the round-1 report records.

### en-p19 — paráfrasis — dev — grupo: yzma-runtime — idioma: en
CONSULTA: why the native llama.cpp build must match the Go binding exactly
ESPERADAS POR EL REDACTOR:
- w-107 [en/observation] contenido:
    Using a newer llama.cpp build (b13833) with yzma v1.36.0 segfaulted inside llama_init_from_model
    because llama_context_params changed layout. The harness must use the exact build yzma pins (release
    v1.2.0, build b13368) and verify the asset digests.

### en-p20 — paráfrasis — test — grupo: no-answer — idioma: en
CONSULTA: why a dense retriever cannot simply return nothing when the topic is absent
ESPERADAS POR EL REDACTOR:
- w-114 [en/semantic] contenido:
    The conjunction query requires every token to appear in a memory, so an unrelated question with
    foreign vocabulary matches nothing. That lexical gate is not shared by dense retrieval, which always
    produces a nearest neighbour.
- w-113 [es/observation] contenido:
    Las tres consultas sin respuesta (replicación de PostgreSQL en Kubernetes, su versión en inglés y la
    política de vacaciones del equipo de ventas) no tuvieron ningún resultado en FTS5; el modelo
    vectorial siempre devolvió un top-5.

### id-01 — identificador exacto — dev — grupo: code-dup — idioma: code
CONSULTA: ExactDuplicate
ESPERADAS POR EL REDACTOR:
- w-135 [mixed/semantic] contenido:
    ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide,
    con mismo memory_type, scope y scope_component, vigente en el instante pedido, no reemplazada ni
    propuesta pendiente o rechazada, y excluye el propio memory_id si se pasa ExcludeMemoryID.
- w-136 [en/observation] contenido:
    Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could
    be queried. Folded into E2T3 with a validation returning invalid_input on memory_type.

### id-02 — identificador exacto — test — grupo: code-search — idioma: code
CONSULTA: buildFTSExpression
ESPERADAS POR EL REDACTOR:
- w-015 [es/decision] contenido:
    buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y
    los une con espacios. FTS5 lee eso como una conjunción de tokens, no como frase ni como sintaxis del
    usuario.
- w-130 [mixed/semantic] contenido:
    buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y
    marcas combinantes, y devuelve los tokens entrecomillados separados por espacios. Si no hay tokens
    devuelve cadena vacía y searchText responde lista vacía.

### id-03 — identificador exacto — test — grupo: code-save — idioma: code
CONSULTA: SaveMemory
ESPERADAS POR EL REDACTOR:
- w-125 [mixed/semantic] contenido:
    SaveMemory en internal/app/save.go valida la entrada, normaliza el contenido, pasa los textos por el
    detector de secretos y llama al repositorio dentro de una transacción. Devuelve memory_id, version,
    status, provenance_level, authority, decision_confirmation, duplicate_of y los campos faltantes.
- w-128 [mixed/procedural] contenido:
    Llama a save con actor_kind agent, content, scope project, project_id, source e idempotency_key. La
    respuesta trae memory_id y version; después get con ese memory_id muestra la memoria completa con su
    evidencia y sus casos abiertos.

### id-04 — identificador exacto — dev — grupo: code-domain — idioma: code
CONSULTA: NormalizeTopicKey
ESPERADAS POR EL REDACTOR:
- w-137 [mixed/semantic] contenido:
    NormalizeTopicKey pasa a minúsculas, quita acentos y usa guiones y barra como separador.
    ValidateTopicKeyFilter rechaza con invalid_input sobre topic_key si un topic_key explícito queda
    vacío tras normalizar; TopicMatches y search comparten esa validación.

### id-05 — identificador exacto — test — grupo: code-domain — idioma: code
CONSULTA: EffectiveAuthority
ESPERADAS POR EL REDACTOR:
- w-026 [es/semantic] contenido:
    authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una
    decisión confirmada por el usuario y el ámbito. Un agente nunca puede subirse la autoridad; la
    calcula el núcleo en SaveVersion.
- w-139 [mixed/semantic] contenido:
    EffectiveAuthority calcula la autoridad de una versión a partir de provenance_level, si es una
    decisión confirmada y el ámbito; nunca lee un campo authority de la entrada. Se prueba en
    version_test.go con un agente que intenta declarar autoridad alta.

### id-06 — identificador exacto — test — grupo: code-delete — idioma: code
CONSULTA: DeleteMemory
ESPERADAS POR EL REDACTOR:
- w-152 [mixed/semantic] contenido:
    DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código,
    confirmaciones que la referencian, filas del índice de texto, claves de idempotencia de otras
    operaciones que la referencian, propuestas y cambios propuestos; cierra todos sus casos con
    memory_deleted y escribe deletion_marks.

### id-07 — identificador exacto — test — grupo: code-cases — idioma: code
CONSULTA: EvaluateCompleteness
ESPERADAS POR EL REDACTOR:
- w-141 [mixed/semantic] contenido:
    EvaluateCompleteness devuelve missing_fields y empty_fields sobre los campos esperados memory_type,
    retrieval_cue, epistemic_status y relevance, usando el conjunto completo de entidades de la versión.
    confidence no es campo esperado.
- w-075 [en/semantic] contenido:
    A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing
    fields. Expected fields are memory_type, retrieval_cue, epistemic_status and relevance. confidence
    is not expected: if absent, the memory is not preliminary.

### id-08 — identificador exacto — dev — grupo: wal-lock — idioma: code
CONSULTA: SQLITE_BUSY
ESPERADAS POR EL REDACTOR:
- w-001 [es/decision] contenido:
    El adaptador SQLite abre la base en modo WAL y fija busy_timeout a 1000 ms. Si una escritura
    mantiene el lock más que el timeout, la búsqueda por texto falla con SQLITE_BUSY. Decisión: un solo
    proceso dueño de la base y transacciones cortas; nunca subir el timeout para tapar el error.
- w-004 [es/observation] contenido:
    En la migración v1→v2 la búsqueda se ejecutó dentro de la misma transacción que la escritura y
    devolvió SQLITE_BUSY. La causa era el lock retenido por la propia transacción; no es un defecto de
    WAL.

### id-09 — identificador exacto — test — grupo: storage — idioma: code
CONSULTA: schema_too_new
ESPERADAS POR EL REDACTOR:
- w-067 [es/observation] contenido:
    Al abrir una base con versión de esquema posterior a la conocida, el adaptador devuelve
    schema_too_new y no escribe. Las migraciones v1→v2 y v2→v3 se aplican en orden dentro de una
    transacción.

### id-10 — variante de identificador — test — grupo: code-dup — idioma: code
CONSULTA: exact duplicate
ESPERADAS POR EL REDACTOR:
- w-054 [es/semantic] contenido:
    Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del
    mismo proyecto o entre memorias globales, y solo contra memorias vigentes en el instante actual. La
    búsqueda no lee nunca otra memoria de otro proyecto.
- w-135 [mixed/semantic] contenido:
    ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide,
    con mismo memory_type, scope y scope_component, vigente en el instante pedido, no reemplazada ni
    propuesta pendiente o rechazada, y excluye el propio memory_id si se pasa ExcludeMemoryID.
- w-136 [en/observation] contenido:
    Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could
    be queried. Folded into E2T3 with a validation returning invalid_input on memory_type.
- d-c-exactduplicate [en/semantic] contenido:
    ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the
    normalised content of the current version, and the row must be valid at the query instant: not
    superseded, not expired, not a pending or rejected proposal. A project lookup sees the memories of
    the same project and the global ones; a global lookup sees the global ones only. A query with
    ExcludeMemoryID keeps that memory out of the answer, so an update never matches its own still-
    current version. It never reads, let alone returns, a memory of another project. Defined in
    internal/adapter/sqlite/search.go as func ExactDuplicate.
- d-c-duplicatequery [en/semantic] contenido:
    DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope
    and scope_component, only within the same project or between global memories both, and only among
    memories valid at At. ProjectID is required for a project-scoped lookup and empty for a global one.
    Content is the already secret-filtered content; the store normalises it. ExcludeMemoryID, when set,
    keeps that memory out of the answer: an update asks for duplicates of its own new version and the
    memory being updated keeps its current version valid until the write lands, so it must never match
    itself. Defined in internal/port/ports.go as type DuplicateQuery.

### id-11 — variante de identificador — dev — grupo: code-search — idioma: code
CONSULTA: build fts expression
ESPERADAS POR EL REDACTOR:
- w-015 [es/decision] contenido:
    buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y
    los une con espacios. FTS5 lee eso como una conjunción de tokens, no como frase ni como sintaxis del
    usuario.
- w-130 [mixed/semantic] contenido:
    buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y
    marcas combinantes, y devuelve los tokens entrecomillados separados por espacios. Si no hay tokens
    devuelve cadena vacía y searchText responde lista vacía.
- d-c-searchtext [en/semantic] contenido:
    SearchText runs the full-text search of §12 with the filters applied before ordering. The query is
    turned into a safe full-text expression, so a raw query holding quotes or FTS syntax never breaks
    the statement. Defined in internal/adapter/sqlite/search.go as func SearchText.

### id-12 — variante de identificador — test — grupo: code-save — idioma: code
CONSULTA: normalize content
ESPERADAS POR EL REDACTOR:
- w-127 [en/semantic] contenido:
    NormalizeContent collapses whitespace, trims and lowercases for comparison, and ExactDuplicate
    compares normalized_content of the current version. The stored content keeps its original casing;
    only the comparison key is normalized.
- w-143 [mixed/semantic] contenido:
    NormalizeContent vive en internal/domain y se usa para comparar contenido duplicado y para
    normalizar el texto antes de decidir si queda algo útil tras el filtro de secretos. No se guarda
    como contenido visible.
- d-f-348 [es/procedural] contenido:
    La prueba TestNormalizeContentAppliesUnicodeNFC vive en internal/domain/normalization_test.go. same
    value, otherwise two typings of "sesión" would not be exact duplicates.

### id-13 — variante de identificador — test — grupo: code-project — idioma: code
CONSULTA: project location by common dir
ESPERADAS POR EL REDACTOR:
- w-148 [mixed/semantic] contenido:
    ProjectLocationByCommonDir busca la ubicación cuyo git_common_dir coincide con el del repositorio;
    si hay varias filas del mismo common dir dentro del mismo proyecto se compara la más reciente.
    Devuelve not_found si ninguna coincide.
- w-022 [en/semantic] contenido:
    A directory moved on disk is detected because its git common dir still points at the same place.
    Mnemora matches the location by ProjectLocationByCommonDir and keeps the memories of the project,
    even though the path changed.
- w-085 [es/procedural] contenido:
    CommonDir apunta al directorio común de Git; dos carpetas con el mismo CommonDir son el mismo
    repositorio (worktrees o carpeta movida). Un clon nuevo tiene otro CommonDir y se empareja por
    remote_hint como possible_match.

### id-14 — variante de identificador — dev — grupo: code-delete — idioma: code
CONSULTA: DELETE MEMORY
ESPERADAS POR EL REDACTOR:
- w-152 [mixed/semantic] contenido:
    DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código,
    confirmaciones que la referencian, filas del índice de texto, claves de idempotencia de otras
    operaciones que la referencian, propuestas y cambios propuestos; cierra todos sus casos con
    memory_deleted y escribe deletion_marks.

### id-15 — variante de identificador — test — grupo: code-cases — idioma: code
CONSULTA: resolve pending case
ESPERADAS POR EL REDACTOR:
- w-155 [mixed/semantic] contenido:
    pending lista los casos abiertos con case_id, kind, cause_code, memory_id, second_memory_id, reason,
    proposed_fields, missing_fields, proposed_for_memory_id, proposed_for_version, la propuesta y la
    fecha. Acepta project_id y kind opcionales.
- w-156 [en/semantic] contenido:
    resolve takes case_id, resolution, resolution_reason and idempotency_key, plus expected_version when
    the case is an approval. resolution is one of approved, rejected, dissolved, replaced or corrected;
    a succession approved restores the earlier memory with a new version valid from now.
- w-170 [es/procedural] contenido:
    El comando de terminal lista los casos abiertos con su case_id, kind, cause_code, memory_id,
    second_memory_id, reason, proposed_fields y proposed_for_version. Antes de pedir confirmación
    muestra el contenido propuesto junto al actual con su provenance_level y su evidencia.

### id-16 — variante de identificador — test — grupo: code-save — idioma: code
CONSULTA: memory type valid
ESPERADAS POR EL REDACTOR:
- w-142 [es/observation] contenido:
    MemoryType.Valid acepta solo episodic, semantic, procedural, decision y state. working queda fuera
    de la etapa 1 y se rechaza con invalid_input sobre memory_type, como comprueba version_test.go.
- w-140 [en/semantic] contenido:
    ValidateVersionInput rejects an unknown memory_type, empty content, invalid scope, confidence
    outside low/medium/high, and valid_until not strictly after valid_from, each with invalid_input
    naming the field. It does not reject empty entities or evidence.
- w-171 [en/procedural] contenido:
    Add the constant in internal/domain/value.go, extend MemoryType.Valid, update the specification
    table, and add tests for the new value and for an unknown one in version_test.go. The terminal texts
    do not change because the core returns codes.

### id-17 — descripción de identificador — dev — grupo: code-domain — idioma: code
CONSULTA: the function that decides the authority of a version from provenance and confirmation
ESPERADAS POR EL REDACTOR:
- w-139 [mixed/semantic] contenido:
    EffectiveAuthority calcula la autoridad de una versión a partir de provenance_level, si es una
    decisión confirmada y el ámbito; nunca lee un campo authority de la entrada. Se prueba en
    version_test.go con un agente que intenta declarar autoridad alta.
- w-026 [es/semantic] contenido:
    authority se calcula, no se acepta como entrada: combina provenance_level, si la memoria es una
    decisión confirmada por el usuario y el ámbito. Un agente nunca puede subirse la autoridad; la
    calcula el núcleo en SaveVersion.
- d-s-060 [es/semantic] contenido:
    `authority` — Derivado — Se calcula de la versión y sus confirmaciones (§5); no se almacena como
    entrada (sección «3. Modelo de datos (C3)» de docs/especificacion-nucleo.md)

### id-18 — descripción de identificador — test — grupo: code-search — idioma: code
CONSULTA: the code that turns a raw query into a safe full-text expression
ESPERADAS POR EL REDACTOR:
- w-130 [mixed/semantic] contenido:
    buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y
    marcas combinantes, y devuelve los tokens entrecomillados separados por espacios. Si no hay tokens
    devuelve cadena vacía y searchText responde lista vacía.
- w-015 [es/decision] contenido:
    buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y
    los une con espacios. FTS5 lee eso como una conjunción de tokens, no como frase ni como sintaxis del
    usuario.
- d-c-searchtext [en/semantic] contenido:
    SearchText runs the full-text search of §12 with the filters applied before ordering. The query is
    turned into a safe full-text expression, so a raw query holding quotes or FTS syntax never breaks
    the statement. Defined in internal/adapter/sqlite/search.go as func SearchText.
- d-c-textquery [en/semantic] contenido:
    TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
    Text is the raw user query; the store turns it into a safe full-text expression. ScopeFilter
    defaults to both when empty; StatusFilter is applied when non-empty; TopicKey is optional and
    normalised by the store; At is the instant validity is computed at; Limit zero means no limit and a
    negative limit is invalid input. IncludeProposals admits the proposals with pending_approval or
    rejected state that a search excludes by default. Defined in internal/port/ports.go as type
    TextQuery.

### id-19 — descripción de identificador — test — grupo: code-delete — idioma: code
CONSULTA: the record kept forever after a memory is erased, without its text
ESPERADAS POR EL REDACTOR:
- w-058 [es/decision] contenido:
    deletion_marks conserva memory_id, tipo, ámbito, proyecto, fechas, autoridad, versión y motivo
    opcional. Nunca guarda contenido, retrieval_cue, evidencia, entidades, topic_key ni huellas: el
    borrado definitivo debe hacerlos irrecuperables.
- w-153 [en/semantic] contenido:
    deletion_marks stores ids, dates, memory_type, scope, project ids, actor ids, last_status,
    provenance_level, authority, version_count, replaced and replacing ids, deleted_at and an optional
    reason. It never stores content, retrieval_cue, evidence text, entity names, topic_key or
    fingerprints.
- d-s-049 [es/semantic] contenido:
    `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`,
    `created_at`, `created_by_actor_kind`, `created_by_person_id`, `created_by_agent_id`,
    `created_by_device_id`, `last_status`, `provenance_level`, `authority`, `version_count`,
    `valid_from`, `valid_until`, `replaced_memory_ids`, `replacing_memory_ids`, `deleted_at`,
    `deleted_by_person_id`, `deleted_by_device_id`, `reason` opcional — **Registro permanente de
    borrado.** Sin contenido, pista de recuperación, texto de evidencia, nombres de entidades ni
    huellas: el borrado definitivo debe hacerlos irrecuperables (§14). El `reason` opcional pasa el
    filtro de secretos y no debe repetir el contenido. Una sola marca por memoria. Impide reutilizar el
    identificador. Ninguna operación de esta etapa la elimina. (sección «3. Modelo de datos (C3)» de
    docs/especificacion-nucleo.md)

### id-20 — descripción de identificador — test — grupo: storage — idioma: code
CONSULTA: the check that refuses to open a database written by a newer schema version
ESPERADAS POR EL REDACTOR:
- w-067 [es/observation] contenido:
    Al abrir una base con versión de esquema posterior a la conocida, el adaptador devuelve
    schema_too_new y no escribe. Las migraciones v1→v2 y v2→v3 se aplican en orden dentro de una
    transacción.
- d-s-037 [es/semantic] contenido:
    `metadata` — `key` PK, `value` — `schema_version` es obligatorio. Al abrir, si `schema_version` es
    mayor que la soportada se rechaza con `schema_too_new` sin escribir. Si es menor, la migración ocupa
    una transacción. (sección «3. Modelo de datos (C3)» de docs/especificacion-nucleo.md)
- d-t46 [es/semantic] contenido:
    La prueba T46 (C3) cubre: Base con `schema_version` mayor que la soportada Su resultado observable
    es: Error `schema_too_new`; archivo sin cambios
- d-c-schemaversion [en/semantic] contenido:
    SchemaVersion is the newest schema this adapter opens, migrates to and reports to status (§3). A
    file that declares a newer one is refused. Version 1 is E1; version 2 adds the normalised content
    and the text index of E2 (§11, §12); version 3 adds pending_cases, relations and evidence and the
    approval cases of the decisions E1 and E2 stored (E3, §3, §5, §6). Defined in
    internal/adapter/sqlite/store.go as const SchemaVersion.

### id-21 — descripción de identificador — dev — grupo: code-dup — idioma: code
CONSULTA: the lookup that finds an identical memory by normalised content and type
ESPERADAS POR EL REDACTOR:
- w-135 [mixed/semantic] contenido:
    ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide,
    con mismo memory_type, scope y scope_component, vigente en el instante pedido, no reemplazada ni
    propuesta pendiente o rechazada, y excluye el propio memory_id si se pasa ExcludeMemoryID.
- w-054 [es/semantic] contenido:
    Mismo contenido normalizado, mismo memory_type, mismo scope y mismo scope_component, solo dentro del
    mismo proyecto o entre memorias globales, y solo contra memorias vigentes en el instante actual. La
    búsqueda no lee nunca otra memoria de otro proyecto.
- d-c-exactduplicate [en/semantic] contenido:
    ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the
    normalised content of the current version, and the row must be valid at the query instant: not
    superseded, not expired, not a pending or rejected proposal. A project lookup sees the memories of
    the same project and the global ones; a global lookup sees the global ones only. A query with
    ExcludeMemoryID keeps that memory out of the answer, so an update never matches its own still-
    current version. It never reads, let alone returns, a memory of another project. Defined in
    internal/adapter/sqlite/search.go as func ExactDuplicate.
- d-c-duplicatequery [en/semantic] contenido:
    DuplicateQuery is the exact-duplicate lookup of §11: the same normalised content, memory_type, scope
    and scope_component, only within the same project or between global memories both, and only among
    memories valid at At. ProjectID is required for a project-scoped lookup and empty for a global one.
    Content is the already secret-filtered content; the store normalises it. ExcludeMemoryID, when set,
    keeps that memory out of the answer: an update asks for duplicates of its own new version and the
    memory being updated keeps its current version valid until the write lands, so it must never match
    itself. Defined in internal/port/ports.go as type DuplicateQuery.

### id-22 — descripción de identificador — test — grupo: code-dup — idioma: code
CONSULTA: the function that lowercases and strips accents from a topic label
ESPERADAS POR EL REDACTOR:
- w-137 [mixed/semantic] contenido:
    NormalizeTopicKey pasa a minúsculas, quita acentos y usa guiones y barra como separador.
    ValidateTopicKeyFilter rechaza con invalid_input sobre topic_key si un topic_key explícito queda
    vacío tras normalizar; TopicMatches y search comparten esa validación.
- w-073 [es/semantic] contenido:
    topic_key se normaliza a minúsculas, sin acentos, con guiones y barra como separador. Si un
    topic_key explícito normaliza a vacío, la búsqueda responde invalid_input sobre topic_key en lugar
    de ignorarlo; se corrigió en E2T2.
- d-c-normalizetopickey [en/semantic] contenido:
    NormalizeTopicKey is the topic_key normalisation of §11.1: lowercase, no accents, and hyphen and
    slash act as separators. A run of whitespace becomes one hyphen, a run that carries a slash becomes
    one slash, and separators at the ends are dropped, so "Base de Datos / Motor" and "base-de-
    datos/motor" normalise to the same key (T118). Defined in internal/domain/normalization.go as func
    NormalizeTopicKey.

### id-23 — descripción de identificador — test — grupo: code-domain — idioma: code
CONSULTA: the check that lists which expected fields a memory still lacks
ESPERADAS POR EL REDACTOR:
- w-141 [mixed/semantic] contenido:
    EvaluateCompleteness devuelve missing_fields y empty_fields sobre los campos esperados memory_type,
    retrieval_cue, epistemic_status y relevance, usando el conjunto completo de entidades de la versión.
    confidence no es campo esperado.
- w-075 [en/semantic] contenido:
    A memory is preliminary when an expected field is missing; EvaluateCompleteness returns the missing
    fields. Expected fields are memory_type, retrieval_cue, epistemic_status and relevance. confidence
    is not expected: if absent, the memory is not preliminary.

### mix-01 — mixta con identificador — dev — grupo: code-delete — idioma: mixed
CONSULTA: si delete devuelve physical_cleanup incomplete qué hay que hacer después
ESPERADAS POR EL REDACTOR:
- w-062 [es/observation] contenido:
    Si la limpieza física no puede completarse, delete responde physical_cleanup='incomplete' y los
    datos lógicos ya están eliminados; status con cleanup:true la reintenta hasta completarla. El
    registro de borrado no puede eliminarse por ninguna operación.

### mix-02 — mixta con identificador — test — grupo: code-search — idioma: mixed
CONSULTA: cuando buildFTSExpression recibe una consulta con comillas qué genera exactamente
ESPERADAS POR EL REDACTOR:
- w-015 [es/decision] contenido:
    buildFTSExpression separa la consulta con las mismas reglas que unicode61, entrecomilla cada token y
    los une con espacios. FTS5 lee eso como una conjunción de tokens, no como frase ni como sintaxis del
    usuario.
- w-130 [mixed/semantic] contenido:
    buildFTSExpression tokeniza la consulta con ftsTokens, que acepta letras, dígitos, guion bajo y
    marcas combinantes, y devuelve los tokens entrecomillados separados por espacios. Si no hay tokens
    devuelve cadena vacía y searchText responde lista vacía.
- d-c-textquery [en/semantic] contenido:
    TextQuery is a full-text lookup over the already secret-filtered text of every memory version (§12).
    Text is the raw user query; the store turns it into a safe full-text expression. ScopeFilter
    defaults to both when empty; StatusFilter is applied when non-empty; TopicKey is optional and
    normalised by the store; At is the instant validity is computed at; Limit zero means no limit and a
    negative limit is invalid input. IncludeProposals admits the proposals with pending_approval or
    rejected state that a search excludes by default. Defined in internal/port/ports.go as type
    TextQuery.

### mix-03 — mixta con identificador — test — grupo: code-dup — idioma: mixed
CONSULTA: por qué ExactDuplicate excluye el propio memory_id al actualizar
ESPERADAS POR EL REDACTOR:
- w-136 [en/observation] contenido:
    Finding (a) of the E2T1 review: ExactDuplicate did not validate MemoryType, so an unknown type could
    be queried. Folded into E2T3 with a validation returning invalid_input on memory_type.
- w-056 [en/observation] contenido:
    R3-update-self-duplicate: update could report a memory as a duplicate of itself. Fixed in a088359 by
    passing the memory id as ExcludeMemoryID to ExactDuplicate; covered by a regression test.
- w-135 [mixed/semantic] contenido:
    ExactDuplicate busca una fila de memories unida a memory_versions cuyo normalized_content coincide,
    con mismo memory_type, scope y scope_component, vigente en el instante pedido, no reemplazada ni
    propuesta pendiente o rechazada, y excluye el propio memory_id si se pasa ExcludeMemoryID.
- d-c-exactduplicate [en/semantic] contenido:
    ExactDuplicate implements the exact-duplicate lookup of §11 (S1). The comparison is over the
    normalised content of the current version, and the row must be valid at the query instant: not
    superseded, not expired, not a pending or rejected proposal. A project lookup sees the memories of
    the same project and the global ones; a global lookup sees the global ones only. A query with
    ExcludeMemoryID keeps that memory out of the answer, so an update never matches its own still-
    current version. It never reads, let alone returns, a memory of another project. Defined in
    internal/adapter/sqlite/search.go as func ExactDuplicate.

### mix-04 — mixta con identificador — test — grupo: wal-lock — idioma: mixed
CONSULTA: por qué un search devuelve SQLITE_BUSY durante una migración
ESPERADAS POR EL REDACTOR:
- w-004 [es/observation] contenido:
    En la migración v1→v2 la búsqueda se ejecutó dentro de la misma transacción que la escritura y
    devolvió SQLITE_BUSY. La causa era el lock retenido por la propia transacción; no es un defecto de
    WAL.

### mix-05 — mixta con identificador — dev — grupo: code-save — idioma: mixed
CONSULTA: qué campos devuelve SaveMemory cuando la memoria queda preliminary
ESPERADAS POR EL REDACTOR:
- w-125 [mixed/semantic] contenido:
    SaveMemory en internal/app/save.go valida la entrada, normaliza el contenido, pasa los textos por el
    detector de secretos y llama al repositorio dentro de una transacción. Devuelve memory_id, version,
    status, provenance_level, authority, decision_confirmation, duplicate_of y los campos faltantes.
- w-053 [es/observation] contenido:
    Una memoria en preliminary por falta de campos esperados lista en missing_fields los ausentes y en
    empty_fields los que llegaron vacíos. Las entidades y la evidencia vacías se permiten y se informan;
    solo se rechaza si falta content, scope o source.

### mix-06 — mixta con identificador — test — grupo: code-project — idioma: mixed
CONSULTA: cómo se responde a confirm_project_link si la ruta lleva un secreto
ESPERADAS POR EL REDACTOR:
- w-006 [es/decision] contenido:
    Una ruta es identidad y nunca se guarda enmascarada. Si el filtro de secretos la encuentra en la
    ruta resuelta, en el common dir de Git o en el remoto normalizado, save/status/confirm_project_link
    rechazan con invalid_input sobre path y los marcadores en secret_markers, sin escribir nada.
- w-009 [es/procedural] contenido:
    Pasa una ruta con un valor que parezca credencial a save o status: la respuesta debe traer
    invalid_input sobre path, secret_markers con la clase detectada y ningún texto con el valor. La base
    queda sin filas nuevas.

### mix-07 — mixta con identificador — test — grupo: code-secret — idioma: mixed
CONSULTA: dónde vive secretdetect y por qué no se llama secrets
ESPERADAS POR EL REDACTOR:
- w-035 [en/decision] contenido:
    The harness guard protects paths named secrets as likely private material, so the package lives in
    internal/adapter/secretdetect. The port contract and the specification quotes are unchanged.
- w-146 [mixed/observation] contenido:
    D10: el guard del harness protege las rutas llamadas secrets como material privado probable, así que
    el detector vive en internal/adapter/secretdetect. El contrato del puerto y la especificación no
    cambian.
- w-033 [en/semantic] contenido:
    internal/adapter/secretdetect recognizes api_key, password, token, private_key and connection
    strings with credentials. detector.go compiles the rules; assignment.go decides attached, prose and
    XML values; the result reports classes and markers, never the secret.

### mix-08 — mixta con identificador — test — grupo: search-runtime — idioma: mixed
CONSULTA: qué hace include_proposals cuando todavía no existe ninguna propuesta
ESPERADAS POR EL REDACTOR:
- w-071 [es/decision] contenido:
    D-E2-4: include_proposals se acepta desde E2 (T74) aunque no existan propuestas; no cambia el
    resultado y se comprueba que no rompe nada. Cuando lleguen las propuestas aparecerán
    pending_approval y rejected etiquetadas.

### mix-09 — mixta con identificador — dev — grupo: project-locations — idioma: mixed
CONSULTA: qué es el match_token que devuelve status cuando hay possible_match
ESPERADAS POR EL REDACTOR:
- w-185 [mixed/semantic] contenido:
    El match_token es el identificador efímero con el que confirm_project_link confirma el candidato
    propuesto; no se guarda en la memoria ni en projects. Si la ubicación ya está vinculada, status
    devuelve linked sin token.
- w-151 [es/semantic] contenido:
    status con path devuelve project_id y el estado linked, new o possible_match, con el candidato y el
    match_token cuando hay possible_match. Con curate devuelve casos y señales; con cleanup el resultado
    de la limpieza física.

### mix-10 — mixta con identificador — test — grupo: topic-key — idioma: mixed
CONSULTA: por qué topic_key no se guarda en deletion_marks
ESPERADAS POR EL REDACTOR:
- w-076 [es/observation] contenido:
    El registro de borrado omite topic_key porque puede describir el contenido borrado. Un topic_key que
    normaliza a vacío se ignora en searchText pero TopicMatches respondía vacío antes de la corrección.
- d-s-049 [es/semantic] contenido:
    `deletion_marks` — `memory_id`, `memory_type`, `scope`, `project_id`, `origin_project_id`,
    `created_at`, `created_by_actor_kind`, `created_by_person_id`, `created_by_agent_id`,
    `created_by_device_id`, `last_status`, `provenance_level`, `authority`, `version_count`,
    `valid_from`, `valid_until`, `replaced_memory_ids`, `replacing_memory_ids`, `deleted_at`,
    `deleted_by_person_id`, `deleted_by_device_id`, `reason` opcional — **Registro permanente de
    borrado.** Sin contenido, pista de recuperación, texto de evidencia, nombres de entidades ni
    huellas: el borrado definitivo debe hacerlos irrecuperables (§14). El `reason` opcional pasa el
    filtro de secretos y no debe repetir el contenido. Una sola marca por memoria. Impide reutilizar el
    identificador. Ninguna operación de esta etapa la elimina. (sección «3. Modelo de datos (C3)» de
    docs/especificacion-nucleo.md)

### mix-11 — mixta con identificador — test — grupo: cases — idioma: mixed
CONSULTA: qué devuelve curate true en status además de los casos
ESPERADAS POR EL REDACTOR:
- w-093 [es/semantic] contenido:
    status con curate:true devuelve en signals las memorias aisladas, las memorias con entities o
    evidence vacías y los topic_key compartidos por varias memorias vigentes. Una memoria aislada es una
    señal, no un error, y no abre caso.
- w-200 [es/observation] contenido:
    status con curate:true lo lista en signals junto con las memorias aisladas y las de entidades o
    evidencia vacías. No abre caso mecánico porque la especificación no lo pide.

### mix-12 — mixta con identificador — test — grupo: code-delete — idioma: mixed
CONSULTA: qué borra DeleteMemory de idempotency_keys y qué conserva
ESPERADAS POR EL REDACTOR:
- w-209 [en/observation] contenido:
    delete removes idempotency_keys rows of other operations that reference the memory, and the index
    rows; the key of delete itself is kept in minimal form so a retry is idempotent.
- w-152 [mixed/semantic] contenido:
    DeleteMemory elimina la memoria, sus versiones, evidencias, relaciones, estado de código,
    confirmaciones que la referencian, filas del índice de texto, claves de idempotencia de otras
    operaciones que la referencian, propuestas y cambios propuestos; cierra todos sus casos con
    memory_deleted y escribe deletion_marks.

### mix-13 — mixta con identificador — test — grupo: yzma-runtime — idioma: mixed
CONSULTA: por qué con yzma el segundo texto fallaba hasta limpiar la caché KV
ESPERADAS POR EL REDACTOR:
- w-108 [en/observation] contenido:
    With llama.cpp through yzma, encoding a second text failed until the KV cache was cleared between
    texts. The harness glue clears the cache before each input and fixes the pooling type explicitly.

### mix-14 — mixta con identificador — test — grupo: rrf — idioma: mixed
CONSULTA: qué constante usa rrf_k en la fusión por rango recíproco
ESPERADAS POR EL REDACTOR:
- w-115 [en/semantic] contenido:
    RRF sums 1/(60 + rank) for each route with a 1-based rank and orders by the sum, ties broken by id.
    In the round-1 harness the routes were the FTS5 baseline and the model alone; round 2 fuses a model
    with the OR-bm25 baseline.
- w-116 [es/decision] contenido:
    Se propuso normalizar los cosenos y combinar puntuaciones con bm25 en una media ponderada. Se
    descartó porque bm25 no tiene rango acotado ni comparable entre consultas; la fusión por rango
    recíproco solo usa posiciones.
- w-117 [es/observation] contenido:
    En la ronda 1 la línea base FTS5 devolvía cero filas en paráfrasis, así que RRF con ella solo dejaba
    pasar el ranking del modelo. Con una línea base OR justa la fusión sí puede aportar coincidencias
    léxicas en identificadores.

### mix-15 — mixta con identificador — test — grupo: code-cases — idioma: mixed
CONSULTA: qué valores acepta resolve en resolution y quién puede usarlo
ESPERADAS POR EL REDACTOR:
- w-156 [en/semantic] contenido:
    resolve takes case_id, resolution, resolution_reason and idempotency_key, plus expected_version when
    the case is an approval. resolution is one of approved, rejected, dissolved, replaced or corrected;
    a succession approved restores the earlier memory with a new version valid from now.
- w-091 [en/semantic] contenido:
    link with relation_type contradicts and a required reason opens a contradiction case between two
    memories; the case is visible in search, get and pending. An agent may resolve a contradiction only
    between memories that are not confirmed; a person resolves the rest.

### na-01 — sin respuesta — dev — grupo: - — idioma: es
CONSULTA: cómo se configura la replicación de PostgreSQL en Kubernetes
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-02 — sin respuesta — test — grupo: - — idioma: en
CONSULTA: how to configure PostgreSQL replication on Kubernetes
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-03 — sin respuesta — test — grupo: - — idioma: es
CONSULTA: cuál es la política de vacaciones del equipo de ventas
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-04 — sin respuesta — test — grupo: - — idioma: es
CONSULTA: receta de arepas con queso para el desayuno del domingo
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-05 — sin respuesta — test — grupo: - — idioma: en
CONSULTA: best noise-cancelling headphones for open plan offices
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-06 — sin respuesta — dev — grupo: - — idioma: es
CONSULTA: cómo renovar el pasaporte en la comisaría del barrio
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-07 — sin respuesta — test — grupo: - — idioma: en
CONSULTA: how to set up a Tailscale exit node on a Raspberry Pi
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-08 — sin respuesta — test — grupo: - — idioma: es
CONSULTA: qué planta trepadora aguanta mejor el sol de la tarde en un balcón
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-09 — sin respuesta — dev — grupo: - — idioma: en
CONSULTA: which programming language is fastest for plotting financial time series
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-10 — sin respuesta — test — grupo: - — idioma: es
CONSULTA: horario de apertura de la biblioteca municipal en agosto
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-11 — sin respuesta — test — grupo: - — idioma: en
CONSULTA: how much RAM does the latest iPhone need for video editing
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)

### na-12 — sin respuesta — dev — grupo: - — idioma: es
CONSULTA: cómo se declara una donación de sangre en la comunidad autónoma
ESPERADAS POR EL REDACTOR: ninguna (tipo sin respuesta)
