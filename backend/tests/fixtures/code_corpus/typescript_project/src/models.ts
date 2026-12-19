export type UserId = string;

export enum Role {
  Admin = 'admin',
  Guest = 'guest',
}

export const DEFAULT_LIMIT = 10;

export class User {
  readonly name: string;

  constructor(name: string) {
    this.name = name;
  }

  get displayName(): string {
    return this.name;
  }

  greet(): string {
    return `hello ${this.name}`;
  }
}
