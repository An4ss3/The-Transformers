import { backendUrl } from "@/lib/backend";

const claim = /^claims\/[A-Za-z0-9_-]+\/live-plan$/;
const run = /^runs\/run-[a-f0-9]{12}(?:\/(decision|evidence|reasoning|graph|audit|images))?$/;
const image = /^runs\/run-[a-f0-9]{12}\/images\/[A-Za-z0-9_-]{1,100}\/(inference|original)$/;
const action = /^runs\/run-[a-f0-9]{12}\/(what-if|replay)$/;
const maxBytes = 64 * 1024;
const uploadMaxBytes = (8 * 5 * 1024 + 256 + 64) * 1024;

function problem(message: string, status: number) {
  return Response.json({ error: { message } }, { status });
}

async function boundedBody(req: Request, limit: number): Promise<Uint8Array<ArrayBuffer> | null> {
  const declaredLength = Number(req.headers.get("content-length") || 0);
  if (!Number.isSafeInteger(declaredLength) || declaredLength > limit) return null;
  const reader = req.body?.getReader();
  if (!reader) return new Uint8Array(0);
  const chunks: Uint8Array[] = [];
  let length = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      length += value.byteLength;
      if (length > limit) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const body = new Uint8Array(length);
  let position = 0;
  for (const chunk of chunks) {
    body.set(chunk, position);
    position += chunk.byteLength;
  }
  return body;
}

async function forward(req: Request, context: { params: Promise<{ path: string[] }> }) {
  const host = req.headers.get("host")?.toLowerCase() || "";
  if (!/^(?:localhost|127\.0\.0\.1|\[::1\])(?::\d{1,5})?$/.test(host)) {
    return problem("Hôte non autorisé.", 403);
  }
  const { path } = await context.params;
  const key = path.join("/");
  const read = req.method === "GET";
  const upload = key === "claims/upload";
  const isImage = image.test(key);
  const allowed = read
    ? ["claims", "runs", "assistant", "scenarios/options"].includes(key) ||
      claim.test(key) || run.test(key) || isImage
    : ["claims/analyze", "assistant"].includes(key) || upload || action.test(key);
  if (!allowed) return problem("Endpoint indisponible.", 404);

  let body: Uint8Array<ArrayBuffer> | undefined;
  const type = req.headers.get("content-type") || "";
  try {
    if (!read) {
      const origin = req.headers.get("origin");
      if (origin && new URL(`http://${host}`).origin !== origin) {
        return problem("Origine non autorisée.", 403);
      }
      const expected = upload ? "multipart/form-data" : "application/json";
      if (type.split(";")[0].trim().toLowerCase() !== expected) {
        return problem("Format du corps de requête non autorisé.", 415);
      }
      const incoming = await boundedBody(req, upload ? uploadMaxBytes : maxBytes);
      if (!incoming) return problem("Requête trop volumineuse.", 413);
      body = incoming;
    }

    const target = backendUrl(`/api/${key}`);
    if (read && claim.test(key)) {
      const max = new URL(req.url).searchParams.get("max_attempts");
      if (max !== null) target.searchParams.set("max_attempts", max);
    }
    const response = await fetch(target, {
      method: req.method,
      headers: read ? undefined : { "content-type": type },
      body,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.any([req.signal, AbortSignal.timeout(read ? 10_000 : 180_000)]),
    });
    if (isImage && response.ok && response.headers.get("content-type") !== "image/png") {
      return problem("Aperçu d’image non valide.", 502);
    }
    return new Response(response.body, {
      status: response.status,
      headers: {
        "content-type": isImage && response.ok ? "image/png" : "application/json",
        "cache-control": "no-store",
        "x-content-type-options": "nosniff",
      },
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
