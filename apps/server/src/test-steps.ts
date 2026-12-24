export class TestSteps {
  private readonly completed: string[] = [];
  private deadline = 0;

  start(timeout = 5_000) {
    // Report the active step before Bun reports its generic test or hook timeout.
    this.deadline = performance.now() + timeout - 200;
  }

  async step<T>(label: string, run: (signal: AbortSignal) => PromiseLike<T> | T): Promise<T> {
    const start = performance.now();
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    try {
      const timeout = new Promise<never>((_, reject) => {
        timer = setTimeout(
          () => {
            const elapsed = (performance.now() - start).toFixed(1);
            reject(
              new Error(
                `${label} timed out after ${elapsed}ms. Completed steps: ${this.completed.join(", ") || "none"}`,
              ),
            );
            controller.abort();
          },
          Math.max(0, this.deadline - start),
        );
      });
      // Descendants can hold subprocess pipes open after the direct child is killed.
      const result = await Promise.race([timeout, run(controller.signal)]);
      this.completed.push(`${label} (${(performance.now() - start).toFixed(1)}ms)`);
      return result;
    } finally {
      clearTimeout(timer);
    }
  }
}
