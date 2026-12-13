"""Akahu 개인 앱으로 ANZ·ASB 거래·잔액을 하루 몇 번 가져온다 (읽기만).
토큰은 server/.env 의 AKAHU_APP_TOKEN · AKAHU_USER_TOKEN. 없으면 아무것도 안 한다."""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import finance, importers

API = "https://api.akahu.io/v1"
NZ = ZoneInfo("Pacific/Auckland")


def configured() -> bool:
    return bool(os.getenv("AKAHU_APP_TOKEN") and os.getenv("AKAHU_USER_TOKEN"))


def _get(path: str, params: dict | None = None) -> dict:
    url = f"{API}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {os.environ['AKAHU_USER_TOKEN']}", "X-Akahu-Id": os.environ["AKAHU_APP_TOKEN"]})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read(5_000_000))


def account_key(account: dict) -> str | None:
    """'01-0123-0456789-03' → '01-0123-0456789-3' · 카드 'xxxx-xxxx-xxxx-1234' → 'card-1234' (CSV 가져오기와 같은 키)."""
    formatted = account.get("formatted_account") or ""
    if account.get("type") == "CREDITCARD" or formatted.lower().startswith("xxxx"):
        return f"card-{formatted[-4:]}" if formatted[-4:].isdigit() else None
    return importers.account_key(formatted)


def nz_date(stamp: str) -> str:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(NZ).date().isoformat()


def description(tx: dict) -> str:
    """분류 규칙·내 계좌 이동 찾기가 쓸 글자: 원문 + 상대 계좌번호 + 가게 이름."""
    meta, merchant = tx.get("meta") or {}, tx.get("merchant") or {}
    parts = [tx.get("description"), meta.get("other_account"), merchant.get("name"), meta.get("particulars"), meta.get("reference")]
    return " ".join(str(p).strip() for p in parts if p and str(p).strip())


def fetch_transactions(start: str) -> list[dict]:
    items, cursor = [], None
    params = {"start": f"{start}T00:00:00+13:00"}
    while True:
        page = _get("/transactions", {**params, **({"cursor": cursor} if cursor else {})})
        items += page.get("items", [])
        cursor = (page.get("cursor") or {}).get("next")
        if not cursor:
            return items


def start_date(con, today: str) -> str:
    """지난번 Akahu 거래 7일 전부터(늦게 확정되는 거래) · 처음이면 CSV 로 올린 마지막 날부터 · 그것도 없으면 60일 전."""
    last = con.execute("SELECT MAX(date) FROM transactions WHERE fingerprint LIKE '%|akahu|%'").fetchone()[0]
    if last:
        return (date.fromisoformat(last) - timedelta(days=14)).isoformat()
    csv = con.execute("SELECT MIN(d) FROM (SELECT MAX(date_to) AS d FROM batches WHERE undone = 0 AND filename NOT LIKE 'Akahu%' "
                      "GROUP BY asset_id)").fetchone()[0]
    return csv or (date.fromisoformat(today) - timedelta(days=60)).isoformat()


def fetch(start: str) -> tuple[list[dict], list[dict]]:
    """네트워크만 (스레드에서 돌림)."""
    return _get("/accounts")["items"], fetch_transactions(start)


def fetch_pending() -> tuple[list[dict], list[dict]]:
    """은행에서 아직 확정 안 된(대기 중) 거래 — DB 에 넣지 않고 보여 주기만. 네트워크라 스레드에서."""
    return _get("/accounts")["items"], _get("/transactions/pending").get("items", [])


def pending_for(con, accounts: list[dict], pending: list[dict], scope: str) -> list[dict]:
    """대기 중 거래를 앱 계좌에 맞춰서 (조인트 가계부는 조인트 계좌 것만)."""
    assets = {}
    for account in accounts:
        key = account_key(account)
        row = key and con.execute("SELECT institution || ' ' || name AS name, shared FROM assets WHERE number = ? AND archived = 0", (key,)).fetchone()
        if row:
            assets[account["_id"]] = row
    out = []
    for t in pending:
        asset = assets.get(t.get("_account"))
        if not asset or bool(asset["shared"]) != (scope == "joint"):
            continue
        stamp = str(t.get("date") or t.get("updated_at") or "")
        try:
            day = nz_date(stamp)
        except ValueError:
            day = stamp[:10]
        out.append({"date": day, "amount": float(t.get("amount") or 0), "description": description(t), "account": asset["name"]})
    return sorted(out, key=lambda t: t["date"], reverse=True)


