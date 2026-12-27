/**
 * Runtime-safe bridge to Zyphron Trader Native Android (`window.ZyphronNative`)
 * with full backwards compatibility for legacy Capacitor Android and Telegram Mini App.
 * Zero native npm dependencies are needed in webapp/, allowing instant remote UI updates.
 */

type ListenerHandle = { remove: () => Promise<void> | void };

interface CapacitorAppPlugin {
  addListener(event: "appUrlOpen", cb: (data: { url: string }) => void): ListenerHandle | Promise<ListenerHandle>;
  addListener(event: "appStateChange", cb: (data: { isActive: boolean }) => void): ListenerHandle | Promise<ListenerHandle>;
  addListener(event: "backButton", cb: (data: { canGoBack: boolean }) => void): ListenerHandle | Promise<ListenerHandle>;
  minimizeApp?: () => Promise<void> | void;
}

interface CapacitorBrowserPlugin {
  open(opts: { url: string; presentationStyle?: "fullscreen" | "popover" }): Promise<void> | void;
  close?: () => Promise<void> | void;
}

interface CapacitorHapticsPlugin {
  impact(opts: { style: "LIGHT" | "MEDIUM" | "HEAVY" }): Promise<void> | void;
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

export interface ZyphronNativeBridge {
  getAppInfo(): string;
  vaultGet(key: string): string | null;
  vaultSet(key: string, value: string): void;
  vaultRemove(key: string): void;
  checkBiometry(): boolean;
  authenticateBiometric(title: string, subtitle: string, callbackId: string): void;
  openExternal(url: string): void;
  haptic(style: string): void;
  checkForUpdate(): void;
  startInAppUpdate(apkUrl: string, sha256: string, versionName: string): void;
  shareCsv(filename: string, csvContent: string): void;
  setAlertsEnabled(enabled: boolean): void;
  isAlertsEnabled(): boolean;
  minimizeApp(): void;
}

export interface NativeAppVersion {
  versionName: string;
  versionCode: number;
  packageId: string;
  isNative: boolean;
}

type NativeCallback = (ok: boolean) => void;
const pendingNativeCallbacks = new Map<string, NativeCallback>();
let nativeCbSeq = 0;

function getZyphronNative(): ZyphronNativeBridge | undefined {
  if (typeof window === "undefined") return undefined;
  return (window as unknown as { ZyphronNative?: ZyphronNativeBridge }).ZyphronNative;
}

function ensureGlobalCallbackDispatcher(): void {
  if (typeof window === "undefined") return;
  const w = window as unknown as { __zyphronNativeCb?: (id: string, ok: boolean) => void };
  if (typeof w.__zyphronNativeCb !== "function") {
    w.__zyphronNativeCb = (id: string, ok: boolean) => {
      const fn = pendingNativeCallbacks.get(id);
      if (fn) {
        pendingNativeCallbacks.delete(id);
        fn(Boolean(ok));
      }
    };
  }
}

function getCap(): CapacitorGlobal | undefined {
  if (typeof window === "undefined") return undefined;
  return (window as unknown as { Capacitor?: CapacitorGlobal }).Capacitor;
}

export function isPureNativeAndroid(): boolean {
  return Boolean(getZyphronNative());
}

export function isNativeAndroid(): boolean {
  if (getZyphronNative()) return true;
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

export function getNativeAppVersion(): NativeAppVersion {
  const zn = getZyphronNative();
  if (zn?.getAppInfo) {
    try {
      const parsed = JSON.parse(zn.getAppInfo()) as Partial<NativeAppVersion>;
      if (typeof parsed.versionCode === "number" && typeof parsed.versionName === "string") {
        return {
          versionName: parsed.versionName,
          versionCode: parsed.versionCode,
          packageId: parsed.packageId || "ir.zyphron.trader",
          isNative: true,
        };
      }
    } catch {
      // ignore malformed JSON
    }
  }
  return {
    versionName: "1.0.0",
    versionCode: 1,
    packageId: "ir.zyphron.trader",
    isNative: isNativeAndroid(),
  };
}

const memoryFallback = new Map<string, string>();
const WEB_FALLBACK_PREFIX = "pip_web_auth_";

export async function secureGet(key: string): Promise<string | null> {
  const zn = getZyphronNative();
  if (zn?.vaultGet) {
    try {
      const val = zn.vaultGet(key);
      return typeof val === "string" && val.length > 0 ? val : null;
    } catch {
      return null;
    }
  }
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
  const zn = getZyphronNative();
  if (zn?.vaultSet) {
    try {
      zn.vaultSet(key, value);
      return;
    } catch {
      // fall through to memory only on unexpected bridge failure
    }
  }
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
  const zn = getZyphronNative();
  if (zn?.vaultRemove) {
    try {
      zn.vaultRemove(key);
    } catch {
      // ignore
    }
  }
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
  const zn = getZyphronNative();
  if (zn?.openExternal) {
    try {
      zn.openExternal(url);
      return true;
    } catch {
      // fall through
    }
  }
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

function isThenable<T>(val: unknown): val is PromiseLike<T> {
  return (typeof val === "object" || typeof val === "function") && val !== null && typeof (val as PromiseLike<T>).then === "function";
}

function registerWindowCustomEvent<T>(eventName: string, cb: (detail: T) => void): () => void {
  if (typeof window === "undefined" || typeof window.addEventListener !== "function") return () => {};
  const handler = (ev: Event) => {
    const custom = ev as CustomEvent<T>;
    if (custom?.detail !== undefined) cb(custom.detail);
  };
  window.addEventListener(eventName, handler);
  return () => {
    window.removeEventListener(eventName, handler);
  };
}

function registerAppListener<T>(
  event: "appUrlOpen" | "appStateChange" | "backButton",
  cb: (data: T) => void,
): () => void {
  if (getZyphronNative()) {
    const map: Record<typeof event, string> = {
      appUrlOpen: "zyphron:url",
      appStateChange: "zyphron:appState",
      backButton: "zyphron:back",
    };
    return registerWindowCustomEvent<T>(map[event], cb);
  }
  const app = getCap()?.Plugins?.App;
  if (!isNativeAndroid() || !app?.addListener) return () => {};
  let removed = false;
  let handle: ListenerHandle | null = null;
  try {
    const result: unknown = (app.addListener as unknown as (e: string, fn: (d: T) => void) => unknown)(
      event,
      (data: T) => {
        if (!removed) cb(data);
      },
    );
    if (isThenable<ListenerHandle>(result)) {
      void Promise.resolve(result)
        .then((h) => {
          handle = h;
          if (removed && typeof h?.remove === "function") {
            void Promise.resolve(h.remove()).catch(() => {});
          }
        })
        .catch(() => {});
    } else if (result && typeof (result as ListenerHandle).remove === "function") {
      handle = result as ListenerHandle;
    }
  } catch {
    // ignore unexpected native bridge failure
  }
  return () => {
    removed = true;
    try {
      if (handle && typeof handle.remove === "function") {
        void Promise.resolve(handle.remove()).catch(() => {});
      }
    } catch {
      // ignore
    }
  };
}

export function triggerHaptic(style: "light" | "medium" | "heavy" = "light"): void {
  const zn = getZyphronNative();
  if (zn?.haptic) {
    try {
      zn.haptic(style.toUpperCase());
      return;
    } catch {
      // ignore
    }
  }
  const haptics = getCap()?.Plugins?.Haptics;
  if (!isNativeAndroid() || !haptics?.impact) return;
  const map = { light: "LIGHT", medium: "MEDIUM", heavy: "HEAVY" } as const;
  try {
    void Promise.resolve(haptics.impact({ style: map[style] })).catch(() => {});
  } catch {
    // ignore
  }
}

export async function isBiometricAvailable(): Promise<boolean> {
  const zn = getZyphronNative();
  if (zn?.checkBiometry) {
    try {
      return Boolean(zn.checkBiometry());
    } catch {
      return false;
    }
  }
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
  const zn = getZyphronNative();
  if (zn?.authenticateBiometric) {
    ensureGlobalCallbackDispatcher();
    return new Promise<boolean>((resolve) => {
      const cbId = `bio_${++nativeCbSeq}`;
      pendingNativeCallbacks.set(cbId, resolve);
      try {
        zn.authenticateBiometric(title, subtitle || "", cbId);
      } catch {
        pendingNativeCallbacks.delete(cbId);
        resolve(false);
      }
    });
  }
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
  return registerAppListener<{ url?: string }>("appUrlOpen", (data) => {
    if (data?.url) cb(data.url);
  });
}

export function onAppStateChange(cb: (isActive: boolean) => void): () => void {
  return registerAppListener<{ isActive?: boolean }>("appStateChange", (data) => {
    cb(Boolean(data?.isActive));
  });
}

export function onBackButton(cb: (canGoBack: boolean) => void): () => void {
  return registerAppListener<{ canGoBack?: boolean }>("backButton", (data) => {
    cb(Boolean(data?.canGoBack));
  });
}

export function minimizeApp(): void {
  const zn = getZyphronNative();
  if (zn?.minimizeApp) {
    try {
      zn.minimizeApp();
      return;
    } catch {
      // ignore
    }
  }
  const app = getCap()?.Plugins?.App;
  if (!isNativeAndroid() || !app?.minimizeApp) return;
  try {
    void Promise.resolve(app.minimizeApp()).catch(() => {});
  } catch {
    // ignore
  }
}

export function triggerNativeUpdateCheck(): boolean {
  const zn = getZyphronNative();
  if (!zn?.checkForUpdate) return false;
  try {
    zn.checkForUpdate();
    return true;
  } catch {
    return false;
  }
}

export function startNativeInAppUpdate(apkUrl: string, sha256: string, versionName: string): boolean {
  const zn = getZyphronNative();
  if (!zn?.startInAppUpdate) return false;
  try {
    zn.startInAppUpdate(apkUrl, sha256, versionName);
    return true;
  } catch {
    return false;
  }
}

export function shareNativeCsv(filename: string, csvContent: string): boolean {
  const zn = getZyphronNative();
  if (!zn?.shareCsv) return false;
  try {
    zn.shareCsv(filename, csvContent);
    return true;
  } catch {
    return false;
  }
}

export function isNativeAlertsEnabled(): boolean {
  const zn = getZyphronNative();
  if (!zn?.isAlertsEnabled) return false;
  try {
    return Boolean(zn.isAlertsEnabled());
  } catch {
    return false;
  }
}

export function setNativeAlertsEnabled(enabled: boolean): boolean {
  const zn = getZyphronNative();
  if (!zn?.setAlertsEnabled) return false;
  try {
    zn.setAlertsEnabled(enabled);
    return true;
  } catch {
    return false;
  }
}
