import { z } from 'zod';

export const HealthResponseSchema = z.object({
  status: z.literal('ok'),
  version: z.string(),
  uptime_seconds: z.number().nonnegative(),
});

export type HealthResponse = z.infer<typeof HealthResponseSchema>;

export function parseHealthResponse(input: unknown): HealthResponse {
  return HealthResponseSchema.parse(input);
}
