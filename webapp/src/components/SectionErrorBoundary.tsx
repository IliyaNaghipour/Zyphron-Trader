import { Component, type ErrorInfo, type ReactNode } from "react";

interface SectionErrorBoundaryProps {
  sectionName: string;
  children: ReactNode;
}

interface SectionErrorBoundaryState {
  error: Error | null;
}

export class SectionErrorBoundary extends Component<SectionErrorBoundaryProps, SectionErrorBoundaryState> {
  state: SectionErrorBoundaryState = { error: null };

  static getDerivedStateFromError(error: Error): SectionErrorBoundaryState {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error(`PIP Core section crash (${this.props.sectionName}):`, error, info);
  }

  componentDidUpdate(prevProps: SectionErrorBoundaryProps): void {
    if (this.state.error && prevProps.sectionName !== this.props.sectionName) {
      this.setState({ error: null });
    }
  }

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div
          style={{
            flex: 1,
            minHeight: 0,
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            justifyContent: "center",
            padding: 20,
            textAlign: "center",
            background: "var(--bg-0)",
            color: "var(--text-1)",
            gap: 10,
          }}
        >
          <div style={{ fontSize: 15, fontWeight: 700, color: "#fb7185" }}>
            خطا در بارگذاری بخش {this.props.sectionName}
          </div>
          <div style={{ fontSize: 12, color: "var(--text-2)", maxWidth: 320, wordBreak: "break-word", direction: "ltr" }}>
            {this.state.error.message}
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => this.setState({ error: null })}
            >
              تلاش مجدد
            </button>
            <button
              type="button"
              className="btn"
              onClick={() => window.location.reload()}
            >
              بارگذاری مجدد
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
