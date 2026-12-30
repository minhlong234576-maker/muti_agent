/**
 * WebSocket client + authenticated REST helper using <meta name="session-token">.
 * Handles close code 1008 / HTTP 401/403 by stopping stale reconnects and reloading.
 */

export function getSessionToken() {
  const meta = document.querySelector('meta[name="session-token"]');
  return meta ? meta.getAttribute('content') || '' : '';
}

function handleSessionExpired() {
  const banner = document.getElementById('sessionExpiredBanner');
  if (banner) banner.classList.remove('hidden');
  setTimeout(() => window.location.reload(), 1200);
}

export async function apiFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set('X-Session-Token', getSessionToken());
  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const resp = await fetch(url, { ...options, headers });
  if (resp.status === 401 || resp.status === 403) {
    handleSessionExpired();
    throw new Error('Session expired or forbidden.');
  }
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(text || `HTTP ${resp.status}`);
  }
  return resp.json();
}

export class OfficeWsClient {
  constructor(onEvent, onStatusChange) {
    this.onEvent = onEvent;
    this.onStatusChange = onStatusChange;
    this.ws = null;
    this.retryDelay = 1000;
    this.stopped = false;
    this.consecutiveFailures = 0;
  }

  connect() {
    if (this.stopped) return;
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const token = encodeURIComponent(getSessionToken());
    const url = `${proto}//${window.location.host}/ws?token=${token}`;

    this.onStatusChange('connecting');
    this.ws = new WebSocket(url);

    this.ws.onopen = () => {
      this.retryDelay = 1000;
      this.consecutiveFailures = 0;
      this.onStatusChange('connected');
    };

    this.ws.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        this.onEvent(data);
      } catch (err) {
        console.error('Invalid WS event:', err);
      }
    };

    this.ws.onclose = async (ev) => {
      this.onStatusChange('disconnected');
      if (ev.code === 1008) {
        // Policy Violation: server restarted & rotated SESSION_TOKEN
        this.stopped = true;
        handleSessionExpired();
        return;
      }
      this.consecutiveFailures += 1;
      if (this.consecutiveFailures >= 2) {
        try {
          await apiFetch('/api/agents');
        } catch (err) {
          // Only stop permanently on 401/403 (handled by apiFetch); keep retrying on network errors.
          if (err && String(err.message).includes('Session expired')) {
            this.stopped = true;
            return;
          }
        }
      }
      if (!this.stopped) {
        setTimeout(() => this.connect(), this.retryDelay);
        this.retryDelay = Math.min(this.retryDelay * 1.8, 10000);
      }
    };
  }

  isConnected() {
    return Boolean(this.ws && this.ws.readyState === WebSocket.OPEN);
  }

  forceReconnect() {
    this.stopped = false;
    this.retryDelay = 1000;
    if (this.ws && this.ws.readyState === WebSocket.CONNECTING) return;
    if (this.ws && this.ws.readyState === WebSocket.OPEN) return;
    this.connect();
  }

  send(command) {
    if (this.isConnected()) {
      this.ws.send(JSON.stringify(command));
      return true;
    }
    return false;
  }
}
