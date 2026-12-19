import type { ClientError } from '../client';
import type { AdapterConfig } from '../config';
import { disabledFailureText, failureText, truncateText } from '../format';
import type { ToolResult } from '../host';

export function okResult(text: string, details: Readonly<Record<string, unknown>>): ToolResult {
  return { content: [{ type: 'text', text: truncateText(text) }], details };
}

export function errorResult(text: string, kind: string): ToolResult {
  return {
    content: [{ type: 'text', text: truncateText(text) }],
    details: { error: kind },
    isError: true,
  };
}

export function isEnabled(config: AdapterConfig): boolean {
  return config.mode === 'observer' && config.canSend;
}

export function disabledResult(prefix: string, config: AdapterConfig): ToolResult {
  return errorResult(disabledFailureText(prefix, config), 'disabled');
}

export function clientErrorResult(prefix: string, error: ClientError, hint?: string): ToolResult {
  return errorResult(failureText(prefix, error.kind, hint), error.kind);
}

export function safeNotify(
  ctx: { readonly ui: { notify(message: string, level?: 'info' | 'warning' | 'error'): void } },
  message: string,
  level: 'info' | 'warning' | 'error',
): void {
  try {
    ctx.ui.notify(truncateText(message), level);
  } catch {
    // UI notifications are best-effort and never propagate.
  }
}
