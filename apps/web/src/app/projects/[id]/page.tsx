import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

interface ProjectDetailPageProps {
  readonly params: Promise<{ id: string }>;
}

export default async function ProjectDetailPage({ params }: ProjectDetailPageProps) {
  const { id } = await params;
  let data;
  try {
    data = await getBackendClient().getProjectIndex(id);
  } catch (error) {
    const kind = backendErrorKind(error);
    return (
      <main id="contenido">
        <h1>Proyecto</h1>
        {kind === 'not_found' ? (
          <section role="status" aria-labelledby="project-not-found-title">
            <h2 id="project-not-found-title">Proyecto no encontrado</h2>
            <p>El proyecto solicitado no existe o no está disponible en este ámbito.</p>
          </section>
        ) : (
          <DegradedSection kind={kind} />
        )}
      </main>
    );
  }

  return (
    <main id="contenido">
      <h1>{data.project_id}</h1>
      <p>
        <a href="/projects">Volver a proyectos</a>
      </p>

      <section aria-labelledby="index-title">
        <h2 id="index-title">Estado del índice</h2>
        <dl className="summary-list">
          <div>
            <dt>Registrado</dt>
            <dd>{data.registered ? 'Sí' : 'No'}</dd>
          </div>
          <div>
            <dt>Archivos</dt>
            <dd>{data.files}</dd>
          </div>
          <div>
            <dt>Símbolos</dt>
            <dd>{data.symbols}</dd>
          </div>
          <div>
            <dt>Aristas</dt>
            <dd>{data.edges}</dd>
          </div>
          <div>
            <dt>Última indexación</dt>
            <dd>
              {data.last_indexed_at ? (
                <time dateTime={data.last_indexed_at}>{data.last_indexed_at}</time>
              ) : (
                'Nunca indexado'
              )}
            </dd>
          </div>
        </dl>

        {data.languages.length === 0 ? (
          <p>Sin lenguajes indexados.</p>
        ) : (
          <table>
            <caption>Lenguajes indexados</caption>
            <thead>
              <tr>
                <th scope="col">Lenguaje</th>
                <th scope="col">Archivos</th>
              </tr>
            </thead>
            <tbody>
              {data.languages.map((language) => (
                <tr key={language.language}>
                  <th scope="row">{language.language}</th>
                  <td>{language.files}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="freshness-title">
        <h2 id="freshness-title">Frescura</h2>
        {data.freshness ? (
          <>
            <dl className="summary-list">
              <div>
                <dt>Estado</dt>
                <dd>{data.freshness.status}</dd>
              </div>
              <div>
                <dt>Actualizado</dt>
                <dd>{data.freshness.is_current ? 'Sí' : 'No'}</dd>
              </div>
              <div>
                <dt>Creados</dt>
                <dd>{data.freshness.created}</dd>
              </div>
              <div>
                <dt>Modificados</dt>
                <dd>{data.freshness.modified}</dd>
              </div>
              <div>
                <dt>Eliminados</dt>
                <dd>{data.freshness.deleted}</dd>
              </div>
              <div>
                <dt>Sin cambios</dt>
                <dd>{data.freshness.unchanged}</dd>
              </div>
              <div>
                <dt>Omitidos</dt>
                <dd>{data.freshness.skipped}</dd>
              </div>
              <div>
                <dt>Errores de análisis</dt>
                <dd>{data.freshness.parse_errors}</dd>
              </div>
            </dl>
            {data.freshness.reasons.length > 0 ? (
              <p>Motivos: {data.freshness.reasons.join(', ')}</p>
            ) : null}
          </>
        ) : (
          <p>Sin datos de frescura.</p>
        )}
      </section>
    </main>
  );
}
