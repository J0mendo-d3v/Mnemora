import { DEFAULT_LIMIT, buildCustomer } from './models';

export class BillingService {
  charge(customerName: string, amount: number): string {
    const customer = buildCustomer(customerName);
    return `charge ${amount} for ${customer.displayName()} (max ${DEFAULT_LIMIT})`;
  }
}

export function chargeCustomer(customerName: string, amount: number): string {
  return new BillingService().charge(customerName, amount);
}
