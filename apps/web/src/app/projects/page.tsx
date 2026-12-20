import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { Pagination } from '@/components/Pagination';
import { boundedInt, firstParam, parseOffset, type SearchParams } from '@/lib/params';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

const MAX_PROJECTS_LIMIT = 100;

interface ProjectsPageProps {
  readonly searchParams?: Promise<SearchParams>;
}

export default async function ProjectsPage({ searchParams }: ProjectsPageProps) {
  const params = (await searchParams) ?? {};
  const limit = boundedInt(firstParam(params.limit), 20, 1, MAX_PROJECTS_LIMIT);
  const offset = parseOffset(params.offset);
  // Ask for one extra row when the endpoint allows it so Next appears only when rows remain.
  const fetchLimit = limit < MAX_PROJECTS_LIMIT ? limit + 1 : limit;

  let data;
  try {
    data = await getBackendClient().listProjects({ limit: fetchLimit, offset });
  } catch (error) {
    return (
      <main id="contenido">
        <h1>Proyectos</h1>
        <DegradedSection kind={backendErrorKind(error)} />
      </main>
    );
  }

  const projects = data.results.slice(0, limit);
  const hasMore = fetchLimit > limit ? data.results.length > limit : projects.length === limit;

  return (
    <main id="contenido">
      <h1>Proyectos</h1>
      {projects.length === 0 ? (
        <p>No hay proyectos registrados.</p>
      ) : (
        <table>
          <caption>Proyectos registrados</caption>
          <thead>
            <tr>
              <th scope="col">Proyecto</th>
              <th scope="col">Memorias</th>
              <th scope="col">Archivos de código</th>
              <th scope="col">Símbolos</th>
              <th scope="col">Sesiones de captura</th>
              <th scope="col">Veredictos pendientes</th>
            </tr>
          </thead>
          <tbody>
            {projects.map((project) => (
              <tr key={project.project_id}>
                <th scope="row">
                  <a href={`/projects/${encodeURIComponent(project.project_id)}`}>
                    {project.project_id}
                  </a>
                </th>
                <td>{project.memories}</td>
                <td>{project.code_files}</td>
                <td>{project.code_symbols}</td>
                <td>{project.capture_sessions}</td>
                <td>{project.pending_verdicts}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <Pagination
        basePath="/projects"
        query={{ limit: String(limit) }}
        limit={limit}
        offset={offset}
        hasMore={hasMore}
      />
    </main>
  );
}
