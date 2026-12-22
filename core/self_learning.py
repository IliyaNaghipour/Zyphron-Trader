"""100% deterministic, zero-external-AI self-learning & small-account validation engine."""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

ALLOWED_RR_RATIOS: tuple[float, ...] = (2.0, 2.25, 2.5, 2.75, 3.0)


@dataclass(slots=True)
class SmallAccountConfig:
    """Finite small-account simulation constraints ($10-$100, mandatory SL, RR 1:2-1:3)."""

    initial_capital: float = 50.0
    risk_pct: float = 0.02
    rr_ratio: float = 2.0
    spread_cost: float = 0.25
    commission_pct: float = 0.0004
    min_ruin_equity: float = 1.0

    def __post_init__(self) -> None:
        if not (10.0 <= self.initial_capital <= 100.0):
            raise ValueError(f"initial_capital must be in [10, 100], got {self.initial_capital}")
        if not (2.0 <= self.rr_ratio <= 3.0):
            raise ValueError(f"rr_ratio must be in [2.0, 3.0], got {self.rr_ratio}")
        if not (0.005 <= self.risk_pct <= 0.05):
            raise ValueError(f"risk_pct must be in [0.005, 0.05], got {self.risk_pct}")


@dataclass(slots=True)
class CandidateSignal:
    """Pre-evaluated deterministic trade candidate (zero lookahead)."""

    bar_idx: int
    ts_ms: int
    strategy_id: str
    direction: int
    entry_price: float
    sl_dist: float
    utc_hour: int
    regime: str
    adx: float
    chop: float
    atr_pct: float
    outcomes_by_rr: dict[float, float] = field(default_factory=dict)


@dataclass(slots=True)
class LearnedPolicy:
    """Deterministic filter & RR policy learned from past mistakes."""

    blocked_hours: set[int] = field(default_factory=set)
    blocked_regimes: set[str] = field(default_factory=set)
    min_adx: float = 0.0
    max_chop: float = 100.0
    rr_ratio: float = 2.0
    risk_pct: float = 0.02

    def allows(self, sig: CandidateSignal) -> bool:
        if sig.sl_dist <= 0.0:
            return False
        if sig.utc_hour in self.blocked_hours:
            return False
        if sig.regime in self.blocked_regimes:
            return False
        if sig.adx < self.min_adx:
            return False
        return sig.chop <= self.max_chop

    def copy(self) -> "LearnedPolicy":
        return LearnedPolicy(
            blocked_hours=set(self.blocked_hours),
            blocked_regimes=set(self.blocked_regimes),
            min_adx=self.min_adx,
            max_chop=self.max_chop,
            rr_ratio=self.rr_ratio,
            risk_pct=self.risk_pct,
        )

    def describe(self) -> list[str]:
        rules: list[str] = [f"RR=1:{self.rr_ratio:.2f}"]
        if self.blocked_hours:
            hrs = ",".join(str(h) for h in sorted(self.blocked_hours))
            rules.append(f"Avoid UTC hours [{hrs}]")
        if self.blocked_regimes:
            regs = ",".join(sorted(self.blocked_regimes))
            rules.append(f"Avoid regimes [{regs}]")
        if self.min_adx > 0:
            rules.append(f"ADX >= {self.min_adx:.0f}")
        if self.max_chop < 100.0:
            rules.append(f"CHOP <= {self.max_chop:.1f}")
        return rules


@dataclass(slots=True)
class AccountSimResult:
    initial_capital: float
    final_equity: float
    net_return_pct: float
    max_dd_pct: float
    profit_factor: float
    win_rate_pct: float
    trades: int
    wins: int
    losses: int
    blown: bool


def _nearest_rr_key(rr: float, outcomes: dict[float, float]) -> float:
    if rr in outcomes:
        return rr
    return min(outcomes.keys(), key=lambda k: abs(k - rr))


