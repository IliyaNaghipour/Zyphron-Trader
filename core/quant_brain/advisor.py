"""Live MarketAdvisor: generates Semi-Auto TradeProposals combining technicals + macro + news."""
from __future__ import annotations

from dataclasses import dataclass, field

from core.quant_brain.feature_engine import QuantFeatureBar
from core.quant_brain.synthesizer import StrategyGenome, evaluate_genome_bar


@dataclass(slots=True)
class TradeProposal:
    proposal_id: str
    symbol: str
    timeframe: str
    strategy_id: str
    direction: int
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: float
    rr_ratio: float
    confidence: float
    macro_bias: float
    news_guard_ok: bool
    reasons: list[str] = field(default_factory=list)
    created_at_utc: int = 0
    expires_at_utc: int = 0


class MarketAdvisor:
    """Evaluates closed XAUUSD bars against active StrategyGenomes + Macro/News guard."""

    def evaluate_bar(
        self,
        feat: QuantFeatureBar,
        prev: QuantFeatureBar,
        genomes: list[StrategyGenome],
        news_blocked: bool = False,
        news_reason: str | None = None,
        timeframe: str = "15m",
        ttl_sec: int = 1800,
    ) -> list[TradeProposal]:
        proposals: list[TradeProposal] = []
        now_sec = int(feat.ts_ms // 1000)

        for g in genomes:
            sig = evaluate_genome_bar(g, feat, prev)
            if sig == 0:
                continue

            sl_dist = max(0.5, feat.atr14 * g.sl_atr_mult)
            entry = feat.close
            sl = round(entry - sig * sl_dist, 2)
            tp1 = round(entry + sig * (sl_dist * min(1.5, g.rr_ratio * 0.6)), 2)
            tp2 = round(entry + sig * (sl_dist * g.rr_ratio), 2)

            conf = 62.0
            if feat.htf_1h_trend == sig:
                conf += 10.0
            if feat.htf_4h_trend == sig:
                conf += 10.0
            if feat.macro_bias * sig > 15.0:
                conf += 8.0
            elif feat.macro_bias * sig < -35.0:
                conf -= 12.0
            if feat.is_killzone:
                conf += 5.0
            if news_blocked:
                conf = min(conf, 40.0)
            conf = round(max(10.0, min(98.0, conf)), 1)

            reasons = [
                f"Trigger={g.entry_trigger}",
                f"Regime={feat.regime} (ADX={feat.adx14:.1f}, CHOP={feat.chop14:.1f})",
                f"Session={feat.session}" + (" [Killzone]" if feat.is_killzone else ""),
                f"HTF 1H={feat.htf_1h_trend:+d}, 4H={feat.htf_4h_trend:+d}",
                f"MacroBias={feat.macro_bias:+.1f}",
            ]
            if news_blocked and news_reason:
                reasons.append(f"NewsGuard={news_reason}")

            proposals.append(
                TradeProposal(
                    proposal_id=f"PROP-{g.strategy_id}-{now_sec}",
                    symbol="XAUUSD",
                    timeframe=timeframe,
                    strategy_id=g.strategy_id,
                    direction=sig,
                    entry_price=round(entry, 2),
                    sl_price=sl,
                    tp1_price=tp1,
                    tp2_price=tp2,
                    rr_ratio=g.rr_ratio,
                    confidence=conf,
                    macro_bias=feat.macro_bias,
                    news_guard_ok=not news_blocked,
                    reasons=reasons,
                    created_at_utc=now_sec,
                    expires_at_utc=now_sec + ttl_sec,
                )
            )
        return proposals
