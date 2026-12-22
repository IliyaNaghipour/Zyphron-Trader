"""StrategyRegistry and @register_strategy decorator for all 34 strategies (S1-S34)."""
from __future__ import annotations

from typing import Callable, Type

from core.strategies.base import BaseCatalogStrategy, StrategyMeta


class StrategyRegistry:
    _registry: dict[str, tuple[StrategyMeta, Type[BaseCatalogStrategy]]] = {}

    @classmethod
    def register(
        cls,
        meta: StrategyMeta,
        strategy_cls: Type[BaseCatalogStrategy],
    ) -> None:
        cls._registry[meta.strategy_id] = (meta, strategy_cls)

    @classmethod
    def get(cls, strategy_id: str) -> BaseCatalogStrategy:
        if strategy_id not in cls._registry:
            raise KeyError(f"Unknown strategy_id: {strategy_id}")
        _meta, strat_cls = cls._registry[strategy_id]
        inst = strat_cls()
        inst.meta = _meta
        return inst

    @classmethod
    def create_all(cls) -> dict[str, BaseCatalogStrategy]:
        return {sid: cls.get(sid) for sid in cls.all_ids()}

    @classmethod
    def all_ids(cls) -> list[str]:
        return sorted(cls._registry.keys(), key=lambda s: (int(s[1:]) if s[1:].isdigit() else 999, s))

    @classmethod
    def all_meta(cls) -> list[StrategyMeta]:
        return [cls._registry[sid][0] for sid in cls.all_ids()]


def register_strategy(
    strategy_id: str,
    name: str,
    family: str,
    timeframes: tuple[str, ...],
    allowed_regimes: tuple[str, ...],
    default_mode: str = "SHADOW",
) -> Callable[[Type[BaseCatalogStrategy]], Type[BaseCatalogStrategy]]:
    meta = StrategyMeta(
        strategy_id=strategy_id,
        name=name,
        family=family,
        timeframes=timeframes,
        allowed_regimes=allowed_regimes,
        default_mode=default_mode,
    )

    def _decorator(cls: Type[BaseCatalogStrategy]) -> Type[BaseCatalogStrategy]:
        cls.meta = meta
        StrategyRegistry.register(meta, cls)
        return cls

    return _decorator
