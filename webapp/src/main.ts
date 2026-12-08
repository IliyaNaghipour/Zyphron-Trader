import type { Time } from "lightweight-charts";
import { ChartManager } from "./chart/chartManager";
import { mountDrawer } from "./ui/drawer";

interface TgWebApp {
  initData?: string;
  ready?: () => void;
  requestFullscreen?: () => void;
  addToHomeScreen?: () => void;
}

declare global {
  interface Window {
    Telegram?: { WebApp?: TgWebApp };
  }
}

async function bootstrap(): Promise<void> {
  const tg = window.Telegram?.WebApp;
  tg?.ready?.();
  tg?.requestFullscreen?.();

  const chartRoot = document.getElementById("chart-root");
  if (!chartRoot) return;
  const manager = new ChartManager(chartRoot);

  const now = Math.floor(Date.now() / 1000);
  const sampleBars = Array.from({ length: 60 }, (_, i) => {
    const t = (now - (60 - i) * 900) as Time;
    const base = 2400 + Math.sin(i / 5) * 8;
    return { time: t, open: base, high: base + 3, low: base - 3, close: base + 1.5 };
  });
  manager.setInitialBars(sampleBars);
  manager.setEquityCurve(
    sampleBars.map((b, i) => ({ time: b.time, value: 10000 + i * 5 })),
  );

  mountDrawer(document.body, (tf) => {
    console.info("Selected TF:", tf);
  });

  if (tg?.initData) {
    try {
      const resp = await fetch("/api/auth/tma", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ init_data: tg.initData }),
      });
      if (resp.ok) {
        const { access_token } = (await resp.json()) as { access_token: string };
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        const ws = new WebSocket(`${proto}//${location.host}/ws/live?token=${encodeURIComponent(access_token)}`);
        ws.onmessage = (ev) => {
          const msg = JSON.parse(ev.data as string);
          if (msg.type === "bar" && msg.bar) {
            manager.updateBar(msg.bar);
          }
        };
      }
    } catch {
      // Offline / preview fallback
    }
  }
}

void bootstrap();
