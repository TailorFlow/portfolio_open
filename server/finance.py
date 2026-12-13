"""자산 원장 · 거래 분류 · 가져오기 · 현금흐름 계산. 화면과 (나중에) AI 가 모두 이것만 쓴다."""
from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import defaultdict
from datetime import date, timedelta

from . import importers

INCOME_GROUPS = {"급여": "salary", "부업": "side", "이자": "invest", "배당": "invest"}


# ---------- 자산 ----------

def list_assets(con: sqlite3.Connection) -> dict:
    assets = []
    for row in con.execute("SELECT * FROM assets ORDER BY sort, rowid"):
        history = [dict(h) for h in con.execute(
            "SELECT as_of AS date, value, quantity, invested, ref, note FROM valuations WHERE asset_id = ? ORDER BY as_of DESC, id DESC",
            (row["id"],))]
        latest = history[0] if history else {"date": None, "value": 0, "quantity": None}
        assets.append({
            "id": row["id"], "group": row["grp"], "institution": row["institution"], "name": row["name"],
            "currency": row["currency"], "number": row["number"], "symbol": row["symbol"], "priceId": row["price_id"],
            "cadence": row["cadence"], "liquid": bool(row["liquid"]), "note": row["note"], "archived": bool(row["archived"]), "shared": bool(row["shared"]),
            "value": latest["value"], "quantity": latest["quantity"], "updated": latest["date"], "history": history,
            "invested": latest.get("invested"), "ref": latest.get("ref"),
        })
    activity = [dict(a) for a in con.execute(
        "SELECT a.at, a.action, a.detail, s.name AS asset, s.institution FROM activity a "
        "LEFT JOIN assets s ON s.id = a.asset_id ORDER BY a.id DESC LIMIT 200")]
    return {"assets": assets, "activity": activity}


