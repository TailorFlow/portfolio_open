from __future__ import annotations

import base64
import asyncio
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import re
import time
import urllib.error
import urllib.request
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
import inspect
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from . import db as finance_db, finance, importers, akahu, receipts, tax

BASE_DIR = Path(__file__).resolve().parent
DIST_DIR = BASE_DIR.parent / "dist"
COOKIE_NAME = "portfolio_session"
SESSION_SECONDS = 60 * 60
MAX_ATTEMPTS = 5
ATTEMPT_WINDOW = 15 * 60
PUBLIC_PREFIX = os.getenv("PORTFOLIO_PUBLIC_PREFIX", "/portfolio").rstrip("/")
_attempts: dict[str, deque[float]] = defaultdict(deque)
MAX_TRACKED_ATTEMPTS = 2048
LOGIN_SEMAPHORE = asyncio.Semaphore(1)
logger = logging.getLogger("portfolio.api")
PRICE_IDS = tuple(c.strip() for c in os.getenv("PORTFOLIO_COINS", "bitcoin,ethereum").split(",") if c.strip())  # CoinGecko id
PRICE_CACHE: dict = {"prices": {}, "fetchedAt": 0}
# 주식 칸: 공개 시세가 없는 펀드는 같은 지수를 따르는 ETF 로 하루 변화만 추정. 예: PORTFOLIO_STOCK_PROXY={"stk-sp500": "IVV"} (자산 id → 야후 기호)
STOCK_PROXY = json.loads(os.getenv("PORTFOLIO_STOCK_PROXY") or "{}")
STOCK_CACHE: dict = {"quotes": {}, "fetchedAt": 0}
FX_CACHE: dict = {"rates": {"USD": 1.65, "AUD": 1.1}, "date": None, "fetchedAt": 0}  # 받기 전 임시값


class ExchangeAPIError(ValueError):
    def __init__(self, message: str, *, status: int | None = None):
        super().__init__(message)
        self.status = status


def hash_password(password: str, *, salt: bytes | None = None, iterations: int = 600_000) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, raw_iterations, raw_salt, expected = encoded.split("$", 3)
        iterations = int(raw_iterations)
        if algorithm != "pbkdf2_sha256" or not 200_000 <= iterations <= 2_000_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(raw_salt), iterations)
        return hmac.compare_digest(actual.hex(), expected)
    except (TypeError, ValueError):
        return False


DUMMY_HASH = hash_password(secrets.token_urlsafe(32))


def make_session(username: str, secret: bytes, *, now: int | None = None) -> str:
    expires = (now or int(time.time())) + SESSION_SECONDS
    payload = f"{username}|{expires}|{secrets.token_urlsafe(12)}".encode()
    encoded = base64.urlsafe_b64encode(payload).rstrip(b"=")
    signature = hmac.new(secret, encoded, hashlib.sha256).hexdigest()
    return f"{encoded.decode()}.{signature}"


def read_session(token: str | None, secret: bytes, users: set[str], *, now: int | None = None) -> str | None:
    if not token:
        return None
    try:
        encoded, signature = token.split(".", 1)
        raw = encoded.encode()
        expected = hmac.new(secret, raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4)).decode()
        username, raw_expires, _nonce = payload.split("|", 2)
        current = now or int(time.time())
        if username not in users or int(raw_expires) < current:
            return None
        return username
    except (TypeError, UnicodeDecodeError, ValueError):
        return None


OWNER = os.getenv("PORTFOLIO_OWNER", "me").strip().lower()      # 모든 화면을 보는 로그인 이름
PARTNER = os.getenv("PORTFOLIO_PARTNER", "partner").strip().lower()  # 조인트 가계부만 보는 로그인 이름 (PORTFOLIO_PARTNER_HASH 가 있을 때만)
NAMES = {"me": os.getenv("PORTFOLIO_OWNER_LABEL", "나"), "partner": os.getenv("PORTFOLIO_PARTNER_LABEL", "파트너")}  # 화면에 보이는 이름


def load_users() -> dict[str, str]:
    users = {OWNER: os.getenv("PORTFOLIO_OWNER_HASH", "")}
    if any(not value for value in users.values()):
        raise RuntimeError("Portfolio user password hashes are not configured")
    if PARTNER and os.getenv("PORTFOLIO_PARTNER_HASH"):  # 조인트 가계부만 보는 계정
        users[PARTNER] = os.environ["PORTFOLIO_PARTNER_HASH"]
    return users


JOINT_ONLY = {PARTNER}
# 조인트 전용 계정이 쓸 수 있는 것: 화면 파일 · 조인트 가계부 읽기 · 조인트 거래 분류·메모 바꾸기 · 카테고리 목록
JOINT_ONLY_API = re.compile(r"^/api/(ledger|me|categories|ledger-goals|bank-feed|transactions/\d+(/receipt)?"
                            r"|receipts(/[\w.-]+)?|receipts/\d+/(analyze|delete|attach))$")


def joint_only_allowed(request: Request) -> bool:
    path = request.url.path
    if not path.startswith("/api/"):
        return not path.endswith((".html", ".md", ".json"))  # 원본 index.html 에는 다른 화면이 다 들어 있음 → '/' 로만
    return bool(JOINT_ONLY_API.match(path))  # 거래는 조인트 계좌 것만 (post_transaction 에서 확인)


