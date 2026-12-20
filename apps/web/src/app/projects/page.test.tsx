import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ProjectsPage from './page';
import { projectsFixture } from '@/test/fixtures';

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

describe('ProjectsPage', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('lists projects with links and counters', async () => {
    const listProjects = vi.fn().mockResolvedValue(projectsFixture);
    mocks.getBackendClient.mockReturnValue({ listProjects });

    render(await ProjectsPage({ searchParams: Promise.resolve({}) }));

    expect(listProjects).toHaveBeenCalledWith({ limit: 21, offset: 0 });
    expect(screen.getByRole('heading', { level: 1, name: 'Proyectos' })).toBeInTheDocument();
    const table = screen.getByRole('table', { name: 'Proyectos registrados' });
    expect(within(table).getByRole('link', { name: 'proj-alpha' })).toHaveAttribute(
      'href',
      '/projects/proj-alpha',
    );
    expect(within(table).getByText('proj-beta')).toBeInTheDocument();
  });

  it('renders pagination links preserving limit and offset', async () => {
    const results = Array.from({ length: 21 }, (_, index) => ({
      ...projectsFixture.results[0]!,
      project_id: `proj-${String(index).padStart(2, '0')}`,
    }));
    const listProjects = vi.fn().mockResolvedValue({ limit: 21, offset: 20, results });
    mocks.getBackendClient.mockReturnValue({ listProjects });

    render(
      await ProjectsPage({
        searchParams: Promise.resolve({ offset: '20', limit: '20' }),
      }),
    );

    expect(listProjects).toHaveBeenCalledWith({ limit: 21, offset: 20 });
    expect(screen.getAllByRole('row')).toHaveLength(21);
    const nav = screen.getByRole('navigation', { name: 'Paginación' });
    expect(within(nav).getByRole('link', { name: 'Anterior' })).toHaveAttribute(
      'href',
      '/projects?limit=20',
    );
    expect(within(nav).getByRole('link', { name: 'Siguiente' })).toHaveAttribute(
      'href',
      '/projects?limit=20&offset=40',
    );
  });

  it('hides the next link on an exact-multiple last page', async () => {
    const results = Array.from({ length: 20 }, (_, index) => ({
      ...projectsFixture.results[0]!,
      project_id: `proj-${String(index).padStart(2, '0')}`,
    }));
    const listProjects = vi.fn().mockResolvedValue({ limit: 21, offset: 0, results });
    mocks.getBackendClient.mockReturnValue({ listProjects });

    render(await ProjectsPage({ searchParams: Promise.resolve({ limit: '20' }) }));

    expect(listProjects).toHaveBeenCalledWith({ limit: 21, offset: 0 });
    expect(screen.queryByRole('navigation', { name: 'Paginación' })).toBeNull();
  });

  it('ignores invalid pagination query values safely', async () => {
    const listProjects = vi.fn().mockResolvedValue({ limit: 20, offset: 0, results: [] });
    mocks.getBackendClient.mockReturnValue({ listProjects });

    render(
      await ProjectsPage({
        searchParams: Promise.resolve({ offset: 'nope', limit: 'nope' }),
      }),
    );

    expect(listProjects).toHaveBeenCalledWith({ limit: 21, offset: 0 });
    expect(screen.getByText('No hay proyectos registrados.')).toBeInTheDocument();
  });

  it('renders a degraded section when the backend fails', async () => {
    mocks.getBackendClient.mockReturnValue({
      listProjects: vi.fn().mockRejectedValue(degradedError('unavailable')),
    });

    render(await ProjectsPage({ searchParams: Promise.resolve({}) }));

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('unavailable');
  });
});
