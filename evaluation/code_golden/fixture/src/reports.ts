import { buildCustomer } from './models';

export function formatReport(customerName: string): string {
  const customer = buildCustomer(customerName);
  return `report for ${customer.displayName()}`;
}

export class ReportService {
  publish(customerName: string): string {
    return formatReport(customerName);
  }
}
