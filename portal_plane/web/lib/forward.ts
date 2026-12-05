// Forwards a browser call on /api/v1/* to the portal API (spec P2 A3).
// Server only (imported by the route file alone): the browser never learns
// where FastAPI is. The API's status and body come back unchanged. Bodies are
// never logged.

export const DEFAULT_API_URL = "http://localhost:8000";
export const FORWARD_TIMEOUT_MS = 30_000;

const UNAVAILABLE = {
  code: "API_UNAVAILABLE",
  message: "The portal API is not reachable",
};

export interface ForwardOptions {
  apiUrl: string;
  fetch?: typeof globalThis.fetch;
  timeoutMs?: number;
}

/** `PANDA_API_URL`, or the local default when it is unset or blank. */
export function apiUrlFromEnv(
  env: Record<string, string | undefined> = process.env,
): string {
  return env.PANDA_API_URL?.trim() || DEFAULT_API_URL;
}

function upstreamUrl(request: Request, path: string[], apiUrl: string): string {
  const base = apiUrl.replace(/\/+$/, "");
  const pieces = path.map(encodeURIComponent).join("/");
  return `${base}/api/v1/${pieces}${new URL(request.url).search}`;
}

export async function forward(
  request: Request,
  path: string[],
  options: ForwardOptions,
): Promise<Response> {
  const doFetch = options.fetch ?? ((...args) => globalThis.fetch(...args));
  const init: RequestInit = {
    method: request.method,
    headers: { accept: "application/json" },
    signal: AbortSignal.timeout(options.timeoutMs ?? FORWARD_TIMEOUT_MS),
    cache: "no-store",
  };
  if (request.method !== "GET" && request.method !== "HEAD") {
    init.headers = {
      accept: "application/json",
      "content-type": "application/json",
    };
    init.body = await request.text();
  }
  let upstream: Response;
  let body: ArrayBuffer;
  try {
    upstream = await doFetch(upstreamUrl(request, path, options.apiUrl), init);
    body = await upstream.arrayBuffer();
  } catch {
    return Response.json(UNAVAILABLE, { status: 503 });
  }
  const headers = new Headers();
  const type = upstream.headers.get("content-type");
  if (type) headers.set("content-type", type);
  return new Response(body, { status: upstream.status, headers });
}
