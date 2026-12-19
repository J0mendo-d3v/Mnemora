import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import ProjectDetailPage from './page';
import { projectIndexFixture, unregisteredProjectIndexFixture } from '@/test/fixtures';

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

describe('ProjectDetailPage', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('renders index state, languages, last indexed and freshness', async () => {
    const getProjectIndex = vi.fn().mockResolvedValue(projectIndexFixture);
    mocks.getBackendClient.mockReturnValue({ getProjectIndex });

    render(await ProjectDetailPage({ params: Promise.resolve({ id: 'proj-alpha' }) }));

    expect(getProjectIndex).toHaveBeenCalledWith('proj-alpha');
    expect(screen.getByRole('heading', { level: 1, name: 'proj-alpha' })).toBeInTheDocument();
    const index = screen.getByRole('region', { name: 'Estado del índice' });
    expect(index).toHaveTextContent('4');
    expect(index).toHaveTextContent('12');
    expect(index).toHaveTextContent('8');
    expect(index).toHaveTextContent('2026-02-03T12:00:00.000000+00:00');
    const freshness = screen.getByRole('region', { name: 'Frescura' });
    expect(freshness).toHaveTextContent('SYNCED');

    const languages = screen.getByRole('table', { name: 'Lenguajes indexados' });
    expect(within(languages).getByRole('rowheader', { name: 'python' })).toBeInTheDocument();
  });

  it('renders empty index state for an unregistered project', async () => {
    mocks.getBackendClient.mockReturnValue({
      getProjectIndex: vi.fn().mockResolvedValue(unregisteredProjectIndexFixture),
    });

    render(await ProjectDetailPage({ params: Promise.resolve({ id: 'proj-alpha' }) }));

    expect(screen.getByText('Sin lenguajes indexados.')).toBeInTheDocument();
    expect(screen.getByText('Sin datos de frescura.')).toBeInTheDocument();
    expect(screen.getByText('Nunca indexado')).toBeInTheDocument();
  });

  it('renders a not-found state for an unknown project', async () => {
    mocks.getBackendClient.mockReturnValue({
      getProjectIndex: vi.fn().mockRejectedValue(degradedError('not_found')),
    });

    render(await ProjectDetailPage({ params: Promise.resolve({ id: 'missing' }) }));

    expect(screen.getByRole('heading', { name: 'Proyecto no encontrado' })).toBeInTheDocument();
  });

  it('renders a degraded section for backend failures', async () => {
    mocks.getBackendClient.mockReturnValue({
      getProjectIndex: vi.fn().mockRejectedValue(degradedError('timeout')),
    });

    render(await ProjectDetailPage({ params: Promise.resolve({ id: 'proj-alpha' }) }));

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('timeout');
  });
});
