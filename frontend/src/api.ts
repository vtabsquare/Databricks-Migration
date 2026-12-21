const API = import.meta.env.VITE_API_URL || '/api';
export const token = () => localStorage.getItem('mf_token') || '';

export function getDeviceWorkspaceId(): string {
  let wid = localStorage.getItem('mf_device_ws_id');
  if (!wid) {
    const rand = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID().replace(/-/g, '').slice(0, 16)
      : Math.random().toString(36).slice(2) + Date.now().toString(36);
    wid = `ws_${rand}`;
    localStorage.setItem('mf_device_ws_id', wid);
  }
  return wid;
}

// Global API Activity Tracker for Universal Live Loading Animation
let activeRequestCount = 0;
const activityListeners = new Set<(count: number) => void>();

export function subscribeApiActivity(cb: (count: number) => void) {
  activityListeners.add(cb);
  cb(activeRequestCount);
  return () => {
    activityListeners.delete(cb);
  };
}

function notifyActivity(delta: number) {
  activeRequestCount = Math.max(0, activeRequestCount + delta);
  activityListeners.forEach((cb) => {
    try {
      cb(activeRequestCount);
    } catch {
      // ignore
    }
  });
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent('api_activity', { detail: { activeCount: activeRequestCount } }));
  }
}

/** `quiet` requests (background polling) don't trigger the global loading animation. */
export async function api<T>(path: string, { quiet = false, ...init }: RequestInit & { quiet?: boolean } = {}): Promise<T> {
  if (!quiet) notifyActivity(1);
  try {
    const h = new Headers(init.headers);
    if (!h.has('Content-Type')) h.set('Content-Type', 'application/json');
    if (token()) h.set('Authorization', `Bearer ${token()}`);
    h.set('X-Workspace-Id', getDeviceWorkspaceId());
    const r = await fetch(`${API}${path}`, { ...init, headers: h });
    const rawText = await r.text().catch(() => '');
    const isHtml = /^\s*</.test(rawText) || (r.headers.get('content-type') || '').includes('text/html');
    let payload: any = {};
    try {
      payload = rawText && !isHtml ? JSON.parse(rawText) : {};
    } catch {
      payload = {};
    }
    if (!payload.detail && !r.ok) {
      if (isHtml) {
        payload = { detail: `Gateway timeout / temporary proxy error (HTTP ${r.status}). Backend job may still be running.` };
      } else {
        const clean = rawText.trim().slice(0, 300);
        payload = { detail: clean || r.statusText || `HTTP ${r.status}` };
      }
    }
    if (r.status === 401) {
      localStorage.removeItem('mf_token');
      window.dispatchEvent(new Event('auth_expired'));
    }
    if (!r.ok) throw new Error(payload.detail || r.statusText || `HTTP ${r.status}`);
    return payload as T;
  } finally {
    if (!quiet) notifyActivity(-1);
  }
}

export async function downloadApi(path: string, filenameFallback = 'migration-log.csv') {
  notifyActivity(1);
  try {
    const h = new Headers();
    if (token()) h.set('Authorization', `Bearer ${token()}`);
    h.set('X-Workspace-Id', getDeviceWorkspaceId());
    let r: Response | null = null;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        r = await fetch(`${API}${path}`, { headers: h });
        break;
      } catch (err) {
        if (attempt === 0) {
          await new Promise((resolve) => setTimeout(resolve, 1200));
          continue;
        }
        const msg = err instanceof Error ? err.message : '';
        throw new Error(
          /failed to fetch|network/i.test(msg)
            ? 'Download interrupted (server busy or connection dropped). Click "Download again" to retry.'
            : msg || 'Download failed'
        );
      }
    }
    if (!r) throw new Error('Download failed');
    if (!r.ok) {
      const payload = await r.json().catch(() => ({ detail: r.statusText }));
      throw new Error(payload.detail || r.statusText);
    }
    const blob = await r.blob();
    const cd = r.headers.get('content-disposition') || '';
    const m = cd.match(/filename="?([^";]+)"?/i);
    const name = m?.[1] || filenameFallback;
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  } finally {
    notifyActivity(-1);
  }
}
