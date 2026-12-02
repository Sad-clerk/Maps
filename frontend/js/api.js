// Обращение к серверу: все запросы к API идут через эту обёртку.

const TOKEN_KEY = "walks.token";

function readToken() {
  try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
}

let token = readToken();
let onUnauthorized = () => {};

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export function setToken(value) {
  token = value || null;
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch { /* хранилище недоступно — работаем до перезагрузки страницы */ }
}

export function hasToken() {
  return Boolean(token);
}

/** Что делать, если сервер ответил «сессия недействительна». */
export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler;
}

async function request(method, url, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (body instanceof FormData) {
    payload = body;
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(url, { method, headers, body: payload });
  } catch {
    throw new ApiError(0, "Нет связи с сервером. Проверьте, что он запущен.");
  }

  let data = null;
  try { data = await response.json(); } catch { /* ответ без тела */ }

  if (!response.ok) {
    if (response.status === 401 && token && !url.endsWith("/auth/login")) {
      setToken(null);
      onUnauthorized();
    }
    const detail = data && data.detail;
    throw new ApiError(
      response.status,
      typeof detail === "string" ? detail : `Сервер ответил ошибкой (${response.status}).`,
    );
  }
  return data;
}

export const api = {
  get: (url) => request("GET", url),
  post: (url, body) => request("POST", url, body === undefined ? {} : body),
  put: (url, body) => request("PUT", url, body),
  del: (url) => request("DELETE", url),
};
