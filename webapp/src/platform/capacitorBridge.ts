/**
 * Runtime-safe bridge to Capacitor Android plugins injected into the WebView.
 * Zero @capacitor/* npm dependencies are needed in webapp/, keeping Vite builds tiny
 * and allowing instant remote UI updates with zero APK rebuilds.
 */

type ListenerHandle = { remove: () => Promise<void> | void };

interface CapacitorAppPlugin {
  addListener(event: "appUrlOpen", cb: (data: { url: string }) => void): Promise<ListenerHandle>;
  addListener(event: "appStateChange", cb: (data: { isActive: boolean }) => void): Promise<ListenerHandle>;
  addListener(event: "backButton", cb: (data: { canGoBack: boolean }) => void): Promise<ListenerHandle>;
  minimizeApp?: () => Promise<void>;
}

interface CapacitorBrowserPlugin {
  open(opts: { url: string; presentationStyle?: "fullscreen" | "popover" }): Promise<void>;
  close?: () => Promise<void>;
}

interface CapacitorHapticsPlugin {
  impact(opts: { style: "LIGHT" | "MEDIUM" | "HEAVY" }): Promise<void>;
}

interface ZyphronVaultPlugin {
  get(opts: { key: string }): Promise<{ value: string | null }>;
  set(opts: { key: string; value: string }): Promise<void>;
  remove(opts: { key: string }): Promise<void>;
  checkBiometry(): Promise<{ isAvailable: boolean; reason?: string }>;
  authenticate(opts: { title?: string; subtitle?: string }): Promise<{ ok: boolean }>;
}

interface CapacitorGlobal {
  isNativePlatform?: () => boolean;
  getPlatform?: () => string;
  Plugins?: {
    App?: CapacitorAppPlugin;
    Browser?: CapacitorBrowserPlugin;
    Haptics?: CapacitorHapticsPlugin;
    ZyphronVault?: ZyphronVaultPlugin;
  };
}

function getCap(): CapacitorGlobal | undefined {
  if (typeof window === "undefined") return undefined;
  return (window as unknown as { Capacitor?: CapacitorGlobal }).Capacitor;
}

export function isNativeAndroid(): boolean {
  const cap = getCap();
  if (cap?.isNativePlatform?.()) {
    const plat = cap.getPlatform?.();
    if (!plat || plat === "android") return true;
  }
  return typeof navigator !== "undefined" && navigator.userAgent.includes("ZyphronTraderAndroid");
}

export function isTelegramMiniApp(): boolean {
  if (typeof window === "undefined") return false;
  const tg = (window as unknown as { Telegram?: { WebApp?: { initData?: string } } }).Telegram?.WebApp;
  return Boolean(tg?.initData && tg.initData.length > 0);
}

const memoryFallback = new Map<string, string>();
const WEB_FALLBACK_PREFIX = "pip_web_auth_";

export async function secureGet(key: string): Promise<string | null> {
  const vault = getCap()?.Plugins?.ZyphronVault;
  if (vault) {
    try {
      const res = await vault.get({ key });
      return typeof res?.value === "string" && res.value.length > 0 ? res.value : null;
    } catch {
      return null;
    }
  }
  if (isNativeAndroid()) {
    return memoryFallback.get(key) ?? null;
  }
  try {
    return window.localStorage.getItem(WEB_FALLBACK_PREFIX + key);
  } catch {
    return memoryFallback.get(key) ?? null;
  }
}

export async function secureSet(key: string, value: string): Promise<void> {
  const vault = getCap()?.Plugins?.ZyphronVault;
  if (vault) {
    try {
      await vault.set({ key, value });
      return;
    } catch {
      // fall through to memory only on unexpected bridge failure
    }
  }
  if (isNativeAndroid()) {
    memoryFallback.set(key, value);
    return;
  }
  try {
    window.localStorage.setItem(WEB_FALLBACK_PREFIX + key, value);
  } catch {
    memoryFallback.set(key, value);
  }
}