def load_secret() -> bytes:
    raw = os.getenv("PORTFOLIO_SESSION_SECRET", "")
    try:
        padded = raw.encode("ascii") + b"=" * (-len(raw) % 4)
        secret = base64.b64decode(padded, altchars=b"-_", validate=True)
    except (UnicodeEncodeError, ValueError) as error:
        raise RuntimeError("PORTFOLIO_SESSION_SECRET must be URL-safe base64") from error
    if len(secret) < 32 or len(set(secret)) < 16:
        raise RuntimeError("PORTFOLIO_SESSION_SECRET must encode at least 32 high-entropy random bytes")
    return secret


def _read_json(url: str, headers: dict[str, str]) -> dict:
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw = response.read(1_000_001)
    except urllib.error.HTTPError as error:
        try:
            details = json.loads(error.read(64_000))
            code = details.get("code", details.get("retCode", ""))
            message = details.get("msg", details.get("retMsg", ""))
            suffix = f" · {code}: {str(message)[:160]}" if code or message else ""
        except (json.JSONDecodeError, AttributeError, UnicodeDecodeError):
            suffix = ""
        raise ExchangeAPIError(f"시세 서버가 요청을 거부했습니다. (HTTP {error.code}{suffix})", status=error.code) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ExchangeAPIError("시세 서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.") from error
    if len(raw) > 1_000_000:
        raise ValueError("시세 응답이 너무 큽니다.")
    try:
        return json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError("시세 응답을 해석할 수 없습니다.") from error


def fetch_market_prices() -> dict:
    ids = ",".join(PRICE_IDS)
    result = _read_json(
        f"https://api.coingecko.com/api/v3/simple/price?ids={ids}&vs_currencies=usd&include_last_updated_at=true",
        {"Accept": "application/json", "User-Agent": "PrivatePortfolio/1.0"},
    )
    prices = {}
    for coin_id in PRICE_IDS:
        value = result.get(coin_id, {})
        try:
            price = float(value["usd"])
        except (KeyError, TypeError, ValueError):
            continue
        if price >= 0:
            prices[coin_id] = {"usd": price, "updatedAt": int(value.get("last_updated_at") or time.time())}
    if not prices:
        raise ValueError("공개 시세 응답에 가격이 없습니다.")
    return prices


def client_ip(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    if peer in {"127.0.0.1", "::1"}:
        forwarded = request.headers.get("x-real-ip", "").strip()
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    return peer


def _attempt_keys(address: str, username: str) -> tuple[str, str]:
    account = username if username == OWNER else "unknown"
    return f"ip:{address}", f"account:{address}:{account}"


def _prune_attempts(current: float) -> None:
    for key, failures in list(_attempts.items()):
        while failures and current - failures[0] > ATTEMPT_WINDOW:
            failures.popleft()
        if not failures:
            _attempts.pop(key, None)


def is_blocked(address: str, username: str = "", *, now: float | None = None) -> bool:
    current = now or time.time()
    keys = _attempt_keys(address, username)
    if len(_attempts) >= MAX_TRACKED_ATTEMPTS:
        _prune_attempts(current)
        if len(_attempts) >= MAX_TRACKED_ATTEMPTS and any(key not in _attempts for key in keys):
            return True
    for key in keys:
        failures = _attempts.get(key)
        if not failures:
            continue
        while failures and current - failures[0] > ATTEMPT_WINDOW:
            failures.popleft()
        if not failures:
            _attempts.pop(key, None)
        elif len(failures) >= MAX_ATTEMPTS:
            return True
    return False


def record_failure(address: str, username: str, *, now: float | None = None) -> None:
    current = now or time.time()
    for key in _attempt_keys(address, username):
        if key not in _attempts and len(_attempts) >= MAX_TRACKED_ATTEMPTS:
            continue
        _attempts[key].append(current)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.users = load_users()
    app.state.session_secret = load_secret()
    task = asyncio.create_task(akahu_loop())
    yield
    task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

READ_ONLY_ALLOWED = {f"/api/{p}" for p in ("assets", "prices", "cashflow", "plan", "transactions", "reminders")}  # ai/portfolio_mcp.py 가 쓰는 것만


def read_token_ok(request: Request) -> bool:
    """PORTFOLIO_READ_TOKEN 이 있으면, 'Authorization: Bearer <그 값>' 으로 정해 둔 GET 몇 개만 허용 (쓰기·백업·영수증 불가)."""
    expected = os.getenv("PORTFOLIO_READ_TOKEN", "")
    given = request.headers.get("authorization", "")
    return (len(expected) >= 32 and request.method == "GET" and request.url.path in READ_ONLY_ALLOWED
            and hmac.compare_digest(given.encode(), f"Bearer {expected}".encode()))


@app.middleware("http")
async def protect_portfolio(request: Request, call_next):
    public_paths = {"/login", "/login.css", "/healthz"}
    if request.url.path not in public_paths:
        username = read_session(
            request.cookies.get(COOKIE_NAME),
            request.app.state.session_secret,
            set(request.app.state.users),
        )
        if not username and read_token_ok(request):
            response = await call_next(request)  # PC 의 AI 연결: GET /api/* 읽기만
        elif not username:
            response = RedirectResponse(f"{PUBLIC_PREFIX}/login", status_code=303)
        elif username in JOINT_ONLY and not joint_only_allowed(request):
            response = JSONResponse({"error": "조인트 가계부만 볼 수 있는 계정이에요."}, status_code=403)
        else:
            request.state.username = username
            response = await call_next(request)
    else:
        response = await call_next(request)

    response.headers.update(
        {
            "Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
            "Referrer-Policy": "no-referrer",
            "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
        }
    )
    return response


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if read_session(
        request.cookies.get(COOKIE_NAME),
        request.app.state.session_secret,
        set(request.app.state.users),
    ):
        return RedirectResponse(f"{PUBLIC_PREFIX}/", status_code=303)
    return FileResponse(BASE_DIR / "login.html")


@app.get("/login.css")
async def login_styles():
    return FileResponse(BASE_DIR / "login.css", media_type="text/css")


@app.post("/login")
async def login(request: Request):
    address = client_ip(request)
    body = await request.body()
    if len(body) > 4096:
        return HTMLResponse("잘못된 요청입니다.", status_code=400)
    values = parse_qs(body.decode("utf-8", errors="ignore"), keep_blank_values=True)
    username = values.get("username", [""])[0].strip().lower()[:64]
    password = values.get("password", [""])[0][:256]
    if is_blocked(address, username):
        return HTMLResponse("잠시 후 다시 시도해 주세요.", status_code=429, headers={"Retry-After": "900"})

    try:
        await asyncio.wait_for(LOGIN_SEMAPHORE.acquire(), timeout=2)
    except TimeoutError:
        return HTMLResponse("잠시 후 다시 시도해 주세요.", status_code=429, headers={"Retry-After": "2"})
    try:
        if is_blocked(address, username):
            return HTMLResponse("잠시 후 다시 시도해 주세요.", status_code=429, headers={"Retry-After": "900"})
        encoded = request.app.state.users.get(username, DUMMY_HASH)
        password_matches = await run_in_threadpool(verify_password, password, encoded)
        if not password_matches or username not in request.app.state.users:
            record_failure(address, username)
            return HTMLResponse("아이디 또는 비밀번호가 올바르지 않습니다.", status_code=401)
    finally:
        LOGIN_SEMAPHORE.release()

    response = RedirectResponse(f"{PUBLIC_PREFIX}/", status_code=303)
    response.set_cookie(
        COOKIE_NAME,
        make_session(username, request.app.state.session_secret),
        max_age=SESSION_SECONDS,
        secure=True,
        httponly=True,
        samesite="strict",
        path=f"{PUBLIC_PREFIX}/",
    )
    return response


@app.post("/logout")
async def logout():
    response = RedirectResponse(f"{PUBLIC_PREFIX}/login", status_code=303)
    response.delete_cookie(COOKIE_NAME, path=f"{PUBLIC_PREFIX}/")
    return response


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}


