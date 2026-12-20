import type { PiHost } from './host';
import { installExtension } from './wiring';

// Pi loads this module via jiti and calls the default factory with its
// ExtensionAPI. The adapter depends only on the structural PiHost subset.
export default function mnemoraExtension(pi: PiHost): void {
  try {
    installExtension(pi);
  } catch {
    // No adapter error may ever reach Pi startup or session handling.
  }
}
