export const DEFAULT_LIMIT = 25;

export class Customer {
  constructor(public name: string) {}

  displayName(): string {
    return this.name.trim();
  }
}

export function buildCustomer(name: string): Customer {
  return new Customer(name);
}
