import { goto } from "$app/navigation";
import { base } from "$app/paths";
import type { Session } from "$lib/types";

const API_BASE = `${base}/api`;
const LOGIN_PATH = `${base}/login`;
const LOGIN_ENDPOINT = "/login";

let csrfToken: string | null = null;

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function isOnLoginPage(): boolean {
  if (typeof window === "undefined") return false;
  return window.location.pathname === LOGIN_PATH ||
    window.location.pathname === `${LOGIN_PATH}/`;
}

function errorDetail(data: unknown, fallback: string): string {
  if (data && typeof data === "object" && "detail" in data) {
    const detail = (data as { detail: unknown }).detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item) =>
          item && typeof item === "object" && "msg" in item
            ? String((item as { msg: unknown }).msg)
            : JSON.stringify(item),
        )
        .join("; ");
    }
    if (detail != null) return JSON.stringify(detail) ?? String(detail);
  }
  return fallback;
}

async function redirectToLogin(): Promise<void> {
  if (isOnLoginPage()) return;
  await goto(LOGIN_PATH);
}

export async function api<T>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");

  const isFormData = typeof FormData !== "undefined" && init.body instanceof FormData;
  if (init.body != null && !isFormData && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (method !== "GET" && method !== "HEAD" && csrfToken) {
    headers.set("X-CSRF-Token", csrfToken);
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    method,
    headers,
    credentials: "same-origin",
  });

  // A 401 from the login endpoint means a wrong password, not an expired
  // session. Let it fall through so the server detail reaches the login page.
  if (response.status === 401 && path !== LOGIN_ENDPOINT) {
    csrfToken = null;
    await redirectToLogin();
    throw new ApiError("登录已过期，请重新登录", 401);
  }

  if (!response.ok) {
    let data: unknown = null;
    try {
      data = await response.json();
    } catch {
      // Non-JSON error body; fall back to the status text.
    }
    throw new ApiError(
      errorDetail(data, response.statusText || `请求失败 (${response.status})`),
      response.status,
    );
  }

  if (response.status === 204) {
    return undefined as T;
  }

  const text = await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export async function getSession(): Promise<Session> {
  const session = await api<Session>("/session");
  csrfToken = session.csrf_token;
  return session;
}

export async function login(password: string): Promise<Session> {
  await api<{ ok: boolean }>("/login", {
    method: "POST",
    body: JSON.stringify({ password }),
  });
  return getSession();
}

export async function logout(): Promise<void> {
  try {
    await api<{ ok: boolean }>("/logout", { method: "POST" });
  } finally {
    csrfToken = null;
  }
}
