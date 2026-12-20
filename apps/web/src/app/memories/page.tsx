import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { Pagination } from '@/components/Pagination';
import {
  MEMORY_STATES,
  MEMORY_TYPES,
  boundedInt,
  firstParam,
  parseMemoryState,
  parseMemoryType,
  parseOffset,
  type SearchParams,
} from '@/lib/params';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

const MAX_MEMORY_LIMIT = 50;

interface MemoriesPageProps {
  readonly searchParams?: Promise<SearchParams>;
}

interface MemoryRow {
  readonly id: string;
  readonly projectId: string;
  readonly type: string;
  readonly state: string;
  readonly confidence: string;
  readonly summary: string;
  readonly updatedAt: string;
}

function FilterForm({
  project,
  q,
  state,
  type,
}: {
  project: string | undefined;
  q: string | undefined;
  state: string | undefined;
  type: string | undefined;
}) {
  return (
    <form className="filters" method="get" action="/memories" aria-label="Filtros de memorias">
      <div className="field">
        <label htmlFor="filter-project">Proyecto</label>
        <input
          id="filter-project"
          name="project"
          type="text"
          defaultValue={project ?? ''}
          autoComplete="off"
        />
      </div>
      <div className="field">
        <label htmlFor="filter-q">Buscar texto</label>
        <input
          id="filter-q"
          name="q"
          type="search"
          defaultValue={q ?? ''}
          autoComplete="off"
          aria-describedby="filter-q-hint"
        />
        <p id="filter-q-hint" className="hint">
          Usa el índice de texto completo y requiere un proyecto.
        </p>
      </div>
      <div className="field">
        <label htmlFor="filter-state">Estado</label>
        <select id="filter-state" name="state" defaultValue={state ?? ''}>
          <option value="">Todos</option>
          {MEMORY_STATES.map((stateOption) => (
            <option key={stateOption} value={stateOption}>
              {stateOption}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor="filter-type">Tipo</label>
        <select id="filter-type" name="type" defaultValue={type ?? ''}>
          <option value="">Todos</option>
          {MEMORY_TYPES.map((typeOption) => (
            <option key={typeOption} value={typeOption}>
              {typeOption}
            </option>
          ))}
        </select>
      </div>
      <div className="actions">
        <button type="submit">Filtrar</button>
        <a href="/memories">Limpiar filtros</a>
      </div>
    </form>
  );
}

export default async function MemoriesPage({ searchParams }: MemoriesPageProps) {
  const params = (await searchParams) ?? {};
  const project = firstParam(params.project)?.trim() || undefined;
  const q = firstParam(params.q)?.trim() || undefined;
  const state = parseMemoryState(params.state);
  const type = parseMemoryType(params.type);
  const limit = boundedInt(firstParam(params.limit), 20, 1, MAX_MEMORY_LIMIT);
  const offset = parseOffset(params.offset);
  // Ask for one extra row when the endpoint allows it so Next appears only when rows remain.
  const fetchLimit = limit < MAX_MEMORY_LIMIT ? limit + 1 : limit;

  const form = <FilterForm project={project} q={q} state={state} type={type} />;

  if (q && !project) {
    return (
      <main id="contenido">
        <h1>Memorias</h1>
        {form}
        <p role="status">La búsqueda requiere un proyecto.</p>
      </main>
    );
  }

  let rows: MemoryRow[];
  let hasMore: boolean;
  try {
    const client = getBackendClient();
    if (q && project) {
      const data = await client.searchMemories({
        q,
        project,
        ...(state ? { states: [state] } : {}),
        limit: fetchLimit,
        offset,
      });
      // The search endpoint has no type filter, so filter the returned hits server-side.
      const matching = type
        ? data.results.filter((result) => result.memory_type === type)
        : data.results;
      const pageResults = matching.slice(0, limit);
      hasMore = fetchLimit > limit ? matching.length > limit : pageResults.length === limit;
      rows = pageResults.map((result) => ({
        id: result.memory_id,
        projectId: result.project_id,
        type: result.memory_type,
        state: result.state,
        confidence: result.confidence,
        summary: result.content,
        updatedAt: '—',
      }));
    } else {
      const data = await client.listMemories({
        ...(project ? { project } : {}),
        ...(state ? { state } : {}),
        ...(type ? { type } : {}),
        limit: fetchLimit,
        offset,
      });
      const pageResults = data.results.slice(0, limit);
      hasMore = fetchLimit > limit ? data.results.length > limit : pageResults.length === limit;
      rows = pageResults.map((result) => ({
        id: result.id,
        projectId: result.project_id,
        type: result.type,
        state: result.state,
        confidence: result.confidence,
        summary: result.summary,
        updatedAt: result.updated_at,
      }));
    }
  } catch (error) {
    return (
      <main id="contenido">
        <h1>Memorias</h1>
        {form}
        <DegradedSection kind={backendErrorKind(error)} />
      </main>
    );
  }

  const hasFilters = Boolean(project || state || type);
  const emptyMessage = q
    ? `Sin resultados para «${q}».`
    : hasFilters
      ? 'Sin memorias para los filtros seleccionados.'
      : 'No hay memorias registradas.';

  return (
    <main id="contenido">
      <h1>Memorias</h1>
      {form}
      {q && type ? (
        <p className="hint" role="note">
          El filtro de tipo se aplica sobre los resultados devueltos por la búsqueda.
        </p>
      ) : null}
      {rows.length === 0 ? (
        <p>{emptyMessage}</p>
      ) : (
        <table>
          <caption>Memorias</caption>
          <thead>
            <tr>
              <th scope="col">Identificador</th>
              <th scope="col">Resumen</th>
              <th scope="col">Tipo</th>
              <th scope="col">Estado</th>
              <th scope="col">Confianza</th>
              <th scope="col">Proyecto</th>
              <th scope="col">Actualizada</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <th scope="row">
                  <a
                    href={`/memories/${encodeURIComponent(row.id)}?project_id=${encodeURIComponent(row.projectId)}`}
                  >
                    {row.id}
                  </a>
                </th>
                <td>{row.summary}</td>
                <td>{row.type}</td>
                <td>{row.state}</td>
                <td>{row.confidence}</td>
                <td>{row.projectId}</td>
                <td>{row.updatedAt}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination
        basePath="/memories"
        query={{
          project,
          state,
          type,
          q,
          limit: String(limit),
        }}
        limit={limit}
        offset={offset}
        hasMore={hasMore}
      />
    </main>
  );
}
