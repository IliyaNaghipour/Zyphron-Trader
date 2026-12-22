import { getAuthToken, refreshAuthToken } from "./client";

export interface WsEvent {
  type: string;
  payload?: Record<string, unknown>;
  [key: string]: unknown;
}

export type WsListener = (ev: WsEvent) => void;
export type WsStatusListener = (connected: boolean) => void;

export class LiveWsClient {
  private ws: WebSocket | null = null;
  private listeners = new Set<WsListener>();
  private statusListeners = new Set<WsStatusListener>();
  private reconnectListeners = new Set<() => void>();
  private closed = false;
  private hasConnectedOnce = false;
  private reconnectTimer: number | null = null;
  private watchdogTimer: number | null = null;
  private lastMsgAt = Date.now();

  subscribe(fn: WsListener): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  onStatusChange(fn: WsStatusListener): () => void {
    this.statusListeners.add(fn);
    return () => this.statusListeners.delete(fn);
  }

  onReconnect(fn: () => void): () => void {
    this.reconnectListeners.add(fn);
    return () => this.reconnectListeners.delete(fn);
  }

  private emitStatus(connected: boolean): void {
    for (const fn of this.statusListeners) fn(connected);
  }

  private startWatchdog(): void {
    if (this.watchdogTimer !== null) return;
    this.watchdogTimer = window.setInterval(() => {
      if (this.closed) return;
      if (this.ws && this.ws.readyState === WebSocket.OPEN && Date.now() - this.lastMsgAt > 25_000) {
        try {
          this.ws.close();
        } catch {
          // ignore
        }
      }
    }, 10_000);
  }

  isConnected(): boolean {
    return this.ws !== null && this.ws.readyState === WebSocket.OPEN;
  }

  ensureConnected(): void {
    if (this.closed) return;
    if (!this.ws || this.ws.readyState === WebSocket.CLOSED || this.ws.readyState === WebSocket.CLOSING) {
      if (this.reconnectTimer !== null) {
        window.clearTimeout(this.reconnectTimer);
        this.reconnectTimer = null;
      }
      this.connect();
    }
  }

  connect(): void {
    this.closed = false;
    this.startWatchdog();
    const tok = getAuthToken() || "";
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const url = `${proto}//${window.location.host}/ws/live?token=${encodeURIComponent(tok)}`;
    try {
      this.ws = new WebSocket(url);
      this.ws.onopen = () => {
        this.lastMsgAt = Date.now();
        this.emitStatus(true);
        if (this.hasConnectedOnce) {
          for (const fn of this.reconnectListeners) fn();
        }
        this.hasConnectedOnce = true;
      };
      this.ws.onmessage = (msg) => {
        this.lastMsgAt = Date.now();
        try {
          const parsed = JSON.parse(msg.data) as WsEvent;
          for (const fn of this.listeners) fn(parsed);
        } catch {
          // ignore malformed messages
        }
      };
      this.ws.onclose = (ev) => {
        this.emitStatus(false);
        this.ws = null;
        if (!this.closed) {
          const scheduleReconnect = () => {
            if (!this.closed) {
              this.reconnectTimer = window.setTimeout(() => this.connect(), 3000);
            }
          };
          if (ev.code === 4401) {
            void refreshAuthToken().finally(scheduleReconnect);
          } else {
            scheduleReconnect();
          }
        }
      };
    } catch {
      this.emitStatus(false);
      if (!this.closed) {
        this.reconnectTimer = window.setTimeout(() => this.connect(), 3000);
      }
    }
  }

  disconnect(): void {
    this.closed = true;
    if (this.reconnectTimer !== null) {
      window.clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    if (this.watchdogTimer !== null) {
      window.clearInterval(this.watchdogTimer);
      this.watchdogTimer = null;
    }
    this.ws?.close();
    this.ws = null;
  }
}