export async function secureRemove(key: string): Promise<void> {
  const vault = getCap()?.Plugins?.ZyphronVault;
  if (vault) {
    try {
      await vault.remove({ key });
    } catch {
      // ignore
    }
  }
  memoryFallback.delete(key);
  try {
    window.localStorage.removeItem(WEB_FALLBACK_PREFIX + key);
  } catch {
    // ignore
  }
}

export async function openInExternalBrowser(url: string): Promise<boolean> {
  const browser = getCap()?.Plugins?.Browser;
  if (isNativeAndroid() && browser?.open) {
    try {
      await browser.open({ url });
      return true;
    } catch {
      // fall through
    }
  }
  return false;
}

export async function closeExternalBrowser(): Promise<void> {
  const browser = getCap()?.Plugins?.Browser;
  if (isNativeAndroid() && browser?.close) {
    try {
      await browser.close();
    } catch {
      // ignore
    }
  }
}

export function triggerHaptic(style: "light" | "medium" | "heavy" = "light"): void {
  const haptics = getCap()?.Plugins?.Haptics;
  if (!isNativeAndroid() || !haptics?.impact) return;
  const map = { light: "LIGHT", medium: "MEDIUM", heavy: "HEAVY" } as const;
  void haptics.impact({ style: map[style] }).catch(() => {});
}

export async function isBiometricAvailable(): Promise<boolean> {
  const vault = getCap()?.Plugins?.ZyphronVault;
  if (!isNativeAndroid() || !vault?.checkBiometry) return false;
  try {
    const res = await vault.checkBiometry();
    return Boolean(res?.isAvailable);
  } catch {
    return false;
  }
}

export async function verifyBiometric(title: string, subtitle?: string): Promise<boolean> {
  const vault = getCap()?.Plugins?.ZyphronVault;
  if (!isNativeAndroid() || !vault?.authenticate) return false;
  try {
    const res = await vault.authenticate({ title, subtitle });
    return Boolean(res?.ok);
  } catch {
    return false;
  }
}

export function onAppUrlOpen(cb: (url: string) => void): () => void {
  const app = getCap()?.Plugins?.App;
  if (!isNativeAndroid() || !app?.addListener) return () => {};
  let removed = false;
  let handle: ListenerHandle | null = null;
  void app
    .addListener("appUrlOpen", (data) => {
      if (!removed && data?.url) cb(data.url);
    })
    .then((h) => {
      handle = h;
      if (removed) void h.remove();
    })
    .catch(() => {});
  return () => {
    removed = true;
    if (handle) void handle.remove();
  };
}

export function onAppStateChange(cb: (isActive: boolean) => void): () => void {
  const app = getCap()?.Plugins?.App;
  if (!isNativeAndroid() || !app?.addListener) return () => {};
  let removed = false;
  let handle: ListenerHandle | null = null;
  void app
    .addListener("appStateChange", (data) => {
      if (!removed) cb(Boolean(data?.isActive));
    })
    .then((h) => {
      handle = h;
      if (removed) void h.remove();
    })
    .catch(() => {});
  return () => {
    removed = true;
    if (handle) void handle.remove();
  };
}

export function onBackButton(cb: (canGoBack: boolean) => void): () => void {
  const app = getCap()?.Plugins?.App;
  if (!isNativeAndroid() || !app?.addListener) return () => {};
  let removed = false;
  let handle: ListenerHandle | null = null;
  void app
    .addListener("backButton", (data) => {
      if (!removed) cb(Boolean(data?.canGoBack));
    })
    .then((h) => {
      handle = h;
      if (removed) void h.remove();
    })
    .catch(() => {});
  return () => {
    removed = true;
    if (handle) void handle.remove();
  };
}

export function minimizeApp(): void {
  const app = getCap()?.Plugins?.App;
  if (isNativeAndroid() && app?.minimizeApp) {
    void app.minimizeApp().catch(() => {});
  }
}