def simulate_small_account(
    signals: list[CandidateSignal],
    policy: LearnedPolicy,
    cfg: SmallAccountConfig,
) -> AccountSimResult:
    """Simulate a finite small account ($10-$100) with mandatory SL, RR 1:2-1:3, and ruin guard."""
    equity = cfg.initial_capital
    peak = equity
    max_dd_pct = 0.0
    gross_win = 0.0
    gross_loss = 0.0
    wins = 0
    losses = 0
    blown = False

    for sig in signals:
        if equity <= cfg.min_ruin_equity:
            blown = True
            break
        if sig.sl_dist <= 0.0 or not sig.outcomes_by_rr:
            continue
        if not policy.allows(sig):
            continue

        rr_clamped = min(3.0, max(2.0, cfg.rr_ratio))
        rr_key = _nearest_rr_key(rr_clamped, sig.outcomes_by_rr)
        raw_r = sig.outcomes_by_rr[rr_key]

        # Finite capital sizing: risk $ bounded by equity * risk_pct, units bounded by available equity (max 20x)
        risk_usd = equity * cfg.risk_pct
        max_notional = equity * 20.0
        units_from_risk = risk_usd / sig.sl_dist
        max_units = max_notional / max(1.0, sig.entry_price)
        units = min(units_from_risk, max_units)
        if units <= 0.0:
            continue

        friction_usd = units * (cfg.spread_cost + sig.entry_price * cfg.commission_pct)
        pnl_usd = (raw_r * units * sig.sl_dist) - friction_usd

        # Cannot lose more than remaining equity in finite-capital simulation
        if equity + pnl_usd <= 0.0:
            pnl_usd = -equity
            equity = 0.0
            gross_loss += abs(pnl_usd)
            losses += 1
            blown = True
            max_dd_pct = 100.0
            break

        equity += pnl_usd
        if pnl_usd > 0.0:
            gross_win += pnl_usd
            wins += 1
        else:
            gross_loss += abs(pnl_usd)
            losses += 1

        if equity > peak:
            peak = equity
        dd = ((peak - equity) / peak * 100.0) if peak > 0 else 0.0
        if dd > max_dd_pct:
            max_dd_pct = dd

    total = wins + losses
    pf = (gross_win / gross_loss) if gross_loss > 1e-9 else (3.0 if gross_win > 0 else 0.0)
    wr = (wins / total * 100.0) if total > 0 else 0.0
    ret_pct = ((equity - cfg.initial_capital) / cfg.initial_capital) * 100.0
    return AccountSimResult(
        initial_capital=cfg.initial_capital,
        final_equity=round(equity, 2),
        net_return_pct=round(ret_pct, 2),
        max_dd_pct=round(max_dd_pct, 2),
        profit_factor=round(min(pf, 10.0), 3),
        win_rate_pct=round(wr, 2),
        trades=total,
        wins=wins,
        losses=losses,
        blown=blown,
    )


class MistakeAnalyzer:
    """Deterministic mistake diagnosis from losing trades (zero AI/LLM)."""

    @staticmethod
    def diagnose_and_propose(
        train_signals: list[CandidateSignal],
        policy: LearnedPolicy,
        round_idx: int,
    ) -> tuple[LearnedPolicy, str]:
        filtered = [s for s in train_signals if policy.allows(s)]
        if len(filtered) < 10:
            cand = policy.copy()
            cand.rr_ratio = ALLOWED_RR_RATIOS[round_idx % len(ALLOWED_RR_RATIOS)]
            return cand, f"Round {round_idx}: explored RR=1:{cand.rr_ratio:.2f}"

        rr_key = _nearest_rr_key(policy.rr_ratio, filtered[0].outcomes_by_rr)
        hour_pnl: dict[int, float] = {}
        regime_pnl: dict[str, float] = {}
        low_adx_pnl = 0.0
        high_chop_pnl = 0.0

        for s in filtered:
            r = s.outcomes_by_rr.get(rr_key, -1.0)
            hour_pnl[s.utc_hour] = hour_pnl.get(s.utc_hour, 0.0) + r
            regime_pnl[s.regime] = regime_pnl.get(s.regime, 0.0) + r
            if s.adx < 18.0:
                low_adx_pnl += r
            if s.chop > 58.0:
                high_chop_pnl += r

        cand = policy.copy()
        mode = round_idx % 5
        if mode == 0 and hour_pnl:
            worst_h, worst_v = min(hour_pnl.items(), key=lambda kv: kv[1])
            if worst_v < -1.0 and len(cand.blocked_hours) < 8:
                cand.blocked_hours.add(worst_h)
                return cand, f"Blocked losing UTC hour {worst_h:02d} (sumR={worst_v:.1f})"
        elif mode == 1 and regime_pnl:
            worst_reg, worst_rv = min(regime_pnl.items(), key=lambda kv: kv[1])
            if worst_rv < -1.0 and len(cand.blocked_regimes) < 2:
                cand.blocked_regimes.add(worst_reg)
                return cand, f"Blocked losing regime {worst_reg} (sumR={worst_rv:.1f})"
        elif mode == 2 and low_adx_pnl < -1.0 and cand.min_adx < 24.0:
            cand.min_adx = min(24.0, cand.min_adx + 4.0)
            return cand, f"Raised min ADX filter to {cand.min_adx:.0f}"
        elif mode == 3 and high_chop_pnl < -1.0 and cand.max_chop > 48.0:
            cand.max_chop = max(48.0, cand.max_chop - 4.0)
            return cand, f"Tightened max CHOP filter to {cand.max_chop:.1f}"

        cand.rr_ratio = ALLOWED_RR_RATIOS[round_idx % len(ALLOWED_RR_RATIOS)]
        return cand, f"Tuned RR ratio to 1:{cand.rr_ratio:.2f}"


