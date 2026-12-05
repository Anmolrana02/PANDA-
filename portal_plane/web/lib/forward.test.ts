// Spec P2 A2-A4: the forwarding route passes /api/v1 calls to FastAPI unchanged.
import { describe, expect, it, vi } from "vitest";

import { forward } from "@/lib/forward";

const API_URL = "http://api.test:8000";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("forward", () => {
  it("A2 POST: same status and body come back; the body goes upstream", async () => {
    const fetch = vi.fn(async () =>
      jsonResponse(201, { audit_id: "aud-1", batches: [] }),
    );
    const request = new Request("http://localhost:3000/api/v1/audits", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ name: "Week 1", npis: ["1000000004"] }),
    });

    const response = await forward(request, ["audits"], {
      apiUrl: API_URL,
      fetch,
    });

    expect(response.status).toBe(201);
    expect(await response.json()).toEqual({ audit_id: "aud-1", batches: [] });
    const [url, init] = fetch.mock.lastCall as unknown as [string, RequestInit];
    expect(url).toBe("http://api.test:8000/api/v1/audits");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      name: "Week 1",
      npis: ["1000000004"],
    });
  });

  it("A3 upstream unreachable: 503 API_UNAVAILABLE", async () => {
    const fetch = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const request = new Request("http://localhost:3000/api/v1/health");

    const response = await forward(request, ["health"], {
      apiUrl: API_URL,
      fetch,
    });

    expect(response.status).toBe(503);
    const body = await response.json();
    expect(body.code).toBe("API_UNAVAILABLE");
    expect(typeof body.message).toBe("string");
    expect(JSON.stringify(body)).not.toContain("api.test");
  });

  it("A4 the query string reaches upstream unchanged", async () => {
    const fetch = vi.fn(async () => jsonResponse(200, []));
    const request = new Request(
      "http://localhost:3000/api/v1/providers?q=123&limit=5",
    );

    await forward(request, ["providers"], { apiUrl: API_URL, fetch });

    expect(fetch).toHaveBeenLastCalledWith(
      "http://api.test:8000/api/v1/providers?q=123&limit=5",
      expect.objectContaining({ method: "GET" }),
    );
  });

  it("error answers pass back unchanged", async () => {
    const fetch = vi.fn(async () =>
      jsonResponse(404, { code: "NOT_FOUND", message: "not found" }),
    );
    const request = new Request("http://localhost:3000/api/v1/batches/bat-x");

    const response = await forward(request, ["batches", "bat-x"], {
      apiUrl: API_URL,
      fetch,
    });

    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({
      code: "NOT_FOUND",
      message: "not found",
    });
  });

  it("path pieces are encoded again, and a trailing slash on the API URL is fine", async () => {
    const fetch = vi.fn(async () => jsonResponse(200, {}));
    const request = new Request(
      "http://localhost:3000/api/v1/cases/a%2Fb/fields",
    );

    await forward(request, ["cases", "a/b", "fields"], {
      apiUrl: `${API_URL}/`,
      fetch,
    });

    expect(fetch).toHaveBeenLastCalledWith(
      "http://api.test:8000/api/v1/cases/a%2Fb/fields",
      expect.anything(),
    );
  });

  it("an upstream that never answers times out as 503", async () => {
    const fetch = vi.fn(
      (_url: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () =>
            reject(new DOMException("aborted")),
          );
        }),
    );
    const request = new Request("http://localhost:3000/api/v1/health");

    const response = await forward(request, ["health"], {
      apiUrl: API_URL,
      fetch,
      timeoutMs: 20,
    });

    expect(response.status).toBe(503);
  });
});
