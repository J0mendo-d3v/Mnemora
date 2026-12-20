import type { Metadata } from 'next';
import type { ReactNode } from 'react';
import './globals.css';

export const metadata: Metadata = {
  title: 'Mnemora',
  description: 'Interfaz web de Mnemora',
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="es">
      <body>
        <a className="skip-link" href="#contenido">
          Saltar al contenido
        </a>
        <header className="site-header">
          <div className="site-header-inner">
            <a className="brand" href="/">
              Mnemora
            </a>
            <nav className="main-nav" aria-label="Navegación principal">
              <ul>
                <li>
                  <a href="/">Inicio</a>
                </li>
                <li>
                  <a href="/projects">Proyectos</a>
                </li>
                <li>
                  <a href="/memories">Memorias</a>
                </li>
                <li>
                  <a href="/code">Código</a>
                </li>
              </ul>
            </nav>
          </div>
        </header>
        {children}
      </body>
    </html>
  );
}
