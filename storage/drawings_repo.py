"""Pydantic v2 models and SQLite repository for chart drawings, UI preferences, and shadow signals."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, model_validator

from storage.db import Database

ToolType = Literal[
    "trendline",
    "hline",
    "rectangle",
    "fib_retrace",
    "fib_ext",
    "text",
    "rr_long",
    "rr_short",
]
LineStyleName = Literal["solid", "dashed", "dotted"]
AlertCondition = Literal["cross", "cross_up", "cross_down"]
ChartType = Literal[
    "candles",
    "hollow_candles",
    "bars",
    "line",
    "area",
    "baseline",
    "heikin_ashi",
]

MIN_POINTS_BY_TOOL: dict[str, int] = {
    "hline": 1,
    "text": 1,
    "trendline": 2,
    "rectangle": 2,
    "fib_retrace": 2,
    "fib_ext": 3,
    "rr_long": 3,
    "rr_short": 3,
}


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class AnchorPoint(BaseModel):
    time: int
    price: float


class DrawingStyle(BaseModel):
    color: str = "#2962ff"
    width: int = Field(default=2, ge=1, le=8)
    lineStyle: LineStyleName = "solid"
    fillOpacity: float = Field(default=0.15, ge=0.0, le=1.0)
    fontSize: Optional[int] = Field(default=12, ge=8, le=32)
    fibLevels: Optional[list[float]] = None
    variant: Optional[str] = Field(default=None, max_length=24)
    extendLeft: Optional[bool] = None
    extendRight: Optional[bool] = None
    showMidline: Optional[bool] = None
    showLabel: Optional[bool] = None
    fibFill: Optional[bool] = None
    textBg: Optional[bool] = None
    labelAlign: Optional[Literal["left", "center", "right"]] = None


class DrawingCreate(BaseModel):
    id: Optional[str] = None
    symbol: str = Field(min_length=3, max_length=20)
    timeframe: str = Field(default="15m", min_length=1, max_length=10)
    tool_type: ToolType
    label: str = ""
    points: list[AnchorPoint]
    style: DrawingStyle = Field(default_factory=DrawingStyle)
    visible: bool = True
    locked: bool = False
    alert_enabled: bool = False
    alert_condition: AlertCondition = "cross"

    @model_validator(mode="after")
    def _validate_points_count(self) -> "DrawingCreate":
        min_pts = MIN_POINTS_BY_TOOL[self.tool_type]
        if len(self.points) < min_pts:
            raise ValueError(f"{self.tool_type} requires at least {min_pts} point(s), got {len(self.points)}")
        return self


class DrawingPatch(BaseModel):
    label: Optional[str] = None
    points: Optional[list[AnchorPoint]] = None
    style: Optional[DrawingStyle] = None
    visible: Optional[bool] = None
    locked: Optional[bool] = None
    alert_enabled: Optional[bool] = None
    alert_condition: Optional[AlertCondition] = None
    alert_triggered: Optional[bool] = None


class DrawingRecord(BaseModel):
    id: str
    symbol: str
    timeframe: str
    tool_type: ToolType
    label: str
    points: list[AnchorPoint]
    style: DrawingStyle
    visible: bool
    locked: bool
    alert_enabled: bool
    alert_condition: AlertCondition
    alert_triggered: bool
    alert_triggered_at_utc: Optional[str] = None
    owner_user_id: str = "admin"
    created_at_utc: str
    updated_at_utc: str


class UiPreferencesModel(BaseModel):
    user_id: str = "admin"
    favorite_intervals: list[str] = Field(default_factory=lambda: ["1m", "5m", "15m", "1h", "4h", "1d"])
    favorite_objects: list[str] = Field(
        default_factory=lambda: ["trendline", "hline", "rectangle", "fib_retrace", "fib_ext", "text", "rr_long"]
    )
    chart_type: ChartType = "candles"
    layout_config: dict[str, Any] = Field(
        default_factory=lambda: {"panes": 1, "mode": "single", "sync": {"symbol": False, "interval": False, "crosshair": True}}
    )
    one_click_enabled: bool = False
    magnet_enabled: bool = True
    language: Literal["fa", "en"] = "fa"
    updated_at_utc: Optional[str] = None


class ShadowSignalCreate(BaseModel):
    strategy_id: str
    symbol: str
    timeframe: str
    regime: str
    direction: Literal[-1, 1]
    entry_price: float
    sl_price: float
    tp1_price: float
    tp2_price: Optional[float] = None
    confidence: float = 50.0
    reason_code: str = ""
    status: Literal["OPEN", "TP1", "TP2", "SL", "EXPIRED", "CLOSED"] = "OPEN"
    realized_r: Optional[float] = None


def _row_to_drawing(row: Any) -> DrawingRecord:
    return DrawingRecord(
        id=row["id"],
        symbol=row["symbol"],
        timeframe=row["timeframe"],
        tool_type=row["tool_type"],
        label=row["label"],
        points=[AnchorPoint(**p) for p in json.loads(row["points_json"])],
        style=DrawingStyle(**json.loads(row["style_json"])),
        visible=bool(row["visible"]),
        locked=bool(row["locked"]),
        alert_enabled=bool(row["alert_enabled"]),
        alert_condition=row["alert_condition"],
        alert_triggered=bool(row["alert_triggered"]),
        alert_triggered_at_utc=row["alert_triggered_at_utc"],
        owner_user_id=str(row["owner_user_id"]) if "owner_user_id" in row.keys() and row["owner_user_id"] else "admin",
        created_at_utc=row["created_at_utc"],
        updated_at_utc=row["updated_at_utc"],
    )


class DrawingsRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    def list_by_symbol(
        self,
        symbol: Optional[str] = None,
        include_hidden: bool = True,
        owner_user_id: Optional[str] = None,
    ) -> list[DrawingRecord]:
        sql = "SELECT * FROM chart_drawings"
        clauses: list[str] = []
        params: list[Any] = []
        if owner_user_id is not None:
            clauses.append("owner_user_id = ?")
            params.append(str(owner_user_id))
        if symbol:
            clauses.append("symbol = ?")
            params.append(symbol.upper())
        if not include_hidden:
            clauses.append("visible = 1")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at_utc ASC"
        with self.db.read() as c:
            rows = c.execute(sql, tuple(params)).fetchall()
        return [_row_to_drawing(r) for r in rows]

    def get_by_id(self, drawing_id: str) -> Optional[DrawingRecord]:
        with self.db.read() as c:
            row = c.execute("SELECT * FROM chart_drawings WHERE id = ?", (drawing_id,)).fetchone()
        return _row_to_drawing(row) if row else None

    def upsert(self, payload: DrawingCreate, owner_user_id: str = "admin") -> DrawingRecord:
        now = _utc_iso()
        drawing_id = payload.id or f"drw_{uuid.uuid4().hex[:12]}"
        pts_json = json.dumps([p.model_dump() for p in payload.points])
        style_json = json.dumps(payload.style.model_dump(exclude_none=True))
        owner = str(owner_user_id or "admin")
        with self.db.write() as c:
            existing = c.execute(
                "SELECT created_at_utc, owner_user_id FROM chart_drawings WHERE id = ?",
                (drawing_id,),
            ).fetchone()
            created_at = existing[0] if existing else now
            if existing is not None and str(existing[1] or "admin") != owner:
                raise PermissionError("Drawing belongs to another user")
            c.execute(
                """
                INSERT INTO chart_drawings (
                    id, symbol, timeframe, tool_type, label, points_json, style_json,
                    visible, locked, alert_enabled, alert_condition, alert_triggered,
                    alert_triggered_at_utc, owner_user_id, created_at_utc, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    symbol = excluded.symbol,
                    timeframe = excluded.timeframe,
                    tool_type = excluded.tool_type,
                    label = excluded.label,
                    points_json = excluded.points_json,
                    style_json = excluded.style_json,
                    visible = excluded.visible,
                    locked = excluded.locked,
                    alert_enabled = excluded.alert_enabled,
                    alert_condition = excluded.alert_condition,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    drawing_id,
                    payload.symbol.upper(),
                    payload.timeframe,
                    payload.tool_type,
                    payload.label,
                    pts_json,
                    style_json,
                    int(payload.visible),
                    int(payload.locked),
                    int(payload.alert_enabled),
                    payload.alert_condition,
                    owner,
                    created_at,
                    now,
                ),
            )
        rec = self.get_by_id(drawing_id)
        assert rec is not None
        return rec

    def patch(self, drawing_id: str, fields: DrawingPatch) -> Optional[DrawingRecord]:
        existing = self.get_by_id(drawing_id)
        if existing is None:
            return None
        updates: dict[str, Any] = {"updated_at_utc": _utc_iso()}
        if fields.label is not None:
            updates["label"] = fields.label
        if fields.points is not None:
            min_pts = MIN_POINTS_BY_TOOL[existing.tool_type]
            if len(fields.points) < min_pts:
                raise ValueError(f"{existing.tool_type} requires at least {min_pts} point(s)")
            updates["points_json"] = json.dumps([p.model_dump() for p in fields.points])
        if fields.style is not None:
            updates["style_json"] = json.dumps(fields.style.model_dump(exclude_none=True))
        if fields.visible is not None:
            updates["visible"] = int(fields.visible)
        if fields.locked is not None:
            updates["locked"] = int(fields.locked)
        if fields.alert_enabled is not None:
            updates["alert_enabled"] = int(fields.alert_enabled)
            if fields.alert_enabled and fields.alert_triggered is None:
                updates["alert_triggered"] = 0
                updates["alert_triggered_at_utc"] = None
        if fields.alert_condition is not None:
            updates["alert_condition"] = fields.alert_condition
        if fields.alert_triggered is not None:
            updates["alert_triggered"] = int(fields.alert_triggered)
            updates["alert_triggered_at_utc"] = _utc_iso() if fields.alert_triggered else None

        assigns = ", ".join(f"{k} = ?" for k in updates)
        params = (*tuple(updates.values()), drawing_id)
        with self.db.write() as c:
            c.execute(f"UPDATE chart_drawings SET {assigns} WHERE id = ?", params)
        return self.get_by_id(drawing_id)

    def delete(self, drawing_id: str) -> bool:
        with self.db.write() as c:
            cur = c.execute("DELETE FROM chart_drawings WHERE id = ?", (drawing_id,))
            return cur.rowcount > 0

    def delete_by_symbol(self, symbol: str, owner_user_id: Optional[str] = None) -> int:
        with self.db.write() as c:
            if owner_user_id is not None:
                cur = c.execute(
                    "DELETE FROM chart_drawings WHERE symbol = ? AND owner_user_id = ?",
                    (symbol.upper(), str(owner_user_id)),
                )
            else:
                cur = c.execute("DELETE FROM chart_drawings WHERE symbol = ?", (symbol.upper(),))
            return int(cur.rowcount)

    def list_user_watchlist(self, user_id: str) -> list[str]:
        uid = str(user_id or "admin")
        with self.db.read() as c:
            rows = c.execute(
                "SELECT symbol FROM user_watchlist_symbols WHERE user_id = ? ORDER BY added_at_utc ASC, symbol ASC",
                (uid,),
            ).fetchall()
        return [str(r[0]).upper() for r in rows]

    def add_user_watchlist_symbol(self, user_id: str, symbol: str) -> list[str]:
        uid = str(user_id or "admin")
        sym_u = symbol.strip().upper()
        now_sec = int(datetime.now(timezone.utc).timestamp())
        with self.db.write() as c:
            c.execute(
                "INSERT OR IGNORE INTO user_watchlist_symbols(user_id, symbol, added_at_utc) VALUES (?,?,?)",
                (uid, sym_u, now_sec),
            )
        return self.list_user_watchlist(uid)

    def remove_user_watchlist_symbol(self, user_id: str, symbol: str) -> list[str]:
        uid = str(user_id or "admin")
        sym_u = symbol.strip().upper()
        with self.db.write() as c:
            c.execute(
                "DELETE FROM user_watchlist_symbols WHERE user_id = ? AND symbol = ?",
                (uid, sym_u),
            )
        return self.list_user_watchlist(uid)

    def reset_alert(self, drawing_id: str) -> Optional[DrawingRecord]:
        return self.patch(drawing_id, DrawingPatch(alert_enabled=True, alert_triggered=False))

    def list_active_alerts(self, symbol: str) -> list[DrawingRecord]:
        with self.db.read() as c:
            rows = c.execute(
                "SELECT * FROM chart_drawings "
                "WHERE symbol = ? AND visible = 1 AND alert_enabled = 1 AND alert_triggered = 0",
                (symbol.upper(),),
            ).fetchall()
        return [_row_to_drawing(r) for r in rows]

    def mark_alert_triggered(self, drawing_id: str) -> None:
        now = _utc_iso()
        with self.db.write() as c:
            c.execute(
                "UPDATE chart_drawings SET alert_triggered = 1, alert_triggered_at_utc = ?, updated_at_utc = ? WHERE id = ?",
                (now, now, drawing_id),
            )

    def log_alert(
        self,
        drawing_id: str,
        symbol: str,
        tool_type: str,
        condition: str,
        trigger_price: float,
        line_price: float,
        telegram_sent: bool = False,
    ) -> int:
        now = _utc_iso()
        with self.db.write() as c:
            cur = c.execute(
                """
                INSERT INTO drawing_alert_logs (
                    drawing_id, symbol, tool_type, condition, trigger_price, line_price, triggered_at_utc, telegram_sent
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (drawing_id, symbol.upper(), tool_type, condition, trigger_price, line_price, now, int(telegram_sent)),
            )
            return int(cur.lastrowid or 0)

    def get_preferences(self, user_id: str = "admin") -> UiPreferencesModel:
        with self.db.read() as c:
            row = c.execute("SELECT * FROM ui_preferences WHERE user_id = ?", (user_id,)).fetchone()
        from storage import repositories as _repo
        lang = str(_repo.get_state(self.db, f"ui_lang:{user_id}", "fa"))
        if lang not in ("fa", "en"):
            lang = "fa"
        if row is None:
            return UiPreferencesModel(user_id=user_id, language=lang, updated_at_utc=_utc_iso())  # type: ignore[arg-type]
        return UiPreferencesModel(
            user_id=row["user_id"],
            favorite_intervals=json.loads(row["favorite_intervals_json"]),
            favorite_objects=json.loads(row["favorite_objects_json"]),
            chart_type=row["chart_type"],
            layout_config=json.loads(row["layout_config_json"]),
            one_click_enabled=bool(row["one_click_enabled"]),
            magnet_enabled=bool(row["magnet_enabled"]),
            language=lang,  # type: ignore[arg-type]
            updated_at_utc=row["updated_at_utc"],
        )

    def save_preferences(self, prefs: UiPreferencesModel) -> UiPreferencesModel:
        from storage import repositories as _repo
        _repo.set_state(self.db, f"ui_lang:{prefs.user_id}", prefs.language)
        now = _utc_iso()
        with self.db.write() as c:
            c.execute(
                """
                INSERT INTO ui_preferences (
                    user_id, favorite_intervals_json, favorite_objects_json, chart_type,
                    layout_config_json, one_click_enabled, magnet_enabled, updated_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    favorite_intervals_json = excluded.favorite_intervals_json,
                    favorite_objects_json = excluded.favorite_objects_json,
                    chart_type = excluded.chart_type,
                    layout_config_json = excluded.layout_config_json,
                    one_click_enabled = excluded.one_click_enabled,
                    magnet_enabled = excluded.magnet_enabled,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    prefs.user_id,
                    json.dumps(prefs.favorite_intervals),
                    json.dumps(prefs.favorite_objects),
                    prefs.chart_type,
                    json.dumps(prefs.layout_config),
                    int(prefs.one_click_enabled),
                    int(prefs.magnet_enabled),
                    now,
                ),
            )
        return self.get_preferences(prefs.user_id)

    def insert_shadow_signal(self, sig: ShadowSignalCreate) -> int:
        now = _utc_iso()
        with self.db.write() as c:
            cur = c.execute(
                """
                INSERT INTO shadow_signals (
                    strategy_id, symbol, timeframe, regime, direction,
                    entry_price, sl_price, tp1_price, tp2_price, confidence,
                    reason_code, status, realized_r, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sig.strategy_id,
                    sig.symbol.upper(),
                    sig.timeframe,
                    sig.regime,
                    sig.direction,
                    sig.entry_price,
                    sig.sl_price,
                    sig.tp1_price,
                    sig.tp2_price,
                    sig.confidence,
                    sig.reason_code,
                    sig.status,
                    sig.realized_r,
                    now,
                ),
            )
            return int(cur.lastrowid or 0)

    def list_shadow_signals(self, strategy_id: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM shadow_signals"
        params: list[Any] = []
        if strategy_id:
            sql += " WHERE strategy_id = ?"
            params.append(strategy_id)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.db.read() as c:
            rows = c.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]