def sync(con, today: str, accounts: list[dict], transactions: list[dict]) -> dict:
    """받아 온 것을 DB 에 넣는다. 몇 번 돌려도 같은 결과."""
    rules, own = finance.load_rules(con), finance.own_accounts(con)
    by_akahu, csv_until, report = {}, {}, []
    for account in accounts:
        key = account_key(account)
        asset = key and con.execute("SELECT id, grp FROM assets WHERE number = ? AND archived = 0", (key,)).fetchone()
        if not asset:
            report.append({"account": account.get("name"), "key": key, "skipped": "앱에 연결된 계좌 없음"})
            continue
        by_akahu[account["_id"]] = (asset, key, account)
        # CSV 로 이미 올린 날까지는 건너뜀 (CSV 와 Akahu 는 설명 글자가 달라 지문으로 못 거름)
        csv_until[asset["id"]] = con.execute(
            "SELECT MAX(date_to) FROM batches WHERE asset_id = ? AND undone = 0 AND filename NOT LIKE 'Akahu%'",
            (asset["id"],)).fetchone()[0] or "0000"
    rows: dict[str, list] = {}
    claimed: set[int] = set()
    for tx in transactions:
        if tx.get("_account") not in by_akahu:
            continue
        asset, key, _ = by_akahu[tx["_account"]]
        day = nz_date(tx["date"])
        if day <= (date.fromisoformat(csv_until[asset["id"]]) + timedelta(days=4)).isoformat() if csv_until[asset["id"]] != "0000" else False:
            # CSV 기간 안: 같은 계좌·같은 금액·±4일 CSV 줄이 있으면 그 거래 (늦게 확정돼 CSV 에 빠진 건 넣음)
            d, skip = date.fromisoformat(day), ",".join("?" * len(claimed)) or "''"
            twin = con.execute(
                "SELECT id FROM transactions WHERE asset_id = ? AND amount = ? AND fingerprint NOT LIKE '%|akahu|%' "
                "AND date BETWEEN ? AND ? AND id NOT IN (" + skip + ") ORDER BY abs(julianday(date) - julianday(?)) LIMIT 1",
                (asset["id"], round(float(tx["amount"]), 2), (d - timedelta(days=4)).isoformat(), (d + timedelta(days=4)).isoformat(),
                 *claimed, day)).fetchone()
            if twin:
                claimed.add(twin["id"])
                continue
        text, amount = description(tx), round(float(tx["amount"]), 2)
        kind, category = finance.classify(text, amount, rules, own, key)
        rows.setdefault(asset["id"], []).append((day, amount, text, kind, category, f"{key}|akahu|{tx['_id']}"))
    for akahu_id, (asset, key, account) in by_akahu.items():
        new = [r for r in rows.get(asset["id"], [])
               if not con.execute("SELECT 1 FROM transactions WHERE fingerprint = ?", (r[5],)).fetchone()]
        name = f"Akahu {today}"
        batch = con.execute("SELECT id FROM batches WHERE asset_id = ? AND filename = ? AND undone = 0", (asset["id"], name)).fetchone()
        if batch:
            con.execute("UPDATE batches SET rows_new = rows_new + ?, date_to = ? WHERE id = ?", (len(new), today, batch["id"]))
            batch_id = batch["id"]
        else:
            dates = [r[0] for r in new] or [today]
            batch_id = con.execute("INSERT INTO batches (asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (?, ?, ?, 0, ?, ?)",
                                   (asset["id"], name, len(new), min(dates), today)).lastrowid
        con.executemany("INSERT OR IGNORE INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", [(asset["id"], *r[:5], batch_id, r[5]) for r in new])
        current = (account.get("balance") or {}).get("current")
        value = None if current is None else abs(float(current)) if asset["grp"] == "debt" else float(current)
        if value is not None and value >= 0:
            finance.add_valuation(con, asset["id"], today, value, note="Akahu 잔액", only_if_changed=True)
        if new:
            finance.log(con, "거래 가져오기", asset["id"], f"Akahu 자동 · 새 거래 {len(new)}건")
        report.append({"account": account.get("name"), "key": key, "asset": asset["id"], "new": len(new), "balance": current})
    return {"accounts": report}
