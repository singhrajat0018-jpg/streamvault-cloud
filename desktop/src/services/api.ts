const KEY = "sv_api_base";
const TOK = "sv_token";
export const getBase = () => localStorage.getItem(KEY) || "http://127.0.0.1:8000";
export const setBase = (v: string) => localStorage.setItem(KEY, v.replace(/\/$/, ""));
export const getToken = () => localStorage.getItem(TOK) || "";
export const setToken = (v: string) => (v ? localStorage.setItem(TOK, v) : localStorage.removeItem(TOK));

export async function api<T = any>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const res = await fetch(`${getBase()}${path}`, {
    ...init,
    headers: { ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
               ...(token ? { Authorization: `Bearer ${token}` } : {}), ...(init.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as any).detail || `Request failed (${res.status})`);
  return data as T;
}

export function uploadWithProgress(file: File, onProgress: (pct: number) => void): Promise<any> {
  return new Promise((resolve, reject) => {
    const fd = new FormData(); fd.append("file", file);
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${getBase()}/media/upload`);
    const token = getToken(); if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(Math.round((e.loaded / e.total) * 100)); };
    xhr.onload = () => { try { const d = JSON.parse(xhr.responseText); if (xhr.status >= 200 && xhr.status < 300) resolve(d); else reject(new Error(d.detail || "upload failed")); } catch { reject(new Error("upload failed")); } };
    xhr.onerror = () => reject(new Error("network error — is the cloud API reachable?"));
    xhr.send(fd);
  });
}

export function wsUrl(path: string) {
  const base = getBase().replace(/^http/, "ws");
  return `${base}${path}?token=${encodeURIComponent(getToken())}`;
}

export const fmtBytes = (n = 0) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : n >= 1e3 ? `${(n / 1e3).toFixed(0)} KB` : `${n} B`;
export const fmtDur = (s = 0) => { const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60); return h ? `${h}h ${m}m` : `${m}m ${sec}s`; };
export const fmtClock = (s = 0) => { const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60); return [h, m, sec].map((v) => String(v).padStart(2, "0")).join(":"); };
