import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { Pagination } from '@/components/Pagination';
import { boundedInt, firstParam, parseOffset, type SearchParams } from '@/lib/params';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

interface ProjectsPageProps {
  readonly searchParams?: Promise<SearchParams>;
}

export default async function ProjectsPage({ searchParams }: ProjectsPageProps) {
  const params = (await searchParams) ?? {};
  const limit = boundedInt(firstParam(params.limit), 20, 1, 100);
  const offset = parseOffset(params.offset);

  let data;
  try {
    data = await getBackendClient().listProjects({ limit, offset });
  } catch (error) {
    return (
      <main id="contenido">
        <h1>Proyectos</h1>
        <DegradedSection kind={backendErrorKind(error)} />
      </main>
    );
  }

  return (
    <main id="contenido">
      <h1>Proyectos</h1>
      {data.results.length === 0 ? (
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
            {data.results.map((project) => (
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
        count={data.results.length}
      />
    </main>
  );
}
