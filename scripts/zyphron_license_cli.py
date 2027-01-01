"""Operator CLI for ZyphronTrade Genesis License Authority."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.license_guard import (  # noqa: E402
    GENESIS_PUBLIC_KEY_B64,
    LicensePayload,
    derive_public_key_b64,
    generate_ed25519_keypair,
    sign_license,
    token_sha256,
)
from storage import license_repo  # noqa: E402
from storage.db import Database  # noqa: E402


def _load_db(db_path: str) -> Database:
    db = Database(db_path)
    db.init_schema()
    return db


def main() -> int:
    parser = argparse.ArgumentParser(description="ZyphronTrade Genesis License Authority CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("keygen", help="Generate a new Ed25519 Genesis keypair")

    p_issue = sub.add_parser("issue", help="Sign and register a new ZYP1 license token")
    p_issue.add_argument("--licensee", required=True)
    p_issue.add_argument("--tier", default="STANDARD")
    p_issue.add_argument("--hosts", default="", help="Comma-separated allowed hostnames/domains")
    p_issue.add_argument("--max-nodes", type=int, default=1)
    p_issue.add_argument("--days", type=int, default=365)
    p_issue.add_argument("--notes", default="")
    p_issue.add_argument("--db", default=os.environ.get("DB_PATH", str(ROOT / "data" / "demo_ledger.db")))
    p_issue.add_argument("--priv-env", default="ZYPHRON_GENESIS_PRIVATE_KEY_B64")

    p_list = sub.add_parser("list", help="List issued licenses and connected node heartbeats")
    p_list.add_argument("--db", default=os.environ.get("DB_PATH", str(ROOT / "data" / "demo_ledger.db")))

    p_rev = sub.add_parser("revoke", help="Revoke a license immediately")
    p_rev.add_argument("--license-id", required=True)
    p_rev.add_argument("--reason", default="REVOKED_BY_OPERATOR")
    p_rev.add_argument("--db", default=os.environ.get("DB_PATH", str(ROOT / "data" / "demo_ledger.db")))

    p_re = sub.add_parser("reinstate", help="Reinstate a previously revoked license")
    p_re.add_argument("--license-id", required=True)
    p_re.add_argument("--db", default=os.environ.get("DB_PATH", str(ROOT / "data" / "demo_ledger.db")))

    args = parser.parse_args()

    if args.cmd == "keygen":
        priv_b64, pub_b64 = generate_ed25519_keypair()
        print(json.dumps({"private_key_b64": priv_b64, "public_key_b64": pub_b64}, indent=2))
        return 0

    db = _load_db(args.db)
    try:
        if args.cmd == "issue":
            priv = os.environ.get(args.priv_env, "").strip()
            if not priv:
                print(f"ERROR: Environment variable {args.priv_env} is required", file=sys.stderr)
                return 2
            pub = derive_public_key_b64(priv)
            if pub != GENESIS_PUBLIC_KEY_B64:
                print("WARNING: Private key does not match embedded GENESIS_PUBLIC_KEY_B64", file=sys.stderr)
            now = datetime.now(timezone.utc)
            exp = (now + timedelta(days=args.days)).isoformat().replace("+00:00", "Z") if args.days > 0 else None
            hosts = [h.strip() for h in args.hosts.split(",") if h.strip()]
            lic_id = f"ZYP-{secrets.token_hex(6).upper()}"
            payload = LicensePayload(
                license_id=lic_id,
                licensee=args.licensee,
                tier=args.tier,
                allowed_hosts=tuple(hosts),
                max_nodes=args.max_nodes,
                issued_at_utc=now.isoformat().replace("+00:00", "Z"),
                expires_at_utc=exp,
                notes=args.notes,
            )
            tok = sign_license(payload, priv)
            grant = license_repo.create_grant(
                db,
                license_id=lic_id,
                licensee=payload.licensee,
                tier=payload.tier,
                allowed_hosts=list(payload.allowed_hosts),
                max_nodes=payload.max_nodes,
                issued_at_utc=payload.issued_at_utc,
                expires_at_utc=payload.expires_at_utc,
                token_sha256_hex=token_sha256(tok),
                notes=payload.notes,
            )
            print(json.dumps({"license_id": lic_id, "token": tok, "grant": grant}, indent=2))
            return 0

        if args.cmd == "list":
            print(json.dumps(license_repo.list_grants_with_nodes(db), indent=2))
            return 0

        if args.cmd == "revoke":
            ok = license_repo.revoke_grant(db, args.license_id, args.reason)
            print(json.dumps({"ok": ok, "license_id": args.license_id, "status": "REVOKED"}))
            return 0 if ok else 1

        if args.cmd == "reinstate":
            ok = license_repo.reinstate_grant(db, args.license_id)
            print(json.dumps({"ok": ok, "license_id": args.license_id, "status": "ACTIVE"}))
            return 0 if ok else 1
    finally:
        db.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
