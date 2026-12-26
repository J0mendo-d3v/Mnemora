export class SpendReporter {
  report(): void {}
}

export interface SpendDeps {
  readonly spend?: SpendReporter | undefined;
}

export function recordSpend(deps: SpendDeps): void {
  deps.spend?.report();
}
