import { afterEach, describe, expect, it, vi } from "vitest";
import {
  getNativeAppVersion,
  isNativeAlertsEnabled,
  isPureNativeAndroid,
  minimizeApp,
  onAppStateChange,
  onAppUrlOpen,
  onBackButton,
  secureGet,
  secureRemove,
  secureSet,
  setNativeAlertsEnabled,
  shareNativeCsv,
  startNativeInAppUpdate,
  triggerHaptic,
  verifyBiometric,
} from "./capacitorBridge";

describe("capacitorBridge Android raw native-bridge compatibility", () => {
  const origWindow = (globalThis as { window?: unknown }).window;

  afterEach(() => {
    if (origWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = origWindow;
    }
    vi.restoreAllMocks();
  });

  it("handles synchronous { remove } listener handles from Capacitor 8 native-bridge.js", () => {
    const callbacks: Record<string, (data: unknown) => void> = {};
    const removeFn = vi.fn(async () => {});
    (globalThis as { window?: unknown }).window = {
      Capacitor: {
        isNativePlatform: () => true,
        getPlatform: () => "android",
        Plugins: {
          App: {
            addListener: (event: string, cb: (data: unknown) => void) => {
              callbacks[event] = cb;
              // Exact return shape of Capacitor 8 native-bridge.js cap.addListener (NOT a Promise!)
              return { remove: removeFn };
            },
          },
        },
      },
    };

    const urlSpy = vi.fn();
    const stateSpy = vi.fn();
    const backSpy = vi.fn();

    const unsubUrl = onAppUrlOpen(urlSpy);
    const unsubState = onAppStateChange(stateSpy);
    const unsubBack = onBackButton(backSpy);

    callbacks.appUrlOpen?.({ url: "zyphron://auth?challenge=abc&code=123456" });
    callbacks.appStateChange?.({ isActive: false });
    callbacks.backButton?.({ canGoBack: true });

    expect(urlSpy).toHaveBeenCalledWith("zyphron://auth?challenge=abc&code=123456");
    expect(stateSpy).toHaveBeenCalledWith(false);
    expect(backSpy).toHaveBeenCalledWith(true);

    unsubUrl();
    unsubState();
    unsubBack();
    expect(removeFn).toHaveBeenCalledTimes(3);

    // Events after unsubscribe must be ignored
    callbacks.appStateChange?.({ isActive: true });
    expect(stateSpy).toHaveBeenCalledTimes(1);
  });

  it("handles Promise<{ remove }> listener handles from npm @capacitor/app wrapper", async () => {
    const removeFn = vi.fn(() => {});
    const callbacks: ((data: unknown) => void)[] = [];
    (globalThis as { window?: unknown }).window = {
      Capacitor: {
        isNativePlatform: () => true,
        getPlatform: () => "android",
        Plugins: {
          App: {
            addListener: (_event: string, cb: (data: unknown) => void) => {
              callbacks.push(cb);
              return Promise.resolve({ remove: removeFn });
            },
          },
        },
      },
    };

    const spy = vi.fn();
    const unsub = onAppStateChange(spy);
    callbacks[0]?.({ isActive: true });
    expect(spy).toHaveBeenCalledWith(true);

    // Unsubscribe before promise resolves -> remove must still run on resolution
    unsub();
    await Promise.resolve();
    expect(removeFn).toHaveBeenCalledTimes(1);
  });

  it("swallows synchronous throws from App/Haptics native bridge methods", () => {
    (globalThis as { window?: unknown }).window = {
      Capacitor: {
        isNativePlatform: () => true,
        getPlatform: () => "android",
        Plugins: {
          App: {
            addListener: () => {
              throw new Error("bridge unavailable");
            },
            minimizeApp: () => {
              throw new Error("minimize failed");
            },
          },
          Haptics: {
            impact: () => {
              throw new Error("haptics failed");
            },
          },
        },
      },
    };

    expect(() => {
      const unsub = onBackButton(() => {});
      unsub();
      triggerHaptic("light");
      minimizeApp();
    }).not.toThrow();
  });

  it("supports pure native Kotlin ZyphronNative bridge (vault, biometric, updater, csv, alerts)", async () => {
    const store = new Map<string, string>();
    let alertsOn = false;
    const shareSpy = vi.fn();
    const updateSpy = vi.fn();
    const fakeWin: Record<string, unknown> = {
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      ZyphronNative: {
        getAppInfo: () => JSON.stringify({ versionName: "2.0.0", versionCode: 200, packageId: "ir.zyphron.trader", isNative: true }),
        vaultGet: (k: string) => store.get(k) ?? null,
        vaultSet: (k: string, v: string) => {
          store.set(k, v);
        },
        vaultRemove: (k: string) => {
          store.delete(k);
        },
        checkBiometry: () => true,
        authenticateBiometric: (_t: string, _s: string, cbId: string) => {
          const cb = fakeWin.__zyphronNativeCb as (id: string, ok: boolean) => void;
          cb(cbId, true);
        },
        openExternal: vi.fn(),
        haptic: vi.fn(),
        checkForUpdate: vi.fn(),
        startInAppUpdate: updateSpy,
        shareCsv: shareSpy,
        setAlertsEnabled: (en: boolean) => {
          alertsOn = en;
        },
        isAlertsEnabled: () => alertsOn,
        minimizeApp: vi.fn(),
      },
    };
    (globalThis as { window?: unknown }).window = fakeWin;

    expect(isPureNativeAndroid()).toBe(true);
    expect(getNativeAppVersion()).toEqual({
      versionName: "2.0.0",
      versionCode: 200,
      packageId: "ir.zyphron.trader",
      isNative: true,
    });

    await secureSet("pip_refresh_token", "tok_123");
    expect(await secureGet("pip_refresh_token")).toBe("tok_123");
    await secureRemove("pip_refresh_token");
    expect(await secureGet("pip_refresh_token")).toBeNull();

    expect(await verifyBiometric("Unlock")).toBe(true);
    expect(startNativeInAppUpdate("https://zafroon.zyphron.ir/downloads/a.apk", "abc", "2.1.0")).toBe(true);
    expect(updateSpy).toHaveBeenCalledWith("https://zafroon.zyphron.ir/downloads/a.apk", "abc", "2.1.0");
    expect(shareNativeCsv("j.csv", "a,b\n1,2")).toBe(true);
    expect(shareSpy).toHaveBeenCalledWith("j.csv", "a,b\n1,2");
    expect(isNativeAlertsEnabled()).toBe(false);
    expect(setNativeAlertsEnabled(true)).toBe(true);
    expect(isNativeAlertsEnabled()).toBe(true);
  });
});
