import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MemoriesPage from './page';
import { memoriesFixture, memorySearchFixture } from '@/test/fixtures';

const mocks = vi.hoisted(() => ({
  getBackendClient: vi.fn(),
}));

vi.mock('@/server/backend', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/server/backend')>();
  return { ...actual, getBackendClient: mocks.getBackendClient };
});

function degradedError(kind: string) {
  return Object.assign(new Error(kind), { kind });
}

describe('MemoriesPage', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('lists memories with filters, row links and escaped summaries', async () => {
    const listMemories = vi.fn().mockResolvedValue(memoriesFixture);
    mocks.getBackendClient.mockReturnValue({ listMemories });

    const { container } = render(
      await MemoriesPage({
        searchParams: Promise.resolve({
          project: 'proj-alpha',
          state: 'ACTIVE',
          type: 'PROJECT_MEMORY',
        }),
      }),
    );

    expect(listMemories).toHaveBeenCalledWith({
      project: 'proj-alpha',
      state: 'ACTIVE',
      type: 'PROJECT_MEMORY',
      limit: 20,
      offset: 0,
    });
    const table = screen.getByRole('table', { name: 'Memorias' });
    expect(within(table).getByRole('link', { name: 'memory-1' })).toHaveAttribute(
      'href',
      '/memories/memory-1?project_id=proj-alpha',
    );
    expect(
      within(table).getByText('<script>alert("xss")</script> texto literal'),
    ).toBeInTheDocument();
    expect(container.querySelector('script')).toBeNull();
  });

  it('uses the existing search endpoint when a query and project are provided', async () => {
    const searchMemories = vi.fn().mockResolvedValue(memorySearchFixture);
    mocks.getBackendClient.mockReturnValue({ searchMemories });

    render(
      await MemoriesPage({
        searchParams: Promise.resolve({
          q: 'wal mode',
          project: 'proj-alpha',
          state: 'ACTIVE',
        }),
      }),
    );

    expect(searchMemories).toHaveBeenCalledWith({
      q: 'wal mode',
      project: 'proj-alpha',
      states: ['ACTIVE'],
      limit: 20,
      offset: 0,
    });
    expect(screen.getByRole('link', { name: 'memory-1' })).toHaveAttribute(
      'href',
      '/memories/memory-1?project_id=proj-alpha',
    );
  });

  it('asks for a project instead of searching without one', async () => {
    const searchMemories = vi.fn();
    const listMemories = vi.fn();
    mocks.getBackendClient.mockReturnValue({ searchMemories, listMemories });

    render(await MemoriesPage({ searchParams: Promise.resolve({ q: 'wal mode' }) }));

    expect(searchMemories).not.toHaveBeenCalled();
    expect(listMemories).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent('La búsqueda requiere un proyecto.');
  });

  it('ignores invalid state/type values and clamps pagination', async () => {
    const listMemories = vi.fn().mockResolvedValue({ limit: 50, offset: 0, results: [] });
    mocks.getBackendClient.mockReturnValue({ listMemories });

    render(
      await MemoriesPage({
        searchParams: Promise.resolve({
          state: 'INVENTED',
          type: 'WRONG',
          limit: '9999',
          offset: 'abc',
        }),
      }),
    );

    expect(listMemories).toHaveBeenCalledWith({ limit: 50, offset: 0 });
    expect(screen.getByText('No hay memorias registradas.')).toBeInTheDocument();
  });

  it('renders pagination links preserving filters', async () => {
    const results = Array.from({ length: 20 }, (_, index) => ({
      ...memoriesFixture.results[0]!,
      id: `memory-${index}`,
    }));
    const listMemories = vi.fn().mockResolvedValue({ limit: 20, offset: 20, results });
    mocks.getBackendClient.mockReturnValue({ listMemories });

    render(
      await MemoriesPage({
        searchParams: Promise.resolve({
          project: 'proj-alpha',
          state: 'ACTIVE',
          offset: '20',
        }),
      }),
    );

    const nav = screen.getByRole('navigation', { name: 'Paginación' });
    expect(within(nav).getByRole('link', { name: 'Anterior' })).toHaveAttribute(
      'href',
      '/memories?project=proj-alpha&state=ACTIVE&limit=20',
    );
    expect(within(nav).getByRole('link', { name: 'Siguiente' })).toHaveAttribute(
      'href',
      '/memories?project=proj-alpha&state=ACTIVE&limit=20&offset=40',
    );
  });

  it('renders empty search results without losing the query', async () => {
    mocks.getBackendClient.mockReturnValue({
      searchMemories: vi.fn().mockResolvedValue({ results: [] }),
    });

    render(
      await MemoriesPage({
        searchParams: Promise.resolve({ q: 'wal mode', project: 'proj-alpha' }),
      }),
    );

    expect(screen.getByText('Sin resultados para «wal mode».')).toBeInTheDocument();
    expect(screen.getByLabelText('Buscar texto')).toHaveValue('wal mode');
    expect(screen.getByLabelText('Proyecto')).toHaveValue('proj-alpha');
  });

  it('renders a degraded section when the backend fails', async () => {
    mocks.getBackendClient.mockReturnValue({
      listMemories: vi.fn().mockRejectedValue(degradedError('unavailable')),
    });

    render(await MemoriesPage({ searchParams: Promise.resolve({}) }));

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('unavailable');
  });
});
