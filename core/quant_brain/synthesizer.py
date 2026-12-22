"""Autonomous evolutionary strategy synthesizer & 2022->Now Purged Walk-Forward validator."""
from __future__ import annotations

import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any

from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar
from core.self_learning import ALLOWED_RR_RATIOS, SmallAccountConfig, simulate_small_account, CandidateSignal

ENTRY_TRIGGERS: tuple[str, ...] = (
    "EMA_PULLBACK",
    "LIQ_SWEEP_REVERSAL",
    "BOS_FVG_RETEST",
    "DONCHIAN_BREAKOUT",
    "BB_MEAN_REVERSION",
    "RSI_EXTREME_SWING",
)

SESSION_SETS: tuple[tuple[str, ...], ...] = (
    ("LONDON", "NEWYORK"),
    ("ASIA", "LONDON", "NEWYORK"),
    ("LONDON",),
    ("NEWYORK",),
)

REGIME_SETS: tuple[tuple[str, ...], ...] = (
    ("TRENDING", "RANGING", "VOLATILE"),
    ("TRENDING", "VOLATILE"),
    ("RANGING", "QUIET"),
    ("TRENDING", "RANGING"),
)

SL_ATR_MULTS: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0)
MACRO_MODES: tuple[str, ...] = ("ANY", "NOT_COUNTER", "ALIGNED")


