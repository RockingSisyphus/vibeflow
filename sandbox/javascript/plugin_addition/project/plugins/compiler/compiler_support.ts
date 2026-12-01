export function createPlugin() {
  return {
    afterCompile() {
      return {annotation: {operation: "addition"}};
    },
  };
}
