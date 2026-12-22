export function isCryptoSymbol(symbol: string): boolean {
  const s = symbol.trim().toUpperCase();
  return (
    s.endsWith("USDT") ||
    s.endsWith("USDC") ||
    s.endsWith("BUSD") ||
    s.startsWith("BTC") ||
    s.startsWith("ETH") ||
    s.startsWith("SOL") ||
    s.startsWith("PAXG")
  );
}

export function getSymbolDigits(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (isCryptoSymbol(s) || s.startsWith("XAU")) return 2;
  if (s.startsWith("XAG") || s.includes("JPY")) return 3;
  return 5;
}

export function getPipSize(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (isCryptoSymbol(s)) return 1.0;
  if (s.startsWith("XAU")) return 0.1;
  if (s.startsWith("XAG") || s.includes("JPY")) return 0.01;
  return 0.0001;
}

export function formatPrice(symbol: string, value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value) || value <= 0) {
    return "—";
  }
  return value.toFixed(getSymbolDigits(symbol));
}

export function getDefaultSlOffset(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (s.startsWith("BTC")) return 500;
  if (s.startsWith("ETH")) return 30;
  if (s.startsWith("SOL")) return 3;
  if (s.startsWith("PAXG")) return 20;
  if (isCryptoSymbol(s)) return 10;
  if (s.startsWith("XAU")) return 10.0;
  if (s.startsWith("XAG")) return 0.4;
  if (s.includes("JPY")) return 0.5;
  return 0.002;
}

export function getLotSizeCents(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (isCryptoSymbol(s) || s.startsWith("XAU")) return 10_000;
  if (s.startsWith("XAG")) return 500_000;
  return 10_000_000;
}

export function formatLots(symbol: string, volumeCents: number): string {
  const lotSize = getLotSizeCents(symbol);
  const lots = volumeCents / lotSize;
  return `${lots.toFixed(2)} lot`;
}

export function getContractSize(symbol: string): number {
  const s = symbol.trim().toUpperCase();
  if (isCryptoSymbol(s)) return 1.0;
  if (s.startsWith("XAU")) return 100.0;
  if (s.startsWith("XAG")) return 5000.0;
  return 100_000.0;
}

export const getContractMultiplier = getContractSize;

export function estimateUsdRisk(
  symbol: string,
  lots: number,
  entryPx: number,
  slPx: number,
): number {
  if (!(lots > 0) || !(entryPx > 0) || !(slPx > 0)) return 0;
  const dist = Math.abs(entryPx - slPx);
  const mult = getContractMultiplier(symbol);
  const raw = lots * dist * mult;
  const s = symbol.trim().toUpperCase();
  if (s.endsWith("JPY")) {
    return raw / entryPx;
  }
  return raw;
}

export function estimateUsdPnl(
  symbol: string,
  direction: number,
  lots: number,
  entryPx: number,
  targetPx: number,
): number {
  if (!(lots > 0) || !(entryPx > 0) || !(targetPx > 0)) return 0;
  const mult = getContractMultiplier(symbol);
  const raw = (targetPx - entryPx) * direction * lots * mult;
  const s = symbol.trim().toUpperCase();
  if (s.endsWith("JPY")) {
    return raw / targetPx;
  }
  return raw;
}
