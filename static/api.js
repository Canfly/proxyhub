let password = "";

export function setPassword(value) {
  password = value;
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export async function getJSON(url, options) {
  const headers = new Headers(options?.headers);
  if (password) headers.set("X-ProxyHub-Password", password);
  const response = await fetch(url, { ...options, headers, cache: "no-store" });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(typeof body?.detail === "string" ? body.detail : `Ошибка запроса (${response.status})`, response.status);
  }
  return response.json();
}

export function postJSON(url, body) {
  return getJSON(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export function readPreference(key, fallback) {
  try { return JSON.parse(localStorage.getItem(`proxyhub_${key}`)) ?? fallback; }
  catch { return fallback; }
}

export function savePreference(key, value) {
  try { localStorage.setItem(`proxyhub_${key}`, JSON.stringify(value)); }
  catch { /* the panel works without browser storage */ }
}
