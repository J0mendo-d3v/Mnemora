import { describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config';

describe('config numeric limits', () => {
  it('parses all limit overrides within bounds', () => {
    const config = loadConfig(
      {
        MNEMORA_BATCH_SIZE: '90',
        MNEMORA_QUEUE_SIZE: '4000',
        MNEMORA_FLUSH_INTERVAL_MS: '5000',
        MNEMORA_REQUEST_TIMEOUT_MS: '6000',
        MNEMORA_SHUTDOWN_DEADLINE_MS: '2500',
      },
      '/tmp/x',
    );
    expect(config.limits).toEqual({
      batchSize: 90,
      queueSize: 4000,
      flushIntervalMs: 5000,
      requestTimeoutMs: 6000,
      shutdownDeadlineMs: 2500,
    });
  });

  it('clamps out-of-range values to their bounds', () => {
    const low = loadConfig(
      {
        MNEMORA_BATCH_SIZE: '0',
        MNEMORA_QUEUE_SIZE: '1',
        MNEMORA_FLUSH_INTERVAL_MS: '1',
        MNEMORA_REQUEST_TIMEOUT_MS: '1',
        MNEMORA_SHUTDOWN_DEADLINE_MS: '1',
      },
      '/tmp/x',
    );
    expect(low.limits).toEqual({
      batchSize: 1,
      queueSize: 50,
      flushIntervalMs: 250,
      requestTimeoutMs: 200,
      shutdownDeadlineMs: 100,
    });

    const high = loadConfig(
      {
        MNEMORA_BATCH_SIZE: '1000',
        MNEMORA_QUEUE_SIZE: '100000',
        MNEMORA_FLUSH_INTERVAL_MS: '999999',
        MNEMORA_REQUEST_TIMEOUT_MS: '999999',
        MNEMORA_SHUTDOWN_DEADLINE_MS: '999999',
      },
      '/tmp/x',
    );
    expect(high.limits).toEqual({
      batchSize: 100,
      queueSize: 5000,
      flushIntervalMs: 30000,
      requestTimeoutMs: 30000,
      shutdownDeadlineMs: 5000,
    });
  });

  it('uses defaults for non-numeric values', () => {
    const config = loadConfig(
      {
        MNEMORA_BATCH_SIZE: 'ten',
        MNEMORA_QUEUE_SIZE: '',
        MNEMORA_FLUSH_INTERVAL_MS: '12.5',
        MNEMORA_REQUEST_TIMEOUT_MS: 'Infinity',
        MNEMORA_SHUTDOWN_DEADLINE_MS: '1e3',
      },
      '/tmp/x',
    );
    expect(config.limits).toEqual({
      batchSize: 20,
      queueSize: 500,
      flushIntervalMs: 2000,
      requestTimeoutMs: 2000,
      shutdownDeadlineMs: 1500,
    });
  });
});
