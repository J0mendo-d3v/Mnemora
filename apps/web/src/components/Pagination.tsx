export type PaginationQuery = Record<string, string | undefined>;

interface PaginationProps {
  readonly basePath: string;
  readonly query: PaginationQuery;
  readonly limit: number;
  readonly offset: number;
  readonly count: number;
}

function buildHref(basePath: string, query: PaginationQuery, offset: number): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== '') {
      params.set(key, value);
    }
  }
  if (offset > 0) {
    params.set('offset', String(offset));
  } else {
    params.delete('offset');
  }
  const queryString = params.toString();
  return queryString === '' ? basePath : `${basePath}?${queryString}`;
}

export function Pagination({ basePath, query, limit, offset, count }: PaginationProps) {
  const hasPrevious = offset > 0;
  const hasNext = limit > 0 && count === limit;
  if (!hasPrevious && !hasNext) {
    return null;
  }
  const page = Math.floor(offset / limit) + 1;
  return (
    <nav className="pagination" aria-label="Paginación">
      <p>Página {page}</p>
      <ul>
        {hasPrevious ? (
          <li>
            <a href={buildHref(basePath, query, Math.max(0, offset - limit))}>Anterior</a>
          </li>
        ) : null}
        {hasNext ? (
          <li>
            <a href={buildHref(basePath, query, offset + limit)}>Siguiente</a>
          </li>
        ) : null}
      </ul>
    </nav>
  );
}