def save_asset(con: sqlite3.Connection, data: dict, today: str) -> str:
    fields = {
        "grp": data["group"], "institution": data["institution"].strip(), "name": data["name"].strip(),
        "currency": data.get("currency", "NZD"), "number": data.get("number") or None,
        "symbol": data.get("symbol"), "price_id": data.get("priceId"), "cadence": int(data.get("cadence") or 0),
        "liquid": 0 if data.get("liquid") is False else 1, "note": data.get("note", ""),
    }
    if "shared" in data:  # 조인트처럼 같이 쓰는 계좌 → 내 가계부에서 빼고 조인트 가계부로
        fields["shared"] = 1 if data["shared"] else 0
    if fields["grp"] not in {"cash", "income", "growth", "crypto", "debt"} or not fields["institution"] or not fields["name"]:
        raise ValueError("자산군·보관처·이름을 확인해 주세요.")
    exists = data.get("id") and con.execute("SELECT 1 FROM assets WHERE id = ?", (data["id"],)).fetchone()
    if exists:
        con.execute(f"UPDATE assets SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), data["id"]))
        asset_id = data["id"]
        log(con, "정보 수정", asset_id, "이름·분류·설정 수정")
    else:
        asset_id = data.get("id") or f"a{con.execute('SELECT COUNT(*) FROM assets').fetchone()[0] + 1}-{today}"
        con.execute(f"INSERT INTO assets (id, {', '.join(fields)}) VALUES (?{', ?' * len(fields)})", (asset_id, *fields.values()))
        log(con, "자산 추가", asset_id, "")
    if data.get("value") is not None:
        add_valuation(con, asset_id, today, float(data["value"]), data.get("quantity"), data.get("valueNote", "정보 수정"), only_if_changed=True)
    return asset_id


def add_valuation(con, asset_id: str, as_of: str, value: float, quantity=None, note: str = "", only_if_changed=False,
                  invested=None, ref=None) -> None:
    if value < 0 or (quantity is not None and float(quantity) < 0) or (invested is not None and invested < 0):
        raise ValueError("0 이상의 값을 입력해 주세요.")
    last = con.execute("SELECT value, quantity, invested FROM valuations WHERE asset_id = ? ORDER BY as_of DESC, id DESC LIMIT 1",
                       (asset_id,)).fetchone()
    if invested is None and last:
        invested = last["invested"]  # 넣은 돈은 따로 고칠 때까지 그대로
    if only_if_changed and last and abs(last["value"] - value) < 0.005 and last["quantity"] == quantity:
        return
    con.execute("INSERT INTO valuations (asset_id, as_of, value, quantity, note, invested, ref) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (asset_id, as_of, round(value, 8), quantity, note, invested, ref))
    if last:
        detail = f"{last['value']:,.2f} → {value:,.2f}" if quantity is None else f"수량 {last['quantity']} → {quantity}"
    else:
        detail = f"{value:,.2f}"
    log(con, note or "평가액 갱신", asset_id, detail)


def log(con, action: str, asset_id: str | None, detail: str) -> None:
    con.execute("INSERT INTO activity (action, asset_id, detail) VALUES (?, ?, ?)", (action, asset_id, detail))


def bootstrap(con, assets: list[dict], today: str) -> int:
    """서버 DB가 비어 있을 때 한 번만: 브라우저에 있던 자산 목록을 그대로 옮긴다."""
    if con.execute("SELECT 1 FROM assets LIMIT 1").fetchone():
        raise ValueError("이미 서버에 자산이 있습니다.")
    for sort, item in enumerate(assets):
        con.execute(
            "INSERT INTO assets (id, grp, institution, name, currency, symbol, price_id, cadence, note, archived, sort, liquid) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item["id"], item["group"], item["institution"], item["name"], item.get("currency", "NZD"), item.get("symbol"),
             item.get("priceId"), int(item.get("cadence") or 0), item.get("note", ""), int(bool(item.get("archived"))), sort,
             0 if "kiwisaver" in item["name"].lower() else 1))
        history = item.get("history") or [{"date": item.get("updated") or today, "value": item.get("value", 0)}]
        for h in reversed(history):  # 브라우저 이력은 최신이 앞
            con.execute("INSERT INTO valuations (asset_id, as_of, value, quantity, note) VALUES (?, ?, ?, ?, ?)",
                        (item["id"], h.get("date") or today, float(h.get("value") or 0), item.get("quantity"), h.get("note") or "시작 값"))
    log(con, "브라우저 자료 이전", None, f"{len(assets)}개 자산")
    return len(assets)


# ---------- 분류 ----------

def load_rules(con) -> list[sqlite3.Row]:
    return con.execute("SELECT * FROM rules ORDER BY priority DESC, length(pattern) DESC").fetchall()


def own_accounts(con) -> dict[str, sqlite3.Row]:
    return {row["number"]: row for row in con.execute("SELECT id, grp, number FROM assets WHERE number IS NOT NULL AND shared = 0")}


# 조인트 카드: ASB 'Card 1234 …' · ANZ(Akahu) 'Card number: 4000 **** **** 1234'. 내 카드 끝 4자리 = PORTFOLIO_MY_CARDS (그 밖 = 파트너)
JOINT_CARD = re.compile(r"\bCard (?:number: \d{4} \*{4} \*{4} )?(\d{4})\b", re.I)
MY_JOINT_CARDS = {c.strip() for c in os.getenv("PORTFOLIO_MY_CARDS", "").split(",") if c.strip()}


def tx_table(scope: str = "me") -> str:
    """내 가계부 = 같이 쓰는 계좌(조인트) 빼고 · 조인트 가계부 = 그 계좌만."""
    if scope == "joint":  # 조인트 ↔ 파트너 계좌 = 쓴 돈이 아니라 파트너가 넣고 뺀 돈 → 이체로 봄
        return ("(SELECT id, asset_id, date, amount, description, CASE WHEN category = '" + PARTNER_MOVE + "' THEN 'transfer' ELSE kind END AS kind, "
                "category, manual, batch_id, fingerprint, note, verdict FROM transactions WHERE asset_id IN (SELECT id FROM assets WHERE shared = 1))")
    return "(SELECT * FROM transactions WHERE asset_id NOT IN (SELECT id FROM assets WHERE shared = 1))"


PARTNER_MOVE = "파트너 송금"  # 조인트와 파트너 개인 계좌 사이 이동
PARTNER_CAT = "파트너"        # 파트너에게 받은·준 돈


def classify(description: str, amount: float, rules, own: dict, self_number: str | None) -> tuple[str, str]:
    for key in importers.all_account_keys(description):
        target = own.get(key)
        if target and key != self_number:
            return ("saving", "투자로 이동") if target["grp"] in ("income", "growth") else ("transfer", "내 계좌 이동")
    text = " ".join(description.lower().split())
    for rule in rules:
        if " ".join(rule["pattern"].lower().split()) in text:
            kind = rule["kind"] if rule["kind"] != "auto" else ("income" if amount > 0 else "expense")
            return kind, rule["category"] or ("내 계좌 이동" if kind == "transfer" else "미분류")
    if (self_number or "").startswith("card-"):
        return "expense", "미분류"  # 카드로 들어온 돈 = 환불 → 지출에서 빠짐
    return ("income", "미분류") if amount > 0 else ("expense", "미분류")


def reapply_rules(con) -> int:
    rules, own = load_rules(con), own_accounts(con)
    numbers = {row["id"]: row["number"] for row in con.execute("SELECT id, number FROM assets")}
    changed = 0
    for tx in con.execute("SELECT id, asset_id, description, amount, kind, category FROM transactions WHERE manual = 0").fetchall():
        kind, category = classify(tx["description"], tx["amount"], rules, own, numbers.get(tx["asset_id"]))
        if (kind, category) != (tx["kind"], tx["category"]):
            con.execute("UPDATE transactions SET kind = ?, category = ? WHERE id = ?", (kind, category, tx["id"]))
            changed += 1
    return changed


# ---------- 가져오기 ----------

def preview_file(con, filename: str, text: str) -> dict:
    parsed = importers.parse_bank_file(filename, text)
    match = con.execute("SELECT id FROM assets WHERE number = ?", (parsed["key"],)).fetchone()
    if not match and parsed["source"] == "asb-card":  # 수기로 만들어 둔 ASB 카드 부채가 있으면 그걸 추천
        match = con.execute("SELECT id FROM assets WHERE grp = 'debt' AND institution = 'ASB' AND number IS NULL "
                            "AND archived = 0 LIMIT 1").fetchone()
    existing = {r[0] for r in con.execute(
        "SELECT fingerprint FROM transactions WHERE fingerprint LIKE ?", (parsed["key"] + "|%",))}
    rules, own = load_rules(con), own_accounts(con)
    new = []
    for row in parsed["rows"]:
        if row["fingerprint"] in existing:
            continue
        kind, category = classify(row["description"], row["amount"], rules, own, parsed["key"])
        new.append({**row, "kind": kind, "category": category})
    dates = [r["date"] for r in parsed["rows"]]
    period = parsed["period"] or ((min(dates), max(dates)) if dates else (None, None))  # 파일이 덮는 기간 (거래 없는 날 포함)
    return {
        "filename": filename, "key": parsed["key"], "label": parsed["label"], "source": parsed["source"],
        "assetId": match["id"] if match else None,
        "total": len(parsed["rows"]), "new": len(new), "duplicate": len(parsed["rows"]) - len(new),
        "from": period[0], "to": period[1],
        "unclassified": sum(1 for r in new if r["category"] == "미분류"),
        "closingBalance": parsed["closing_balance"], "balanceDate": parsed["balance_date"],
        "rows": new,
    }


def commit_file(con, filename: str, text: str, asset_id: str | None, balance: float | None, today: str) -> dict:
    parsed = importers.parse_bank_file(filename, text)
    was_linked = bool(con.execute("SELECT 1 FROM assets WHERE number = ?", (parsed["key"],)).fetchone())
    if asset_id in (None, "", "__new__"):
        # 고르지 않으면: 이 계좌번호로 이미 만든 자산을 쓰고, 없으면 새로 만든다 (잔액 기록 없이 → 순자산에 안 더해짐)
        found = con.execute("SELECT id FROM assets WHERE number = ?", (parsed["key"],)).fetchone()
        asset_id = found["id"] if found else save_asset(con, {
            "id": f"acct-{parsed['key']}", "group": "debt" if parsed["source"] == "asb-card" else "cash",
            "institution": parsed["label"].split()[0], "name": parsed["label"], "number": parsed["key"],
            "note": "가져오기에서 자동으로 만든 계좌", "cadence": 0}, today)
    asset = con.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
    if not asset:
        raise ValueError("연결할 자산을 찾지 못했습니다.")
    if asset["number"] and asset["number"] != parsed["key"]:
        raise ValueError(f"이 자산은 이미 다른 계좌({asset['number']})와 연결되어 있습니다.")
    con.execute("UPDATE assets SET number = ? WHERE id = ?", (parsed["key"], asset_id))
    if not was_linked:
        reapply_rules(con)  # 먼저 올린 파일에서 이 계좌로 보낸 줄이 이제 '내 계좌 이동'이 됨
    preview = preview_file(con, filename, text)
    cursor = con.execute("INSERT INTO batches (asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (?, ?, ?, ?, ?, ?)",
                         (asset_id, filename, preview["new"], preview["duplicate"], preview["from"], preview["to"]))
    batch = cursor.lastrowid
    con.executemany(
        "INSERT OR IGNORE INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(asset_id, r["date"], r["amount"], r["description"], r["kind"], r["category"], batch, r["fingerprint"]) for r in preview["rows"]])
    check = None
    if balance is None:
        balance, as_of = parsed["closing_balance"], parsed["balance_date"]
    else:
        as_of = today
    if balance is not None:
        check = reconcile(con, asset_id, balance, as_of)
        sign = -1 if asset["grp"] == "debt" else 1
        add_valuation(con, asset_id, as_of, sign * balance, note="파일 잔액")
    log(con, "거래 가져오기", asset_id, f"{filename} · 새 거래 {preview['new']}건 · 중복 {preview['duplicate']}건")
    return {"batch": batch, "new": preview["new"], "duplicate": preview["duplicate"], "check": check}


def reconcile(con, asset_id: str, balance: float, as_of: str) -> dict | None:
    """지난번 파일 잔액 + 그 사이 거래 합 = 이번 잔액 인지. 1센트라도 다르면 빠진 거래가 있다."""
    prev = con.execute("SELECT as_of, value FROM valuations WHERE asset_id = ? AND note = '파일 잔액' AND as_of < ? "
                       "ORDER BY as_of DESC, id DESC LIMIT 1", (asset_id, as_of)).fetchone()
    if not prev:
        return None
    moved = con.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE asset_id = ? AND date > ? AND date <= ?",
                        (asset_id, prev["as_of"], as_of)).fetchone()[0]
    expected = round(prev["value"] + moved, 2)
    return {"from": prev["as_of"], "expected": expected, "actual": round(balance, 2), "ok": abs(expected - balance) < 0.005}


def undo_batch(con, batch_id: int) -> int:
    batch = con.execute("SELECT * FROM batches WHERE id = ? AND undone = 0", (batch_id,)).fetchone()
    if not batch:
        raise ValueError("이미 취소했거나 없는 업로드입니다.")
    from . import receipts  # 지우는 거래에 붙은 영수증 사진·품목도 같이 (남으면 백업에 개인정보가 남음)
    ids = "SELECT id FROM transactions WHERE batch_id = ?"
    for (name,) in con.execute(f"SELECT file FROM receipts WHERE tx_id IN ({ids})", (batch_id,)).fetchall():
        (receipts.DIR / name).unlink(missing_ok=True)
    con.execute(f"DELETE FROM receipts WHERE tx_id IN ({ids})", (batch_id,))
    con.execute(f"DELETE FROM tx_items WHERE tx_id IN ({ids})", (batch_id,))
    removed = con.execute("DELETE FROM transactions WHERE batch_id = ?", (batch_id,)).rowcount
    con.execute("UPDATE batches SET undone = 1 WHERE id = ?", (batch_id,))
    log(con, "가져오기 취소", batch["asset_id"], f"{batch['filename']} · {removed}건 삭제")
    return removed


def save_payslip(con, slip: dict) -> dict:
    for field in ("period_end", "gross", "paye", "ks_employee", "net"):
        if slip.get(field) in (None, ""):
            raise ValueError("급여일·세전·PAYE·KiwiSaver·실수령액을 모두 채워 주세요.")
    period = slip["period_end"]
    tax_year_start = f"{int(period[:4]) - (period[5:] < '04-01')}-04-01"
    prev = con.execute("SELECT ks_employer_ytd FROM payslips WHERE period_end < ? AND period_end >= ? "
                       "AND ks_employer_ytd IS NOT NULL ORDER BY period_end DESC LIMIT 1", (period, tax_year_start)).fetchone()
    ytd = slip.get("ks_employer_ytd")
    if ytd is not None and prev:
        employer, estimated = round(ytd - prev[0], 2), 0
    else:
        employer, estimated = float(slip["ks_employee"]), 1  # 지난 명세서가 없으면 본인 납입과 같다고 둠
    con.execute(
        "INSERT OR REPLACE INTO payslips VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (period, slip["gross"], slip["paye"], slip["ks_employee"], employer, ytd, estimated,
         slip.get("other_deductions") or 0, slip["net"]))
    log(con, "급여명세서", None, f"{period} · 실수령 {float(slip['net']):,.2f}")
    return {"period_end": period, "ks_employer": employer, "estimated": bool(estimated)}


