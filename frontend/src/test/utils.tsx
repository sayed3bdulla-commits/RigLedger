import { render } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { vi } from "vitest";

import type { Me, Role } from "../api/types";
import { setCsrfToken } from "../api/client";
import { App } from "../App";
import i18n, { type Language } from "../i18n";
import { ROLE_PERMS } from "./rolePerms";
import { Providers } from "../Providers";

export type Handler = (init: RequestInit & { url: string }) => { status: number; body?: unknown; headers?: Record<string, string> };

/** Stub global fetch with a route table: "METHOD /path" -> handler. Records calls. */
export function mockApi(routes: Record<string, Handler>) {
  const calls: Array<{ method: string; url: string; headers: Record<string, string>; body?: string }> = [];
  const fetchMock = vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? "GET";
    calls.push({ method, url, headers: (init.headers ?? {}) as Record<string, string>, body: init.body as string });
    const handler = routes[`${method} ${url}`];
    const res = handler ? handler({ ...init, url }) : { status: 404, body: { detail: "not_found" } };
    return new Response(res.status === 204 ? null : JSON.stringify(res.body ?? {}), {
      status: res.status,
      headers: { "Content-Type": "application/json", ...(res.headers ?? {}) },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export function makeMe(role: Role = "admin"): Me {
  return {
    user: {
      id: 1, username: role, display_name: `Test ${role}`, role, is_active: true, is_owner: role === "admin",
      partner_id: null, last_login_at: null, created_at: "2026-10-29T10:00:00Z",
    },
    permissions: ROLE_PERMS[role],
    csrf_token: "csrf-123",
    session_expires_at: "2026-11-05T10:00:00Z",
  };
}

export async function renderApp(path = "/", lang: Language = "ar") {
  setCsrfToken(null);
  await i18n.changeLanguage(lang);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <Providers queryClient={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </Providers>,
  );
}
