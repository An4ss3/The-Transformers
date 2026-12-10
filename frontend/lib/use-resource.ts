"use client";

import { useEffect, useState } from "react";
import { readableError, request } from "./http";

export function useResource<T>(path: string) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  useEffect(() => {
    const instance = new AbortController();
    request<T>(path, { signal: instance.signal })
      .then((result) => { if (!instance.signal.aborted) setData(result); })
      .catch((reason) => { if (!instance.signal.aborted) setError(readableError(reason)); });
    return () => instance.abort();
  }, [path]);
  return { data, error };
}
