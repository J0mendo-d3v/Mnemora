import type { components } from '@/contracts/api';
import { DegradedSection, backendErrorKind } from '@/components/BackendStatus';
import { getBackendClient } from '@/server/backend';

type ConsoleOverview = components['schemas']['ConsoleOverviewResponse'];

export const dynamic = 'force-dynamic';

function formatValue(value: unknown): string {
  if (value === null || value === undefined) return 'Sin datos';
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  return JSON.stringify(value);
}

function SummaryBlock({ title, id, value }: { title: string; id: string; value: unknown }) {
  const entries =
    typeof value === 'object' && value !== null && !Array.isArray(value)
      ? Object.entries(value as Record<string, unknown>).sort(([a], [b]) => a.localeCompare(b))
      : null;
  return (
    <article className="card" aria-labelledby={id}>
      <h3 id={id}>{title}</h3>
      {entries ? (
        <dl>
          {entries.map(([key, entryValue]) => (
            <div key={key}>
              <dt>{key}</dt>
              <dd>{formatValue(entryValue)}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p>{formatValue(value)}</p>
      )}
    </article>
  );
}

function CountTable({ caption, counts }: { caption: string; counts: Record<string, number> }) {
  const rows = Object.entries(counts).sort(([a], [b]) => a.localeCompare(b));
  return (
    <table>
      <caption>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">Categoría</th>
          <th scope="col">Memorias</th>
        </tr>
      </thead>
      <tbody>
        {rows.length === 0 ? (
          <tr>
            <td colSpan={2}>Sin datos.</td>
          </tr>
        ) : (
          rows.map(([key, count]) => (
            <tr key={key}>
              <th scope="row">{key}</th>
              <td>{count}</td>
            </tr>
          ))
        )}
      </tbody>
    </table>
  );
}

function EvaluationSection({ overview }: { overview: ConsoleOverview }) {
  const evaluation = overview.last_evaluation;
  return (
    <section aria-labelledby="evaluation-title">
      <h2 id="evaluation-title">Evaluación integral</h2>
      {evaluation ? (
        <>
          <p>
            Generada: <time dateTime={evaluation.generated_at}>{evaluation.generated_at}</time>{' '}
            (esquema {evaluation.schema_version})
          </p>
          <div className="cards">
            <SummaryBlock title="Calidad" id="eval-quality" value={evaluation.summary.quality} />
            <SummaryBlock title="Tiempo" id="eval-time" value={evaluation.summary.time} />
            <SummaryBlock
              title="Consumo"
              id="eval-consumption"
              value={evaluation.summary.consumption}
            />
            <SummaryBlock title="Fallos" id="eval-failures" value={evaluation.summary.failures} />
          </div>
        </>
      ) : (
        <p>Sin evaluación registrada.</p>
      )}
    </section>
  );
}

export default async function HomePage() {
  let overview: ConsoleOverview;
  try {
    overview = await getBackendClient().getOverview();
  } catch (error) {
    return (
      <main id="contenido">
        <h1>Mnemora</h1>
        <DegradedSection kind={backendErrorKind(error)} />
      </main>
    );
  }

  const readiness = overview.readiness;
  return (
    <main id="contenido">
      <h1>Mnemora</h1>

      <section aria-labelledby="system-title">
        <h2 id="system-title">Estado del sistema</h2>
        <dl className="summary-list">
          <div>
            <dt>Versión</dt>
            <dd>{overview.version}</dd>
          </div>
          <div>
            <dt>Salud</dt>
            <dd>{overview.health.status}</dd>
          </div>
          <div>
            <dt>Tiempo encendido (s)</dt>
            <dd>{overview.health.uptime_seconds}</dd>
          </div>
          <div>
            <dt>Disponibilidad</dt>
            <dd>{readiness.status}</dd>
          </div>
          {readiness.reason ? (
            <div>
              <dt>Motivo de disponibilidad</dt>
              <dd>{readiness.reason}</dd>
            </div>
          ) : null}
          {readiness.migrations !== undefined && readiness.migrations !== null ? (
            <div>
              <dt>Migraciones aplicadas</dt>
              <dd>{readiness.migrations}</dd>
            </div>
          ) : null}
        </dl>
      </section>

      <section aria-labelledby="memories-title">
        <h2 id="memories-title">Memorias</h2>
        <p>Total de memorias: {overview.memory_total}</p>
        {overview.memory_total === 0 ? <p>Sin memorias registradas.</p> : null}
        <div className="table-grid">
          <CountTable caption="Memorias por estado" counts={overview.memory_counts_by_state} />
          <CountTable caption="Memorias por tipo" counts={overview.memory_counts_by_type} />
        </div>
      </section>

      <section aria-labelledby="activity-title">
        <h2 id="activity-title">Actividad</h2>
        <dl className="summary-list">
          <div>
            <dt>Sesiones de captura</dt>
            <dd>{overview.capture_session_count}</dd>
          </div>
          <div>
            <dt>Veredictos pendientes</dt>
            <dd>{overview.pending_verdict_count}</dd>
          </div>
        </dl>
      </section>

      <EvaluationSection overview={overview} />
    </main>
  );
}