def fetch_fx() -> dict:
    """유럽중앙은행 기준 환율(무료·키 없음). 1 USD/AUD 가 몇 NZD 인지."""
    result = _read_json("https://api.frankfurter.app/latest?from=NZD&to=USD,AUD", {"Accept": "application/json", "User-Agent": "PrivatePortfolio/1.0"})
    rates = result.get("rates", {})
    return {"rates": {code: round(1 / float(rates[code]), 5) for code in ("USD", "AUD") if rates.get(code)}, "date": result.get("date")}


def fetch_stock_quotes() -> dict:
    quotes = {}
    for symbol in set(STOCK_PROXY.values()):
        try:
            meta = _read_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d",
                              {"Accept": "application/json", "User-Agent": "Mozilla/5.0"})["chart"]["result"][0]["meta"]
            quotes[symbol] = {"usd": float(meta["regularMarketPrice"]), "at": int(meta.get("regularMarketTime") or time.time())}
        except (ExchangeAPIError, ValueError, KeyError, TypeError, IndexError):
            logger.warning("stock quote failed: %s", symbol)
    return quotes


async def stock_quotes() -> dict:
    now = int(time.time())
    if now - FX_CACHE["fetchedAt"] > 6 * 3600:  # 기준 시세를 NZD 로 바꿀 때 임시 환율 쓰지 않게
        try:
            FX_CACHE.update(await asyncio.to_thread(fetch_fx), fetchedAt=now)
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            logger.warning("FX fetch failed; keeping last rates")
    if now - STOCK_CACHE["fetchedAt"] > 300:
        quotes = await asyncio.to_thread(fetch_stock_quotes)
        if quotes:
            STOCK_CACHE.update(quotes={**STOCK_CACHE["quotes"], **quotes}, fetchedAt=now)
    return STOCK_CACHE


@app.get("/api/stock-prices")
async def stock_prices():
    cache = await stock_quotes()
    return {"quotes": cache["quotes"], "fetchedAt": cache["fetchedAt"], "proxy": STOCK_PROXY,
            "fx": FX_CACHE["rates"], "source": "Yahoo Finance (지연 시세)"}


