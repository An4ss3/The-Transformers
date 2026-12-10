import { backendUrl } from "@/lib/backend";

const claim = /^claims\/[A-Za-z0-9_-]+\/live-plan$/;
const run = /^runs\/run-[a-f0-9]+(?:\/(decision|evidence|reasoning|graph|audit))?$/;
const action = /^runs\/run-[a-f0-9]+\/(what-if|replay)$/;
const maxBytes = 64 * 1024;

function problem(message: string, status: number) {
  return Response.json({ error: { message } }, { status });
}

async function forward(req: Request, context: { params: Promise<{ path: string[] }> }) {
  const host = req.headers.get("host")?.toLowerCase() || "";
  if (!/^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$/.test(host)) {
    return problem("Hôte non autorisé.", 403);
  }
  const { path } = await context.params;
  const key = path.join("/");
  const read = req.method === "GET";
  const allowed = read ? key === "claims" || key === "runs" || claim.test(key) || run.test(key)
    : key === "claims/analyze" || action.test(key);
  if (!allowed) return problem("Endpoint indisponible.", 404);

  let body: string | undefined;
  if (!read) {
    const origin = req.headers.get("origin");
    if (origin && new URL(`http://${host}`).origin !== origin) {
      return problem("Origine non autorisée.", 403);
    }
    if (!req.headers.get("content-type")?.startsWith("application/json")) {
      return problem("Le corps de la requête doit être au format JSON.", 415);
    }
    const declaredLength = Number(req.headers.get("content-length") || 0);
    if (declaredLength > maxBytes) return problem("Requête trop volumineuse.", 413);
    const reader = req.body?.getReader();
    const chunks: Uint8Array[] = [];
    let length = 0;
    if (reader) {
      try {
        for (;;) {
          const { done, value } = await reader.read();
          if (done) break;
          length += value.byteLength;
          if (length > maxBytes) {
            await reader.cancel();
            return problem("Requête trop volumineuse.", 413);
          }
          chunks.push(value);
        }
      } finally {
        reader.releaseLock();
      }
    }
    body = Buffer.concat(chunks).toString("utf8");
  }

  try {
    const target = backendUrl(`/api/${key}`);
    if (read && claim.test(key)) {
      const max = new URL(req.url).searchParams.get("max_attempts");
      if (max !== null) target.searchParams.set("max_attempts", max);
    }
    const response = await fetch(target, {
      method: req.method,
      headers: read ? undefined : { "content-type": "application/json" },
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([req.signal, AbortSignal.timeout(read ? 10_000 : 180_000)]),
    });
    return new Response(response.body, {
      status: response.status,
      headers: { "content-type": "application/json", "cache-control": "no-store" },
    });
  } catch (error) {
    if (error instanceof Error && error.name === "TimeoutError") {
      return problem("L’API n’a pas répondu à temps. Actualisez les analyses avant de relancer.", 504);
    }
    return problem("API VeriClaim indisponible. Vérifiez que FastAPI fonctionne localement.", 503);
  }
}

export const GET = forward;
export const POST = forward;
