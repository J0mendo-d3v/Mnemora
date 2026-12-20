import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import HomePage from './page';

describe('HomePage', () => {
  it('muestra el título Mnemora y el área de estado pendiente', () => {
    render(<HomePage />);

    expect(screen.getByRole('heading', { level: 1, name: 'Mnemora' })).toBeInTheDocument();

    const status = screen.getByRole('status', { name: 'Estado del sistema' });
    expect(status).toHaveTextContent('Pendiente de conexión con el backend');
  });
});