# ---------- 할부 이자 ----------

def loan_interest(con) -> dict[int, float]:
    """할부 납부 거래마다 이자 몫. 명세서 한 장(날짜·잔액·이율)을 기준으로 앞뒤 납부를 원리금 균등으로 계산.
    기준일 뒤 납부: 이자 = 직전 잔액 × 월이율. 기준일 전 납부: 잔액을 거꾸로 되돌리며 같은 식."""
    out: dict[int, float] = {}
    for loan in con.execute("SELECT * FROM loans"):
        r = loan["annual_rate"] / 100 / 12
        pays = con.execute("SELECT id, date, -amount AS paid FROM transactions WHERE kind = 'debt' AND category = ? ORDER BY date",
                           (loan["category"],)).fetchall()
        balance = loan["anchor_balance"]
        for p in (p for p in pays if p["date"] > loan["anchor_date"]):
            out[p["id"]] = round(balance * r, 2)
            balance -= p["paid"] - out[p["id"]]
        balance = loan["anchor_balance"]
        for p in reversed([p for p in pays if p["date"] <= loan["anchor_date"]]):
            before = (balance + p["paid"]) / (1 + r)
            out[p["id"]] = round(before * r, 2)
            balance = before
    return out


# ---------- 현금흐름 ----------

def cashflow(con, by: str = "cycle", today: str | None = None, scope: str = "me") -> dict:
    today = today or date.today().isoformat()
    txs = con.execute(f"SELECT id, date, amount, kind, category, asset_id FROM {tx_table(scope)} ORDER BY date").fetchall()
    interest = loan_interest(con)
    slips = con.execute("SELECT * FROM payslips ORDER BY period_end").fetchall()
    coverage = {r["asset_id"]: (r["lo"], r["hi"]) for r in con.execute(
        f"SELECT asset_id, MIN(date_from) lo, MAX(date_to) hi FROM batches WHERE undone = 0 AND asset_id IN (SELECT DISTINCT asset_id FROM {tx_table(scope)}) GROUP BY asset_id")}
    names = {r["id"]: f"{r['institution']} {r['name']}" for r in con.execute("SELECT id, institution, name FROM assets")}

    if by == "month":
        def period_of(d: str) -> str:
            return d[:7]
        periods = sorted({t["date"][:7] for t in txs})
        bounds = {p: (f"{p}-01", (date.fromisoformat(f"{p}-01") + timedelta(days=32)).replace(day=1).isoformat()) for p in periods}
    else:
        pay_dates = []
        # 조인트는 급여가 안 들어오니 내 급여일로 끊음 (둘 다 급여일마다 넣음)
        src = txs if scope != "joint" else con.execute(f"SELECT date, kind, category FROM {tx_table('me')} WHERE kind = 'income' AND category = '급여'").fetchall()
        for d in sorted({t["date"] for t in src if t["kind"] == "income" and t["category"] == "급여"}):
            # 정산·휴가비처럼 정규 급여 며칠 뒤 따로 들어온 돈은 새 주기로 치지 않음
            if not pay_dates or (date.fromisoformat(d) - date.fromisoformat(pay_dates[-1])).days >= 10:
                pay_dates.append(d)
        if not pay_dates:
            return {"periods": [], "note": "급여 입금을 찾지 못했습니다."}
        edges = pay_dates + ["9999-12-31"]
        bounds = {edges[i]: (edges[i], edges[i + 1]) for i in range(len(pay_dates))}
        periods = pay_dates

        def period_of(d: str) -> str | None:
            for p in reversed(periods):
                if d >= p:
                    return p
            return None

    acc = {p: {"income": defaultdict(float), "expense": defaultdict(float), "saving": 0.0, "debt": 0.0, "salaryCount": 0} for p in periods}
    for t in txs:
        p = period_of(t["date"])
        if p is None:
            continue
        a = acc[p]
        if t["kind"] == "income" or (scope == "joint" and t["kind"] == "transfer"):  # 조인트: 내가 넣은 돈(− 도로 뺀 돈)도 들어온 돈
            a["income"][INCOME_GROUPS.get(t["category"], "other")] += t["amount"]
            a["salaryCount"] += t["category"] == "급여"
        elif t["kind"] == "expense":
            a["expense"][t["category"]] -= t["amount"]
        elif t["kind"] == "saving":
            a["saving"] -= t["amount"]
        elif t["kind"] == "debt":
            paid_interest = interest.get(t["id"], 0.0)  # 이자는 지출, 나머지(원금)만 빚 갚기
            a["expense"][f"{t['category']} 이자"] += paid_interest
            a["debt"] -= t["amount"] + paid_interest
    for s in slips:  # 마감일 + 2일에 입금
        p = period_of((date.fromisoformat(s["period_end"]) + timedelta(days=2)).isoformat())
        if p in acc:
            acc[p]["ks"] = acc[p].get("ks", 0) + s["ks_employee"] + s["ks_employer"]

    result = []
    for p in reversed(periods):
        a, (start, end) = acc[p], bounds[p]
        end_inclusive = (date.fromisoformat(min(end, "9999-12-30")) - timedelta(days=1)).isoformat() if end != "9999-12-31" else today
        income = sum(a["income"].values())
        expense = sum(a["expense"].values())
        saved = income - expense
        ks = a.get("ks", 0.0)
        missing = [names[aid] for aid, (lo, hi) in coverage.items() if lo > start or hi < end_inclusive]
        result.append({
            "period": p, "start": start, "end": end_inclusive, "open": end_inclusive >= today,
            "income": round(income, 2), "incomeBy": {k: round(v, 2) for k, v in a["income"].items()},
            "expense": round(expense, 2),
            "expenseBy": dict(sorted(((k, round(v, 2)) for k, v in a["expense"].items()), key=lambda kv: -kv[1])),
            "saved": round(saved, 2), "rate": round(saved / income, 4) if income > 0 else None,
            "movedToInvest": round(a["saving"], 2), "debtRepaid": round(a["debt"], 2),
            "kiwisaver": round(ks, 2),
            "rateWithKs": round((saved + ks) / (income + ks), 4) if income + ks > 0 else None,
            "salaryCount": a["salaryCount"], "missing": missing,
        })
    return {"by": by, "periods": result}


def unpaired_transfers(con) -> list[dict]:
    """모든 은행 파일이 겹치는 기간 안에서, 반대쪽 짝(반대 금액 · 5일 안 · 다른 계좌)이 없는 이체."""
    spans = con.execute("SELECT MAX(lo), MIN(hi) FROM (SELECT MIN(date_from) lo, MAX(date_to) hi FROM batches "
                        "WHERE undone = 0 GROUP BY asset_id)").fetchone()
    if not spans[0]:
        return []
    rows = [dict(r) for r in con.execute(
        "SELECT t.id, t.asset_id, t.date, t.amount, t.description, s.institution || ' ' || s.name AS account "
        "FROM transactions t JOIN assets s ON s.id = t.asset_id WHERE t.kind = 'transfer' AND t.date BETWEEN ? AND ? "
        "ORDER BY t.date", spans)]
    used: set[int] = set()
    for i, a in enumerate(rows):
        if i in used:
            continue
        for j in range(i + 1, len(rows)):
            b = rows[j]
            if (date.fromisoformat(b["date"]) - date.fromisoformat(a["date"])).days > 5:
                break
            if j not in used and b["asset_id"] != a["asset_id"] and abs(a["amount"] + b["amount"]) < 0.005:
                used |= {i, j}
                break
    return [r for i, r in enumerate(rows) if i not in used]


# ---------- 할 일 알림 ----------

HOW_TO = {
    "ASB": "PC 브라우저 → FastNet Classic → 메뉴 → Search and export transactions → 계좌 선택 → CSV",
    "ANZ": "PC 브라우저 → ANZ Internet Banking → 계좌 선택 → Export → CSV",
}


