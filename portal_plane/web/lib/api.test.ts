// Spec P2 A1: the typed API client.
import { describe, expect, it, vi } from "vitest";

import { ApiError, createApi } from "@/lib/api";

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("A1 error answers", () => {
  it("409 BATCH_NOT_TAKEN becomes ApiError with status and code", async () => {
    const fetch = vi.fn(async () =>
      jsonResponse(409, {
        code: "BATCH_NOT_TAKEN",
        message: "take the batch first",
      }),
    );
    const api = createApi({ fetch });
    const error = await api
      .saveAction("pcase-1", {
        finding_key: "phone|HPHC|PL-0001",
        decision: "OUTREACH",
        decided_value: null,
        feedback: null,
      })
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 409,
      code: "BATCH_NOT_TAKEN",
      message: "take the batch first",
    });
  });

  it("the whole body stays on the error (missing of BATCH_INCOMPLETE)", async () => {
    const missing = [{ case_id: "pcase-1", report_missing: true, keys: [] }];
    const fetch = vi.fn(async () =>
      jsonResponse(409, {
        code: "BATCH_INCOMPLETE",
        message: "not done",
        missing,
      }),
    );
    const error = await createApi({ fetch })
      .finishBatch("bat-1")
      .catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).body).toMatchObject({ missing });
  });

  it("an answer that is not JSON becomes 503 API_UNAVAILABLE", async () => {
    const fetch = vi.fn(
      async () => new Response("<html>bad gateway</html>", { status: 502 }),
    );
    const error = await createApi({ fetch })
      .health()
      .catch((caught: unknown) => caught);
    expect(error).toMatchObject({ status: 503, code: "API_UNAVAILABLE" });
  });

  it("a network failure becomes 503 API_UNAVAILABLE", async () => {
    const fetch = vi.fn(async () => {
      throw new TypeError("fetch failed");
    });
    const error = await createApi({ fetch })
      .health()
      .catch((caught: unknown) => caught);
    expect(error).toMatchObject({ status: 503, code: "API_UNAVAILABLE" });
  });
});

describe("requests", () => {
  it("calls the relative /api/v1 path with the query and JSON body", async () => {
    const fetch = vi.fn(async () => jsonResponse(200, []));
    const api = createApi({ fetch });
    await api.searchProviders("smi th", 5);
    expect(fetch).toHaveBeenLastCalledWith(
      "/api/v1/providers?q=smi+th&limit=5",
      expect.objectContaining({ method: "GET" }),
    );

    fetch.mockResolvedValueOnce(jsonResponse(201, { audit_id: "aud-1" }));
    await api.createAudit({ name: "Week 1", npis: ["1000000004"] });
    const [url, init] = fetch.mock.lastCall as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/audits");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      name: "Week 1",
      npis: ["1000000004"],
    });
  });

  it("puts ids and finding keys into the path safely", async () => {
    const fetch = vi.fn(async () => jsonResponse(200, []));
    await createApi({ fetch }).getHistory("pcase-1", "phone|HPHC|PL 1");
    expect(fetch).toHaveBeenLastCalledWith(
      "/api/v1/cases/pcase-1/history?finding_key=phone%7CHPHC%7CPL+1",
      expect.anything(),
    );
  });
});
