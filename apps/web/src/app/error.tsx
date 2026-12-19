'use client';

interface ErrorBoundaryProps {
  error: Error & { digest?: string };
  reset: () => void;
}

export default function ErrorBoundary({ reset }: ErrorBoundaryProps) {
  return (
    <main id="contenido">
      <h1>Error</h1>
      <section className="notice notice-error" role="alert" aria-labelledby="error-title">
        <h2 id="error-title">No se pudo cargar la página</h2>
        <p>Se produjo un error inesperado al preparar el contenido.</p>
        <button type="button" onClick={() => reset()}>
          Reintentar
        </button>
      </section>
    </main>
  );
}
