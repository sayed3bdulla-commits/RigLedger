// Thin fetch wrapper. Session lives in an HttpOnly cookie the browser sends itself; this
// module only adds the CSRF header to state-changing requests and turns error responses
// into ApiError with the backend's machine-readable code (e.g. "invalid_credentials").

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    public readonly retryAfterSeconds?: number,
    /** What else the server said with the code (e.g. `count` with 409 currency_in_use). */
    public readonly info?: Record<string, unknown>,
  ) {
    super(code);
    this.name = "ApiError";
  }
}

let csrfToken: string | null = null;

export function setCsrfToken(token: string | null): void {
  csrfToken = token;
}

/** Asks the person for their action password; null means they cancelled. Set by ActionPasswordGate. */
export type ActionPasswordPrompt = (reason: "required" | "not_set" | "wrong") => Promise<string | null>;
let askActionPassword: ActionPasswordPrompt | null = null;

export function setActionPasswordPrompt(prompt: ActionPasswordPrompt | null): void {
  askActionPassword = prompt;
}

/** While several changes are saved together, the password given for the first is used for the rest,
 *  then forgotten (the owner, 2026-12-13: «مرة وحدة تنحفظ التعديلات واكتب كلمة السر»). */
let batchPassword: string | null = null;
let inBatch = false;

/** Runs each change in turn under one action password: asked at most once (again only if it was
 *  wrong), never kept after. Each result says whether that change went through. */
export async function withOnePassword(steps: Array<() => Promise<unknown>>): Promise<Array<{ ok: true } | { ok: false; error: unknown }>> {
  inBatch = true;
  const out: Array<{ ok: true } | { ok: false; error: unknown }> = [];
  try {
    for (const step of steps) {
      try {
        await step();
        out.push({ ok: true });
      } catch (error) {
        out.push({ ok: false, error });
        // Cancelled at the password: the rest would only ask again.
        if (error instanceof ApiError && error.code === "action_cancelled") break;
      }
    }
  } finally {
    inBatch = false;
    batchPassword = null;
  }
  return out;
}

const ACTION_REASON: Record<string, "required" | "not_set"> = {
  action_password_required: "required",
  action_password_not_set: "not_set",
};

type Method = "GET" | "POST" | "PATCH" | "PUT" | "DELETE";

export async function api<T>(
  path: string,
  options: { method?: Method; body?: unknown } = {},
  actionPassword?: string,
): Promise<T> {
  const method = options.method ?? "GET";
  if (!actionPassword && inBatch && batchPassword && method !== "GET") actionPassword = batchPassword;
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && csrfToken) headers["X-CSRF-Token"] = csrfToken;
  if (actionPassword) headers["X-Action-Password"] = actionPassword;

  let res: Response;
  try {
    res = await fetch(path, {
      method,
      headers,
      credentials: "same-origin",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    });
  } catch {
    throw new ApiError(0, "network_error");
  }

  if (res.status === 204) return undefined as T;
  const data: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = (data as { detail?: unknown } | null)?.detail;
    // A detail may also be an object carrying its code and more ({code: "currency_in_use", count: 3}).
    const obj = detail && typeof detail === "object" && !Array.isArray(detail) ? (detail as Record<string, unknown>) : null;
    const code =
      typeof detail === "string" ? detail : typeof obj?.code === "string" ? obj.code : Array.isArray(detail) ? "validation_error" : "server_error";
    const info = obj ?? (data && typeof data === "object" ? (data as Record<string, unknown>) : undefined);
    // The server stopped the action before doing anything, so asking and sending again is safe.
    const reason = code === "wrong_password" && actionPassword ? "wrong" : ACTION_REASON[code];
    if (reason && askActionPassword) {
      const given = await askActionPassword(reason);
      if (given === null) throw new ApiError(0, "action_cancelled");
      if (inBatch) batchPassword = given;
      return api<T>(path, options, given);
    }
    const retry = Number(res.headers.get("Retry-After"));
    throw new ApiError(res.status, code, Number.isFinite(retry) && retry > 0 ? retry : undefined, info);
  }
  return data as T;
}