def reminders(con, today: str, every_days: int = 14) -> list[dict]:
    """급여가 2주마다라서 은행 파일도 2주마다. 마지막 파일이 덮은 날짜 다음 날부터 받으면 된다."""
    items = []
    t = date.fromisoformat(today)
    for row in con.execute(
            "SELECT s.id, s.institution, s.name, MAX(b.date_to) AS last FROM batches b JOIN assets s ON s.id = b.asset_id "
            "WHERE b.undone = 0 AND s.archived = 0 GROUP BY s.id ORDER BY s.institution, s.name"):
        if not row["last"]:
            continue
        gap = (t - date.fromisoformat(row["last"])).days
        if gap >= every_days:
            start = (date.fromisoformat(row["last"]) + timedelta(days=1)).isoformat()
            items.append({"type": "bank", "title": f"{row['institution']} {row['name']} 거래내역",
                          "detail": f"{start} 부터 오늘까지 · {HOW_TO.get(row['institution'], '은행 사이트에서 CSV 로 받기')}",
                          "days": gap})
    last_slip = con.execute("SELECT MAX(period_end) FROM payslips").fetchone()[0]
    if last_slip and (t - date.fromisoformat(last_slip)).days >= every_days + 2:
        items.append({"type": "payslip", "title": "급여명세서 PDF",
                      "detail": f"{last_slip} 다음 급여명세서 · 회사에서 받은 PDF 그대로", "days": (t - date.fromisoformat(last_slip)).days})
    return items


# ---------- 미분류 정리 도우미 ----------

_PREFIX = re.compile(r"^(?:(?:debit|credit|eftpos|eft-pos|visa purchase|visa refund|payment|direct credit|direct debit|d/c|from|"
                     r"billpay|automatic payment|tfr out|tfr in|mb transfer|atm cash deposit|atm debit|bill payment|pmt to)\s+)+")
_CARD = re.compile(r"^(?:\d{4}-\*{4}-\*{4}-\d{4}\s+df\s+|card \d{4}\s+(?:auckland\s+)?)")  # ASB 명세서 'Card 1234 Auckland Bubble Tea'


def merchant_key(description: str) -> str:
    """'DEBIT CORNER MALL AUCKLAND' / 'Visa Purchase 4000-****-****-1234 Df Corner Mall' → 'corner mall'.
    앞의 거래 종류 말과 카드 번호를 떼고, 숫자가 4개 이상 든 낱말부터 뒤는 버린다. 결과는 원문 안에 그대로 들어 있는 글자라 규칙으로 쓸 수 있다."""
    text = " ".join(description.lower().split())
    text = _CARD.sub("", _PREFIX.sub("", text))
    words = []
    for word in text.split():
        if sum(ch.isdigit() for ch in word) >= 4 or "****" in word:
            break
        words.append(word)
    while words and words[-1] in {"auckland", "nz", "ltd", "c", "df"}:
        words.pop()
    key = " ".join(words[:5])
    return key if len(key) >= 3 else text[:30]


def unclassified_groups(con, limit: int = 60) -> dict:
    groups: dict[str, dict] = {}
    for t in con.execute("SELECT date, amount, description FROM transactions WHERE category = '미분류' ORDER BY date"):
        g = groups.setdefault(merchant_key(t["description"]), {"count": 0, "total": 0.0, "first": t["date"], "sample": t["description"]})
        g["count"] += 1
        g["total"] += t["amount"]
        g["last"] = t["date"]
    rows = sorted(({"key": k, **v, "total": round(v["total"], 2)} for k, v in groups.items()), key=lambda g: -abs(g["total"]))
    return {"groups": rows[:limit], "groupCount": len(rows),
            "count": sum(g["count"] for g in rows), "spent": round(-sum(g["total"] for g in rows if g["total"] < 0), 2)}


# 은행 설명에 흔히 붙는 말 — 이것만으로 규칙을 만들면 급여·이체까지 한꺼번에 바뀐다 (11-18 'transfer' 사고)
GENERIC_WORDS = {"transfer", "tfr", "tfr out", "tfr in", "payment", "debit", "credit", "eftpos", "eft-pos", "visa purchase",
                 "bill payment", "billpay", "d/c", "d/c from", "direct credit", "direct debit", "auckland", "nz", "ltd", "limited",
                 # 우리 이름 조각(PORTFOLIO_NAME_WORDS) — 내 계좌끼리 이동·파트너 입금에 다 들어 있어서 규칙으로 쓰면 이체가 다 바뀜
                 *(w.strip().lower() for w in os.getenv("PORTFOLIO_NAME_WORDS", "").split(",") if w.strip())}


def add_rule(con, pattern: str, kind: str, category: str) -> int:
    pattern = " ".join(pattern.split())
    if len(pattern) < 3:
        raise ValueError("규칙 글자는 3자 이상이어야 합니다.")
    if pattern.lower() in GENERIC_WORDS:
        raise ValueError(f"'{pattern}' 은(는) 은행 거래 거의 모두에 들어 있어서 규칙으로 쓸 수 없어요. 가게·사람 이름을 넣어 주세요.")
    if kind not in {"income", "expense", "transfer", "saving", "debt", "auto"}:
        raise ValueError("종류를 골라 주세요.")
    con.execute("INSERT INTO rules (pattern, kind, category, priority) VALUES (?, ?, ?, 10)", (pattern[:80], kind, (category or "미분류")[:40]))
    return reapply_rules(con)


# ---------- 목표 · 예산 · 시나리오 ----------

CYCLES_PER_MONTH = 26 / 12  # 2주 급여


def months_to_goal(current: float, target: float, monthly: float, annual_rate: float = 0.0, limit: int = 600) -> int | None:
    """매달 monthly 를 넣고 연 annual_rate% 로 불어날 때 target 에 닿는 달 수. 못 닿으면 None."""
    if current >= target:
        return 0
    r = annual_rate / 100 / 12
    value = current
    for month in range(1, limit + 1):
        value = value * (1 + r) + monthly
        if value >= target:
            return month
    return None


def future_value(current: float, monthly: float, annual_rate: float, years: float) -> float:
    r = annual_rate / 100 / 12
    value = current
    for _ in range(round(years * 12)):
        value = value * (1 + r) + monthly
    return round(value, 2)


def plan(con, today: str, recent: int = 6) -> dict:
    """최근 끝난 급여 주기 평균(월로 환산), 이번 주기 카테고리별 지출, 예산, 목표."""
    periods = cashflow(con, "cycle", today)["periods"]
    closed = [p for p in periods if not p["open"] and p["income"] > 0][:recent]
    current = next((p for p in periods if p["open"]), None)
    n = len(closed) or 1
    avg = {k: round(sum(p[k] for p in closed) / n, 2) for k in ("income", "expense", "saved")}
    by_cat: dict[str, float] = defaultdict(float)
    for p in closed:
        for cat, value in p["expenseBy"].items():
            by_cat[cat] += value / n
    budgets = {r["category"]: r["per_cycle"] for r in con.execute("SELECT * FROM budgets")}
    categories = sorted(set(by_cat) | set(budgets) | set(current["expenseBy"] if current else {}),
                        key=lambda c: -(by_cat.get(c, 0)))
    goals = [{**dict(r), "asset_ids": json.loads(r["asset_ids"])} for r in con.execute("SELECT * FROM goals ORDER BY sort, id")]
    return {
        "cycles": len(closed),
        "perCycle": avg,
        "perMonth": {k: round(v * CYCLES_PER_MONTH, 2) for k, v in avg.items()},
        "current": {"start": current["start"], "end": current["end"], "expenseBy": current["expenseBy"]} if current else None,
        "categories": [{"category": c, "avgPerCycle": round(by_cat.get(c, 0), 2), "budget": budgets.get(c),
                        "thisCycle": round((current or {"expenseBy": {}})["expenseBy"].get(c, 0), 2)} for c in categories],
        "goals": goals,
        "budgetLog": [dict(r) for r in con.execute("SELECT * FROM budget_log ORDER BY rowid DESC LIMIT 8")],
        "challenge": challenge(con, today),
    }


