import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'ir.zyphron.trader',
  appName: 'Zyphron Trader',
  webDir: 'www',
  android: {
    allowMixedContent: false,
    backgroundColor: '#070a0f',
    captureInput: true,
    appendUserAgent: 'ZyphronTraderAndroid',
  },
  server: {
    url: 'https://zafroon.zyphron.ir',
    androidScheme: 'https',
    cleartext: false,
    errorPath: 'error.html',
    allowNavigation: ['zafroon.zyphron.ir'],
  },
};

export default config;
