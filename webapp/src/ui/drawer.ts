export interface MtfRow {
  tf: string;
  status: string;
  trend: number;
  ema_dist_pct: number | null;
  atr: number | null;
}

export interface StatsPayload {
  total_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number;
  profit_factor: number | null;
  net_profit: number;
  commission: number;
  max_abs_dd: number;
  max_pct_dd: number;
  ob_trades: number;
  x123_trades: number;
}

export interface JournalTrade {
  direction: string;
  setup: string;
  net_pl: number;
  r: number | null;
  tp1: boolean;
  tp2: boolean;
  sl: boolean;
}

export interface DrawerController {
  setActiveTf(tf: string): void;
  setMtf(regime: string, rows: MtfRow[]): void;
  setStats(stats: StatsPayload): void;
  setJournal(trades: JournalTrade[]): void;
  setControls(paused: boolean, shadow: boolean): void;
}

export function mountDrawer(
  menuBtn: HTMLElement,
  onTfSelect: (tf: string) => void,
  onTogglePause: () => void,
  onToggleShadow: () => void,
): DrawerController {
  const backdrop = document.createElement("div");
  Object.assign(backdrop.style, {
    position: "fixed",
    inset: "0",
    background: "rgba(0,0,0,0.45)",
    zIndex: "25",
    display: "none",
  });

  const drawer = document.createElement("aside");
  Object.assign(drawer.style, {
    position: "fixed",
    top: "0",
    left: "-290px",
    width: "275px",
    height: "100%",
    zIndex: "30",
    background: "#0d1117",
    borderRight: "1px solid #30363d",
    padding: "max(14px, env(safe-area-inset-top)) 14px 18px 14px",
    boxSizing: "border-box",
    transition: "left 0.2s ease",
    overflowY: "auto",
    fontSize: "12px",
  });

  drawer.innerHTML = `
    <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px;">
      <strong style="font-size:14px;">PIP Core 5.3</strong>
      <button id="drawer-close" type="button" style="background:#21262d;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:4px 9px;cursor:pointer;">✕</button>
    </div>
    <div style="color:#8b949e;margin-bottom:6px;">Timeframe (XAUUSD)</div>
    <div id="tf-row" style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:14px;"></div>
    <div style="color:#8b949e;margin-bottom:6px;">Controls</div>
    <div style="display:flex;gap:8px;margin-bottom:14px;">
      <button id="btn-pause" type="button" style="flex:1;padding:6px;border-radius:6px;border:1px solid #30363d;background:#161b22;color:#e6edf3;cursor:pointer;">Pause: OFF</button>
      <button id="btn-shadow" type="button" style="flex:1;padding:6px;border-radius:6px;border:1px solid #30363d;background:#161b22;color:#e6edf3;cursor:pointer;">Shadow: OFF</button>
    </div>
    <div id="mtf-box" style="margin-bottom:14px;"></div>
    <div id="stats-box" style="margin-bottom:14px;"></div>
    <div id="journal-box"></div>
  `;

  const tfButtons = new Map<string, HTMLButtonElement>();
  const tfRow = drawer.querySelector("#tf-row") as HTMLElement;
  for (const tf of ["15m", "1H", "4H", "1D", "1M"]) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = tf;
    Object.assign(b.style, {
      padding: "5px 10px",
      borderRadius: "6px",
      border: "1px solid #30363d",
      background: "#161b22",
      color: "#e6edf3",
      fontSize: "12px",
      cursor: "pointer",
    });
    b.onclick = () => {
      onTfSelect(tf);
      closeDrawer();
    };
    tfButtons.set(tf, b);
    tfRow.appendChild(b);
  }

  const openDrawer = () => {
    drawer.style.left = "0";
    backdrop.style.display = "block";
  };
  const closeDrawer = () => {
    drawer.style.left = "-290px";
    backdrop.style.display = "none";
  };

  menuBtn.addEventListener("click", openDrawer);
  backdrop.addEventListener("click", closeDrawer);
  drawer.querySelector("#drawer-close")?.addEventListener("click", closeDrawer);

  const btnPause = drawer.querySelector("#btn-pause") as HTMLButtonElement;
  const btnShadow = drawer.querySelector("#btn-shadow") as HTMLButtonElement;
  btnPause.onclick = onTogglePause;
  btnShadow.onclick = onToggleShadow;

  document.body.appendChild(backdrop);
  document.body.appendChild(drawer);

  const mtfBox = drawer.querySelector("#mtf-box") as HTMLElement;
  const statsBox = drawer.querySelector("#stats-box") as HTMLElement;
  const journalBox = drawer.querySelector("#journal-box") as HTMLElement;

  return {
    setActiveTf(active: string) {
      for (const [tf, b] of tfButtons) {
        b.style.background = tf === active ? "#1f6feb" : "#161b22";
        b.style.borderColor = tf === active ? "#388bfd" : "#30363d";
      }
    },
    setMtf(regime: string, rows: MtfRow[]) {
      const items = rows
        .map((r) => {
          const arrow = r.status !== "READY" ? r.status : r.trend === 1 ? "▲ Bull" : r.trend === -1 ? "▼ Bear" : "● Neut";
          const col = r.trend === 1 ? "#26a69a" : r.trend === -1 ? "#ef5350" : "#8b949e";
          return `<div style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid #21262d;">
            <span>${r.tf}</span><span style="color:${col}">${arrow}</span><span>${r.ema_dist_pct !== null ? `${r.ema_dist_pct}%` : "—"}</span>
          </div>`;
        })
        .join("");
      mtfBox.innerHTML = `<div style="color:#8b949e;margin-bottom:4px;">MTF Matrix (${regime})</div>${items}`;
    },
    setStats(st: StatsPayload) {
      const col = st.net_profit >= 0 ? "#26a69a" : "#ef5350";
      statsBox.innerHTML = `
        <div style="color:#8b949e;margin-bottom:4px;">S1 Stats (Net P/L)</div>
        <div style="background:#161b22;border:1px solid #30363d;border-radius:6px;padding:8px;line-height:1.6;">
          <div>Net P/L: <strong style="color:${col}">$${st.net_profit}</strong></div>
          <div>Trades: ${st.total_trades} (W:${st.wins} / L:${st.losses}) · WR: ${st.win_rate_pct}%</div>
          <div>PF: ${st.profit_factor ?? "—"} · MaxDD: ${st.max_pct_dd}%</div>
          <div>OB: ${st.ob_trades} | 1-2-3: ${st.x123_trades}</div>
        </div>`;
    },
    setJournal(trades: JournalTrade[]) {
      if (trades.length === 0) {
        journalBox.innerHTML = `<div style="color:#8b949e;">Journal: No closed trades</div>`;
        return;
      }
      const rows = trades
        .slice(0, 8)
        .map((t) => {
          const col = t.net_pl >= 0 ? "#26a69a" : "#ef5350";
          return `<div style="display:flex;justify-content:space-between;padding:3px 0;border-bottom:1px solid #21262d;">
            <span>${t.direction} ${t.setup}</span>
            <span style="color:${col}">$${t.net_pl} (${t.r ?? 0}R)</span>
          </div>`;
        })
        .join("");
      journalBox.innerHTML = `<div style="color:#8b949e;margin-bottom:4px;">Recent Journal</div>${rows}`;
    },
    setControls(paused: boolean, shadow: boolean) {
      btnPause.textContent = `Pause: ${paused ? "ON" : "OFF"}`;
      btnPause.style.background = paused ? "#9e6a03" : "#161b22";
      btnShadow.textContent = `Shadow: ${shadow ? "ON" : "OFF"}`;
      btnShadow.style.background = shadow ? "#1f6feb" : "#161b22";
    },
  };
}
