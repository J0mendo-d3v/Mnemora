export function repeat(value, times) {
  let result = '';
  for (let index = 0; index < times; index += 1) {
    result += value;
  }
  return result;
}
