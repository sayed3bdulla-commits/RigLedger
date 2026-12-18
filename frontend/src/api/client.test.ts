import { describe, expect, it } from "vitest";

import { mockApi } from "../test/utils";
import { api, ApiError, setCsrfToken } from "./client";

describe("api client", () => {
  it("sends the CSRF header on mutations only", async () => {
    const calls = mockApi({
      "GET /api/x": () => ({ status: 200, body: { ok: 1 } }),
      "POST /api/x": () => ({ status: 204 }),
    });
    setCsrfToken("tok");
    await api("/api/x");
    await api("/api/x", { method: "POST", body: { a: 1 } });
    expect(calls[0].headers["X-CSRF-Token"]).toBeUndefined();
    expect(calls[1].headers["X-CSRF-Token"]).toBe("tok");
    expect(calls[1].headers["Content-Type"]).toBe("application/json");
    expect(calls[1].body).toBe('{"a":1}');
  });

  it("maps backend error codes and Retry-After", async () => {
    mockApi({
      "POST /api/auth/login": () => ({
        status: 429, body: { detail: "too_many_attempts" }, headers: { "Retry-After": "120" },
      }),
    });
    const err = await api("/api/auth/login", { method: "POST", body: {} }).catch((e) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 429, code: "too_many_attempts", retryAfterSeconds: 120 });
  });

  it("maps FastAPI validation errors", async () => {
    mockApi({ "POST /api/users": () => ({ status: 422, body: { detail: [{ msg: "x" }] } }) });
    await expect(api("/api/users", { method: "POST", body: {} })).rejects.toMatchObject({
      code: "validation_error",
    });
  });
});