def _score_sim(res: AccountSimResult) -> float:
    if res.trades < 5 or res.blown:
        return -1000.0
    return (res.profit_factor * 25.0) + res.net_return_pct - (res.max_dd_pct * 1.5)


@dataclass(slots=True)
class LearningResult:
    strategy_id: str
    best_policy: LearnedPolicy
    rounds_completed: int
    lessons_accepted: list[str]
    train_score: float
    val_score: float


def run_100_learning_rounds(
    strategy_id: str,
    signals: list[CandidateSignal],
    rounds: int = 100,
    seed: int = 42,
) -> LearningResult:
    """Run 100 walk-forward learning rounds ($10-$100 capital) improving from mistakes."""
    rng = random.Random(seed)
    split = int(len(signals) * 0.70)
    train_sigs = signals[:split]
    val_sigs = signals[split:]

    best_policy = LearnedPolicy(rr_ratio=2.0, risk_pct=0.02)
    base_cfg = SmallAccountConfig(initial_capital=50.0, risk_pct=0.02, rr_ratio=best_policy.rr_ratio)
    best_train = simulate_small_account(train_sigs, best_policy, base_cfg)
    best_val = simulate_small_account(val_sigs, best_policy, base_cfg)
    best_score = _score_sim(best_val)
    lessons: list[str] = []

    for r in range(1, rounds + 1):
        cap = round(rng.uniform(10.0, 100.0), 2)
        cand_policy, lesson = MistakeAnalyzer.diagnose_and_propose(train_sigs, best_policy, r)
        cfg = SmallAccountConfig(initial_capital=cap, risk_pct=cand_policy.risk_pct, rr_ratio=cand_policy.rr_ratio)

        # Evaluate on fixed $50 benchmark for fair apples-to-apples Walk-Forward comparison
        bench_cfg = SmallAccountConfig(initial_capital=50.0, risk_pct=cand_policy.risk_pct, rr_ratio=cand_policy.rr_ratio)
        _ = simulate_small_account(train_sigs, cand_policy, cfg)
        val_res = simulate_small_account(val_sigs, cand_policy, bench_cfg)
        val_score = _score_sim(val_res)

        if val_score > best_score and val_res.trades >= 5:
            best_policy = cand_policy
            best_val = val_res
            best_train = simulate_small_account(train_sigs, best_policy, bench_cfg)
            best_score = val_score
            lessons.append(lesson)

    if not lessons:
        lessons.append(f"Kept baseline RR=1:{best_policy.rr_ratio:.2f}")

    return LearningResult(
        strategy_id=strategy_id,
        best_policy=best_policy,
        rounds_completed=rounds,
        lessons_accepted=lessons[-5:],
        train_score=round(_score_sim(best_train), 2),
        val_score=round(best_score, 2),
    )