@app.get("/api/prices")
async def market_prices():
    now = int(time.time())
    if now - FX_CACHE["fetchedAt"] > 6 * 3600:
        try:
            FX_CACHE.update(await asyncio.to_thread(fetch_fx), fetchedAt=now)
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            logger.warning("FX fetch failed; keeping last rates")
    fx = {"fx": FX_CACHE["rates"], "fxDate": FX_CACHE["date"]}
    if PRICE_CACHE["prices"] and now - PRICE_CACHE["fetchedAt"] < 60:
        return {**PRICE_CACHE, **fx, "source": "CoinGecko", "stale": False}
    try:
        PRICE_CACHE["prices"] = await asyncio.to_thread(fetch_market_prices)
        PRICE_CACHE["fetchedAt"] = now
        return {**PRICE_CACHE, **fx, "source": "CoinGecko", "stale": False}
    except ValueError:
        if PRICE_CACHE["prices"]:
            return {**PRICE_CACHE, **fx, "source": "CoinGecko", "stale": True}
        return JSONResponse({"error": "공개 시세를 불러오지 못했습니다.", **fx}, status_code=503)


# ---------- 자산 원장 · 가져오기 · 현금흐름 ----------

_db = None


def get_db():
    global _db
    if _db is None:
        _db = finance_db.connect()
    return _db


def nz_today() -> str:
    return datetime.now(ZoneInfo("Pacific/Auckland")).date().isoformat()


AKAHU_LOCK = asyncio.Lock()


async def akahu_sync() -> dict:
    if not akahu.configured():
        raise ValueError("Akahu 토큰이 아직 없습니다 (server/.env).")
    async with AKAHU_LOCK:
        con, today = get_db(), nz_today()
        accounts, transactions = await asyncio.to_thread(akahu.fetch, akahu.start_date(con, today))
        try:
            result = akahu.sync(con, today, accounts, transactions)
            con.commit()
            return result
        except Exception:
            con.rollback()
            raise


async def akahu_loop():
    """Akahu 는 하루 한 번 은행에서 새로 받음 → 6시간마다 가져오면 충분."""
    while True:
        try:
            if receipts.purge(get_db()):  # 3개월 지난 영수증 사진 지우기 (품목은 남음)
                get_db().commit()
        except Exception as error:
            logging.getLogger("portfolio").warning("receipt purge failed: %s", error)
        if akahu.configured():
            try:
                await akahu_sync()
            except Exception as error:  # 네트워크·토큰 문제는 다음 차례에 다시
                logging.getLogger("portfolio").warning("Akahu sync failed: %s", error)
        await asyncio.sleep(6 * 3600)


async def read_json(request: Request, limit: int = 64_000) -> dict:
    body = await request.body()
    if len(body) > limit:
        raise ValueError("입력 내용이 너무 큽니다.")
    try:
        return json.loads(body or b"{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("잘못된 요청입니다.") from error


def api(handler):
    """ValueError → 400 + 한국어 메시지, 성공하면 commit."""
    async def wrapped(*args, **kwargs):
        con = get_db()
        try:
            result = await handler(con, *args, **kwargs)
            con.commit()
            return result
        except (ValueError, KeyError, sqlite3.IntegrityError) as error:
            con.rollback()
            message = str(error) if isinstance(error, ValueError) else "입력 내용을 확인해 주세요."
            return JSONResponse({"error": message}, status_code=400)
    wrapped.__name__ = handler.__name__
    wrapped.__signature__ = inspect.signature(handler).replace(parameters=list(inspect.signature(handler).parameters.values())[1:])
    return wrapped


@app.get("/api/assets")
@api
async def get_assets(con):
    return finance.list_assets(con)


@app.post("/api/assets")
@api
async def post_asset(con, request: Request):
    asset_id = finance.save_asset(con, await read_json(request), nz_today())
    return {"id": asset_id}


@app.post("/api/assets/bootstrap")
@api
async def post_bootstrap(con, request: Request):
    data = await read_json(request, 1_000_000)
    return {"imported": finance.bootstrap(con, data["assets"], nz_today())}


@app.post("/api/assets/{asset_id}/valuation")
@api
async def post_valuation(con, asset_id: str, request: Request):
    data = await read_json(request)
    if not con.execute("SELECT 1 FROM assets WHERE id = ?", (asset_id,)).fetchone():
        raise ValueError("없는 자산입니다.")
    quantity, invested, ref = data.get("quantity"), data.get("invested"), None
    if asset_id in STOCK_PROXY:  # 저장한 순간의 기준 시세(NZD) → 나중에 라이브 추정의 출발점
        quote = (await stock_quotes())["quotes"].get(STOCK_PROXY[asset_id])
        ref = quote["usd"] * FX_CACHE["rates"].get("USD", 0) if quote else None
    finance.add_valuation(con, asset_id, nz_today(), float(data["value"]), float(quantity) if quantity is not None else None,
                          str(data.get("note") or "평가액 갱신")[:80], invested=float(invested) if invested is not None else None, ref=ref)
    return {"ok": True}


@app.post("/api/assets/{asset_id}/archive")
@api
async def post_archive(con, asset_id: str, request: Request):
    archived = bool((await read_json(request)).get("archived"))
    con.execute("UPDATE assets SET archived = ? WHERE id = ?", (int(archived), asset_id))
    finance.log(con, "자산 보관" if archived else "자산 복원", asset_id, "")
    return {"archived": archived}


def _decode_files(data: dict) -> list[dict]:
    files = data.get("files") or []
    if not files or len(files) > 20:
        raise ValueError("파일을 1~20개 골라 주세요.")
    return files


@app.post("/api/import/preview")
@api
async def post_import_preview(con, request: Request):
    out = []
    for f in _decode_files(await read_json(request, 8_000_000)):
        name = str(f.get("name", ""))[:200]
        try:
            if name.lower().endswith(".pdf"):
                slip = importers.parse_payslip(base64.b64decode(f["base64"]))
                out.append({"filename": name, "kind": "payslip", "payslip": slip})
            else:
                out.append({"filename": name, "kind": "bank", **finance.preview_file(con, name, f["text"])})
        except (ValueError, KeyError, StopIteration, AttributeError) as error:
            out.append({"filename": name, "kind": "error", "error": str(error) if isinstance(error, ValueError) else "읽을 수 없는 파일입니다."})
    return {"files": out}


@app.post("/api/import/commit")
@api
async def post_import_commit(con, request: Request):
    results = []
    for f in _decode_files(await read_json(request, 8_000_000)):
        if f.get("kind") == "payslip":
            results.append(finance.save_payslip(con, f["payslip"]))
        else:
            balance = f.get("balance")
            results.append(finance.commit_file(con, str(f["name"])[:200], f["text"], f.get("assetId"),
                                               float(balance) if balance not in (None, "") else None, nz_today()))
    return {"results": results}


@app.post("/api/akahu/sync")
async def post_akahu_sync(request: Request):
    try:
        return await akahu_sync()
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=400)


