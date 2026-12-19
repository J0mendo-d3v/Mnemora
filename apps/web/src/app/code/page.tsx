import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { firstParam, type SearchParams } from '@/lib/params';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

interface CodePageProps {
  readonly searchParams?: Promise<SearchParams>;
}

function isTruncated(limits: Record<string, unknown>): boolean {
  if (limits.truncated === true || limits.truncated_response_budget === true) return true;
  if (Array.isArray(limits.dropped_blocks) && limits.dropped_blocks.length > 0) return true;
  return Object.entries(limits).some(
    ([key, value]) => key.startsWith('truncated_') && value === true,
  );
}

export default async function CodePage({ searchParams }: CodePageProps) {
  const params = (await searchParams) ?? {};
  const project = firstParam(params.project)?.trim() || undefined;
  const query = firstParam(params.q)?.trim() || undefined;

  const form = (
    <form className="filters" method="get" action="/code" aria-label="Explorar código">
      <div className="field">
        <label htmlFor="code-project">Proyecto</label>
        <input
          id="code-project"
          name="project"
          type="text"
          defaultValue={project ?? ''}
          autoComplete="off"
        />
      </div>
      <div className="field">
        <label htmlFor="code-query">Pregunta</label>
        <input id="code-query" name="q" type="text" defaultValue={query ?? ''} autoComplete="off" />
      </div>
      <div className="actions">
        <button type="submit">Explorar</button>
      </div>
    </form>
  );

  if (!project || !query) {
    return (
      <main id="contenido">
        <h1>Código</h1>
        {form}
        <p>Indica un proyecto y una pregunta para explorar el índice de código.</p>
      </main>
    );
  }

  let data;
  try {
    data = await getBackendClient().exploreCode(project, query);
  } catch (error) {
    const kind = backendErrorKind(error);
    return (
      <main id="contenido">
        <h1>Código</h1>
        {form}
        {kind === 'not_found' ? (
          <section role="status" aria-labelledby="code-not-found-title">
            <h2 id="code-not-found-title">Proyecto no encontrado</h2>
            <p>El proyecto indicado no está registrado en el índice de código.</p>
          </section>
        ) : (
          <DegradedSection kind={kind} />
        )}
      </main>
    );
  }

  const truncated = isTruncated(data.context_limits as unknown as Record<string, unknown>);

  return (
    <main id="contenido">
      <h1>Código</h1>
      {form}

      <section aria-labelledby="code-results-title">
        <h2 id="code-results-title">Resultados de exploración</h2>
        <p>{data.summary.trim() === '' ? 'Sin resumen disponible.' : data.summary}</p>
        {truncated ? (
          <p role="status" className="notice">
            Resultados truncados para respetar el límite de respuesta.
          </p>
        ) : null}
      </section>

      <section aria-labelledby="code-symbols-title">
        <h2 id="code-symbols-title">Símbolos relevantes</h2>
        {data.relevant_symbols.length === 0 ? (
          <p>Sin símbolos relevantes.</p>
        ) : (
          <table>
            <caption>Símbolos relevantes</caption>
            <thead>
              <tr>
                <th scope="col">Nombre calificado</th>
                <th scope="col">Tipo</th>
                <th scope="col">Lenguaje</th>
                <th scope="col">Archivo</th>
                <th scope="col">Líneas</th>
              </tr>
            </thead>
            <tbody>
              {data.relevant_symbols.map((symbol) => (
                <tr key={symbol.id}>
                  <th scope="row">{symbol.qualified_name}</th>
                  <td>{symbol.kind}</td>
                  <td>{symbol.language}</td>
                  <td>{symbol.file_path}</td>
                  <td>
                    {symbol.start_line}-{symbol.end_line}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="code-snippets-title">
        <h2 id="code-snippets-title">Fragmentos de código</h2>
        {data.snippets.length === 0 ? (
          <p>Sin fragmentos de código.</p>
        ) : (
          <ul className="snippet-list">
            {data.snippets.map((snippet) => (
              <li key={`${snippet.symbol_id}-${snippet.path}-${snippet.start_line}`}>
                <h3>
                  {snippet.path}:{snippet.start_line}-{snippet.end_line}
                </h3>
                <p>
                  {snippet.qualified_name}
                  {snippet.stale ? ' (desactualizado)' : ''}
                  {snippet.redacted ? ' (redactado)' : ''}
                  {snippet.truncated ? ' (fragmento truncado)' : ''}
                </p>
                <pre className="memory-content">{snippet.text}</pre>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
