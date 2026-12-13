import base64
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette.requests import Request

from server.app import MAX_ATTEMPTS, PRICE_CACHE, _attempts, app, client_ip, hash_password, is_blocked, load_secret, make_session, read_session, record_failure, verify_password


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        _attempts.clear()
        self.secret = b"x" * 48

    def test_password_hash_and_rejection(self):
        encoded = hash_password("test-password", salt=b"0" * 16, iterations=200_000)
        self.assertTrue(verify_password("test-password", encoded))
        self.assertFalse(verify_password("wrong-password", encoded))
        self.assertNotIn("test-password", encoded)

    def test_session_accepts_valid_and_rejects_tampering_and_expiry(self):
        token = make_session("me", self.secret, now=1_000)
        self.assertEqual("me", read_session(token, self.secret, {"me"}, now=1_001))
        self.assertIsNone(read_session(token + "x", self.secret, {"me"}, now=1_001))
        self.assertIsNone(read_session("eA.한글", self.secret, {"me"}, now=1_001))
        self.assertIsNone(read_session(token, self.secret, {"me"}, now=5_000))

    def test_rate_limit_blocks_after_five_failures(self):
        for _ in range(MAX_ATTEMPTS):
            record_failure("192.0.2.1", "me", now=100.0)
        self.assertTrue(is_blocked("192.0.2.1", "me", now=101.0))
        self.assertTrue(is_blocked("192.0.2.1", "unknown", now=101.0))
        self.assertFalse(is_blocked("192.0.2.1", "me", now=2_000.0))

    def test_only_loopback_proxy_can_supply_real_ip(self):
        trusted = Request({"type": "http", "client": ("127.0.0.1", 1), "headers": [(b"x-real-ip", b"198.51.100.8")]})
        untrusted = Request({"type": "http", "client": ("203.0.113.9", 1), "headers": [(b"x-real-ip", b"198.51.100.8")]})
        self.assertEqual("198.51.100.8", client_ip(trusted))
        self.assertEqual("203.0.113.9", client_ip(untrusted))

    def test_session_secret_requires_strict_high_entropy_base64(self):
        valid = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        with patch.dict(os.environ, {"PORTFOLIO_SESSION_SECRET": valid}):
            self.assertEqual(bytes(range(48)), load_secret())
        for invalid in ("s" * 48, "not base64 !!!", "c2hvcnQ"):
            with self.subTest(invalid=invalid), patch.dict(os.environ, {"PORTFOLIO_SESSION_SECRET": invalid}):
                with self.assertRaises(RuntimeError):
                    load_secret()

    def test_http_login_boundary_and_security_headers(self):
        encoded = hash_password("test-password", salt=b"1" * 16, iterations=200_000)
        secret = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        environment = {
            "PORTFOLIO_OWNER_HASH": encoded,
            "PORTFOLIO_SESSION_SECRET": secret,
        }

        with patch.dict(os.environ, environment), TestClient(app, base_url="https://testserver") as client:
            blocked = client.get("/", follow_redirects=False)
            self.assertEqual(303, blocked.status_code)
            self.assertEqual("/portfolio/login", blocked.headers["location"])

            signed_in = client.post(
                "/login",
                data={"username": "me", "password": "test-password"},
                follow_redirects=False,
            )
            self.assertEqual(303, signed_in.status_code)
            cookie = signed_in.headers["set-cookie"]
            self.assertIn("HttpOnly", cookie)
            self.assertIn("Secure", cookie)
            self.assertIn("SameSite=strict", cookie)
            self.assertIn("Path=/portfolio/", cookie)

            protected = client.get(
                "/",
                headers={"cookie": f"portfolio_session={signed_in.cookies.get('portfolio_session')}"},
            )
            self.assertEqual(200, protected.status_code)
            self.assertIn("frame-ancestors 'none'", protected.headers["content-security-policy"])
            self.assertEqual("DENY", protected.headers["x-frame-options"])
            self.assertIn('aria-label="로그아웃"', protected.text)
            self.assertNotIn('id="lockButton"', protected.text)

            signed_out = client.post(
                "/logout",
                headers={"cookie": f"portfolio_session={signed_in.cookies.get('portfolio_session')}"},
                follow_redirects=False,
            )
            self.assertEqual(303, signed_out.status_code)
            self.assertIn("portfolio_session=", signed_out.headers["set-cookie"])

            rejected = client.post(
                "/login",
                data={"username": "unknown", "password": "wrong"},
                follow_redirects=False,
            )
            self.assertEqual(401, rejected.status_code)

            with patch("server.app.verify_password", return_value=False) as verifier:
                client.post(
                    "/login",
                    data={"username": "does-not-exist", "password": "wrong"},
                    follow_redirects=False,
                )
                verifier.assert_called_once()

    def test_joint_only_account_sees_only_the_joint_ledger(self):
        encoded = hash_password("test-password", salt=b"1" * 16, iterations=200_000)
        secret = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        environment = {"PORTFOLIO_OWNER_HASH": encoded, "PORTFOLIO_PARTNER_HASH": encoded, "PORTFOLIO_SESSION_SECRET": secret}
        with patch.dict(os.environ, environment), TestClient(app, base_url="https://testserver") as client:
            signed_in = client.post("/login", data={"username": "partner", "password": "test-password"}, follow_redirects=False)
            self.assertEqual(303, signed_in.status_code)
            cookie = {"cookie": f"portfolio_session={signed_in.cookies.get('portfolio_session')}"}
            home = client.get("/", headers=cookie)
            self.assertEqual(200, home.status_code)
            self.assertIn('id="view-ledger"', home.text)
            for hidden in ('id="view-plan"', 'id="view-assets"', 'id="view-overview"', 'data-view="plan"', "투자 계획"):
                self.assertNotIn(hidden, home.text)
            self.assertEqual(403, client.get("/index.html", headers=cookie).status_code)
            self.assertEqual(403, client.get("/api/assets", headers=cookie).status_code)
            self.assertEqual(403, client.get("/api/backup", headers=cookie).status_code)
            self.assertEqual(403, client.get("/api/plan", headers=cookie).status_code)
            self.assertEqual(403, client.post("/api/rules", headers=cookie, json={}).status_code)
            self.assertEqual(403, client.post("/api/categories/delete", headers=cookie, json={"name": "외식"}).status_code)  # 개인 거래까지 바뀜
            self.assertEqual(200, client.get("/api/categories", headers=cookie).status_code)  # 조인트 거래만 센 목록
            self.assertEqual({"user": "partner", "jointOnly": True}, {k: v for k, v in client.get("/api/me", headers=cookie).json().items() if k not in ("receiptRead", "names")})
            self.assertEqual(200, client.get("/app.js", headers=cookie).status_code)

    def test_http_rate_limit_returns_429(self):
        encoded = hash_password("test-password", salt=b"2" * 16, iterations=200_000)
        secret = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        environment = {
            "PORTFOLIO_OWNER_HASH": encoded,
            "PORTFOLIO_SESSION_SECRET": secret,
        }
        with patch.dict(os.environ, environment), TestClient(app, base_url="https://testserver") as client:
            for _ in range(MAX_ATTEMPTS):
                self.assertEqual(401, client.post("/login", data={"username": "me", "password": "wrong"}).status_code)
            limited = client.post("/login", data={"username": "me", "password": "wrong"})
            self.assertEqual(429, limited.status_code)
            self.assertEqual("900", limited.headers["retry-after"])

    def test_public_prices_are_protected_and_cached(self):
        encoded = hash_password("test-password", salt=b"4" * 16, iterations=200_000)
        secret = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        environment = {"PORTFOLIO_OWNER_HASH": encoded, "PORTFOLIO_SESSION_SECRET": secret}
        PRICE_CACHE.update({"prices": {}, "fetchedAt": 0})
        quote = {"bitcoin": {"usd": 100_000.0, "updatedAt": 1_000}}
        with patch.dict(os.environ, environment), patch("server.app.fetch_market_prices", return_value=quote) as fetcher, TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(303, client.get("/api/prices", follow_redirects=False).status_code)
            signed_in = client.post("/login", data={"username": "me", "password": "test-password"}, follow_redirects=False)
            headers = {"cookie": f"portfolio_session={signed_in.cookies.get('portfolio_session')}"}
            first = client.get("/api/prices", headers=headers)
            second = client.get("/api/prices", headers=headers)
            self.assertEqual(100_000.0, first.json()["prices"]["bitcoin"]["usd"])
            self.assertEqual("CoinGecko", second.json()["source"])
            fetcher.assert_called_once()

    def test_read_token_opens_only_the_ai_paths(self):
        encoded = hash_password("test-password", salt=b"5" * 16, iterations=200_000)
        secret = base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("=")
        token = "t" * 40
        environment = {"PORTFOLIO_OWNER_HASH": encoded, "PORTFOLIO_SESSION_SECRET": secret, "PORTFOLIO_READ_TOKEN": token}
        bearer = {"authorization": f"Bearer {token}"}
        with patch.dict(os.environ, environment), patch("server.app.fetch_market_prices", return_value={}), TestClient(app, base_url="https://testserver") as client:
            self.assertEqual(200, client.get("/api/prices", headers=bearer).status_code)
            for closed in ("/api/receipts", "/api/receipts/1-aaaaaaaaaaaa.jpg", "/api/backup", "/api/ledger", "/api/categories"):
                self.assertNotEqual(200, client.get(closed, headers=bearer, follow_redirects=False).status_code, closed)


if __name__ == "__main__":
    unittest.main()

