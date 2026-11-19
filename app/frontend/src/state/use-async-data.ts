import { useCallback, useEffect, useRef, useState, type DependencyList } from "react";
import { errorMessage } from "@/api/ledger-api";
import { useSession } from "@/state/session";

export function useAsyncData<T>(loader: () => Promise<T>, deps: DependencyList) {
  const { checkFailure } = useSession();
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;

  useEffect(() => {
    let active = true;
    setData(undefined);
    setError("");
    loaderRef
      .current()
      .then((value) => {
        if (active) setData(value);
      })
      .catch((failure) => {
        if (active) {
          setError(errorMessage(failure));
          checkFailure(failure);
        }
      });
    return () => {
      active = false;
    };
  }, [...deps, revision, checkFailure]);

  const reload = useCallback(() => setRevision((value) => value + 1), []);
  return { data, error, reload };
}