@app.get("/api/import/batches")
@api
async def get_batches(con):
    rows = con.execute("SELECT b.*, s.institution || ' ' || s.name AS account FROM batches b JOIN assets s ON s.id = b.asset_id "
                       "ORDER BY b.id DESC LIMIT 50").fetchall()
    return {"batches": [dict(r) for r in rows]}


@app.post("/api/import/{batch_id}/undo")
@api
async def post_undo(con, batch_id: int):
    return {"removed": finance.undo_batch(con, batch_id)}


@app.get("/api/transactions")
@api
async def get_transactions(con, request: Request):
    q = request.query_params
    where, args = ["1 = 1"], []
    for field, column in (("from", "t.date >="), ("to", "t.date <="), ("asset", "t.asset_id ="), ("kind", "t.kind ="), ("category", "t.category =")):
        if q.get(field):
            where.append(f"{column} ?"); args.append(q[field])
    if q.get("q"):
        where.append("t.description LIKE ?"); args.append(f"%{q['q']}%")
    rows = con.execute(
        f"SELECT t.id, t.date, t.amount, t.description, t.kind, t.category, t.manual, s.institution || ' ' || s.name AS account "
        f"FROM transactions t JOIN assets s ON s.id = t.asset_id WHERE {' AND '.join(where)} ORDER BY t.date DESC, t.id DESC LIMIT 1000",
        args).fetchall()
    categories = [r[0] for r in con.execute("SELECT DISTINCT category FROM transactions UNION SELECT category FROM rules WHERE category IS NOT NULL ORDER BY 1")]
    return {"transactions": [dict(r) for r in rows], "categories": categories,
            "unpaired": finance.unpaired_transfers(con) if q.get("unpaired") else None}


@app.post("/api/transactions/{tx_id}")
@api
async def post_transaction(con, tx_id: int, request: Request):
    data = await read_json(request)
    row = con.execute("SELECT t.kind, t.note, s.shared FROM transactions t JOIN assets s ON s.id = t.asset_id WHERE t.id = ?", (tx_id,)).fetchone()
    if not row:
        raise ValueError("거래를 찾지 못했어요.")
    joint_only = getattr(request.state, "username", None) in JOINT_ONLY
    if joint_only and not row["shared"]:
        raise ValueError("조인트 계좌 거래만 바꿀 수 있어요.")
    kind, category = data.get("kind") or row["kind"], str(data.get("category") or "미분류").strip()[:40]
    if kind not in {"income", "expense", "transfer", "saving", "debt"}:
        raise ValueError("종류를 골라 주세요.")
    note = str(data["note"]).strip()[:200] if "note" in data else row["note"]
    con.execute("UPDATE transactions SET kind = ?, category = ?, note = ?, manual = 1 WHERE id = ?", (kind, category, note, tx_id))
    finance.save_tx_review(con, tx_id, data.get("verdict"), data.get("items"))
    changed = 0
    pattern = str(data.get("remember") or "").strip()
    if pattern and not joint_only:  # "앞으로 이 글자가 들어 있으면 자동으로" · 규칙은 모든 거래에 걸리니 파트너는 못 만듦
        changed = finance.add_rule(con, pattern, kind, category)  # 흔한 말('transfer' 등) 막는 검사 포함
    return {"ok": True, "changed": changed}


@app.get("/api/tax/{section}")
@api
async def get_tax(con, section: str, fy: int | None = None):
    """세금 탭: loan(최근 3개월) · yearend(IR3B) · donation(IR526). 정리·계산만, IRD 에 내지 않음."""
    if section == "loan":
        return tax.loan(con)
    if section == "yearend":
        return tax.year_end(con, fy)
    if section == "donation":
        return tax.donations(con, fy)
    raise ValueError("알 수 없는 칸이에요.")


@app.post("/api/tax/{section}")
@api
async def post_tax(con, section: str, request: Request, fy: int | None = None):
    body = await read_json(request, limit=32_000)
    if not isinstance(body, dict):
        raise ValueError("입력 내용을 확인해 주세요.")
    tax.save_settings(con, section, body, fy)
    return {"ok": True}


