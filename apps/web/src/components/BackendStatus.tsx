export function backendErrorKind(error: unknown): string {
  if (
    typeof error === 'object' &&
    error !== null &&
    'kind' in error &&
    typeof (error as { kind: unknown }).kind === 'string'
  ) {
    return (error as { kind: string }).kind;
  }
  return 'unavailable';
}

export function DegradedSection({ kind }: { kind: string }) {
  return (
    <section className="notice notice-error" role="alert" aria-labelledby="backend-degraded-title">
      <h2 id="backend-degraded-title">Backend no disponible</h2>
      <p>
        Motivo: <code>{kind}</code>
      </p>
    </section>
  );
}