def save_goal(con, data: dict) -> int:
    name = str(data.get("name", "")).strip()[:60]
    target = data.get("target")
    months = data.get("months")
    if not name or (target in (None, "") and not months):
        raise ValueError("목표 이름과 금액(또는 비상자금 개월 수)을 적어 주세요.")
    values = (name, float(target) if target not in (None, "") else None, int(months) if months else None,
              json.dumps([str(a) for a in data.get("asset_ids", [])]), float(data.get("monthly") or 0), float(data.get("rate") or 0))
    if data.get("id"):
        con.execute("UPDATE goals SET name=?, target=?, months=?, asset_ids=?, monthly=?, rate=? WHERE id=?", (*values, int(data["id"])))
        return int(data["id"])
    return con.execute("INSERT INTO goals (name, target, months, asset_ids, monthly, rate) VALUES (?, ?, ?, ?, ?, ?)", values).lastrowid


def save_budget(con, category: str, per_cycle) -> None:
    category = category.strip()[:40]
    if not category:
        raise ValueError("카테고리를 골라 주세요.")
    old = con.execute("SELECT per_cycle FROM budgets WHERE category = ?", (category,)).fetchone()
    old = old[0] if old else None
    new = None if per_cycle in (None, "") else float(per_cycle)
    if new is not None and new < 0:
        raise ValueError("0 이상의 금액을 적어 주세요.")
    if new == old:
        return
    if new is None:
        con.execute("DELETE FROM budgets WHERE category = ?", (category,))
    else:
        con.execute("INSERT OR REPLACE INTO budgets VALUES (?, ?)", (category, new))
    con.execute("INSERT INTO budget_log (category, old, new) VALUES (?, ?, ?)", (category, old, new))


# ---------- 가계부 (월 단위) ----------

LEDGER_GROUPS = [  # (키, 이름, 설명, 카테고리) — 목록에 없는 카테고리는 '생활 지출'
    ("fixed", "고정 지출", "매달 거의 같은 돈 · 줄이려면 해지·재계약", ["생활비 분담", "주거", "보험", "구독", "통신", "건강·운동", "할부 이자", "헌금·기부"]),
    ("living", "생활 지출", "매일 고르는 돈 · 가장 아끼기 쉬운 곳", ["장보기", "외식", "교통·주유", "쇼핑", "술·담배", "여가", "교육", "미분류", "모름"]),
    ("occasional", "가끔 지출", "1년에 몇 번 · 달마다 조금씩 떼어 두면 덜 아픔", ["여행", "차량 정비", "벌금·행정", "수수료", "개인 송금", "파트너", "환전", "해외 송금", "현금 인출", "코인 환전"]),
    ("cut", "줄이기로 한 것", "목표 0", ["도박"]),
    ("business", "부업", "장사 비용 · 부업 수입과 같이 봄", ["부업", "AI 부업"]),
]
GROUP_OF = {c: key for key, _, _, cats in LEDGER_GROUPS for c in cats}
GROUP_KEYS = [g[0] for g in LEDGER_GROUPS]


def group_map(con) -> dict[str, str]:
    """기본 묶음 + 내가 만든·종류를 바꾼 카테고리 (categories 표)."""
    out = dict(GROUP_OF)
    out.update({r["name"]: r["grp"] for r in con.execute("SELECT name, grp FROM categories WHERE hidden = 0")})
    return out


def categories(con, joint_only: bool = False) -> list[dict]:
    """고를 수 있는 지출 카테고리 (지운 것 빼고) · 이 카테고리 거래 수. joint_only = 파트너용, 조인트 거래만 센다."""
    hidden = {r[0] for r in con.execute("SELECT name FROM categories WHERE hidden = 1")}
    custom = {r[0] for r in con.execute("SELECT name FROM categories WHERE hidden = 0")}
    shared = " AND asset_id IN (SELECT id FROM assets WHERE shared = 1)" if joint_only else ""
    counts = dict(con.execute(f"SELECT category, COUNT(*) FROM transactions WHERE kind = 'expense'{shared} GROUP BY category").fetchall())
    groups = group_map(con)
    names = (set(groups) | set(counts)) - hidden
    return sorted(({"name": n, "grp": groups.get(n, "living"), "custom": n in custom and n not in GROUP_OF, "count": counts.get(n, 0)} for n in names),
                  key=lambda c: (GROUP_KEYS.index(c["grp"]) if c["grp"] in GROUP_KEYS else 9, c["name"]))


def save_category(con, name: str, grp: str) -> None:
    name = " ".join(str(name).split())[:30]
    if not name or grp not in GROUP_KEYS:
        raise ValueError("카테고리 이름과 종류(고정·생활·가끔·줄이기·부업)를 정해 주세요.")
    con.execute("INSERT INTO categories (name, grp, hidden) VALUES (?, ?, 0) ON CONFLICT(name) DO UPDATE SET grp = excluded.grp, hidden = 0", (name, grp))
    log(con, "카테고리", None, f"{name} · 종류 {grp}")


def delete_category(con, name: str, move_to: str = "미분류") -> int:
    """지우기: 이 카테고리 거래는 move_to 로 옮기고, 이 카테고리로 보내던 규칙도 move_to 로."""
    if name in ("미분류", move_to):
        raise ValueError("이 카테고리는 지울 수 없어요.")
    moved = con.execute("UPDATE transactions SET category = ?, manual = 1 WHERE category = ?", (move_to, name)).rowcount
    con.execute("UPDATE rules SET category = ? WHERE category = ?", (move_to, name))
    con.execute("INSERT INTO categories (name, grp, hidden) VALUES (?, 'living', 1) ON CONFLICT(name) DO UPDATE SET hidden = 1", (name,))
    log(con, "카테고리 지움", None, f"{name} · 거래 {moved}건 → {move_to}")
    return moved


def _month_add(month: str, n: int) -> str:
    y, m = divmod(int(month[:4]) * 12 + int(month[5:7]) - 1 + n, 12)
    return f"{y:04d}-{m + 1:02d}"


def _days_in(month: str) -> int:
    return ((date.fromisoformat(f"{_month_add(month, 1)}-01")) - date.fromisoformat(f"{month}-01")).days


BILL_NAMES = {  # 반복 결제 표시 이름 (설명이나 카테고리에 이 글자가 있으면)
    "생활비 분담": "생활비 분담 (조인트 계좌)", "youtube": "YouTube Premium", "netflix": "Netflix", "spotify": "Spotify",
    "openai": "ChatGPT", "anthropic": "Claude", "google one": "Google One",
}


