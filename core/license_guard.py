"""Pure-Python Ed25519 license verification guard for ZyphronTrade Genesis Authority.

Pure stdlib + cryptography only (zero broker, web, bot, or dataframe dependencies).
"""
from __future__ import annotations

import base64
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import platform
import socket
from typing import Any
import uuid

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

# Genesis Authority Ed25519 Public Key (raw 32-byte URL-safe base64, unpadded).
# The corresponding private key lives strictly on the operator's Genesis server.
GENESIS_PUBLIC_KEY_B64 = "y9HcTThuYvH8icLU5erwfdKsbrIe8OYrCF65xZPMnvI"

TOKEN_PREFIX = "ZYP1"


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(data: str) -> bytes:
    s = data.strip()
    pad = "=" * ((4 - len(s) % 4) % 4)
    return base64.urlsafe_b64decode((s + pad).encode("ascii"))


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_host(host: str) -> str:
    h = host.strip().lower()
    if "://" in h:
        h = h.split("://", 1)[1]
    h = h.split("/", 1)[0].split(":", 1)[0].strip(".")
    return h


def _host_matches(current_host: str, allowed_hosts: list[str] | tuple[str, ...]) -> bool:
    if not allowed_hosts:
        return True
    cur = _normalize_host(current_host)
    if not cur:
        return False
    for raw in allowed_hosts:
        pat = _normalize_host(raw)
        if not pat:
            continue
        if pat == "*" or cur == pat:
            return True
        if pat.startswith("*.") and cur.endswith(pat[1:]):
            return True
    return False


@dataclass(frozen=True)
class LicensePayload:
    license_id: str
    licensee: str
    tier: str = "STANDARD"
    allowed_hosts: tuple[str, ...] = ()
    max_nodes: int = 1
    issued_at_utc: str = ""
    expires_at_utc: str | None = None
    notes: str = ""

    def to_canonical_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["allowed_hosts"] = list(self.allowed_hosts)
        return d


@dataclass(frozen=True)
class LicenseVerificationResult:
    valid: bool
    reason: str
    payload: LicensePayload | None = None


def generate_ed25519_keypair() -> tuple[str, str]:
    """Generate a new (private_key_b64, public_key_b64) Ed25519 keypair."""
    priv = Ed25519PrivateKey.generate()
    priv_raw = priv.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return _b64u_encode(priv_raw), _b64u_encode(pub_raw)


def derive_public_key_b64(private_key_b64: str) -> str:
    """Derive the raw URL-safe base64 public key from an Ed25519 private key."""
    priv_raw = _b64u_decode(private_key_b64)
    priv = Ed25519PrivateKey.from_private_bytes(priv_raw)
    pub_raw = priv.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return _b64u_encode(pub_raw)


