"""Pure-Python Drawing Alert Engine for horizontal lines and sloped trendlines."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional


@dataclass(slots=True, frozen=True)
class DrawingAlertSpec:
    id: str
    symbol: str
    tool_type: str
    label: str
    points: tuple[tuple[int, float], ...]  # ((time_sec, price), ...)
    visible: bool = True
    alert_enabled: bool = False
    alert_condition: str = "cross"  # cross | cross_up | cross_down
    alert_triggered: bool = False


@dataclass(slots=True, frozen=True)
class DrawingAlertTrigger:
    drawing_id: str
    symbol: str
    tool_type: str
    label: str
    condition: str
    trigger_price: float
    line_price: float
    ts_sec: int


def _crossed(prev_px: float, cur_px: float, target_px: float, condition: str) -> bool:
    if condition == "cross_up":
        return prev_px < target_px <= cur_px
    if condition == "cross_down":
        return prev_px > target_px >= cur_px
    # "cross" (either direction)
    return (prev_px < target_px <= cur_px) or (prev_px > target_px >= cur_px)


def trendline_price_at(p1_time: int, p1_price: float, p2_time: int, p2_price: float, cur_ts: int) -> Optional[float]:
    if p2_time == p1_time or cur_ts < min(p1_time, p2_time):
        return None
    slope = (p2_price - p1_price) / float(p2_time - p1_time)
    return p1_price + slope * float(cur_ts - p1_time)


class DrawingAlertEngine:
    """Stateless evaluator for manual chart drawing alerts (zero I/O or web imports)."""

    def evaluate_price_move(
        self,
        symbol: str,
        prev_price: float,
        cur_price: float,
        cur_ts: int,
        drawings: Iterable[DrawingAlertSpec],
    ) -> list[DrawingAlertTrigger]:
        sym = symbol.upper()
        triggers: list[DrawingAlertTrigger] = []
        for d in drawings:
            if d.symbol.upper() != sym:
                continue
            if not d.visible or not d.alert_enabled or d.alert_triggered:
                continue

            line_px: Optional[float] = None
            if d.tool_type == "hline" and len(d.points) >= 1:
                line_px = float(d.points[0][1])
            elif d.tool_type == "trendline" and len(d.points) >= 2:
                t1, p1 = d.points[0]
                t2, p2 = d.points[1]
                line_px = trendline_price_at(int(t1), float(p1), int(t2), float(p2), int(cur_ts))

            if line_px is None:
                continue

            if _crossed(prev_price, cur_price, line_px, d.alert_condition):
                triggers.append(
                    DrawingAlertTrigger(
                        drawing_id=d.id,
                        symbol=sym,
                        tool_type=d.tool_type,
                        label=d.label,
                        condition=d.alert_condition,
                        trigger_price=cur_price,
                        line_price=round(line_px, 6),
                        ts_sec=int(cur_ts),
                    )
                )
        return triggers
