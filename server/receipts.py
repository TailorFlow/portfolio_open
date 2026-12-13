"""영수증 사진: 저장 · Groq 무료 비전 모델로 품목 읽기.

사진은 server/data/receipts/ 에 파일로, 목록은 DB receipts 표에.
읽기(analyze)는 GROQ_API_KEY 가 server/.env 에 있을 때만 — 없으면 사진만 저장된다.
무료 한도(분당 토큰)에 걸리면 기다렸다가 한 장씩 차례로 읽는다.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageOps

from . import db

Image.MAX_IMAGE_PIXELS = 20_000_000  # 6MB 안에 숨은 거대한 사진(압축 폭탄)은 열지 않음 · 휴대폰 사진은 보통 1,200만 화소

DIR = db.DB_PATH.parent / "receipts"
FILE_RE = re.compile(r"^\d+-[0-9a-f]{12}\.(jpg|png)$")
MAX_BYTES = 6_000_000
MODEL = "qwen/qwen3.8-27b"
URL = "https://api.groq.com/openai/v1/chat/completions"
KEEP_DAYS = 90  # 사진은 3개월만 · 읽은 품목은 계속
MAX_WAIT = 180  # 한도 대기 총 상한(초)

PROMPT = ("Receipt photo. Return JSON only: {\"store\": str, \"date\": \"YYYY-MM-DD\", \"total\": number, \"items\": [{\"name\": str, \"amount\": number}]}. "
          "amount = the line amount exactly as printed in the right-hand column. "
          "Discount/offer/promo lines (e.g. '2 FOR $6 -3.00', 'OFFER -0.30') are their own items with a NEGATIVE amount. "
          "Fees and surcharges are items too. Read each row once, top to bottom; never repeat or skip a row. "
          "Tax, GST, subtotal, change, card/payment lines are not items. total = the grand total. "
          "date = the purchase date; NZ receipts print day/month/year; \"\" if not visible. "
          "If you cannot read the receipt, return items = []. "
          "The photos are consecutive parts of ONE receipt from top to bottom; neighbouring parts overlap a little, "
          "so list a row that appears in two photos only once.")


def configured() -> bool:
    return bool(os.getenv("GROQ_API_KEY"))


def save(con, tx_id: int, data_url: str, scope: str = "") -> dict:
    """data:image/jpeg;base64,... → 파일 저장 + receipts 줄. tx_id 0 = 보관함(아직 거래에 안 붙음)."""
    head, _, b64 = str(data_url).partition(",")
    raw = base64.b64decode(b64, validate=True)
    if len(raw) > MAX_BYTES:
        raise ValueError("사진이 너무 커요 (6MB 까지).")
    ext = "jpg" if raw[:3] == b"\xff\xd8\xff" else "png" if raw[:8] == b"\x89PNG\r\n\x1a\n" else None
    if not ext:
        raise ValueError("JPG 나 PNG 사진만 올릴 수 있어요.")
    if tx_id and not con.execute("SELECT 1 FROM transactions WHERE id = ?", (tx_id,)).fetchone():
        raise ValueError("거래를 찾지 못했어요.")
    DIR.mkdir(parents=True, exist_ok=True)
    name = f"{tx_id}-{secrets.token_hex(6)}.{ext}"
    (DIR / name).write_bytes(raw)
    rid = con.execute("INSERT INTO receipts (tx_id, file, scope) VALUES (?, ?, ?)", (tx_id, name, scope)).lastrowid
    return {"id": rid, "file": name}


def path_of(name: str) -> Path:
    if not FILE_RE.match(name):
        raise ValueError("사진 이름이 올바르지 않아요.")
    return DIR / name


def delete(con, rid: int) -> None:
    row = con.execute("SELECT file FROM receipts WHERE id = ?", (rid,)).fetchone()
    if row:
        if row["file"]:
            path_of(row["file"]).unlink(missing_ok=True)
        con.execute("DELETE FROM receipts WHERE id = ?", (rid,))


def purge(con, days: int = KEEP_DAYS) -> int:
    """오래된 사진 파일만 지우고 읽은 품목은 남김. 품목이 하나도 없으면(못 읽음·안 적음) 사진이 유일한 기록이라 안 지움."""
    old = con.execute("SELECT id, file FROM receipts r WHERE file != '' AND created_at < datetime('now', ?) "
                      "AND (parsed IS NOT NULL OR EXISTS (SELECT 1 FROM tx_items i WHERE i.tx_id = r.tx_id))", (f"-{days} days",)).fetchall()
    for row in old:
        path_of(row["file"]).unlink(missing_ok=True)
        con.execute("UPDATE receipts SET file = '' WHERE id = ?", (row["id"],))
    return len(old)


def candidates(con, scope: str, parsed: dict, uploaded: str) -> tuple[list[dict], list[dict]]:
    """(금액이 똑같은 거래, 날짜가 가까운 다른 거래). 이미 영수증·품목이 있는 거래는 '똑같은' 쪽에서 뺌."""
    anchor = date.fromisoformat(parsed["date"] or uploaded[:10])
    day = lambda n, base=anchor: (base + timedelta(days=n)).isoformat()
    up = date.fromisoformat(uploaded[:10])
    rows = [dict(r) for r in con.execute(
        "SELECT t.id, t.date, t.amount, t.description, t.kind, t.category, t.note, t.verdict, a.institution || ' ' || a.name AS account, "
        "EXISTS (SELECT 1 FROM tx_items i WHERE i.tx_id = t.id) OR EXISTS (SELECT 1 FROM receipts r WHERE r.tx_id = t.id) AS used "
        "FROM transactions t JOIN assets a ON a.id = t.asset_id WHERE t.amount < 0 AND t.kind != 'saving' AND (? != 'joint' OR a.shared = 1) "
        "AND t.date BETWEEN ? AND ?", (scope, min(day(-5), day(-45, up)), max(day(14), day(10, up))))]
    far = lambda t: min(abs((date.fromisoformat(t["date"]) - x).days) for x in (anchor, up))
    same = sorted((t for t in rows if abs(-t["amount"] - parsed["total"]) <= 0.011 and not t["used"]), key=far)
    if parsed["date"]:  # 날짜를 읽었으면 그 근처만 · 없으면(날짜를 잘못 읽었을 수 있음) 넓게
        same = [t for t in same if day(-2) <= t["date"] <= day(10)] or same
    ids = {t["id"] for t in same}
    # 날짜를 잘못 읽었을 수도 있어 올린 날 근처도 같이
    near = sorted((t for t in rows if t["id"] not in ids and (day(-5) <= t["date"] <= day(14) or day(-7, up) <= t["date"] <= day(10, up))),
                  key=lambda t: (abs(-t["amount"] - parsed["total"]), far(t)))[:15]
    return same, near


def _call(body: dict) -> dict:
    req = urllib.request.Request(URL, json.dumps(body).encode(), {
        "Authorization": "Bearer " + os.environ["GROQ_API_KEY"].strip(),
        "Content-Type": "application/json", "User-Agent": "portfolio-receipts"})
    deadline = time.monotonic() + MAX_WAIT
    while True:
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            wait = float(e.headers.get("retry-after") or 10) + 1
            if e.code != 429 or time.monotonic() + wait > deadline:
                raise
            time.sleep(wait)


def check(result: dict) -> dict:
    """모델 답을 정리하고 품목 합과 합계 차이(diff)를 코드로 계산. 0 이 아니면 화면에서 경고."""
    items = [{"name": str(i.get("name") or "").strip()[:120], "amount": round(float(i.get("amount") or 0), 2)}
             for i in result.get("items") or [] if isinstance(i, dict)]
    total = round(float(result.get("total") or 0), 2)
    diff = round(sum(i["amount"] for i in items) - total, 2) if items else 0.0
    when = str(result.get("date") or "")[:10]
    try:
        when = when if date(2020, 1, 1) <= date.fromisoformat(when) <= date.today() + timedelta(days=2) else ""
    except ValueError:
        when = ""
    return {"store": str(result.get("store") or "").strip()[:80], "date": when, "total": total, "items": items, "diff": diff}


def parts(im, turn: int = 0) -> list[str]:
    """사진 → 위아래 두 조각(조금 겹침). 긴 영수증을 통째로 보내면 글자가 작아져 줄이 빠지고 금액이 밀린다."""
    if turn:
        im = im.rotate(turn, expand=True)
    out = []
    for top, bottom in ((0, .54), (.46, 1)):
        buf = io.BytesIO()
        im.crop((0, int(im.height * top), im.width, int(im.height * bottom))).save(buf, "JPEG", quality=85)
        out.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    return out


def analyze(path: Path) -> dict:
    """사진 → {store, total, items:[{name, amount}], diff}. 네트워크 호출이라 스레드에서 부른다.

    합계가 안 맞으면 거꾸로·옆으로 찍힌 사진일 수 있어 돌려서 다시 읽고, 차이가 가장 작은 결과를 쓴다."""
    if not configured():
        raise ValueError("사진 읽기는 server/.env 에 GROQ_API_KEY 를 넣어야 켜져요. 사진은 저장됐어요.")
    with Image.open(path) as f:
        im = ImageOps.exif_transpose(f).convert("RGB")
    best = None
    for turn in (0, 180) if im.height >= im.width else (0, 90, 270):
        try:
            r = _read(parts(im, turn))
        except ValueError:
            if best and best["items"]:  # 앞에서 읽은 게 있으면 그걸 씀
                break
            raise
        if best is None or (r["items"] and (not best["items"] or abs(r["diff"]) < abs(best["diff"]))):
            best = r
        if best["items"] and abs(best["diff"]) <= 0.011:
            break
    return best


def _read(images: list[str]) -> dict:
    body = {"model": MODEL, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": [{"type": "text", "text": PROMPT}] +
                          [{"type": "image_url", "image_url": {"url": u}} for u in images]}]}
    try:
        reply = _call(body)
    except urllib.error.HTTPError as e:
        if e.code == 429:  # 하루 한도(약 65장)면 기다릴 시간이 길다 — 그 시간을 알려 준다
            mins = max(1, round(float(e.headers.get("retry-after") or 60) / 60))
            raise ValueError(f"무료 한도에 걸렸어요. 약 {mins}분 뒤 다시 눌러 주세요. 사진은 저장돼 있어요.") from e
        raise
    choice = reply["choices"][0]
    if choice.get("finish_reason") == "length":
        raise ValueError("영수증이 너무 길어서 다 못 읽었어요. 위아래로 나눠 찍어 주세요.")
    try:
        return check(json.loads(choice["message"]["content"]))
    except (json.JSONDecodeError, TypeError, ValueError) as e:
        raise ValueError("읽은 내용을 정리하지 못했어요. 다시 눌러 주세요.") from e
