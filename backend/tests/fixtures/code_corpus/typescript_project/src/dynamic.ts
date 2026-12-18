export async function loadModule(name: string): Promise<void> {
  const loaded = await import('./models');
  console.log(name, loaded);
}
