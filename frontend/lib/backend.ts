import "server-only";
import type { Claim, Run, Workspace } from "./contracts";

export function backendUrl(path: string): URL {
  const origin = new URL(process.env.VERICLAIM_API_URL || "http://127.0.0.1:8000");
  if (!["127.0.0.1", "localhost", "[::1]"].includes(origin.hostname) || origin.protocol !== "http:") {
    throw new Error("VERICLAIM_API_URL doit désigner une API HTTP locale.");
  }
  return new URL(path, origin);
}

async function read<T>(path: string): Promise<T> {
  const response = await fetch(backendUrl(path), { cache: "no-store", signal: AbortSignal.timeout(2500) });
  if (!response.ok) throw new Error("API VeriClaim indisponible");
  return response.json() as Promise<T>;
}

export async function loadWorkspace(): Promise<Workspace> {
  try {
    const [claims, runs] = await Promise.all([read<Claim[]>("/api/claims"), read<Run[]>("/api/runs")]);
    return { claims, runs, online: true };
  } catch {
    return { claims: [], runs: [], online: false };
  }
}