def recurring(con, month: str, today: str, scope: str = "me") -> list[dict]:
    """매달 반복되는 결제: 같은 가게 · 비슷한 금액(±30%)끼리 묶어서, 최근 4달 중 2달 이상 나온 것.
    같은 가게라도 금액이 다르면 따로 본다 (예: 같은 보험사 차 $100 / 집 $50, 구독 평소 $20 / 한 번 튄 $90)."""
    lo = f"{_month_add(month, -4)}-01"
    hi = f"{_month_add(month, 1)}-01"
    recent = f"{_month_add(month, -2)}-01"  # 그 뒤로 안 나온 건 해지된 것
    GROUP_OF = group_map(con)
    seen: dict[str, list[list]] = defaultdict(list)
    for t in con.execute(f"SELECT date, amount, description, kind, category FROM {tx_table(scope)} "
                         "WHERE kind IN ('expense', 'debt') AND amount < 0 AND date >= ? AND date < ? ORDER BY date", (lo, hi)):
        if GROUP_OF.get(t["category"]) in ("business", "cut"):
            continue
        text = (t["description"] + " " + t["category"]).lower()
        clusters = seen[next((v for k, v in BILL_NAMES.items() if k in text), merchant_key(t["description"]))]
        home = next((c for c in clusters if abs(t["amount"] - c[-1]["amount"]) <= 0.3 * -c[-1]["amount"]), None)
        home.append(t) if home else clusters.append([t])
    items = []
    for key, txs in ((k, c) for k, cs in seen.items() for c in cs):
        months = defaultdict(list)
        for t in txs:
            months[t["date"][:7]].append(t)
        past = [m for m in months if m < month]
        fixed_cat = GROUP_OF.get(txs[-1]["category"]) == "fixed" or txs[-1]["kind"] == "debt"
        if not fixed_cat or len(past) < 2 or txs[-1]["date"] < recent or max(len(v) for v in months.values()) > 3:
            continue
        # 한 달 금액 = 가장 최근 1회 금액(지금 요금) × 보통 한 달 횟수 (급여 3번 든 달에 생활비 분담이 3배로 잡히지 않게)
        last_paid = [t for m in sorted(past) for t in months[m]][-1]
        counts = sorted(len(months[m]) for m in past)
        per_month = -last_paid["amount"] * counts[len(counts) // 2]
        if per_month < 10:
            continue  # 자판기 같은 잔돈
        days = sorted(int(t["date"][8:]) for t in txs)
        day = days[len(days) // 2]
        paid = months.get(month, [])
        items.append({"name": key, "category": txs[-1]["category"], "day": day,
                      "amount": round(per_month, 2), "paid": round(-sum(t["amount"] for t in paid), 2),
                      "paidDates": [t["date"] for t in paid]})
    return sorted(items, key=lambda i: i["day"])


VERDICTS = {"", "good", "ok", "bad"}


def attach_extras(con, tx: list[dict]) -> None:
    """거래마다 영수증 품목(items)과 사진(receipts)을 붙임."""
    by_id = {t["id"]: t for t in tx}
    for t in tx:
        t.setdefault("items", []), t.setdefault("receipts", [])
    marks = ",".join("?" * len(by_id)) or "''"
    for it in con.execute(f"SELECT id, tx_id, name, amount, verdict FROM tx_items WHERE tx_id IN ({marks}) ORDER BY id", list(by_id)):
        by_id[it["tx_id"]]["items"].append(dict(it))
    for r in con.execute(f"SELECT id, tx_id, file FROM receipts WHERE tx_id IN ({marks}) ORDER BY id", list(by_id)):
        by_id[r["tx_id"]]["receipts"].append({"id": r["id"], "file": r["file"]})


def bank_feed(con, scope: str, since: str) -> dict:
    """Akahu 로 들어온 거래 그대로 (가계부에 어떻게 들어갔는지 같이)."""
    rows = [dict(r) for r in con.execute(
        f"SELECT t.id, t.date, t.amount, t.description, t.kind, t.category, t.note, t.verdict, b.created_at AS imported, "
        f"a.institution || ' ' || a.name AS account FROM {tx_table(scope)} t JOIN batches b ON b.id = t.batch_id JOIN assets a ON a.id = t.asset_id "
        "WHERE t.fingerprint LIKE '%|akahu|%' AND t.date >= ? ORDER BY t.date DESC, t.id DESC LIMIT 300", (since,))]
    for r in rows:
        r["shop"] = merchant_key(r["description"])
    attach_extras(con, rows)
    checked = con.execute("SELECT MAX(created_at) FROM valuations WHERE note = 'Akahu 잔액'").fetchone()[0]
    return {"items": rows, "checked": checked, "since": since}


def review_of(tx: list[dict], groups: dict[str, str]) -> dict:
    """돌아보기: 품목이 있으면 품목별 판정, 없으면 거래 전체 판정. 아까움(bad)은 카테고리별로도 (부업 제외)."""
    out = {"good": 0.0, "bad": 0.0, "unreviewed": 0, "byCategory": defaultdict(float)}
    for t in tx:
        if groups.get(t["category"]) == "business":
            continue
        judged = [(i["verdict"], i["amount"]) for i in t["items"] if i["verdict"]]
        if not judged and t["verdict"]:
            judged = [(t["verdict"], -t["amount"])]
        if not judged:
            out["unreviewed"] += 1
        for verdict, amount in judged:
            if verdict in ("good", "bad"):
                out[verdict] += amount
            if verdict == "bad":
                out["byCategory"][t["category"]] += amount
    return {**{k: round(out[k], 2) for k in ("good", "bad")}, "unreviewed": out["unreviewed"],
            "byCategory": {k: round(v, 2) for k, v in out["byCategory"].items()}}


def save_tx_review(con, tx_id: int, verdict: str | None, items: list | None) -> None:
    if verdict is not None:
        if verdict not in VERDICTS:
            raise ValueError("판정은 잘 씀·그냥·아까움 중에서 골라 주세요.")
        con.execute("UPDATE transactions SET verdict = ? WHERE id = ?", (verdict, tx_id))
    if items is not None:
        con.execute("DELETE FROM tx_items WHERE tx_id = ?", (tx_id,))
        for i in items[:200]:
            name, amount, v = " ".join(str(i.get("name", "")).split())[:60], float(i.get("amount") or 0), str(i.get("verdict") or "")
            if v not in VERDICTS:
                raise ValueError("품목 판정을 확인해 주세요.")
            if name or amount:
                con.execute("INSERT INTO tx_items (tx_id, name, amount, verdict) VALUES (?, ?, ?, ?)", (tx_id, name or "품목", round(amount, 2), v))


def save_goals(con, scope: str, month: str, goals: list[dict]) -> None:
    """다음 달 목표: amount 가 비면 지움."""
    if scope not in ("me", "joint") or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("목표 달을 확인해 주세요.")
    for g in goals:
        category, amount = str(g.get("category", "")).strip()[:40], g.get("amount")
        if amount in (None, ""):
            con.execute("DELETE FROM ledger_goals WHERE scope = ? AND month = ? AND category = ?", (scope, month, category))
        else:
            con.execute("INSERT INTO ledger_goals VALUES (?, ?, ?, ?) ON CONFLICT(scope, month, category) DO UPDATE SET amount = excluded.amount",
                        (scope, month, category, round(max(0.0, float(amount)), 2)))


def inflow_between(con, scope: str, lo: str, hi: str) -> list[dict]:
    """'들어온 돈(넣은 돈)' 거래 — cashflow 와 같은 규칙: 수입 + (조인트는 넣고 뺀 이체). who = 조인트에서 누가."""
    out = []
    for t in con.execute(f"SELECT t.id, t.date, t.amount, t.description, t.kind, t.category, a.institution || ' ' || a.name AS account "
                         f"FROM {tx_table(scope)} t JOIN assets a ON a.id = t.asset_id WHERE t.date BETWEEN ? AND ? "
                         "AND (t.kind = 'income' OR (? = 'joint' AND t.kind = 'transfer')) ORDER BY t.date, t.id", (lo, hi, scope)):
        who = None
        if scope == "joint":
            who = "partner" if t["category"] in (PARTNER_MOVE, PARTNER_CAT) else "me" if t["kind"] == "transfer" else "other"
        out.append({**dict(t), "who": who})
    return out


def joint_spent_by(con, lo: str, hi: str, groups: dict[str, str]) -> dict:
    """조인트 누가 썼나: 카드 끝 4자리로 (카드가 아닌 것 = 렌트·자동이체 같은 같이 쓰는 돈)."""
    spent_by = {"me": 0.0, "partner": 0.0, "shared": 0.0}
    for t in con.execute(f"SELECT amount, description, category FROM {tx_table('joint')} WHERE kind = 'expense' AND date BETWEEN ? AND ?", (lo, hi)):
        if groups.get(t["category"]) == "business":
            continue
        card = JOINT_CARD.search(t["description"])
        spent_by["shared" if not card else "me" if card.group(1) in MY_JOINT_CARDS else "partner"] -= t["amount"]
    return {k: round(v, 2) for k, v in spent_by.items()}


def joint_balance_before(con, day: str) -> float:
    """조인트 계좌들(옛 ASB + ANZ) 합친 잔액, day 시작 시점. = 명세서 첫 줄 잔액에서 거꾸로 구한 처음 잔액 + day 전 모든 거래.
    은행 잔액(Akahu)은 카드 대기 거래까지 빼서 하루 늦은 앱 거래와 안 맞으니 쓰지 않는다."""
    shared = "SELECT id FROM assets WHERE shared = 1"
    first = con.execute(f"SELECT amount, fingerprint FROM transactions WHERE asset_id IN ({shared}) AND fingerprint NOT LIKE '%|akahu|%' "
                        "ORDER BY date, id LIMIT 1").fetchone()
    opening = 0.0
    if first:  # 명세서 지문 = 계좌|날짜|금액|잔액
        try:
            opening = float(first["fingerprint"].rsplit("|", 1)[1]) - first["amount"]
        except (IndexError, ValueError):
            pass
    moved = con.execute(f"SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE asset_id IN ({shared}) AND date < ?", (day,)).fetchone()[0]
    return round(opening + moved, 2)


# 조인트 플랜 (선택 · PORTFOLIO_JOINT_PLAN 에 JSON). 예: 각자 2주 $500 · 조인트에 남은 돈 ≥ $800 이면 반씩 · 비상금 $2,000
# {"since": "2026-01-01", "each": 500, "living": 600, "rent_cat": "주거", "split_at": 800, "emergency": "자산 id", "emergency_target": 2000}
JOINT_PLAN = json.loads(os.getenv("PORTFOLIO_JOINT_PLAN") or "null")


def joint_plan(con, today: str) -> dict:
    P = JOINT_PLAN
    if not P:
        return None
    saved = joint_balance_before(con, _day_add(today, 1)) - joint_balance_before(con, P["since"])
    val = con.execute("SELECT value, as_of FROM valuations WHERE asset_id = ? ORDER BY as_of DESC, id DESC LIMIT 1", (P["emergency"],)).fetchone()
    after = val["as_of"] if val else "0000"
    balance = (val["value"] if val else 0) + con.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE asset_id = ? AND date > ?",
                                                          (P["emergency"], after)).fetchone()[0]
    who = {"me": 0.0, "partner": 0.0}
    for t in con.execute("SELECT amount, category FROM transactions WHERE asset_id = ? AND date >= ? AND amount > 0", (P["emergency"], P["since"])):
        who["partner" if t["category"] == PARTNER_MOVE else "me"] += t["amount"]
    return {**P, "saved": round(saved, 2), "emergencyBalance": round(balance, 2), "emergencyWho": {k: round(v, 2) for k, v in who.items()}}


EARLY_DAYS = 3
_day_add = lambda d, n: (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def ledger_cycles(con, today: str, month: str, scope: str, groups: dict[str, str]) -> list[dict]:
    """이 달에 걸친 급여 주기(급여일 ~ 다음 급여 전날)마다 넣은 돈·쓴 돈 — 맨 위 칸 '급여 주기' 보기용."""
    first, last = f"{month}-01", f"{month}-{_days_in(month):02d}"
    out = []
    for p in cashflow(con, "cycle", today, scope)["periods"]:
        if p["start"] > last or p["end"] < first:
            continue
        by_group = defaultdict(float)
        for c, v in p["expenseBy"].items():
            by_group[groups.get(c, "living")] += v
        tx = [{**dict(r), "shop": merchant_key(r["description"])} for r in con.execute(
            f"SELECT t.id, t.date, t.amount, t.description, t.category, t.note, t.verdict, a.institution || ' ' || a.name AS account "
            f"FROM {tx_table(scope)} t JOIN assets a ON a.id = t.asset_id WHERE t.kind = 'expense' AND t.date BETWEEN ? AND ? ORDER BY t.date, t.id",
            (p["start"], p["end"]))]
        attach_extras(con, tx)
        inflow = inflow_between(con, scope, p["start"], p["end"])
        contrib = spent_by = None
        carry = joint_balance_before(con, p["start"]) if scope == "joint" else None
        if scope == "joint":
            # 파트너가 내 급여일 1~3일 전에 넣은 생활비는 다음 주기 몫
            early = lambda i, nxt: i["who"] == "partner" and i["amount"] > 0 and _day_add(nxt, -EARLY_DAYS) <= i["date"] < nxt
            moved_in = [i for i in inflow_between(con, scope, _day_add(p["start"], -EARLY_DAYS), _day_add(p["start"], -1)) if early(i, p["start"])]
            nxt = _day_add(p["start"], 14) if p["open"] else _day_add(p["end"], 1)  # 진행 중 주기의 end = 오늘이라 다음 급여일로
            moved_out = [i for i in inflow if early(i, nxt)]
            inflow = moved_in + [i for i in inflow if i not in moved_out]
            shift = sum(i["amount"] for i in moved_in) - sum(i["amount"] for i in moved_out)
            p = {**p, "income": round(p["income"] + shift, 2)}
            carry = round(carry - sum(i["amount"] for i in moved_in), 2)
            contrib = {k: round(sum(i["amount"] for i in inflow if i["who"] == k), 2) for k in ("me", "partner", "other")}
            spent_by = joint_spent_by(con, p["start"], p["end"], groups)
        out.append({"start": p["start"], "end": p["end"], "open": p["open"], "income": p["income"],
                    "carry": carry,
                    "spent": round(sum(v for k, v in by_group.items() if k != "business"), 2),
                    "groups": {k: round(v, 2) for k, v in by_group.items()}, "tx": tx, "inflow": inflow, "contrib": contrib, "spentBy": spent_by})
    return sorted(out, key=lambda c: c["start"])


def ledger(con, today: str, month: str | None = None, scope: str = "me") -> dict:
    month = month or today[:7]
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("달은 2026-11 처럼 적어 주세요.")
    GROUP_OF = group_map(con)
    flows = {p["period"]: p for p in cashflow(con, "month", today, scope)["periods"]}
    empty = {"expenseBy": {}, "incomeBy": {}}
    this, last = flows.get(month, empty), flows.get(_month_add(month, -1), empty)
    prev3 = [flows[m] for m in (_month_add(month, -i) for i in (1, 2, 3)) if m in flows]
    budgets = {r["category"]: r["per_cycle"] * CYCLES_PER_MONTH for r in con.execute("SELECT * FROM budgets")}
    goals = dict(con.execute("SELECT category, amount FROM ledger_goals WHERE scope = ? AND month = ?", (scope, month)).fetchall())
    cats = set(this["expenseBy"]) | set(last["expenseBy"]) | {c for p in prev3 for c in p["expenseBy"]} | set(goals)

    groups = []
    for key, name, note, _ in LEDGER_GROUPS:
        rows = []
        for c in sorted(c for c in cats if GROUP_OF.get(c, "living") == key):
            avg = sum(p["expenseBy"].get(c, 0) for p in prev3) / (len(prev3) or 1)
            rows.append({"category": c, "this": this["expenseBy"].get(c, 0), "last": last["expenseBy"].get(c, 0),
                         "avg3": round(avg, 2), "budget": round(budgets[c], 2) if c in budgets else None,
                         "goal": goals.get(c), "regret": 0.0})
        rows.sort(key=lambda r: -max(r["this"], r["avg3"]))
        total = lambda k: round(sum(r[k] for r in rows), 2)
        groups.append({"key": key, "name": name, "note": note, "rows": rows,
                       "this": total("this"), "last": total("last"), "avg3": total("avg3")})
    by_key = {g["key"]: g for g in groups}
    business = by_key["business"]
    business["income"] = round(this["incomeBy"].get("side", 0), 2)
    business["profit"] = round(business["income"] - business["this"], 2)

    # 하루하루 누적 지출 (부업 제외) — 이번 달 vs 지난달
    def daily(m: str) -> list[float]:
        out = [0.0] * _days_in(m)
        for t in con.execute(f"SELECT date, amount, category FROM {tx_table(scope)} WHERE kind = 'expense' AND date LIKE ?", (f"{m}-%",)):
            if GROUP_OF.get(t["category"]) != "business":
                out[int(t["date"][8:]) - 1] -= t["amount"]
        run, acc = 0.0, []
        for v in out:
            run += v
            acc.append(round(run, 2))
        return acc

    fixed_items = recurring(con, month, today, scope)
    spent = round(sum(g["this"] for g in groups if g["key"] != "business"), 2)
    projection = None
    if month == today[:7]:
        day, days = int(today[8:]), _days_in(month)
        living_now = by_key["living"]["this"]
        unpaid = sum(i["amount"] - i["paid"] for i in fixed_items if i["paid"] < 0.9 * i["amount"])  # 아직 안 나간 고정 지출
        projection = round(spent + living_now / day * (days - day) + unpaid, 2)

    # 어디로 나가나: 생활·가끔 지출 가게별 합 (이번 달)
    shops: dict[str, float] = defaultdict(float)
    tx = []  # 이 달 지출 한 건씩 — 화면에서 카테고리별 가게·날짜·달력으로 펼침
    for t in con.execute(f"SELECT id, date, amount, description, category, note, verdict FROM {tx_table(scope)} WHERE kind = 'expense' AND date LIKE ? ORDER BY date", (f"{month}-%",)):
        tx.append({"id": t["id"], "date": t["date"], "amount": t["amount"], "category": t["category"], "description": t["description"],
                   "note": t["note"], "verdict": t["verdict"], "items": [], "shop": merchant_key(t["description"])})
        if GROUP_OF.get(t["category"], "living") in ("living", "occasional"):
            shops[merchant_key(t["description"])] -= t["amount"]
    top = sorted(({"name": k, "amount": round(v, 2)} for k, v in shops.items() if v > 0), key=lambda s: -s["amount"])[:8]
    attach_extras(con, tx)
    review = review_of(tx, GROUP_OF)
    # '들어온 돈(넣은 돈)' 계산 내역 — cashflow 와 같은 규칙: 수입 + (조인트는 넣고 뺀 이체)
    inflow = inflow_between(con, scope, f"{month}-01", f"{month}-31")
    balances = None
    if scope == "joint":  # 남은 돈(이 달 들어온 − 쓴)과 헷갈리지 않게 지금 계좌 잔액도
        balances = [dict(r) for r in con.execute(
            "SELECT a.institution || ' ' || a.name AS name, v.value, v.as_of FROM assets a JOIN valuations v ON v.id = "
            "(SELECT id FROM valuations WHERE asset_id = a.id ORDER BY as_of DESC, id DESC LIMIT 1) WHERE a.shared = 1 AND a.archived = 0")]
    for g in groups:
        for r in g["rows"]:
            r["regret"] = review["byCategory"].get(r["category"], 0.0)

    tips = []
    for g in groups:
        if g["key"] in ("living", "occasional", "cut"):
            for r in g["rows"]:
                if g["key"] == "cut" and r["this"] > 0:
                    tips.append(f"{r['category']} {r['this']:,.0f} — 줄이기로 한 칸이에요")
                elif r["this"] > r["avg3"] * 1.2 and r["this"] - r["avg3"] > 30:
                    tips.append(f"{r['category']} 이번 달 {r['this']:,.0f} · 평소({r['avg3']:,.0f})보다 {r['this'] - r['avg3']:,.0f} 많아요")
    subs = sum(i["amount"] for i in fixed_items if i["category"] == "구독")
    if subs:
        tips.append(f"구독이 한 달 {subs:,.0f} · 1년이면 {subs * 12:,.0f}이에요")

    months_have = sorted(flows)
    history = []  # 최근 6달 종류별 지출 + 수입 (막대 그래프)
    for m in (_month_add(month, -i) for i in range(5, -1, -1)):
        p = flows.get(m, empty)
        sums = defaultdict(float)
        for c, v in p["expenseBy"].items():
            sums[GROUP_OF.get(c, "living")] += v
        history.append({"month": m, "income": round(p.get("income", 0), 2), **{k: round(sums[k], 2) for k, *_ in LEDGER_GROUPS}})
    contrib = spent_by = None
    if scope == "joint":
        # 누가 넣었나: 내 계좌와 오간 돈(넣은 것 − 도로 뺀 것) · 파트너 · 그 밖
        contrib = {"me": 0.0, "partner": 0.0, "other": 0.0}
        for t in con.execute(f"SELECT amount, kind, category FROM {tx_table('joint')} WHERE date LIKE ?", (f"{month}-%",)):
            if t["kind"] == "transfer":
                contrib["partner" if t["category"] == PARTNER_MOVE else "me"] += t["amount"]
            elif t["amount"] > 0:
                contrib["partner" if t["category"] == PARTNER_CAT else "other"] += t["amount"]
        contrib = {k: round(v, 2) for k, v in contrib.items()}
        # 누가 썼나: 카드 끝 4자리로 (카드가 아닌 것 = 렌트·자동이체 같은 같이 쓰는 돈)
        spent_by = joint_spent_by(con, f"{month}-01", f"{month}-31", GROUP_OF)
    return {"cycles": ledger_cycles(con, today, month, scope, GROUP_OF),
            "carry": joint_balance_before(con, f"{month}-01") if scope == "joint" else None,"scope": scope, "contrib": contrib, "spentBy": spent_by, "history": history, "month": month, "prev": _month_add(month, -1), "next": _month_add(month, 1) if month < today[:7] else None,
            "first": months_have[0] if months_have else month,
            "spent": spent, "lastSpent": round(sum(g["last"] for g in groups if g["key"] != "business"), 2),
            "projection": projection, "income": this.get("income", 0), "groups": groups, "fixedItems": fixed_items,
            "daily": daily(month), "dailyLast": daily(_month_add(month, -1)), "top": top, "tips": tips, "tx": tx, "review": review, "inflow": inflow, "balances": balances,
            "missing": this.get("missing", []), "plan": joint_plan(con, today) if scope == "joint" else None}


# ---------- 주간 저축 챌린지 ----------

def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def challenge(con, today: str) -> dict | None:
    """급여 주기(2주)마다 '모은 돈' = 저축 통장이 늘어난 만큼 + 투자 계좌로 보낸 돈.
    목표(주 금액 × 2) 이상이면 클리어. 급여가 2주마다라 2주 단위로 봐야 매주 들쭉날쭉하지 않다.
    저축 통장에서 송금·꺼내 쓴 돈은 빠지지만, 할부(빚 갚기)는 빼지 않는다 — 빚이 줄어든 것도 재산이 는 것.
    저축 통장 → 투자 계좌는 양쪽이 상쇄돼 두 번 세지 않는다. start 는 급여일로 둔다."""
    row = con.execute("SELECT * FROM challenges ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None
    accounts = json.loads(row["accounts"] or "[]")
    marks = ",".join("?" * len(accounts)) or "''"
    names = [f"{r['institution']} {r['name']}" for r in con.execute(f"SELECT institution, name FROM assets WHERE id IN ({marks})", accounts)]
    data_until = con.execute("SELECT MIN(hi) FROM (SELECT MAX(date_to) hi FROM batches b JOIN assets s ON s.id = b.asset_id "
                             "WHERE b.undone = 0 AND s.archived = 0 GROUP BY b.asset_id)").fetchone()[0] or "0000"
    start, now = date.fromisoformat(row["start"]), date.fromisoformat(today)
    target = row["weekly"] * 2
    weeks, total, streak, best, run = [], 0.0, 0, 0, 0
    w = start
    while w <= now:
        end = w + timedelta(days=13)
        span = (w.isoformat(), end.isoformat())
        saved = -(con.execute("SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE kind = 'saving' AND date BETWEEN ? AND ?", span).fetchone()[0])
        saved += con.execute(f"SELECT COALESCE(SUM(amount), 0) FROM transactions WHERE asset_id IN ({marks}) AND kind != 'debt' "
                             "AND date BETWEEN ? AND ?", (*accounts, *span)).fetchone()[0]
        total += saved
        if saved >= target:
            status = "clear"
        elif end >= now:
            status = "now"
        elif end.isoformat() > data_until:
            status = "wait"  # 은행 파일이 아직 이 주를 다 덮지 않음
        else:
            status = "miss"
        if status == "clear":
            run += 1
            best = max(best, run)
        elif status == "miss":
            run = 0
        weeks.append({"start": w.isoformat(), "end": min(end, now).isoformat(), "saved": round(saved, 2), "status": status})
        w += timedelta(days=14)
    streak = run
    clears = sum(1 for x in weeks if x["status"] == "clear")
    level = 1 + int(max(total, 0) // 1000)
    badges = [  # 연속은 2주 단위 → 주로 바꿔 부름
        ("첫 클리어", clears >= 1), ("4주 연속", best >= 2), ("12주 연속", best >= 6), ("26주 연속", best >= 13), ("52주 연속", best >= 26),
        ("누적 1,000", total >= 1000), ("누적 5,000", total >= 5000), ("누적 10,000", total >= 10000), ("누적 25,000", total >= 25000),
    ]
    return {"id": row["id"], "name": row["name"], "weekly": row["weekly"], "target": target, "start": row["start"], "weeks": weeks,
            "total": round(total, 2), "clears": clears, "streak": streak, "best": best, "level": level,
            "nextLevel": level * 1000, "badges": [{"name": n, "got": g} for n, g in badges], "dataUntil": data_until,
            "accounts": accounts, "accountNames": names}


def save_challenge(con, data: dict, today: str) -> int:
    weekly = float(data.get("weekly") or 0)
    if weekly <= 0:
        raise ValueError("한 주에 모을 금액을 적어 주세요.")
    name = str(data.get("name") or "주간 저축 챌린지").strip()[:60]
    prev = con.execute("SELECT accounts FROM challenges ORDER BY id DESC LIMIT 1").fetchone()
    accounts = data.get("accounts", json.loads(prev[0]) if prev else [])  # 안 보내면 지난번 저축 통장 그대로
    known = {r[0] for r in con.execute("SELECT id FROM assets")}
    accounts = [str(a) for a in accounts if str(a) in known]
    payday = con.execute("SELECT MAX(date) FROM transactions WHERE kind = 'income' AND category = '급여' AND date <= ?", (today,)).fetchone()[0]
    start = str(data.get("start") or payday or today)[:10]  # 2주 칸이 급여일에 맞춰지게
    return con.execute("INSERT INTO challenges (name, weekly, start, accounts) VALUES (?, ?, ?, ?)",
                       (name, weekly, start, json.dumps(accounts))).lastrowid
