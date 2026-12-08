export function mountDrawer(root: HTMLElement, onTfSelect: (tf: string) => void): void {
  const toggleBtn = document.createElement("button");
  toggleBtn.textContent = "PIP 5.3";
  Object.assign(toggleBtn.style, {
    position: "fixed",
    top: "10px",
    left: "10px",
    zIndex: "20",
    padding: "6px 10px",
    borderRadius: "8px",
    border: "1px solid #30363d",
    background: "rgba(22,27,34,0.85)",
    color: "#e6edf3",
    fontSize: "12px",
    cursor: "pointer",
  });

  const drawer = document.createElement("aside");
  Object.assign(drawer.style, {
    position: "fixed",
    top: "0",
    left: "-260px",
    width: "240px",
    height: "100%",
    zIndex: "30",
    background: "rgba(13,17,23,0.96)",
    borderRight: "1px solid #30363d",
    padding: "14px",
    boxSizing: "border-box",
    transition: "left 0.2s ease",
    overflowY: "auto",
  });

  const tfs = ["1m", "5m", "15m", "1H", "4H", "1D", "1M"];
  const tfRow = document.createElement("div");
  tfRow.style.display = "flex";
  tfRow.style.flexWrap = "wrap";
  tfRow.style.gap = "6px";
  for (const tf of tfs) {
    const b = document.createElement("button");
    b.textContent = tf;
    Object.assign(b.style, {
      padding: "4px 8px",
      borderRadius: "6px",
      border: "1px solid #30363d",
      background: "#161b22",
      color: "#e6edf3",
      fontSize: "12px",
    });
    b.onclick = () => {
      onTfSelect(tf);
      drawer.style.left = "-260px";
    };
    tfRow.appendChild(b);
  }

  drawer.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
    <strong>PIP Core 5.3</strong>
    <span id="drawer-close" style="cursor:pointer;padding:4px 8px;">✕</span>
  </div>
  <div style="font-size:12px;color:#8b949e;margin-bottom:6px;">7TF Matrix</div>`;
  drawer.appendChild(tfRow);

  const info = document.createElement("div");
  info.style.marginTop = "14px";
  info.style.fontSize = "12px";
  info.innerHTML = `<div>Strategies: S1 / S2 / S3 / S4</div><div>Calendar &amp; Journal: Live</div>`;
  drawer.appendChild(info);

  toggleBtn.onclick = () => {
    drawer.style.left = "0";
  };
  drawer.querySelector("#drawer-close")?.addEventListener("click", () => {
    drawer.style.left = "-260px";
  });

  root.appendChild(toggleBtn);
  root.appendChild(drawer);
}
