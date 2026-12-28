// Thin fetch wrapper for /v1. Dev-only: the tenant key lives in localStorage (README §K).

export class ApiError extends Error {
  constructor(public status: number, message: string, public category?: string) {
    super(message);
  }
}

export function getKey(): string {
  try {
    return localStorage.getItem("apiKey") ?? "";
  } catch {
    return "";
  }
}

export function setKey(key: string) {
  try {
    localStorage.setItem("apiKey", key);
  } catch {
    /* storage unavailable: key lasts for this page only */
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const key = getKey();
  if (key) headers.set("Authorization", `Bearer ${key}`);
  const res = await fetch(path, { ...init, headers });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    // Gateway errors: {error: {category, message, request_id}}; auth/validation errors: {detail}.
    throw new ApiError(res.status, body.error?.message ?? (typeof body.detail === "string" ? body.detail : res.statusText), body.error?.category);
  }
  return res.json();
}

export type Health = { status: string; version: string; db: string };
export type Me = { tenant_id: string; name: string };
