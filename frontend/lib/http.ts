export async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`/gateway/${path}`, { cache: "no-store", ...options });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error?.message || `Erreur API (${response.status}).`);
  return data as T;
}

export function post<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function readableError(value: unknown): string {
  return value instanceof Error ? value.message : "Opération indisponible.";
}

export function download(name: string, payload: unknown) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2) + "\n"], {
    type: "application/json",
  }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