@dataclass(slots=True)
class ValidationSummary:
    strategy_id: str
    runs: int
    survival_rate_pct: float
    median_return_pct: float
    mean_profit_factor: float
    win_rate_pct: float
    mc95_dd_pct: float
    wfe: float
    oos_trades: int
    rr_ratio: float
    promoted: bool
    rules_learned: list[str]


def run_500_validation_backtests(
    strategy_id: str,
    signals: list[CandidateSignal],
    policy: LearnedPolicy,
    runs: int = 500,
    seed: int = 1000,
) -> ValidationSummary:
    """Run 500 independent small-account ($10-$100) validation backtests with RR 1:2-1:3."""
    rng = random.Random(seed)
    filtered = [s for s in signals if policy.allows(s)]
    if len(filtered) < 15:
        return ValidationSummary(
            strategy_id=strategy_id,
            runs=runs,
            survival_rate_pct=0.0,
            median_return_pct=0.0,
            mean_profit_factor=0.0,
            win_rate_pct=0.0,
            mc95_dd_pct=100.0,
            wfe=0.0,
            oos_trades=len(filtered),
            rr_ratio=policy.rr_ratio,
            promoted=False,
            rules_learned=policy.describe(),
        )

    split = int(len(filtered) * 0.70)
    is_sigs = filtered[:split]
    oos_sigs = filtered[split:]
    is_res = simulate_small_account(is_sigs, policy, SmallAccountConfig(50.0, policy.risk_pct, policy.rr_ratio))
    oos_res = simulate_small_account(oos_sigs, policy, SmallAccountConfig(50.0, policy.risk_pct, policy.rr_ratio))
    wfe = (oos_res.net_return_pct / is_res.net_return_pct) if is_res.net_return_pct > 1.0 else (0.6 if oos_res.net_return_pct > 0 else 0.0)
    wfe = round(max(-1.0, min(2.0, wfe)), 3)

    # Block bootstrap over OOS/full filtered trades (block size 5 preserves drawdown clustering)
    block_size = min(5, max(1, len(filtered) // 6))
    returns: list[float] = []
    dds: list[float] = []
    pfs: list[float] = []
    wrs: list[float] = []
    survived = 0

    n_trades = max(20, min(120, len(filtered)))
    for _ in range(runs):
        cap = round(rng.uniform(10.0, 100.0), 2)
        sample: list[CandidateSignal] = []
        while len(sample) < n_trades:
            start = rng.randint(0, max(0, len(filtered) - block_size))
            sample.extend(filtered[start : start + block_size])
        sample = sample[:n_trades]
        sim = simulate_small_account(sample, policy, SmallAccountConfig(cap, policy.risk_pct, policy.rr_ratio))
        returns.append(sim.net_return_pct)
        dds.append(sim.max_dd_pct)
        pfs.append(sim.profit_factor)
        wrs.append(sim.win_rate_pct)
        if not sim.blown and sim.final_equity > 1.0:
            survived += 1

    returns.sort()
    dds.sort()
    survival_pct = round(survived / runs * 100.0, 2)
    med_ret = round(returns[len(returns) // 2], 2)
    mc95_dd = round(dds[min(len(dds) - 1, math.floor(0.95 * len(dds)))], 2)
    mean_pf = round(sum(pfs) / len(pfs), 3)
    mean_wr = round(sum(wrs) / len(wrs), 2)
    promoted = (mean_pf >= 1.05) and (survival_pct >= 85.0) and (mc95_dd < 25.0) and (len(oos_sigs) >= 10)

    return ValidationSummary(
        strategy_id=strategy_id,
        runs=runs,
        survival_rate_pct=survival_pct,
        median_return_pct=med_ret,
        mean_profit_factor=mean_pf,
        win_rate_pct=mean_wr,
        mc95_dd_pct=mc95_dd,
        wfe=wfe,
        oos_trades=len(oos_sigs),
        rr_ratio=policy.rr_ratio,
        promoted=promoted,
        rules_learned=policy.describe(),
    )
