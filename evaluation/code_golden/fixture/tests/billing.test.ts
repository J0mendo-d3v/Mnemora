import { chargeCustomer } from '../src/billing';

export function testChargeCustomer(): void {
  chargeCustomer('ada', 1);
}
