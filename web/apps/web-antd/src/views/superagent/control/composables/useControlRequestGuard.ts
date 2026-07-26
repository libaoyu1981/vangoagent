export function useControlRequestGuard() {
  const generations = new Map<string, number>();
  const controllers = new Map<string, AbortController>();

  function next(scope: string) {
    const generation = (generations.get(scope) ?? 0) + 1;
    generations.set(scope, generation);
    return generation;
  }

  function isCurrent(scope: string, generation: number) {
    return generations.get(scope) === generation;
  }

  function invalidate(scope: string) {
    controllers.get(scope)?.abort();
    controllers.delete(scope);
    next(scope);
  }

  function begin(scope: string) {
    invalidate(scope);
    const generation = generations.get(scope) ?? 0;
    const controller = new AbortController();
    controllers.set(scope, controller);
    return { generation, signal: controller.signal };
  }

  function finish(scope: string, generation: number) {
    if (isCurrent(scope, generation)) controllers.delete(scope);
  }

  return {
    invalidate,
    isCurrent,
    begin,
    finish,
    next,
  };
}
