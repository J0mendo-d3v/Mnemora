import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import CodePage from './page';
import { codeExploreFixture, truncatedCodeExploreFixture } from '@/test/fixtures';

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

describe('CodePage', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('shows the explore form without calling the backend before a query exists', async () => {
    const exploreCode = vi.fn();
    mocks.getBackendClient.mockReturnValue({ exploreCode });

    render(await CodePage({ searchParams: Promise.resolve({}) }));

    expect(exploreCode).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Proyecto')).toBeInTheDocument();
    expect(screen.getByLabelText('Pregunta')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Explorar' })).toBeInTheDocument();
  });

  it('renders explore summary, symbols and snippets as plain text', async () => {
    const exploreCode = vi.fn().mockResolvedValue(codeExploreFixture);
    mocks.getBackendClient.mockReturnValue({ exploreCode });

    render(
      await CodePage({
        searchParams: Promise.resolve({ project: 'proj-alpha', q: 'UserService' }),
      }),
    );

    expect(exploreCode).toHaveBeenCalledWith('proj-alpha', 'UserService');
    expect(screen.getByText('Resumen de exploración de código.')).toBeInTheDocument();
    const symbols = screen.getByRole('table', { name: 'Símbolos relevantes' });
    expect(within(symbols).getByText('app.users.UserService')).toBeInTheDocument();
    expect(screen.getByText(/class UserService:/)).toBeInTheDocument();
    expect(
      screen.queryByText('Resultados truncados para respetar el límite de respuesta.'),
    ).toBeNull();
  });

  it('shows a truncation notice when context limits report truncation', async () => {
    mocks.getBackendClient.mockReturnValue({
      exploreCode: vi.fn().mockResolvedValue(truncatedCodeExploreFixture),
    });

    render(
      await CodePage({
        searchParams: Promise.resolve({ project: 'proj-alpha', q: 'UserService' }),
      }),
    );

    expect(
      screen.getByText('Resultados truncados para respetar el límite de respuesta.'),
    ).toBeInTheDocument();
  });

  it('renders empty states when explore returns no symbols or snippets', async () => {
    mocks.getBackendClient.mockReturnValue({
      exploreCode: vi.fn().mockResolvedValue({
        ...codeExploreFixture,
        summary: '',
        relevant_symbols: [],
        snippets: [],
      }),
    });

    render(
      await CodePage({
        searchParams: Promise.resolve({ project: 'proj-alpha', q: 'nada' }),
      }),
    );

    expect(screen.getByText('Sin resumen disponible.')).toBeInTheDocument();
    expect(screen.getByText('Sin símbolos relevantes.')).toBeInTheDocument();
    expect(screen.getByText('Sin fragmentos de código.')).toBeInTheDocument();
  });

  it('renders a degraded section when the backend fails', async () => {
    mocks.getBackendClient.mockReturnValue({
      exploreCode: vi.fn().mockRejectedValue(degradedError('unavailable')),
    });

    render(
      await CodePage({
        searchParams: Promise.resolve({ project: 'proj-alpha', q: 'UserService' }),
      }),
    );

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('unavailable');
  });
});