@app.get("/api/tax/{section}/download")
@api
async def download_tax(con, section: str, lang: str = "en", fy: int | None = None):
    name, data = tax.build_zip(con, section, lang, fy)
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/backup")
async def get_backup():
    """DB 전체를 한 파일로. 서버에도 최근 10개를 남기고(server/data/backups), 같은 파일을 내려준다."""
    folder = finance_db.DB_PATH.parent / "backups"
    folder.mkdir(exist_ok=True)
    stamp = datetime.now(ZoneInfo("Pacific/Auckland")).strftime("%Y%m%d-%H%M%S")
    target = folder / f"portfolio-{stamp}.db"
    copy = sqlite3.connect(target)
    get_db().backup(copy)  # 쓰는 중이어도 안전하게 한 시점을 통째로 복사
    copy.close()
    for old in sorted(folder.glob("portfolio-*.db"))[:-10]:
        old.unlink()
    return FileResponse(target, filename=target.name, media_type="application/octet-stream")


@app.get("/api/unclassified")
@api
async def get_unclassified(con):
    return finance.unclassified_groups(con)


@app.post("/api/rules")
@api
async def post_rule(con, request: Request):
    data = await read_json(request)
    return {"changed": finance.add_rule(con, str(data.get("pattern", "")), data.get("kind"), str(data.get("category") or "").strip())}


@app.get("/api/plan")
@api
async def get_plan(con):
    return finance.plan(con, nz_today())


@app.post("/api/goals")
@api
async def post_goal(con, request: Request):
    return {"id": finance.save_goal(con, await read_json(request))}


@app.post("/api/goals/{goal_id}/delete")
@api
async def post_goal_delete(con, goal_id: int):
    con.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
    return {"ok": True}


@app.post("/api/budgets")
@api
async def post_budget(con, request: Request):
    data = await read_json(request)
    finance.save_budget(con, str(data.get("category", "")), data.get("perCycle"))
    return {"ok": True}


@app.post("/api/budgets/batch")
@api
async def post_budgets(con, request: Request):  # 「예산 수정」 → 「저장」 한 번에
    for row in (await read_json(request)).get("items", []):
        finance.save_budget(con, str(row.get("category", "")), row.get("perCycle"))
    return {"ok": True}


@app.get("/api/ledger")
@api
async def get_ledger(con, request: Request):
    joint_only = getattr(request.state, "username", None) in JOINT_ONLY
    scope = "joint" if joint_only or request.query_params.get("scope") == "joint" else "me"
    return finance.ledger(con, nz_today(), request.query_params.get("month"), scope)


def check_tx_access(con, request: Request, tx_id: int) -> None:
    """조인트 전용 계정은 조인트 계좌 거래만."""
    row = con.execute("SELECT s.shared FROM transactions t JOIN assets s ON s.id = t.asset_id WHERE t.id = ?", (tx_id,)).fetchone()
    if not row:
        raise ValueError("거래를 찾지 못했어요.")
    if getattr(request.state, "username", None) in JOINT_ONLY and not row["shared"]:
        raise ValueError("조인트 계좌 거래만 볼 수 있어요.")


@app.get("/api/bank-feed")
@api
async def get_bank_feed(con, request: Request):
    joint_only = getattr(request.state, "username", None) in JOINT_ONLY
    scope = "joint" if joint_only or request.query_params.get("scope") == "joint" else "me"
    since = request.query_params.get("since") or ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
        raise ValueError("since 는 2026-11-01 처럼.")
    feed = finance.bank_feed(con, scope, since)
    feed["pending"] = None  # None = 못 가져옴 (토큰 없음·네트워크) · [] = 대기 중 없음
    if akahu.configured():
        try:
            now = time.time()
            if now - PENDING_CACHE.get("at", 0) > 600:  # 10분 캐시 — 펼칠 때마다 은행 API 부르지 않게
                PENDING_CACHE.update(at=now, data=await asyncio.wait_for(asyncio.to_thread(akahu.fetch_pending), timeout=25))
            feed["pending"] = akahu.pending_for(con, *PENDING_CACHE["data"], scope)
        except Exception as error:
            logging.getLogger("portfolio").warning("Akahu pending failed: %s", error)
    return feed


PENDING_CACHE: dict = {}


@app.post("/api/transactions/{tx_id}/receipt")
@api
async def post_receipt(con, tx_id: int, request: Request):
    check_tx_access(con, request, tx_id)
    data = await read_json(request, limit=9_000_000)
    return receipts.save(con, tx_id, data.get("image", ""))


@app.get("/api/receipts/{name}")
async def get_receipt(name: str, request: Request):
    con = get_db()
    row = con.execute("SELECT tx_id, scope FROM receipts WHERE file = ?", (name,)).fetchone()
    try:
        if not row:
            raise ValueError("사진이 없어요.")
        check_receipt_access(con, request, row)
        return FileResponse(receipts.path_of(name))
    except ValueError as error:
        return JSONResponse({"error": str(error)}, status_code=404)


RECEIPT_LOCK = asyncio.Lock()  # 무료 한도가 분당이라 한 장씩
RECEIPT_JOBS: dict[int, asyncio.Task] = {}  # ponytail: 메모리에만 — 서버가 재시작하면 다시 누르면 됨


