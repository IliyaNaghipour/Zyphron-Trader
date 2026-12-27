"""Tests for Android OTP auth, 30-day rotating sessions, and Telegram bot non-regression."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest


def _build_signed_init_data(bot_token: str, user_id: int, auth_date: int) -> str:
    payload = {
        "auth_date": str(auth_date),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "signature": "sig_v8_android_coexist",
        "user": json.dumps({"id": user_id, "first_name": "Sara"}, separators=(",", ":")),
    }
    dcs = "\n".join(f"{k}={payload[k]}" for k in sorted(payload.keys()))
    secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    payload["hash"] = hmac.new(secret_key, dcs.encode(), hashlib.sha256).hexdigest()
    return urlencode(payload)


class _FakeMessage:
    def __init__(self, text: str, user_id: int, first_name: str = "Ali", username: str = "ali_dev") -> None:
        self.text = text
        self.from_user = SimpleNamespace(id=user_id, first_name=first_name, username=username)
        self.replies: list[dict] = []

    async def answer(self, text: str, **kwargs) -> None:
        self.replies.append({"text": text, **kwargs})


def _extract_start_handler(dp):
    for router in dp.sub_routers:
        for obs in router.message.handlers:
            if obs.callback.__name__ == "cmd_start":
                return obs.callback
    raise AssertionError("cmd_start handler not found")


def test_otp_challenge_and_rotating_session_repo(tmp_path):
    from api.auth_tma import generate_opaque_token, hash_auth_secret
    from storage import auth_sessions_repo, brokers_repo
    from storage.db import Database

    db = Database(tmp_path / "demo_repo.db")
    db.init_schema()
    try:
        pepper = "pepper_secret_32_bytes_minimum_!"
        uid = 55112233
        brokers_repo.upsert_user(db, uid, username="trader", first_name="Trader", role="user", is_approved=True)

        # 1. Challenge created -> verify before bot bind returns PENDING_BOT
        cid = "a1b2c3d4e5f60718"
        poll_sec = generate_opaque_token(24)
        poll_hash = hash_auth_secret(poll_sec, pepper)
        auth_sessions_repo.create_otp_challenge(db, cid, poll_hash, ttl_sec=300, now=1000)

        got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            db, cid, poll_hash, hash_auth_secret("123456", pepper), now=1010
        )
        assert got_uid is None and reason == "PENDING_BOT"

        # 2. Bot binds OTP code -> wrong poll_secret rejected (anti session-fixation)
        ok, bind_reason = auth_sessions_repo.bind_otp_code(db, cid, uid, hash_auth_secret("654321", pepper), now=1015)
        assert ok and bind_reason == "OK"

        got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            db, cid, hash_auth_secret("wrong_secret", pepper), hash_auth_secret("654321", pepper), now=1020
        )
        assert got_uid is None and reason == "INVALID_SECRET"

        # 3. Wrong code increments attempts up to 5 -> locks out challenge
        for i in range(4):
            got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
                db, cid, poll_hash, hash_auth_secret(f"00000{i}", pepper), now=1020
            )
            assert got_uid is None and reason == "INVALID_CODE"
        got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            db, cid, poll_hash, hash_auth_secret("999999", pepper), now=1020
        )
        assert got_uid is None and reason == "INVALID_CODE"
        got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            db, cid, poll_hash, hash_auth_secret("654321", pepper), now=1021
        )
        assert got_uid is None and reason == "CONSUMED"

        # 4. Expired challenge rejected
        cid_exp = "b2c3d4e5f6071829"
        auth_sessions_repo.create_otp_challenge(db, cid_exp, poll_hash, ttl_sec=60, now=1000)
        ok, reason = auth_sessions_repo.bind_otp_code(db, cid_exp, uid, hash_auth_secret("111222", pepper), now=1070)
        assert not ok and reason == "EXPIRED"

        # 5. Valid consume is single-use
        cid_ok = "c3d4e5f60718293a"
        auth_sessions_repo.create_otp_challenge(db, cid_ok, poll_hash, ttl_sec=300, now=2000)
        auth_sessions_repo.bind_otp_code(db, cid_ok, uid, hash_auth_secret("445566", pepper), now=2005)
        got_uid, reason = auth_sessions_repo.verify_and_consume_otp(
            db, cid_ok, poll_hash, hash_auth_secret("445566", pepper), now=2010
        )
        assert got_uid == uid and reason == "OK"
        got_uid2, reason2 = auth_sessions_repo.verify_and_consume_otp(
            db, cid_ok, poll_hash, hash_auth_secret("445566", pepper), now=2011
        )
        assert got_uid2 is None and reason2 == "CONSUMED"

        # 6. Refresh rotation + reuse detection revokes whole token family
        t1 = hash_auth_secret("tok_1", pepper)
        t2 = hash_auth_secret("tok_2", pepper)
        t3 = hash_auth_secret("tok_3", pepper)
        s1 = auth_sessions_repo.create_session(db, uid, t1, ttl_sec=2_592_000, now=3000)
        s2, r2 = auth_sessions_repo.rotate_session(db, t1, t2, ttl_sec=2_592_000, now=3100)
        assert s2 is not None and r2 == "OK" and s2["family_id"] == s1["family_id"]

        # Replaying old t1 revokes the entire family (so t2 stops working too)
        replay, r_rep = auth_sessions_repo.rotate_session(db, t1, t3, ttl_sec=2_592_000, now=3200)
        assert replay is None and r_rep == "TOKEN_REUSED"
        after, r_after = auth_sessions_repo.rotate_session(db, t2, t3, ttl_sec=2_592_000, now=3201)
        assert after is None and r_after == "TOKEN_REUSED"
    finally:
        db.close()


def test_android_otp_endpoints_and_telegram_non_regression(tmp_path):
    pytest.importorskip("fastapi")
    pytest.importorskip("aiogram")
    pytest.importorskip("jwt")
    from fastapi.testclient import TestClient

    from api.server import create_app
    from bot.handlers import build_dispatcher
    from config.settings import Settings
    from storage import brokers_repo

    bot_token = "123456:TEST_BOT_TOKEN_XYZ"
    admin_id = 99887766
    sec = "whsec_android_test_secret_32bytes!"
    cfg = Settings(
        _env_file=None,
        PIP_ENV="DEMO",
        DB_PATH=str(tmp_path / "demo_android.db"),
        TELEGRAM_BOT_TOKEN=bot_token,
        TELEGRAM_ADMIN_ID=str(admin_id),
        TELEGRAM_WEBHOOK_SECRET=sec,
        ALLOW_PUBLIC_USERS=True,
    )
    app = create_app(cfg, enable_live_feed=False)
    with TestClient(app) as client:
        dp = build_dispatcher(
            admin_id=admin_id,
            webapp_url="https://zafroon.zyphron.ir",
            db=app.state.db,
            allow_public_users=True,
            auth_secret=app.state.jwt_secret,
            app_domain="zafroon.zyphron.ir",
        )
        cmd_start = _extract_start_handler(dp)

        # A. Telegram bot normal /start works identically to before
        msg_normal = _FakeMessage("/start", admin_id, first_name="Boss")
        asyncio.run(cmd_start(msg_normal))
        assert len(msg_normal.replies) == 2
        assert "Zyphron Trader" in msg_normal.replies[0]["text"]
        assert msg_normal.replies[0].get("reply_markup") is not None

        # B. Telegram bot /start with invalid login challenge never crashes
        msg_bad = _FakeMessage("/start login_nothex", admin_id)
        asyncio.run(cmd_start(msg_bad))
        assert len(msg_bad.replies) == 1
        assert "نامعتبر" in msg_bad.replies[0]["text"]

        # C. Telegram Mini App /api/auth/tma and /api/auth/refresh still work unchanged
        init_data = _build_signed_init_data(bot_token, 44332211, int(time.time()))
        r_tma = client.post("/api/auth/tma", json={"init_data": init_data})
        assert r_tma.status_code == 200
        tma_tok = r_tma.json()["access_token"]
        r_tma_ref = client.post("/api/auth/refresh", headers={"Authorization": f"Bearer {tma_tok}"})
        assert r_tma_ref.status_code == 200 and r_tma_ref.json()["access_token"]

        # D. Full Android OTP login flow via bot deep-link
        r_start = client.post("/api/auth/tg-otp/start", json={"device_label": "Pixel 9"})
        assert r_start.status_code == 200
        start_data = r_start.json()
        cid = start_data["challenge_id"]
        poll_secret = start_data["poll_secret"]
        assert f"start=login_{cid}" in start_data["bot_url"]

        msg_otp = _FakeMessage(f"/start login_{cid}", 77665544, first_name="Nima", username="nima_fx")
        asyncio.run(cmd_start(msg_otp))
        assert len(msg_otp.replies) == 1
        m = re.search(r"<code>(\d{6})</code>", msg_otp.replies[0]["text"])
        assert m is not None
        code = m.group(1)
        inline_kb = msg_otp.replies[0]["reply_markup"]
        assert f"/app-auth?challenge={cid}&code={code}" in inline_kb.inline_keyboard[0][0].url

        r_ver = client.post(
            "/api/auth/tg-otp/verify",
            json={"challenge_id": cid, "poll_secret": poll_secret, "code": code, "device_label": "Pixel 9"},
        )
        assert r_ver.status_code == 200
        vdata = r_ver.json()
        assert vdata["user"]["id"] == 77665544
        rt1 = vdata["refresh_token"]
        at1 = vdata["access_token"]

        # /api/auth/me works with Android JWT
        r_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {at1}"})
        assert r_me.status_code == 200 and r_me.json()["user"]["id"] == 77665544

        # Rotating refresh works and returns new refresh token
        r_rot = client.post("/api/auth/session/refresh", json={"refresh_token": rt1})
        assert r_rot.status_code == 200
        rt2 = r_rot.json()["refresh_token"]
        assert rt2 != rt1

        # Replaying old rt1 fails (reuse detection) and kills rt2 too
        assert client.post("/api/auth/session/refresh", json={"refresh_token": rt1}).status_code == 401
        assert client.post("/api/auth/session/refresh", json={"refresh_token": rt2}).status_code == 401

        # Logout revokes an active session
        r_start2 = client.post("/api/auth/tg-otp/start", json={"device_label": "Galaxy S24"})
        s2 = r_start2.json()
        msg_otp2 = _FakeMessage(f"/start login_{s2['challenge_id']}", 77665544)
        asyncio.run(cmd_start(msg_otp2))
        code2 = re.search(r"<code>(\d{6})</code>", msg_otp2.replies[0]["text"]).group(1)
        rt_out = client.post(
            "/api/auth/tg-otp/verify",
            json={"challenge_id": s2["challenge_id"], "poll_secret": s2["poll_secret"], "code": code2},
        ).json()["refresh_token"]
        assert client.post("/api/auth/logout", json={"refresh_token": rt_out}).json()["revoked"] is True
        assert client.post("/api/auth/session/refresh", json={"refresh_token": rt_out}).status_code == 401

        # Admin disabling user blocks refresh immediately
        r_start3 = client.post("/api/auth/tg-otp/start", json={})
        s3 = r_start3.json()
        msg_otp3 = _FakeMessage(f"/start login_{s3['challenge_id']}", 77665544)
        asyncio.run(cmd_start(msg_otp3))
        code3 = re.search(r"<code>(\d{6})</code>", msg_otp3.replies[0]["text"]).group(1)
        rt_ban = client.post(
            "/api/auth/tg-otp/verify",
            json={"challenge_id": s3["challenge_id"], "poll_secret": s3["poll_secret"], "code": code3},
        ).json()["refresh_token"]
        with app.state.db.write() as c:
            c.execute("UPDATE users SET is_approved = 0 WHERE tg_user_id = ?", (77665544,))
        assert client.post("/api/auth/session/refresh", json={"refresh_token": rt_ban}).status_code == 403
        assert brokers_repo.get_user(app.state.db, 77665544)["is_approved"] == 0
