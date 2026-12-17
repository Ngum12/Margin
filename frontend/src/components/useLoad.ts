import { useCallback, useEffect, useState } from "react";

export type Load<T> =
  { status: "loading" } | { status: "error"; error: unknown } | { status: "ready"; data: T };

/** Load data on mount (and when `deps` change). `reload` fetches again; `set` replaces it. */
export function useLoad<T>(loader: () => Promise<T>, deps: readonly unknown[], pollMs?: number) {
  const [state, setState] = useState<Load<T>>({ status: "loading" });
  const [version, setVersion] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    loader()
      .then((data) => {
        if (!cancelled) setState({ status: "ready", data });
      })
      .catch((error: unknown) => {
        if (!cancelled) setState({ status: "error", error });
      })
      .finally(() => {
        // Delay after completion so a slow school server can finish before the next poll.
        if (!cancelled && pollMs)
          timer = setTimeout(() => {
            setVersion((v) => v + 1);
          }, pollMs);
      });
    return () => {
      clearTimeout(timer);
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- deps are supplied by the caller
  }, [...deps, version, pollMs]);

  const reload = useCallback(() => {
    setVersion((v) => v + 1);
  }, []);
  const set = useCallback((data: T) => {
    setState({ status: "ready", data });
  }, []);
  return { state, reload, set };
}