async def read_receipt(rid: int, path: Path) -> dict:
    """읽고 결과를 DB 에 남김 — 화면을 닫아도 보관함에 남아 있음."""
    async with RECEIPT_LOCK:
        result = await asyncio.to_thread(receipts.analyze, path)
    if result["items"]:
        con = get_db()
        con.execute("UPDATE receipts SET parsed = ? WHERE id = ?", (json.dumps(result, ensure_ascii=False), rid))
        con.commit()
    return result


def start_reading(rid: int, file: str) -> asyncio.Task:
    job = RECEIPT_JOBS[rid] = asyncio.create_task(read_receipt(rid, receipts.path_of(file)))
    return job


def job_result(job: asyncio.Task) -> dict:
    try:
        return job.result()
    except ValueError:
        raise
    except Exception as error:  # 네트워크·키 문제 — 사진은 그대로 남음
        logging.getLogger("portfolio").warning("receipt analyze failed: %s", error)
        raise ValueError("사진을 읽는 중에 문제가 생겼어요. 잠시 뒤 다시 눌러 주세요.") from error


def is_joint_only(request: Request) -> bool:
    return getattr(request.state, "username", None) in JOINT_ONLY


def check_receipt_access(con, request: Request, row) -> None:
    """거래에 붙은 사진 = 그 거래를 볼 수 있으면 · 보관함 사진 = 조인트 전용 계정은 조인트에서 올린 것만."""
    if row["tx_id"]:
        check_tx_access(con, request, row["tx_id"])
    elif is_joint_only(request) and row["scope"] != "joint":
        raise ValueError("사진이 없어요.")


@app.post("/api/receipts")
@api
async def post_inbox(con, request: Request):
    """보관함에 올리기: 거래를 안 골라도 됨 · 올리면 바로 뒤에서 읽기 시작."""
    data = await read_json(request, limit=9_000_000)
    scope = "joint" if is_joint_only(request) or data.get("scope") == "joint" else "me"
    saved = receipts.save(con, 0, data.get("image", ""), scope)
    con.commit()
    start_reading(saved["id"], saved["file"])
    return saved


@app.get("/api/receipts")
@api
async def get_inbox(con, request: Request):
    scope = "joint" if is_joint_only(request) or request.query_params.get("scope") == "joint" else "me"
    out = []
    for r in con.execute("SELECT id, file, parsed, created_at FROM receipts WHERE tx_id = 0 AND scope = ? ORDER BY id DESC", (scope,)).fetchall():
        item = {"id": r["id"], "file": r["file"], "created": r["created_at"], "reading": False, "error": "", "result": None, "same": [], "near": []}
        job = RECEIPT_JOBS.get(r["id"])
        if job and not job.done():
            item["reading"] = True
        elif r["parsed"]:
            item["result"] = json.loads(r["parsed"])
            item["same"], item["near"] = receipts.candidates(con, scope, item["result"], r["created_at"])
        elif job is None:  # 읽다가 서버가 재시작됨 → 다시 시작
            start_reading(r["id"], r["file"])
            item["reading"] = True
        else:
            try:
                job_result(job)
                item["error"] = "품목을 읽지 못했어요. 더 밝게, 똑바로 다시 찍어 주세요."
            except ValueError as error:
                item["error"] = str(error)
        out.append(item)
    return {"items": out, "keepDays": receipts.KEEP_DAYS}


@app.post("/api/receipts/{rid}/attach")
@api
async def attach_receipt(con, rid: int, request: Request):
    """보관함 사진을 거래에 붙임. save = 품목까지 바로 저장 (합계가 전부 맞고 거래에 품목이 없을 때만)."""
    data = await read_json(request)
    row = con.execute("SELECT tx_id, scope, parsed FROM receipts WHERE id = ?", (rid,)).fetchone()
    if not row or row["tx_id"]:
        raise ValueError("보관함에 없는 영수증이에요. 화면을 새로 고쳐 주세요.")
    check_receipt_access(con, request, row)
    tx_id = int(data.get("txId") or 0)
    check_tx_access(con, request, tx_id)
    tx = dict(con.execute("SELECT id, date, amount, description, kind, category, note, verdict FROM transactions WHERE id = ?", (tx_id,)).fetchone())
    tx["shop"] = finance.merchant_key(tx["description"])
    result = json.loads(row["parsed"]) if row["parsed"] else None
    if data.get("save"):
        if not result or abs(result["diff"]) > 0.011 or abs(result["total"] + tx["amount"]) > 0.011:
            raise ValueError("금액이 서로 달라서 바로 저장하지 않았어요. '열어서 확인'을 눌러 주세요.")
        if con.execute("SELECT 1 FROM tx_items WHERE tx_id = ?", (tx_id,)).fetchone():
            raise ValueError("이 거래에는 이미 품목이 있어요. '열어서 확인'을 눌러 주세요.")
        finance.save_tx_review(con, tx_id, None, result["items"])
    con.execute("UPDATE receipts SET tx_id = ? WHERE id = ?", (tx_id, rid))
    finance.attach_extras(con, [tx])
    return {"tx": tx, "result": result}


