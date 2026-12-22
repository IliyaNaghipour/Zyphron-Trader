"""CLI helper to print cTrader OAuth URL and inspect stored token status."""
from __future__ import annotations

from brokers.ctrader_oauth import OAuthTokenManager, build_authorize_url
from config.settings import Settings
from storage.db import Database


def main() -> None:
    cfg = Settings()
    redirect_uri = cfg.CTRADER_REDIRECT_URI or f"https://{cfg.APP_DOMAIN}/ctrader/callback"
    db = Database(cfg.DB_PATH)
    db.init_schema()
    try:
        mgr = OAuthTokenManager(db, cfg.PIP_ENV)
        tok = mgr.load()
        print(f"Environment: {cfg.PIP_ENV} | DB: {cfg.DB_PATH}")
        if tok:
            print(f"Stored OAuth token found. Days remaining: {mgr.days_remaining()}")
        else:
            print("No OAuth token stored yet for this environment.")

        if not cfg.CTRADER_CLIENT_ID:
            print("CTRADER_CLIENT_ID is empty in .env; set it before authorizing.")
            return

        url = build_authorize_url(cfg.CTRADER_CLIENT_ID, redirect_uri)
        print("\nIMPORTANT: Register this Redirect URI in the 2nd row of https://openapi.ctrader.com/apps:")
        print(f"  {redirect_uri}")
        print("\nOpen this URL in your browser to authorize:")
        print(f"  {url}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
