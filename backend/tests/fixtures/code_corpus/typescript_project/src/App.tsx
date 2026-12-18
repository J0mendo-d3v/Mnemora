export interface AppProps {
  title: string;
}

export function App(props: AppProps) {
  return <h1>{props.title}</h1>;
}
