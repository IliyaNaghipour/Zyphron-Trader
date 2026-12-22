import { Component, StrictMode, type ErrorInfo, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import "./styles/theme.css";
import { App } from "./App";

class RootErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error): { error: Error } {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("PIP Core UI Crash:", error, info);
  }

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          style={{
            minHeight: "100dvh",
            background: "#0b0e11",
            color: "#edf1f7",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            padding: 20,
            textAlign: "center",
            fontFamily: "system-ui, -apple-system, sans-serif",
          }}
        >
          <div style={{ fontSize: 16, fontWeight: 700, color: "#f23645", marginBottom: 8 }}>
            خطا در نمایش ترمینال
          </div>
          <div style={{ fontSize: 12, color: "#94a3b8", marginBottom: 14, maxWidth: 320, wordBreak: "break-word" }}>
            {this.state.error.message}
          </div>
          <button
            type="button"
            onClick={() => window.location.reload()}
            style={{
              background: "#2962ff",
              color: "#fff",
              border: "none",
              borderRadius: 8,
              padding: "8px 16px",
              fontSize: 12,
              fontWeight: 700,
              cursor: "pointer",
            }}
          >
            بارگذاری مجدد
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}

const tgApp = (window as unknown as { Telegram?: { WebApp?: { expand?: () => void; disableVerticalSwipes?: () => void } } }).Telegram?.WebApp;
tgApp?.expand?.();
tgApp?.disableVerticalSwipes?.();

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
