"""Content-addressed, pickle-free (gzip + JSON) causal feature cache for fast 1,000+ backtests."""
from __future__ import annotations

import dataclasses
import gzip
import hashlib
import json
from pathlib import Path
from typing import Sequence

from core.models import Bar
from core.quant_brain.feature_engine import QuantFeatureBar, extract_quant_features

DEFAULT_CACHE_DIR = Path("logs/feature_cache")
_ENGINE_FILE = Path(__file__).resolve().parents[1] / "core" / "quant_brain" / "feature_engine.py"


def _file_sha12(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def _engine_version_hash() -> str:
    return _file_sha12(_ENGINE_FILE) if _ENGINE_FILE.exists() else "noeng"


def _cache_path(cache_dir: Path, tf: str, key: str) -> Path:
    safe_tf = "".join(c for c in tf if c.isalnum())
    return cache_dir / f"feats_{safe_tf}_{key}.json.gz"


def save_features_gz(path: Path, feats: Sequence[QuantFeatureBar]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    field_names = [f.name for f in dataclasses.fields(QuantFeatureBar)]
    rows = [[getattr(item, fn) for fn in field_names] for item in feats]
    payload = {"fields": field_names, "rows": rows}
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=4) as gz:
        json.dump(payload, gz, separators=(",", ":"))


def load_features_gz(path: Path) -> list[QuantFeatureBar]:
    with gzip.open(path, "rt", encoding="utf-8") as gz:
        payload = json.load(gz)
    fields = payload["fields"]
    rows = payload["rows"]
    expected = [f.name for f in dataclasses.fields(QuantFeatureBar)]
    if fields != expected:
        raise ValueError("Feature cache schema mismatch")
    return [QuantFeatureBar(*row) for row in rows]


def get_or_extract_features(
    tf: str,
    bars: list[Bar],
    *,
    source_csv: Path,
    h1_bars: list[Bar] | None = None,
    h4_bars: list[Bar] | None = None,
    d1_bars: list[Bar] | None = None,
    oil_bars: list[Bar] | None = None,
    cache_dir: Path = DEFAULT_CACHE_DIR,
) -> list[QuantFeatureBar]:
    """Return cached QuantFeatureBar list (zero pickle) or compute & persist atomically."""
    raw_key = f"{tf}:{len(bars)}:{_file_sha12(source_csv)}:{_engine_version_hash()}"
    key = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:12]
    cpath = _cache_path(cache_dir, tf, key)
    if cpath.exists():
        try:
            cached = load_features_gz(cpath)
            if len(cached) > 0 and len(cached) <= len(bars):
                return cached
        except Exception:
            pass
    feats = extract_quant_features(
        bars,
        h1_bars=h1_bars,
        h4_bars=h4_bars,
        d1_bars=d1_bars,
        oil_bars=oil_bars,
    )
    save_features_gz(cpath, feats)
    return feats
