import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { firstParam, type SearchParams } from '@/lib/params';
import { getBackendClient } from '@/server/backend';

export const dynamic = 'force-dynamic';

interface MemoryDetailPageProps {
  readonly params: Promise<{ id: string }>;
  readonly searchParams?: Promise<SearchParams>;
}

export default async function MemoryDetailPage({ params, searchParams }: MemoryDetailPageProps) {
  const { id } = await params;
  const query = (await searchParams) ?? {};
  const projectId = firstParam(query.project_id)?.trim() || undefined;

  if (!projectId) {
    return (
      <main id="contenido">
        <h1>Memoria</h1>
        <p role="status">La inspección de una memoria requiere el parámetro project_id.</p>
        <p>
          <a href="/memories">Volver a memorias</a>
        </p>
      </main>
    );
  }

  let memory;
  try {
    memory = await getBackendClient().getMemory(id, projectId);
  } catch (error) {
    const kind = backendErrorKind(error);
    return (
      <main id="contenido">
        <h1>Memoria</h1>
        {kind === 'not_found' ? (
          <section role="status" aria-labelledby="memory-not-found-title">
            <h2 id="memory-not-found-title">Memoria no encontrada</h2>
            <p>La memoria solicitada no existe o no pertenece al proyecto indicado.</p>
          </section>
        ) : (
          <DegradedSection kind={kind} />
        )}
        <p>
          <a href="/memories">Volver a memorias</a>
        </p>
      </main>
    );
  }

  return (
    <main id="contenido">
      <h1>Memoria {memory.memory_id}</h1>
      <p>
        <a href={`/memories?project=${encodeURIComponent(memory.project_id)}`}>
          Volver a memorias del proyecto
        </a>
      </p>

      <section aria-labelledby="memory-metadata-title">
        <h2 id="memory-metadata-title">Metadatos</h2>
        <dl className="summary-list">
          <div>
            <dt>Proyecto</dt>
            <dd>{memory.project_id}</dd>
          </div>
          <div>
            <dt>Tipo</dt>
            <dd>{memory.memory_type}</dd>
          </div>
          <div>
            <dt>Estado</dt>
            <dd>{memory.state}</dd>
          </div>
          <div>
            <dt>Confianza</dt>
            <dd>{memory.confidence}</dd>
          </div>
          <div>
            <dt>Versión</dt>
            <dd>
              {memory.version_number} ({memory.version_id})
            </dd>
          </div>
          <div>
            <dt>Ámbito</dt>
            <dd>{memory.tenant_id}</dd>
          </div>
        </dl>
      </section>

      <section aria-labelledby="memory-content-title">
        <h2 id="memory-content-title">Contenido</h2>
        <pre className="memory-content">{memory.content}</pre>
      </section>
    </main>
  );
}
