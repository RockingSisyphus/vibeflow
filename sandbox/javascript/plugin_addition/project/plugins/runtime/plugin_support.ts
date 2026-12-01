export function createRuntime({config}: {config: Readonly<Record<string, unknown>>}) {
  return {
    afterRun() {
      console.log(`Addition complete (${config.label})`);
    },
  };
}
