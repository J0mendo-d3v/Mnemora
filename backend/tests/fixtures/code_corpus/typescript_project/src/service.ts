import { Repository } from './interfaces';
import { User } from './models';

export class BaseService {
  audit(message: string): void {
    console.log(message);
  }
}

export class UserService extends BaseService implements Repository {
  save(payload: string): void {
    this.record(payload);
  }

  record(payload: string): void {
    this.audit(payload);
  }
}

export function buildUser(name: string): User {
  const user = new User(name);
  return user;
}
