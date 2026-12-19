import axios from 'axios';

import { User, createUser } from './index';
import { formatName as formatLabel } from './lib/format';

export function main(): void {
  const local = createUser('ada');
  const label = formatLabel('ada');
  console.log(label, local, User);
  axios.get('https://example.test');
}