@dataclass(slots=True)
class StrategyGenome:
    strategy_id: str
    name: str
    entry_trigger: str
    require_htf_align: bool
    allowed_sessions: tuple[str, ...]
    allowed_regimes: tuple[str, ...]
    min_adx: float
    max_chop: float
    rsi_long_max: float
    rsi_short_min: float
    macro_align_mode: str
    sl_atr_mult: float
    rr_ratio: float
    blocked_hours: tuple[int, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["rules"] = self.describe_rules()
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "StrategyGenome":
        return cls(
            strategy_id=str(d["strategy_id"]),
            name=str(d["name"]),
            entry_trigger=str(d["entry_trigger"]),
            require_htf_align=bool(d.get("require_htf_align", False)),
            allowed_sessions=tuple(d.get("allowed_sessions", ("LONDON", "NEWYORK"))),
            allowed_regimes=tuple(d.get("allowed_regimes", ("TRENDING", "RANGING"))),
            min_adx=float(d.get("min_adx", 0.0)),
            max_chop=float(d.get("max_chop", 100.0)),
            rsi_long_max=float(d.get("rsi_long_max", 70.0)),
            rsi_short_min=float(d.get("rsi_short_min", 30.0)),
            macro_align_mode=str(d.get("macro_align_mode", "ANY")),
            sl_atr_mult=float(d.get("sl_atr_mult", 1.5)),
            rr_ratio=float(d.get("rr_ratio", 2.0)),
            blocked_hours=tuple(int(h) for h in d.get("blocked_hours", ())),
        )

    def describe_rules(self) -> list[str]:
        rules = [
            f"Trigger: {self.entry_trigger}",
            f"Sessions: {','.join(self.allowed_sessions)}",
            f"Regimes: {','.join(self.allowed_regimes)}",
            f"SL={self.sl_atr_mult:.2f}xATR | RR=1:{self.rr_ratio:.2f}",
        ]
        if self.require_htf_align:
            rules.append("HTF 1H+4H aligned")
        if self.min_adx > 0:
            rules.append(f"ADX >= {self.min_adx:.0f}")
        if self.max_chop < 100.0:
            rules.append(f"CHOP <= {self.max_chop:.0f}")
        if self.macro_align_mode != "ANY":
            rules.append(f"Macro: {self.macro_align_mode}")
        if self.blocked_hours:
            rules.append(f"Avoid UTC {list(self.blocked_hours)}")
        return rules


@dataclass(slots=True)
class SynthesizedStrategyResult:
    genome: StrategyGenome
    wfe: float
    profit_factor: float
    win_rate_pct: float
    mc95_dd_pct: float
    survival_rate_pct: float
    oos_trades: int
    oos_return_pct: float
    promoted: bool
    rules_learned: list[str] = field(default_factory=list)


def _raw_trigger(trigger: str, f: QuantFeatureBar, prev: QuantFeatureBar) -> int:
    if trigger == "EMA_PULLBACK":
        if f.ema_trend == 1 and prev.low <= f.ema20 and f.close > f.ema20:
            return 1
        if f.ema_trend == -1 and prev.high >= f.ema20 and f.close < f.ema20:
            return -1
    elif trigger == "LIQ_SWEEP_REVERSAL":
        return f.sweep_dir
    elif trigger == "BOS_FVG_RETEST":
        if f.fvg_dir == 1 and f.ema_trend >= 0 and f.close > f.open:
            return 1
        if f.fvg_dir == -1 and f.ema_trend <= 0 and f.close < f.open:
            return -1
    elif trigger == "DONCHIAN_BREAKOUT":
        return f.donchian_break
    elif trigger == "BB_MEAN_REVERSION":
        if f.bb_pos <= -0.95 and f.close > f.open:
            return 1
        if f.bb_pos >= 0.95 and f.close < f.open:
            return -1
    elif trigger == "RSI_EXTREME_SWING":
        if prev.rsi14 < 32.0 and f.rsi14 >= 32.0 and f.close > f.open:
            return 1
        if prev.rsi14 > 68.0 and f.rsi14 <= 68.0 and f.close < f.open:
            return -1
    return 0


def evaluate_genome_bar(genome: StrategyGenome, feat: QuantFeatureBar, prev: QuantFeatureBar) -> int:
    if feat.session not in genome.allowed_sessions:
        return 0
    if feat.regime not in genome.allowed_regimes:
        return 0
    if feat.utc_hour in genome.blocked_hours:
        return 0
    if feat.adx14 < genome.min_adx or feat.chop14 > genome.max_chop:
        return 0

    sig = _raw_trigger(genome.entry_trigger, feat, prev)
    if sig == 0:
        return 0
    if sig == 1 and feat.rsi14 > genome.rsi_long_max:
        return 0
    if sig == -1 and feat.rsi14 < genome.rsi_short_min:
        return 0

    if genome.require_htf_align:
        if feat.htf_1h_trend != sig or feat.htf_4h_trend == -sig:
            return 0

    if genome.macro_align_mode == "NOT_COUNTER" and feat.macro_bias * sig < -35.0:
        return 0
    if genome.macro_align_mode == "ALIGNED" and feat.macro_bias * sig < 10.0:
        return 0

    return sig


def _eval_outcome(bars: list[Bar], bar_idx: int, direction: int, entry: float, sl_dist: float, rr: float, max_hold: int = 96) -> float:
    sl_px = entry - direction * sl_dist
    tp_px = entry + direction * (sl_dist * rr)
    end = min(len(bars), bar_idx + 1 + max_hold)
    for j in range(bar_idx + 1, end):
        b = bars[j]
        if (direction == 1 and b.low <= sl_px) or (direction == -1 and b.high >= sl_px):
            return -1.0
        if (direction == 1 and b.high >= tp_px) or (direction == -1 and b.low <= tp_px):
            return rr
    last_close = bars[end - 1].close
    rem = ((last_close - entry) * direction) / sl_dist
    return max(-1.0, min(rr, rem))


def _score_r_list(r_list: list[float]) -> tuple[float, float, float]:
    """Return (profit_factor, win_rate_pct, net_r)."""
    if not r_list:
        return 0.0, 0.0, 0.0
    wins = [r for r in r_list if r > 0]
    losses = [abs(r) for r in r_list if r < 0]
    gw = sum(wins)
    gl = sum(losses)
    pf = (gw / gl) if gl > 1e-9 else (3.0 if gw > 0 else 0.0)
    wr = (len(wins) / len(r_list)) * 100.0
    return pf, wr, sum(r_list)


def _random_genome(rng: random.Random, idx: int) -> StrategyGenome:
    trig = rng.choice(ENTRY_TRIGGERS)
    return StrategyGenome(
        strategy_id=f"SYN_{idx:02d}",
        name=f"Auto {trig.replace('_', ' ').title()}",
        entry_trigger=trig,
        require_htf_align=rng.choice([True, False]),
        allowed_sessions=rng.choice(SESSION_SETS),
        allowed_regimes=rng.choice(REGIME_SETS),
        min_adx=rng.choice([0.0, 16.0, 20.0, 24.0]),
        max_chop=rng.choice([52.0, 58.0, 65.0, 100.0]),
        rsi_long_max=rng.choice([65.0, 72.0, 80.0]),
        rsi_short_min=rng.choice([20.0, 28.0, 35.0]),
        macro_align_mode=rng.choice(MACRO_MODES),
        sl_atr_mult=rng.choice(SL_ATR_MULTS),
        rr_ratio=rng.choice(ALLOWED_RR_RATIOS),
    )


def _mutate(rng: random.Random, g: StrategyGenome, idx: int) -> StrategyGenome:
    d = asdict(g)
    d["strategy_id"] = f"SYN_{idx:02d}"
    gene = rng.choice([
        "entry_trigger", "require_htf_align", "allowed_sessions", "allowed_regimes",
        "min_adx", "max_chop", "macro_align_mode", "sl_atr_mult", "rr_ratio",
    ])
    if gene == "entry_trigger":
        d["entry_trigger"] = rng.choice(ENTRY_TRIGGERS)
    elif gene == "require_htf_align":
        d["require_htf_align"] = not d["require_htf_align"]
    elif gene == "allowed_sessions":
        d["allowed_sessions"] = rng.choice(SESSION_SETS)
    elif gene == "allowed_regimes":
        d["allowed_regimes"] = rng.choice(REGIME_SETS)
    elif gene == "min_adx":
        d["min_adx"] = rng.choice([0.0, 16.0, 20.0, 24.0])
    elif gene == "max_chop":
        d["max_chop"] = rng.choice([52.0, 58.0, 65.0, 100.0])
    elif gene == "macro_align_mode":
        d["macro_align_mode"] = rng.choice(MACRO_MODES)
    elif gene == "sl_atr_mult":
        d["sl_atr_mult"] = rng.choice(SL_ATR_MULTS)
    elif gene == "rr_ratio":
        d["rr_ratio"] = rng.choice(ALLOWED_RR_RATIOS)
    d["name"] = f"Auto {d['entry_trigger'].replace('_', ' ').title()}"
    return StrategyGenome(**d)


def synthesize_strategies(
    features: list[QuantFeatureBar],
    bars_15m: list[Bar],
    population_size: int = 80,
    generations: int = 12,
    top_k: int = 5,
    seed: int = 42,
    spread_cost: float = 0.25,
) -> list[SynthesizedStrategyResult]:
    """Evolve & validate custom XAUUSD strategies using Purged Train/Val/OOS + Monte Carlo."""
    nf = len(features)
    if nf < 300:
        return []

    # Pre-extract candidate bars per trigger once for ultra-fast evolutionary scoring
    trigger_cache: dict[str, list[tuple[int, QuantFeatureBar, QuantFeatureBar, int]]] = {t: [] for t in ENTRY_TRIGGERS}
    last_i: dict[str, int] = {}
    for pos in range(1, nf - 5):
        f = features[pos]
        p = features[pos - 1]
        for trig in ENTRY_TRIGGERS:
            if pos - last_i.get(trig, -10) < 6:
                continue
            sig = _raw_trigger(trig, f, p)
            if sig != 0:
                last_i[trig] = pos
                trigger_cache[trig].append((pos, f, p, sig))

    # Purged 55% Train / 20% Val / 25% OOS Holdout
    purge = min(100, nf // 20)
    train_end = int(nf * 0.55)
    val_start = train_end + purge
    val_end = int(nf * 0.75)
    oos_start = val_end + purge

    outcome_cache: dict[tuple[int, float, float, int], float] = {}

    def _get_r(f: QuantFeatureBar, sig: int, sl_mult: float, rr: float) -> float:
        key = (f.idx, sl_mult, rr, sig)
        val = outcome_cache.get(key)
        if val is None:
            sl_dist = max(0.5, f.atr14 * sl_mult)
            val = _eval_outcome(bars_15m, f.idx, sig, f.close, sl_dist, rr)
            outcome_cache[key] = val
        return val

    def _eval_genome_split(g: StrategyGenome, lo: int, hi: int) -> list[tuple[QuantFeatureBar, int, float]]:
        res: list[tuple[QuantFeatureBar, int, float]] = []
        for pos, f, p, _raw in trigger_cache[g.entry_trigger]:
            if pos < lo or pos >= hi:
                continue
            sig = evaluate_genome_bar(g, f, p)
            if sig != 0:
                r = _get_r(f, sig, g.sl_atr_mult, g.rr_ratio)
                res.append((f, sig, r))
        return res

    def _fitness(g: StrategyGenome) -> float:
        tr = _eval_genome_split(g, 1, train_end)
        if len(tr) < 15:
            return -10.0
        pf_tr, _wr_tr, net_tr = _score_r_list([x[2] for x in tr])
        if pf_tr < 1.0:
            return pf_tr - 2.0
        val = _eval_genome_split(g, val_start, val_end)
        if len(val) < 8:
            return pf_tr * 0.3
        pf_val, _wr_val, net_val = _score_r_list([x[2] for x in val])
        return (pf_tr * 0.4 + pf_val * 0.6) + 0.05 * min(20.0, net_val) + 0.02 * min(20.0, net_tr)

    rng = random.Random(seed)
    pop = [_random_genome(rng, i + 1) for i in range(population_size)]
    seq = population_size + 1

    for _gen in range(generations):
        scored = sorted((( _fitness(g), g) for g in pop), key=lambda x: x[0], reverse=True)
        elites = [g for _, g in scored[: max(6, population_size // 5)]]
        next_pop = list(elites)
        while len(next_pop) < population_size:
            parent = rng.choice(elites)
            next_pop.append(_mutate(rng, parent, seq))
            seq += 1
        pop = next_pop

    # Deduplicate by structural signature & run OOS + Monte Carlo Small-Account Simulation
    final_scored = sorted(((_fitness(g), g) for g in pop), key=lambda x: x[0], reverse=True)
    seen_keys: set[tuple[Any, ...]] = set()
    results: list[SynthesizedStrategyResult] = []
    syn_idx = 1

    for _fit, g in final_scored:
        sig_key = (g.entry_trigger, g.allowed_sessions, g.allowed_regimes, g.macro_align_mode, g.rr_ratio)
        if sig_key in seen_keys:
            continue
        seen_keys.add(sig_key)

        tr_ev = _eval_genome_split(g, 1, train_end)
        oos_ev = _eval_genome_split(g, oos_start, nf - 5)
        min_oos = max(4, min(15, nf // 80))
        if len(oos_ev) < min_oos:
            continue

        pf_tr, _wr_tr, net_tr = _score_r_list([x[2] for x in tr_ev])
        pf_oos, wr_oos, net_oos = _score_r_list([x[2] for x in oos_ev])
        wfe = round(max(0.0, min(2.0, (net_oos / max(1, len(oos_ev))) / max(0.05, net_tr / max(1, len(tr_ev))))), 3) if net_tr > 0 else 0.0

        # Block-Bootstrap Monte Carlo (250 runs) on OOS CandidateSignals
        cand_sigs = [
            CandidateSignal(
                bar_idx=f.idx,
                ts_ms=f.ts_ms,
                strategy_id=f"SYN_{syn_idx:02d}",
                direction=sig,
                entry_price=f.close,
                sl_dist=max(0.5, f.atr14 * g.sl_atr_mult),
                utc_hour=f.utc_hour,
                regime=f.regime,
                adx=f.adx14,
                chop=f.chop14,
                atr_pct=f.atr_pct,
                outcomes_by_rr={g.rr_ratio: r},
            )
            for f, sig, r in oos_ev
        ]
        from core.self_learning import LearnedPolicy

        pol = LearnedPolicy(rr_ratio=g.rr_ratio)
        dds: list[float] = []
        rets: list[float] = []
        survived = 0
        mc_runs = 250
        for r_i in range(mc_runs):
            mc_rng = random.Random(7000 + syn_idx * 300 + r_i)
            cap = round(mc_rng.uniform(10.0, 100.0), 2)
            sample = [cand_sigs[mc_rng.randrange(len(cand_sigs))] for _ in range(len(cand_sigs))]
            sim = simulate_small_account(sample, pol, SmallAccountConfig(initial_capital=cap, risk_pct=0.02, rr_ratio=g.rr_ratio, spread_cost=spread_cost))
            dds.append(sim.max_dd_pct)
            rets.append(sim.net_return_pct)
            if not sim.blown and sim.final_equity > 1.0:
                survived += 1

        dds.sort()
        rets.sort()
        mc95_dd = round(dds[min(len(dds) - 1, int(0.95 * len(dds)))], 2)
        med_ret = round(rets[len(rets) // 2], 2)
        surv_pct = round((survived / mc_runs) * 100.0, 2)

        promoted = (
            len(oos_ev) >= 25
            and wfe >= 0.50
            and pf_oos >= 1.25
            and mc95_dd <= 15.0
            and surv_pct >= 85.0
        )

        clean_genome = StrategyGenome(
            strategy_id=f"SYN_{syn_idx:02d}",
            name=f"Quant {g.entry_trigger.replace('_', ' ').title()} #{syn_idx}",
            entry_trigger=g.entry_trigger,
            require_htf_align=g.require_htf_align,
            allowed_sessions=g.allowed_sessions,
            allowed_regimes=g.allowed_regimes,
            min_adx=g.min_adx,
            max_chop=g.max_chop,
            rsi_long_max=g.rsi_long_max,
            rsi_short_min=g.rsi_short_min,
            macro_align_mode=g.macro_align_mode,
            sl_atr_mult=g.sl_atr_mult,
            rr_ratio=g.rr_ratio,
            blocked_hours=g.blocked_hours,
        )
        results.append(
            SynthesizedStrategyResult(
                genome=clean_genome,
                wfe=wfe,
                profit_factor=round(pf_oos, 3),
                win_rate_pct=round(wr_oos, 2),
                mc95_dd_pct=mc95_dd,
                survival_rate_pct=surv_pct,
                oos_trades=len(oos_ev),
                oos_return_pct=med_ret,
                promoted=promoted,
                rules_learned=clean_genome.describe_rules(),
            )
        )
        syn_idx += 1
        if len(results) >= top_k:
            break

    return results
