import { chargeCustomer } from './billing';
import { formatReport } from './reports';

export function runBilling(): string {
  return `${chargeCustomer('ada', 3)} | ${formatReport('ada')}`;
}
