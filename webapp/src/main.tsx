import { Component, StrictMode, type ErrorInfo, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/theme.css";
import { App } from "./App";

const runtimeErrors: string[] = [];

function recordRuntimeError(kind: string, message: string): void {
  const entry = `[${kind}] ${message}`;
  runtimeErrors.push(entry);
  if (runtimeErrors.length > 10) runtimeErrors.shift();
}

window.addEventListener("error", (ev) => {
  const msg = ev.error instanceof Error ? ev.error.message : ev.message || "Unknown script error";
  recordRuntimeError("error", msg);
});

window.addEventListener("unhandledrejection", (ev) => {
  const reason = ev.reason instanceof Error ? ev.reason.message : String(ev.reason ?? "Unhandled rejection");
  recordRuntimeError("promise", reason);
});

function resetLocalCacheAndReload(): void {
  try {
    window.localStorage.removeItem("pip_pending_otp_v1");
    window.localStorage.removeItem("pip_web_auth_pip_refresh_token");
  } catch {
    // ignore storage errors
  }
  try {
    window.sessionStorage.clear();
  } catch {
    // ignore storage errors
  }
  window.location.reload();
}

interface RootErrorBoundaryState {
  error: Error | null;
  componentStack: string;
  copied: boolean;
}

class RootErrorBoundary extends Component<{ children: ReactNode }, RootErrorBoundaryState> {
  state: RootErrorBoundaryState = { error: null, componentStack: "", copied: false };

  static getDerivedStateFromError(error: Error): Partial<RootErrorBoundaryState> {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("PIP Core UI Crash:", error, info);
    recordRuntimeError("react", error.message);
    this.setState({ componentStack: info.componentStack || "" });
  }

  private handleCopyReport = async (): Promise<void> => {
    const report = [
      `Error: ${this.state.error?.message || "unknown"}`,
      `UA: ${navigator.userAgent}`,
      `URL: ${window.location.href}`,
      this.state.componentStack ? `Component: ${this.state.componentStack.trim().slice(0, 400)}` : "",
      runtimeErrors.length > 0 ? `Recent: ${runtimeErrors.join(" | ")}` : "",
    ]
      .filter(Boolean)
      .join("\n");
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(report);
        this.setState({ copied: true });
        window.setTimeout(() => this.setState({ copied: false }), 2500);
      }
    } catch {
      // ignore clipboard errors
    }
  };

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          dir="rtl"
          style={{
            minHeight: "100dvh",
            background: "#070a0f",
            color: "#edf1f7",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            padding: 20,
            textAlign: "center",
            fontFamily: "system-ui, -apple-system, Tahoma, sans-serif",
            gap: 10,
          }}
        >
          <div style={{ fontSize: 16, fontWeight: 700, color: "#f43f5e" }}>
            خطا در نمایش ترمینال
          </div>
          <div
            style={{
              fontSize: 12,
              color: "#cbd5e1",
              background: "#0f131b",
              border: "1px solid #262e3d",
              borderRadius: 10,
              padding: "10px 12px",
              maxWidth: 340,
              width: "100%",
              wordBreak: "break-word",
              direction: "ltr",
              textAlign: "left",
            }}
          >
            {this.state.error.message}
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 8, width: "100%", maxWidth: 260 }}>
            <button
              type="button"
              onClick={() => window.location.reload()}
              style={{
                background: "#2962ff",
                color: "#fff",
                border: "none",
                borderRadius: 8,
                padding: "10px 16px",
                fontSize: 13,
                fontWeight: 700,
                cursor: "pointer",
              }}
            >
              بارگذاری مجدد
            </button>
            <button
              type="button"
              onClick={() => void this.handleCopyReport()}
              style={{
                background: "#161b26",
                color: "#e2e8f0",
                border: "1px solid #39445a",
                borderRadius: 8,
                padding: "9px 14px",
                fontSize: 12,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              {this.state.copied ? "گزارش خطا کپی شد ✓" : "کپی گزارش خطا"}
            </button>
            <button
              type="button"
              onClick={resetLocalCacheAndReload}
              style={{
                background: "transparent",
                color: "#fda4af",
                border: "1px solid rgba(244,63,94,0.45)",
                borderRadius: 8,
                padding: "8px 14px",
                fontSize: 11.5,
                fontWeight: 600,
                cursor: "pointer",
              }}
            >
              پاکسازی کش محلی و ورود مجدد
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}

try {
  const tgApp = (window as unknown as { Telegram?: { WebApp?: { expand?: () => void; disableVerticalSwipes?: () => void } } }).Telegram?.WebApp;
  tgApp?.expand?.();
  tgApp?.disableVerticalSwipes?.();
} catch {
  // ignore non-Telegram environments
}

const rootEl = document.getElementById("root");
if (rootEl) {
  createRoot(rootEl).render(
    <StrictMode>
      <RootErrorBoundary>
        <App />
      </RootErrorBoundary>
    </StrictMode>,
  );
}