def sign_license(payload: LicensePayload, private_key_b64: str) -> str:
    """Sign a LicensePayload into a compact ZYP1.<payload_b64>.<sig_b64> token."""
    if not payload.license_id.strip():
        raise ValueError("license_id is required")
    if not payload.licensee.strip():
        raise ValueError("licensee is required")
    if payload.max_nodes < 1:
        raise ValueError("max_nodes must be >= 1")
    issued = payload.issued_at_utc.strip() or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    final_payload = LicensePayload(
        license_id=payload.license_id.strip(),
        licensee=payload.licensee.strip(),
        tier=payload.tier.strip().upper() or "STANDARD",
        allowed_hosts=tuple(_normalize_host(h) for h in payload.allowed_hosts if h.strip()),
        max_nodes=int(payload.max_nodes),
        issued_at_utc=issued,
        expires_at_utc=payload.expires_at_utc.strip() if payload.expires_at_utc else None,
        notes=payload.notes.strip(),
    )
    body_bytes = json.dumps(
        final_payload.to_canonical_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")
    body_b64 = _b64u_encode(body_bytes)
    priv = Ed25519PrivateKey.from_private_bytes(_b64u_decode(private_key_b64))
    sig = priv.sign(f"{TOKEN_PREFIX}.{body_b64}".encode("ascii"))
    return f"{TOKEN_PREFIX}.{body_b64}.{_b64u_encode(sig)}"


def verify_license_offline(
    token: str,
    *,
    public_key_b64: str = GENESIS_PUBLIC_KEY_B64,
    current_host: str = "",
    now_utc: datetime | None = None,
) -> LicenseVerificationResult:
    """Verify Ed25519 signature, expiration, and allowed host offline."""
    tok = (token or "").strip()
    if not tok:
        return LicenseVerificationResult(False, "MISSING_LICENSE_KEY")

    parts = tok.split(".")
    if len(parts) != 3 or parts[0] != TOKEN_PREFIX:
        return LicenseVerificationResult(False, "MALFORMED_LICENSE_KEY")

    _, body_b64, sig_b64 = parts
    try:
        pub = Ed25519PublicKey.from_public_bytes(_b64u_decode(public_key_b64))
        sig_bytes = _b64u_decode(sig_b64)
        pub.verify(sig_bytes, f"{TOKEN_PREFIX}.{body_b64}".encode("ascii"))
    except (InvalidSignature, ValueError):
        return LicenseVerificationResult(False, "INVALID_SIGNATURE")

    try:
        raw = json.loads(_b64u_decode(body_b64).decode("utf-8"))
        if not isinstance(raw, dict):
            return LicenseVerificationResult(False, "INVALID_PAYLOAD")
        allowed_raw = raw.get("allowed_hosts")
        if allowed_raw is None:
            allowed_raw = []
        if not isinstance(allowed_raw, list):
            return LicenseVerificationResult(False, "INVALID_PAYLOAD")
        payload = LicensePayload(
            license_id=str(raw["license_id"]).strip(),
            licensee=str(raw["licensee"]).strip(),
            tier=str(raw.get("tier") or "STANDARD").strip().upper(),
            allowed_hosts=tuple(str(h) for h in allowed_raw if str(h).strip()),
            max_nodes=max(1, int(raw.get("max_nodes") or 1)),
            issued_at_utc=str(raw.get("issued_at_utc") or ""),
            expires_at_utc=str(raw["expires_at_utc"]) if raw.get("expires_at_utc") else None,
            notes=str(raw.get("notes") or ""),
        )
    except (KeyError, TypeError, ValueError, UnicodeDecodeError, json.JSONDecodeError):
        return LicenseVerificationResult(False, "INVALID_PAYLOAD")

    if not payload.license_id or not payload.licensee:
        return LicenseVerificationResult(False, "INVALID_PAYLOAD")

    ref_now = now_utc.astimezone(timezone.utc) if now_utc is not None else datetime.now(timezone.utc)
    if payload.expires_at_utc:
        try:
            exp = _parse_iso_utc(payload.expires_at_utc)
        except ValueError:
            return LicenseVerificationResult(False, "INVALID_EXPIRY", payload)
        if exp is not None and ref_now >= exp:
            return LicenseVerificationResult(False, "LICENSE_EXPIRED", payload)

    if current_host and payload.allowed_hosts and not _host_matches(current_host, payload.allowed_hosts):
        return LicenseVerificationResult(False, "HOST_NOT_ALLOWED", payload)

    return LicenseVerificationResult(True, "OK", payload)


def compute_node_fingerprint(app_domain: str = "") -> str:
    """Compute a stable SHA-256 node identifier for Genesis Authority telemetry."""
    raw = "|".join(
        [
            socket.gethostname().strip().lower(),
            platform.system().lower(),
            platform.machine().lower(),
            f"{uuid.getnode():012x}",
            _normalize_host(app_domain),
        ]
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def token_sha256(token: str) -> str:
    return hashlib.sha256((token or "").strip().encode("utf-8")).hexdigest()
