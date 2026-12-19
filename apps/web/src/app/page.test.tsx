import { render, screen, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import HomePage from './page';
import { emptyOverviewFixture, overviewFixture } from '@/test/fixtures';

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

describe('HomePage dashboard', () => {
  beforeEach(() => {
    mocks.getBackendClient.mockReset();
  });

  it('renders health, readiness, memory counts, sessions, verdicts and evaluation cards', async () => {
    mocks.getBackendClient.mockReturnValue({
      getOverview: vi.fn().mockResolvedValue(overviewFixture),
    });

    render(await HomePage());

    expect(screen.getByRole('heading', { level: 1, name: 'Mnemora' })).toBeInTheDocument();
    const system = screen.getByRole('region', { name: 'Estado del sistema' });
    expect(system).toHaveTextContent('ok');
    expect(system).toHaveTextContent('ready');
    expect(system).toHaveTextContent('42.5');

    const states = screen.getByRole('table', { name: 'Memorias por estado' });
    expect(within(states).getByRole('rowheader', { name: 'ACTIVE' })).toBeInTheDocument();
    expect(within(states).getAllByRole('cell', { name: '3' }).length).toBeGreaterThan(0);

    const types = screen.getByRole('table', { name: 'Memorias por tipo' });
    expect(within(types).getByRole('rowheader', { name: 'PROJECT_MEMORY' })).toBeInTheDocument();

    const activity = screen.getByRole('region', { name: 'Actividad' });
    expect(within(activity).getByText('Sesiones de captura')).toBeInTheDocument();
    expect(within(activity).getByText('Veredictos pendientes')).toBeInTheDocument();
    expect(within(activity).getByText('2')).toBeInTheDocument();

    const evaluation = screen.getByRole('region', { name: 'Evaluación integral' });
    expect(evaluation).toHaveTextContent('2026-02-03T12:00:00+00:00');
    for (const name of ['Calidad', 'Tiempo', 'Consumo', 'Fallos']) {
      expect(within(evaluation).getByRole('heading', { level: 3, name })).toBeInTheDocument();
    }
    expect(evaluation).toHaveTextContent('memory_recall_at_k');
    expect(evaluation).toHaveTextContent('peak_rss_mb');
  });

  it('renders empty states without inventing data', async () => {
    mocks.getBackendClient.mockReturnValue({
      getOverview: vi.fn().mockResolvedValue(emptyOverviewFixture),
    });

    render(await HomePage());

    expect(screen.getByText('Sin memorias registradas.')).toBeInTheDocument();
    expect(screen.getByText('Sin evaluación registrada.')).toBeInTheDocument();
  });

  it('renders a degraded section with the error kind only', async () => {
    mocks.getBackendClient.mockReturnValue({
      getOverview: vi.fn().mockRejectedValue(degradedError('timeout')),
    });

    render(await HomePage());

    const alert = screen.getByRole('alert');
    expect(
      within(alert).getByRole('heading', { name: 'Backend no disponible' }),
    ).toBeInTheDocument();
    expect(alert).toHaveTextContent('timeout');
    expect(alert).not.toHaveTextContent('stack');
  });
});