@app.post("/api/receipts/{rid}/analyze")
@api
async def analyze_receipt(con, rid: int, request: Request):
    """처음 부르면 뒤에서 읽기 시작, 다시 부르면 {"reading": true} 또는 결과 (nginx 가 60초에 끊어서 기다리게 하지 않음)."""
    row = con.execute("SELECT tx_id, scope, file, parsed FROM receipts WHERE id = ?", (rid,)).fetchone()
    if not row:
        raise ValueError("사진이 없어요.")
    check_receipt_access(con, request, row)
    job = RECEIPT_JOBS.get(rid)
    if (await read_json(request)).get("again") and job and job.done():  # 보관함 '다시 읽기': 지난 오류는 버리고 새로
        job = None
    old = json.loads(row["parsed"]) if row["parsed"] else None
    if old and (not row["file"] or abs(old["diff"]) <= 0.011):  # 합계가 안 맞은 건 다시 누르면 새로 읽음
        return old
    if job is None:
        job = start_reading(rid, row["file"])
    if not job.done():
        return {"reading": True}
    RECEIPT_JOBS.pop(rid)
    return job_result(job)


@app.post("/api/receipts/{rid}/delete")
@api
async def delete_receipt(con, rid: int, request: Request):
    row = con.execute("SELECT tx_id, scope FROM receipts WHERE id = ?", (rid,)).fetchone()
    if row:
        check_receipt_access(con, request, row)
        receipts.delete(con, rid)
    return {"ok": True}


@app.post("/api/ledger-goals")
@api
async def post_ledger_goals(con, request: Request):
    data = await read_json(request)
    joint_only = getattr(request.state, "username", None) in JOINT_ONLY
    finance.save_goals(con, "joint" if joint_only else str(data.get("scope", "me")), str(data.get("month", "")), list(data.get("goals") or []))
    return {"ok": True}


@app.get("/api/me")
async def get_me(request: Request):
    user = getattr(request.state, "username", None)
    return {"user": user, "jointOnly": user in JOINT_ONLY, "receiptRead": receipts.configured(), "names": NAMES}


@app.get("/api/setup")
@api
async def get_setup(con):
    """처음 켠 사람용 '시작하기' 체크 목록 — 무엇이 이미 됐는지."""
    one = lambda sql: bool(con.execute(sql).fetchone())
    return {"transactions": one("SELECT 1 FROM transactions LIMIT 1"),
            "salary": one("SELECT 1 FROM transactions WHERE kind = 'income' AND category = '급여' LIMIT 1"),
            "joint": one("SELECT 1 FROM assets WHERE shared = 1 AND archived = 0 LIMIT 1"),
            "akahu": akahu.configured(), "receipts": receipts.configured(),
            "partner": bool(os.getenv("PORTFOLIO_PARTNER_HASH"))}


@app.get("/api/categories")
@api
async def get_categories(con, request: Request):
    return {"categories": finance.categories(con, joint_only=is_joint_only(request)),"groups": [{"key": k, "name": n} for k, n, *_ in finance.LEDGER_GROUPS]}


@app.post("/api/categories")
@api
async def post_category(con, request: Request):
    data = await read_json(request)
    finance.save_category(con, data.get("name", ""), data.get("grp", ""))
    return {"ok": True}


@app.post("/api/categories/delete")
@api
async def delete_category(con, request: Request):
    data = await read_json(request)
    return {"moved": finance.delete_category(con, str(data.get("name", "")), str(data.get("moveTo") or "미분류"))}


@app.post("/api/challenge")
@api
async def post_challenge(con, request: Request):
    return {"id": finance.save_challenge(con, await read_json(request), nz_today())}


@app.get("/api/buy-done")
@api
async def get_buy_done(con):
    return {"months": [r[0] for r in con.execute("SELECT month FROM buy_done ORDER BY month")]}


@app.post("/api/buy-done")
@api
async def post_buy_done(con, request: Request):
    month = str((await read_json(request)).get("month", ""))
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])(-(0[1-9]|[12]\d|3[01]))?", month):  # 달('2026-12') 또는 매수 날('2027-01-08')
        raise ValueError("날짜 형식은 2027-01-08 처럼 주세요.")
    con.execute("INSERT OR IGNORE INTO buy_done (month) VALUES (?)", (month,))
    finance.log(con, "매수 완료", None, month)
    return {"ok": True}


@app.get("/api/reminders")
@api
async def get_reminders(con):
    return {"items": finance.reminders(con, nz_today())}


@app.get("/api/cashflow")
@api
async def get_cashflow(con, request: Request):
    return finance.cashflow(con, request.query_params.get("by", "cycle"), nz_today())


@app.get("/")
async def portfolio_home(request: Request):
    page = (DIST_DIR / "index.html").read_text(encoding="utf-8")
    lock_button = '<button id="lockButton" type="button" aria-label="화면 잠금">⌁</button>'
    logout_form = '<form method="post" action="logout"><button type="submit" aria-label="로그아웃">↪</button></form>'
    page = page.replace(lock_button, logout_form)
    if getattr(request.state, "username", None) in JOINT_ONLY:  # 가계부 말고 다른 화면(투자 계획 등)은 아예 안 내려보냄
        page = re.sub(r'<section class="view[^"]*" id="view-(?!ledger")[^"]*".*?</section>', "", page, flags=re.S)
        page = re.sub(r'<button class="nav-item[^"]*" data-view="(?!ledger")[^"]*">.*?</button>', "", page, flags=re.S)
    return HTMLResponse(page)


app.mount("/", StaticFiles(directory=DIST_DIR), name="portfolio-static")

