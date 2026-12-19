import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import MemoryDetailPage from './page';
import { memoryDetailFixture } from '@/test/fixtures';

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

describe('MemoryDetailPage', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('inspects one memory and renders content as plain text', async () => {
    const getMemory = vi.fn().mockResolvedValue(memoryDetailFixture);
    mocks.getBackendClient.mockReturnValue({ getMemory });

    const { container } = render(
      await MemoryDetailPage({
        params: Promise.resolve({ id: 'memory-1' }),
        searchParams: Promise.resolve({ project_id: 'proj-alpha' }),
      }),
    );

    expect(getMemory).toHaveBeenCalledWith('memory-1', 'proj-alpha');
    expect(screen.getByRole('heading', { level: 1, name: 'Memoria memory-1' })).toBeInTheDocument();
    const content = screen.getByRole('region', { name: 'Contenido' });
    expect(content).toHaveTextContent('<script>alert("xss")</script>');
    expect(container.querySelector('script')).toBeNull();
    expect(screen.getByText('ACTIVE')).toBeInTheDocument();
    expect(screen.getByText('PROJECT_MEMORY')).toBeInTheDocument();
  });

  it('requires the project_id parameter', async () => {
    const getMemory = vi.fn();
    mocks.getBackendClient.mockReturnValue({ getMemory });

    render(
      await MemoryDetailPage({
        params: Promise.resolve({ id: 'memory-1' }),
        searchParams: Promise.resolve({}),
      }),
    );

    expect(getMemory).not.toHaveBeenCalled();
    expect(screen.getByRole('status')).toHaveTextContent(
      'La inspección de una memoria requiere el parámetro project_id.',
    );
  });

  it('renders a not-found state for an unknown memory', async () => {
    mocks.getBackendClient.mockReturnValue({
      getMemory: vi.fn().mockRejectedValue(degradedError('not_found')),
    });

    render(
      await MemoryDetailPage({
        params: Promise.resolve({ id: 'missing' }),
        searchParams: Promise.resolve({ project_id: 'proj-alpha' }),
      }),
    );

    expect(screen.getByRole('heading', { name: 'Memoria no encontrada' })).toBeInTheDocument();
  });

  it('renders a degraded section when the backend fails', async () => {
    mocks.getBackendClient.mockReturnValue({
      getMemory: vi.fn().mockRejectedValue(degradedError('unavailable')),
    });

    render(
      await MemoryDetailPage({
        params: Promise.resolve({ id: 'memory-1' }),
        searchParams: Promise.resolve({ project_id: 'proj-alpha' }),
      }),
    );

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('unavailable');
  });
});
