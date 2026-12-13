"""설계 §8 — 이게 통과해야 저축률 숫자를 믿을 수 있다. 실행: python -m pytest server/test_finance.py"""
import pytest

from server import db, finance

# 예시 사용자 설정 — 실제 앱에선 .env (PORTFOLIO_MY_CARDS · PORTFOLIO_JOINT_PLAN) 와 내가 만든 분류 규칙
TEST_RULES = [("ACME PAYROLL", "income", "급여"), ("Mr A Smith", "transfer", None), ("Fundco", "saving", "Fundco"),
              ("Car Financial", "debt", "할부"), ("0555555", "expense", "생활비 분담")]


@pytest.fixture(autouse=True)
def example_user(monkeypatch):
    monkeypatch.setattr(db, "DEFAULT_RULES", db.DEFAULT_RULES + TEST_RULES)
    monkeypatch.setattr(finance, "MY_JOINT_CARDS", {"2222"})
    monkeypatch.setattr(finance, "JOINT_PLAN", {"since": "2026-11-28", "each": 800, "living": 800, "rent_cat": "주거",
                                                "split_at": 1000, "emergency": "acct-12-3456-0999999-0", "emergency_target": 1000})

ASB = """Created date / time : 18 November 2026 / 13:36:12
Bank 12; Branch 3456; Account 0123456-00 (Everyday)
From date 20261029
To date 20261111
Avail Bal : 0.00 as of 20261111
Ledger Balance : 0.00 as of 20261111
Date,Unique Id,Tran Type,Cheque Number,Payee,Memo,Amount

2026/10/29,2026102901,D/C,,"D/C FROM ACME PAYROLL","NOTPROVIDED",2000.00
2026/10/29,2026102902,TFR OUT,,"MB TRANSFER","TO 12-3456- 0555555-00",-1000.00
2026/10/29,2026102903,TFR OUT,,"MB TRANSFER","TO CARD 1111  THANK YOU",-500.00
2026/10/29,2026102904,BILLPAY,,"PMT TO FC01-0123-0456789-01","BILL PAYMENT TO alex",-500.00
"""
CARD = """Created date / time : 18 November 2026 / 13:36:24
Card Number XXXX-XXXX-XXXX-1111 (Visa Light)
From date 20261029
To date 20261111
Date Processed,Date of Transaction,Unique Id,Tran Type,Reference,Description,Amount

2026/10/30,2026/10/29,2026103001,DEBIT,1111,"CORNER MALL AUCKLAND",120.00
2026/10/30,2026/10/29,2026103002,DEBIT,1111,"CORNER MALL AUCKLAND",120.00
2026/10/31,2026/10/31,2026103101,CREDIT,1111,"PAYMENT RECEIVED THANK YOU",-500.00
2026/11/01,2026/11/01,2026110101,CREDIT,1111,"CORNER MALL AUCKLAND",-20.00
"""
ANZ_NAME = "01-0123-0456789-01_Transactions_2026-10-29_2026-11-11.csv"
ANZ = """Type,Details,Particulars,Code,Reference,Amount,Date,ForeignCurrencyAmount,ConversionCharge
Payment,Fundco P2P Lending,Alexsmith,02000000000,Ref123,-300.00,02/11/2026,,
Direct Credit,Mr A Smith,Alex Smith,,,500.00,30/10/2026,,
"""


def setup(tmp_path):
    con = db.connect(tmp_path / "t.db")
    for a in [dict(id="asb", group="cash", institution="ASB", name="Everyday"),
              dict(id="card", group="debt", institution="ASB", name="Visa"),
              dict(id="anz", group="cash", institution="ANZ", name="-01"),
              dict(id="sq", group="income", institution="Fundco", name="Fund")]:
        finance.save_asset(con, a, "2026-11-18")
    return con


def load_all(con):
    finance.commit_file(con, "Export1.csv", ASB, "asb", None, "2026-11-18")
    finance.commit_file(con, "Export2.csv", CARD, "card", None, "2026-11-18")
    finance.commit_file(con, ANZ_NAME, ANZ, "anz", None, "2026-11-18")


def test_savings_rate(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    [cycle] = finance.cashflow(con, "cycle", "2026-11-11")["periods"]
    # 수입 2000 (급여) · 지출 = 조인트 1000 + 카드 120×2 − 환불 20 = 1220 · 카드대금·ASB→ANZ·Fundco 은 지출 아님
    assert cycle["income"] == 2000
    assert cycle["expense"] == 1220
    assert cycle["saved"] == 780
    assert cycle["rate"] == 0.39
    assert cycle["movedToInvest"] == 300
    assert cycle["expenseBy"]["생활비 분담"] == 1000


def test_same_file_twice_adds_nothing(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    again = finance.preview_file(con, "Export2.csv", CARD)
    assert again["new"] == 0 and again["duplicate"] == 4  # 같은 날 같은 가게 120 두 번도 둘 다 살아 있었음


def test_transfers_pair_up(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    assert finance.unpaired_transfers(con) == []  # ASB→카드 500, ASB→ANZ 500 모두 짝


def test_undo_removes_only_that_upload(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    batch = con.execute("SELECT id FROM batches WHERE asset_id = 'card'").fetchone()[0]
    assert finance.undo_batch(con, batch) == 4
    assert con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 6


def test_balance_check_catches_missing_rows(tmp_path):
    con = setup(tmp_path)
    finance.commit_file(con, "Export1.csv", ASB, "asb", None, "2026-11-18")  # 11/11 잔액 0
    later = ASB.replace("20261111", "20261118").replace("Ledger Balance : 0.00", "Ledger Balance : 50.00")
    later += '2026/11/12,2026111201,D/C,,"D/C FROM ACME PAYROLL","NOTPROVIDED",100.00\n'
    result = finance.commit_file(con, "Export3.csv", later, "asb", None, "2026-11-18")
    assert result["check"] == {"from": "2026-11-11", "expected": 100.0, "actual": 50.0, "ok": False}


def test_api_round_trip(tmp_path, monkeypatch):
    """로그인한 상태로 자산 저장 → 파일 미리보기 → 저장 → 현금흐름까지 HTTP 로 한 바퀴."""
    import base64
    from fastapi.testclient import TestClient
    from server import app as web

    secret = bytes(range(48))
    monkeypatch.setenv("PORTFOLIO_OWNER_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(secret).decode().rstrip("="))
    monkeypatch.setattr(web, "_db", db.connect(tmp_path / "api.db"))
    with TestClient(web.app, base_url="https://testserver") as client:
        client.cookies.set(web.COOKIE_NAME, web.make_session("me", secret))
        assert client.post("/api/assets", json=dict(id="asb", group="cash", institution="ASB", name="Everyday", value=0)).status_code == 200
        preview = client.post("/api/import/preview", json={"files": [{"name": "Export1.csv", "text": ASB}]}).json()["files"][0]
        assert preview["assetId"] == None and preview["new"] == 4  # 아직 계좌번호 연결 전
        saved = client.post("/api/import/commit", json={"files": [{"name": "Export1.csv", "text": ASB, "assetId": "asb"}]})
        assert saved.json()["results"][0]["new"] == 4
        flow = client.get("/api/cashflow").json()["periods"][0]
        assert flow["income"] == 2000
        bad = client.post("/api/assets/asb/valuation", json={"value": -1})
        assert bad.status_code == 400 and "0 이상" in bad.json()["error"]
        assets = client.get("/api/assets").json()["assets"]
        assert assets[0]["number"] == "12-3456-0123456-0" and assets[0]["value"] == 0


def test_commit_without_choosing_creates_account_once(tmp_path):
    con = db.connect(tmp_path / "n.db")
    first = finance.commit_file(con, ANZ_NAME, ANZ, "__new__", None, "2026-11-18")
    again = finance.commit_file(con, ANZ_NAME, ANZ, None, None, "2026-11-18")
    accounts = con.execute("SELECT id, grp, number FROM assets").fetchall()
    assert [tuple(a) for a in accounts] == [("acct-01-0123-0456789-1", "cash", "01-0123-0456789-1")]
    assert first["new"] == 2 and again["new"] == 0
    assert finance.list_assets(con)["assets"][0]["value"] == 0  # 잔액 기록 없음 → 순자산 그대로


def test_reminders_after_two_weeks(tmp_path):
    con = setup(tmp_path)
    load_all(con)  # 파일 기간은 11/11 까지
    assert finance.reminders(con, "2026-11-20") == []
    due = finance.reminders(con, "2026-11-25")
    assert {d["title"] for d in due} == {"ASB Everyday 거래내역", "ASB Visa 거래내역", "ANZ -01 거래내역"}
    assert due[0]["detail"].startswith("2026-11-12 부터")


def test_extra_pay_days_do_not_split_cycle(tmp_path):
    con = setup(tmp_path)
    extra = ASB.replace("20261111", "20261118") + '2026/11/03,2026110301,D/C,,"D/C FROM ACME PAYROLL","NOTPROVIDED",100.00\n'
    finance.commit_file(con, "Export1.csv", extra, "asb", None, "2026-11-18")
    [cycle] = finance.cashflow(con, "cycle", "2026-11-11")["periods"]
    assert cycle["income"] == 2100 and cycle["salaryCount"] == 2


def test_backup_download_is_a_full_copy(tmp_path, monkeypatch):
    import base64, sqlite3
    from fastapi.testclient import TestClient
    from server import app as web

    secret = bytes(range(48))
    monkeypatch.setenv("PORTFOLIO_OWNER_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(secret).decode().rstrip("="))
    monkeypatch.setattr(web.finance_db, "DB_PATH", tmp_path / "live.db")
    con = setup(tmp_path)
    load_all(con)
    con.commit()
    monkeypatch.setattr(web, "_db", con)
    with TestClient(web.app, base_url="https://testserver") as client:
        client.cookies.set(web.COOKIE_NAME, web.make_session("me", secret))
        for _ in range(12):
            response = client.get("/api/backup")
        assert response.status_code == 200 and "attachment" in response.headers["content-disposition"]
    restored = tmp_path / "restored.db"
    restored.write_bytes(response.content)
    copy = sqlite3.connect(restored)
    assert copy.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 10
    assert len(list((tmp_path / "backups").glob("*.db"))) <= 10


def test_merchant_key_groups_same_shop_across_banks():
    k = finance.merchant_key
    assert k("DEBIT CORNER MALL AUCKLAND") == k("Visa Purchase 4000-****-****-4444  Df Corner Mall") == "corner mall"
    assert k("Eft-Pos Sunny Day Bakery 4000******** 4444   C 261101120000") == "sunny day bakery"
    assert k("DEBIT SKY AIRLINES  1234567890123 WWW.SKYAIR") == "sky airlines"
    assert k("Payment Jordan Taylor") == "jordan taylor"


def test_group_rule_classifies_all_matches(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    groups = finance.unclassified_groups(con)
    nh = next(g for g in groups["groups"] if g["key"] == "corner mall")
    assert nh["count"] == 3 and nh["total"] == -220
    assert finance.add_rule(con, nh["key"], "expense", "장보기") == 3
    assert all(g["key"] != "corner mall" for g in finance.unclassified_groups(con)["groups"])
    with pytest.raises(ValueError):  # 'transfer' 같은 흔한 말로 급여·이체를 통째로 바꾸지 못하게
        finance.add_rule(con, "Transfer", "income", "신용카드 대금")


def test_budget_log_and_ledger_and_challenge(tmp_path):
    con = setup(tmp_path)
    load_all(con)
    finance.save_budget(con, "외식", 80)
    finance.save_budget(con, "외식", 80)  # 같은 값 → 기록 안 함
    finance.save_budget(con, "외식", 100)
    assert [(r["old"], r["new"]) for r in con.execute("SELECT * FROM budget_log")] == [(None, 80), (80, 100)]
    month = con.execute("SELECT MAX(date) FROM transactions").fetchone()[0][:7]
    led = finance.ledger(con, f"{month}-28", month)
    assert {g["key"] for g in led["groups"]} == {"fixed", "living", "occasional", "cut", "business"}
    assert abs(led["spent"] - sum(g["this"] for g in led["groups"] if g["key"] != "business")) < 0.01
    with pytest.raises(ValueError):
        finance.ledger(con, "2026-11-18", "2026-13")
    finance.save_challenge(con, {"weekly": 100, "start": f"{month}-01"}, f"{month}-28")
    ch = finance.challenge(con, f"{month}-28")
    assert ch["weekly"] == 100 and ch["weeks"] and ch["weeks"][-1]["status"] in {"now", "clear"}
    assert ch["streak"] <= ch["best"] and ch["level"] == 1 + int(ch["total"] // 1000)
    # 저축 통장을 지정하면 그 계좌의 한 주 증감이 더해진다
    acct = con.execute("SELECT asset_id, date, SUM(amount) FROM transactions GROUP BY asset_id ORDER BY 3 DESC LIMIT 1").fetchone()
    finance.save_challenge(con, {"weekly": 100, "start": acct[1], "accounts": [acct[0], "없는-계좌"]}, f"{month}-28")
    ch2 = finance.challenge(con, f"{month}-28")
    assert ch2["accounts"] == [acct[0]] and ch2["accountNames"]
    finance.save_challenge(con, {"weekly": 120}, f"{month}-28")  # 계좌를 안 보내면 지난번 것 그대로
    assert finance.challenge(con, f"{month}-28")["accounts"] == [acct[0]]


def test_goal_math():
    assert finance.months_to_goal(0, 1000, 100) == 10
    assert finance.months_to_goal(1200, 1000, 0) == 0
    assert finance.months_to_goal(0, 1000, 0) is None
    assert finance.future_value(0, 500, 0, 5) == 30000
    assert 34000 < finance.future_value(0, 500, 6, 5) < 35000  # 연 6% 면 약 34,885


def test_plan_averages_and_budget(tmp_path):
    con = setup(tmp_path)
    later = ASB.replace("20261111", "20261125") + '2026/11/12,2026111201,D/C,,"D/C FROM ACME PAYROLL","NOTPROVIDED",2000.00\n'
    finance.commit_file(con, "Export1.csv", later, "asb", None, "2026-11-25")
    finance.save_budget(con, "생활비 분담", 900)
    finance.save_goal(con, {"name": "비상자금", "months": 6, "asset_ids": ["asb"], "monthly": 500})
    p = finance.plan(con, "2026-11-20")
    assert p["cycles"] == 1 and p["perCycle"]["saved"] == 500  # 2000 − 조인트 1000 − (ANZ 파일이 없어 미분류로 남은) 500
    joint = next(c for c in p["categories"] if c["category"] == "생활비 분담")
    assert joint == {"category": "생활비 분담", "avgPerCycle": 1000, "budget": 900, "thisCycle": 0}
    assert p["goals"][0]["months"] == 6 and p["goals"][0]["asset_ids"] == ["asb"]


def test_read_token_allows_only_get_api(tmp_path, monkeypatch):
    import base64
    from fastapi.testclient import TestClient
    from server import app as web

    monkeypatch.setenv("PORTFOLIO_OWNER_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(bytes(range(48))).decode().rstrip("="))
    monkeypatch.setenv("PORTFOLIO_READ_TOKEN", "r" * 40)
    monkeypatch.setattr(web, "_db", db.connect(tmp_path / "t.db"))
    good = {"Authorization": "Bearer " + "r" * 40}
    with TestClient(web.app, base_url="https://testserver") as client:
        assert client.get("/api/assets", headers=good).status_code == 200
        assert client.get("/api/assets", headers={"Authorization": "Bearer wrong"}, follow_redirects=False).status_code == 303
        assert client.post("/api/assets", headers=good, json={}, follow_redirects=False).status_code == 303  # 쓰기 불가
        assert client.get("/api/backup", headers=good, follow_redirects=False).status_code == 303  # DB 파일 불가
        assert client.get("/", headers=good, follow_redirects=False).status_code == 303  # 화면도 불가


def test_loan_interest_matches_statement(tmp_path):
    """할부 명세서 예시: 2026-08-27 잔액 5,000 · 10% · 매달 400 납부 (가짜 숫자)."""
    con = setup(tmp_path)
    con.execute("INSERT INTO loans VALUES ('할부', 10, '2026-08-27', 5000)")
    rows = "".join(f"Direct Debit,Car Financial Servic,Car Finance1,12345Payment,,-400,09/{m:02d}/2026,,\n" for m in (7, 8, 9))
    name = "01-0123-0456789-03_Transactions_2026-07-01_2026-09-30.csv"
    finance.commit_file(con, name, "Type,Details,Particulars,Code,Reference,Amount,Date,ForeignCurrencyAmount,ConversionCharge\n" + rows, None, None, "2026-11-18")
    interest = sorted(finance.loan_interest(con).values())
    assert interest == [41.67, 44.63, 47.57]  # 9/9 는 계산값 (8/27 잔액 × 월이율)
    month = {p["period"]: p for p in finance.cashflow(con, "month", "2026-11-18")["periods"]}["2026-08"]
    assert month["expenseBy"]["할부 이자"] == 44.63 and month["debtRepaid"] == 355.37


def test_stock_invested_carries_forward(tmp_path):
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "stk-x", "group": "growth", "institution": "Broker", "name": "X"}, "2026-11-19")
    finance.add_valuation(con, "stk-x", "2026-11-19", 1000, invested=1000, ref=1300.0)
    finance.add_valuation(con, "stk-x", "2026-11-20", 1100)  # 금액만 고침 → 넣은 돈 그대로
    x = next(a for a in finance.list_assets(con)["assets"] if a["id"] == "stk-x")
    assert (x["value"], x["invested"], x["ref"]) == (1100, 1000, None)
    assert [h["invested"] for h in x["history"]] == [1000, 1000]


def test_akahu_sync_skips_csv_days_and_is_idempotent(tmp_path):
    from server import akahu
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    finance.save_asset(con, {"id": "go", "group": "cash", "institution": "ANZ", "name": "Go", "number": "01-0123-0456789-0"}, "2026-11-19")
    finance.save_asset(con, {"id": "visa", "group": "debt", "institution": "ASB", "name": "Visa", "number": "card-1111"}, "2026-11-19")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'make', 'x.csv', 1, 0, '2026-11-01', '2026-11-18')")
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES ('make', '2026-11-17', -5, 'CSV 글자', 'expense', '미분류', 1, 'csv1')")
    accounts = [{"_id": "a1", "name": "Big Saver", "formatted_account": "01-0123-0456789-03", "balance": {"current": 900.5}},
                {"_id": "a2", "name": "Go 1", "formatted_account": "01-0123-0456789-00", "balance": {"current": 250}},
                {"_id": "a3", "name": "Visa Light", "type": "CREDITCARD", "formatted_account": "xxxx-xxxx-xxxx-1111", "balance": {"current": -300}},
                {"_id": "a4", "name": "Other", "formatted_account": "01-0001-0000001-00"}]
    txs = [{"_id": "t0", "_account": "a1", "date": "2026-11-18T05:00:00Z", "amount": -5, "description": "CSV 에 이미 있음"},
           {"_id": "t1", "_account": "a1", "date": "2026-11-18T12:00:00Z", "amount": -250, "description": "TRANSFER",
            "meta": {"other_account": "01-0123-0456789-00"}},  # NZ 11-19 · 내 계좌(00)로 이동
           {"_id": "t2", "_account": "a2", "date": "2026-11-19T01:00:00Z", "amount": -12.5, "description": "COFFEE"},
           {"_id": "t3", "_account": "a1", "date": "2026-11-15T01:00:00Z", "amount": -1630, "description": "ELECTRONICS STORE"}]  # 늦게 확정 → CSV 에 없음
    first = akahu.sync(con, "2026-11-19", accounts, txs)
    again = akahu.sync(con, "2026-11-19", accounts, txs)
    got = {r["description"]: (r["date"], r["kind"]) for r in con.execute("SELECT * FROM transactions")}
    assert got == {"CSV 글자": ("2026-11-17", "expense"), "TRANSFER 01-0123-0456789-00": ("2026-11-19", "transfer"),
                   "COFFEE": ("2026-11-19", "expense"), "ELECTRONICS STORE": ("2026-11-15", "expense")}
    assert [r.get("new") for r in first["accounts"]] == [None, 2, 1, 0] and all(not r.get("new") for r in again["accounts"])
    values = {a["id"]: a["value"] for a in finance.list_assets(con)["assets"]}
    assert values == {"make": 900.5, "go": 250, "visa": 300}


def test_joint_account_is_its_own_ledger(tmp_path):
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    finance.save_asset(con, {"id": "joint", "group": "cash", "institution": "ANZ", "name": "Joint", "number": "01-0456-0987654-0"}, "2026-11-19")
    con.execute("UPDATE assets SET shared = 1 WHERE id = 'joint'")
    finance.add_rule(con, "0987654", "expense", "생활비 분담")
    finance.add_rule(con, "MS J DOE", "auto", "파트너")
    finance.add_rule(con, "COUNTDOWN", "expense", "장보기")
    finance.add_rule(con, "0777777", "auto", "파트너 송금")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'make', 'x', 0, 0, '2026-11-01', '2026-11-25')")
    rules, own = finance.load_rules(con), finance.own_accounts(con)
    rows = [("make", -1000, "To: 01-0456-0987654-00 Transfer", "01-0123-0456789-3"),   # 나 → 조인트 = 내 지출(생활비 분담)
            ("joint", 1000, "From: 01-0123-0456789-03 Transfer", "01-0456-0987654-0"),  # 조인트 쪽 = 내가 넣은 돈
            ("joint", 800, "MS J DOE", "01-0456-0987654-0"),
            ("joint", -150, "COUNTDOWN AUCKLAND", "01-0456-0987654-0"),                 # 카드 아님 = 같이
            ("joint", -40, "Card 2222         Auckland Bubble Tea", "01-0456-0987654-0"),   # ASB 내 카드
            ("joint", -30, "Corner Cafe Card number: 4000 **** **** 3333", "01-0456-0987654-0"),  # ANZ 파트너 카드
            ("joint", -200, "MB Transfer To 01-0123-0456789-03", "01-0456-0987654-0"),    # 내가 도로 뺌
            ("joint", -300, "To 12-3456- 0777777-00", "01-0456-0987654-0"),               # 파트너 계좌로 = 파트너 가 뺌 (쓴 돈 아님)
            ("joint", 100, "Ex 12-3456- 0777777-00", "01-0456-0987654-0")]                # 파트너 계좌에서 = 파트너 가 넣음
    for i, (asset, amount, text, key) in enumerate(rows):
        kind, cat = finance.classify(text, amount, rules, own, key)
        con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                    "VALUES (?, '2026-11-20', ?, ?, ?, ?, 1, ?)", (asset, amount, text, kind, cat, f"f{i}"))
    me, joint = finance.ledger(con, "2026-11-25"), finance.ledger(con, "2026-11-25", scope="joint")
    spent = lambda L: {r["category"]: r["this"] for g in L["groups"] for r in g["rows"]}
    assert spent(me) == {"생활비 분담": 1000} and me["income"] == 0       # 조인트 장보기·파트너 입금은 안 섞임
    assert spent(joint) == {"장보기": 150, "미분류": 70}
    assert joint["contrib"] == {"me": 800, "partner": 600, "other": 0}
    assert joint["spentBy"] == {"me": 40, "partner": 30, "shared": 150}
    assert joint["income"] == 1400  # 조인트 들어온 돈 = 내가 넣은 순액 800 + 파트너 800 − 파트너 계좌로 뺀 순액 200
    assert sum(i["amount"] for i in joint["inflow"]) == joint["income"]  # 계산 내역 목록 = 화면 숫자
    who = {k: sum(i["amount"] for i in joint["inflow"] if i["who"] == k) for k in ("me", "partner")}
    assert who == {"me": joint["contrib"]["me"], "partner": joint["contrib"]["partner"]}
    assert sum(-t["amount"] for t in joint["tx"]) == joint["spent"]
    # 급여 주기 보기: 조인트는 내 급여일로 끊음 · 이 달 거래가 다 한 주기 안이면 달 숫자와 같아야
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES ('make', '2026-11-12', 3000, 'PAY', 'income', '급여', 1, 'pay1')")
    cycles = finance.ledger(con, "2026-11-25", scope="joint")["cycles"]
    assert [(c["start"], c["income"], c["spent"]) for c in cycles] == [("2026-11-12", 1400, 220)]
    assert cycles[0]["contrib"] == {"me": 800, "partner": 600, "other": 0}
    # 이월 = 기간 시작 잔액. 명세서 지문(…|잔액)이 있으면 그 첫 줄에서 처음 잔액을 거꾸로 구함
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES ('joint', '2026-10-01', -10, 'OLD', 'expense', '외식', 1, '12-3456-0555555-0|2026-10-01|-10.00|90.00')")
    assert finance.joint_balance_before(con, "2026-10-01") == 100       # 첫 줄 전 = 90 + 10
    assert finance.ledger(con, "2026-11-25", scope="joint")["cycles"][0]["carry"] == 90  # 11-12 전: 100 − 10
    assert finance.joint_balance_before(con, "2026-11-21") == 90 + 1400 - 220  # 이월 + 넣은 돈 − 쓴 돈 = 지금 잔액
    # 파트너 가 내 급여일(11-26) 하루 전에 넣은 생활비 = 다음 주기 몫 · 이월에서 빠지고 넣은 돈으로 (합은 그대로)
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES ('make', '2026-11-26', 3000, 'PAY', 'income', '급여', 1, 'pay2')")
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES ('joint', '2026-11-25', 1000, 'Ex 12-3456- 0777777-00', 'income', '파트너 송금', 1, 'early')")
    old, new = finance.ledger(con, "2026-11-30", month="2026-11", scope="joint")["cycles"]
    assert (old["income"], new["income"]) == (1400, 1000) and new["contrib"]["partner"] == 1000
    assert new["carry"] == 90 + 1400 - 220 and new["carry"] + new["income"] == finance.joint_balance_before(con, "2026-11-26")


def test_custom_category_joins_its_group_and_delete_moves_rows(tmp_path):
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'make', 'x', 0, 0, '2026-11-01', '2026-11-25')")
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint, manual) "
                "VALUES ('make', '2026-11-20', -6, 'COFFEE', 'expense', '커피', 1, 'c1', 1)")  # 손으로 고친 것 = 규칙 다시 걸어도 그대로
    finance.add_rule(con, "COFFEE CLUB", "expense", "커피")
    finance.save_category(con, "커피", "cut")
    group = lambda: next(g["key"] for g in finance.ledger(con, "2026-11-25")["groups"] if any(r["category"] == "커피" and r["this"] for r in g["rows"]))
    assert group() == "cut"
    assert any(c["name"] == "커피" and c["custom"] for c in finance.categories(con))
    assert finance.delete_category(con, "커피", "외식") == 1
    assert "커피" not in {c["name"] for c in finance.categories(con)}
    assert con.execute("SELECT category FROM transactions").fetchone()[0] == "외식"
    assert con.execute("SELECT category FROM rules WHERE pattern = 'COFFEE CLUB'").fetchone()[0] == "외식"
    with pytest.raises(ValueError):
        finance.delete_category(con, "미분류")


def test_receipt_items_review_and_next_month_goal(tmp_path):
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'make', 'x', 0, 0, '2026-11-01', '2026-11-25')")
    for i, (amount, cat) in enumerate([(-100, "장보기"), (-30, "외식"), (-20, "외식")]):
        con.execute("INSERT INTO transactions (id, asset_id, date, amount, description, kind, category, batch_id, fingerprint, manual) "
                    "VALUES (?, 'make', '2026-11-20', ?, 'X', 'expense', ?, 1, ?, 1)", (i + 1, amount, cat, f"r{i}"))
    finance.save_tx_review(con, 1, None, [{"name": "우유", "amount": 4, "verdict": "good"}, {"name": "과자", "amount": 25, "verdict": "bad"}, {"name": "", "amount": 0}])
    finance.save_tx_review(con, 2, "bad", None)
    finance.save_goals(con, "me", "2026-11", [{"category": "외식", "amount": 20}])
    L = finance.ledger(con, "2026-11-25")
    assert L["review"] == {"good": 4, "bad": 55, "unreviewed": 1, "byCategory": {"장보기": 25, "외식": 30}}
    row = next(r for g in L["groups"] for r in g["rows"] if r["category"] == "외식")
    assert row["goal"] == 20 and row["regret"] == 30
    assert len(next(t for t in L["tx"] if t["id"] == 1)["items"]) == 2  # 빈 줄은 안 들어감
    assert finance.ledger(con, "2026-11-25", scope="joint")["groups"][1]["rows"] == []  # 목표는 가계부(scope)마다 따로
    finance.save_goals(con, "me", "2026-11", [{"category": "외식", "amount": ""}])
    assert con.execute("SELECT COUNT(*) FROM ledger_goals").fetchone()[0] == 0
    with pytest.raises(ValueError):
        finance.save_tx_review(con, 3, "great", None)


def test_bank_feed_and_receipt_photos(tmp_path, monkeypatch):
    import base64
    from server import receipts
    monkeypatch.setattr(receipts, "DIR", tmp_path / "receipts")
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'make', 'Akahu 2026-11-20', 0, 0, '2026-11-01', '2026-11-20')")
    con.execute("INSERT INTO transactions (id, asset_id, date, amount, description, kind, category, batch_id, fingerprint) "
                "VALUES (1, 'make', '2026-11-19', -152, 'PAK N SAVE AUCKLAND', 'expense', '장보기', 1, 'k|akahu|a1'), "
                "(2, 'make', '2026-11-19', -9, 'CSV ROW', 'expense', '외식', 1, 'csv-1')")
    jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff\xe0fake").decode()
    saved = receipts.save(con, 1, jpg)
    assert receipts.path_of(saved["file"]).read_bytes().startswith(b"\xff\xd8\xff")
    feed = finance.bank_feed(con, "me", "2026-11-01")
    assert [t["id"] for t in feed["items"]] == [1]  # Akahu 로 들어온 것만
    assert feed["items"][0]["receipts"] == [{"id": saved["id"], "file": saved["file"]}]
    with pytest.raises(ValueError):
        receipts.save(con, 1, "data:image/gif;base64," + base64.b64encode(b"GIF89a").decode())
    with pytest.raises(ValueError):
        receipts.path_of("../portfolio.db")
    receipts.delete(con, saved["id"])
    assert not (tmp_path / "receipts" / saved["file"]).exists()


def test_akahu_pending_is_shown_per_ledger_not_saved(tmp_path):
    from server import akahu
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "make", "group": "cash", "institution": "ANZ", "name": "Big Saver", "number": "01-0123-0456789-3"}, "2026-11-19")
    finance.save_asset(con, {"id": "joint", "group": "cash", "institution": "ANZ", "name": "Joint", "number": "01-0456-0987654-0"}, "2026-11-19")
    con.execute("UPDATE assets SET shared = 1 WHERE id = 'joint'")
    accounts = [{"_id": "a1", "formatted_account": "01-0123-0456789-03"}, {"_id": "a2", "formatted_account": "01-0456-0987654-00"}]
    pending = [{"_account": "a2", "date": "2026-11-19T21:00:00Z", "amount": -6, "description": "Store Nz 100"},
               {"_account": "a2", "date": "2026-11-20T01:00:00Z", "amount": 26, "description": "From: 01-0123-0456789-03"},
               {"_account": "a1", "date": "2026-11-20T01:00:00Z", "amount": -26, "description": "To: joint"},
               {"_account": "zz", "date": "2026-11-20T01:00:00Z", "amount": -1, "description": "모르는 계좌"}]
    joint = akahu.pending_for(con, accounts, pending, "joint")
    assert sorted((t["date"], t["amount"]) for t in joint) == [("2026-11-20", -6), ("2026-11-20", 26)]  # 11-19 21:00Z = NZ 11-20
    assert [t["amount"] for t in akahu.pending_for(con, accounts, pending, "me")] == [-26]
    assert con.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0  # 보여 주기만


def test_joint_plan_saved_and_emergency(tmp_path):
    con = db.connect(tmp_path / "t.db")
    P = finance.JOINT_PLAN
    con.execute("INSERT INTO assets (id, grp, institution, name, number, shared) VALUES ('j', 'cash', 'ANZ', '조인트', '06-1', 1)")
    con.execute("INSERT INTO assets (id, grp, institution, name, number) VALUES (?, 'cash', 'ASB', 'CMA', '12-2')", (P["emergency"],))
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup, date_from, date_to) VALUES (1, 'j', 'x', 0, 0, '2026-11-01', '2026-12-31')")
    rows = [("j", "2026-11-20", 500, "transfer", "내 계좌 이동"),      # 이사 전 = 기준 잔액
            ("j", "2026-12-10", 1600, "transfer", "내 계좌 이동"),     # 이사 뒤 넣은 돈
            ("j", "2026-12-12", -1200, "expense", "주거"),
            (P["emergency"], "2026-12-11", 500, "transfer", "내 계좌 이동"),
            (P["emergency"], "2026-12-11", 500, "transfer", finance.PARTNER_MOVE)]
    for i, (a, d, amt, kind, cat) in enumerate(rows):
        con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES (?, ?, ?, 'x', ?, ?, 1, ?)",
                    (a, d, amt, kind, cat, f"p{i}"))
    plan = finance.joint_plan(con, "2026-12-15")
    assert plan["saved"] == 400 and plan["emergencyBalance"] == 1000 and plan["emergencyWho"] == {"me": 500, "partner": 500}


def test_receipt_check_diff():
    from server import receipts
    r = receipts.check({"store": " Coles ", "total": "79.09", "items": [
        {"name": "Soup", "amount": 4.5}, {"name": "2 FOR $6", "amount": -3}, {"name": "Milk", "amount": "77.59"}, "junk"]})
    assert r == {"store": "Coles", "date": "", "total": 79.09, "items": [
        {"name": "Soup", "amount": 4.5}, {"name": "2 FOR $6", "amount": -3.0}, {"name": "Milk", "amount": 77.59}], "diff": 0.0}
    assert receipts.check({"total": 10, "items": [{"name": "a", "amount": 8.4}]})["diff"] == -1.6
    assert receipts.check({"total": 5, "items": []})["diff"] == 0.0


def test_receipt_upside_down_is_turned(tmp_path, monkeypatch):
    from PIL import Image
    from server import receipts
    monkeypatch.setenv("GROQ_API_KEY", "x")
    for size, turns in (((30, 60), 2), ((60, 30), 3)):
        Image.new("RGB", size).save(tmp_path / "a.jpg")
        seen = []
        def fake(images, last=turns):
            seen.append(images)
            assert len(images) == 2
            return receipts.check({"total": 5, "items": [{"name": "a", "amount": 5 if len(seen) == last else 1}]})
        monkeypatch.setattr(receipts, "_read", fake)
        assert receipts.analyze(tmp_path / "a.jpg")["diff"] == 0 and len(seen) == turns
    monkeypatch.setattr(receipts, "_read", lambda i: receipts.check({"total": 5, "items": [{"name": "a", "amount": 1}]}))
    assert receipts.analyze(tmp_path / "a.jpg")["diff"] == -4


def test_receipt_reads_in_background_one_at_a_time(tmp_path, monkeypatch):
    """읽기는 바로 {"reading"} 을 주고 뒤에서 한 장씩. 결과는 저장돼 다시 안 읽고, 오류 뒤엔 다시 시도할 수 있다."""
    import base64
    import threading
    import time
    from fastapi.testclient import TestClient
    from server import app as web, receipts
    con = setup(tmp_path)
    load_all(con)
    ids = [r[0] for r in con.execute("SELECT id FROM transactions LIMIT 2")]
    secret = bytes(range(48))
    monkeypatch.setenv("PORTFOLIO_OWNER_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(secret).decode().rstrip("="))
    monkeypatch.setattr(web, "_db", con)
    monkeypatch.setattr(web, "RECEIPT_JOBS", {})
    monkeypatch.setattr(receipts, "DIR", tmp_path / "receipts")
    gate, calls, running = threading.Event(), [], []

    def slow(path):
        running.append(1)
        assert len(running) == 1  # 동시에 두 장을 읽지 않음
        gate.wait(5)
        calls.append(path.name)
        running.pop()
        if len(calls) == 1:
            raise ValueError("무료 한도에 걸렸어요.")
        return receipts.check({"store": "S", "total": 2, "items": [{"name": "a", "amount": 3}, {"name": "할인", "amount": -1}]})
    monkeypatch.setattr(receipts, "analyze", slow)

    with TestClient(web.app, base_url="https://testserver") as client:
        client.cookies.set(web.COOKIE_NAME, web.make_session("me", secret))
        jpg = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"0" * 20).decode()
        a, b = [client.post(f"/api/transactions/{i}/receipt", json={"image": jpg}).json()["id"] for i in ids]
        read = lambda rid: client.post(f"/api/receipts/{rid}/analyze", json={})

        def wait(rid):
            for _ in range(200):
                r = read(rid)
                if r.json() != {"reading": True}:
                    return r
                time.sleep(.02)
        assert read(a).json() == {"reading": True} and read(b).json() == {"reading": True}
        gate.set()
        first = wait(a)
        assert first.status_code == 400 and "한도" in first.json()["error"]
        assert wait(b).json()["diff"] == 0
        assert wait(a).json()["total"] == 2  # 오류 뒤 다시 누르면 다시 읽음
        done = len(calls)
        assert read(a).json()["items"][1]["amount"] == -1 and len(calls) == done  # 저장된 결과 · 다시 안 읽음
        monkeypatch.setattr(receipts, "analyze", lambda p: calls.append(p) or receipts.check({"total": 9, "items": [{"name": "a", "amount": 1}]}))
        c = client.post(f"/api/transactions/{ids[0]}/receipt", json={"image": jpg}).json()["id"]
        read(c)
        assert wait(c).json()["diff"] == -8
        done = len(calls)
        read(c)
        assert wait(c).json()["diff"] == -8 and len(calls) == done + 1  # 합계가 안 맞은 건 다시 누르면 새로 읽음
        items = [{"name": f"x{n}", "amount": 1, "verdict": ""} for n in range(80)] + [{"name": "할인", "amount": -1.5, "verdict": ""}]
        assert client.post(f"/api/transactions/{ids[0]}", json={"category": "장보기", "items": items}).status_code == 200
        assert con.execute("SELECT COUNT(*), MIN(amount) FROM tx_items WHERE tx_id = ?", (ids[0],)).fetchone()[:] == (81, -1.5)


def test_receipt_inbox_matches_bank_and_keeps_data(tmp_path, monkeypatch):
    """보관함: 거래 없이 올림 → 읽음 → 금액 같은 거래만 바로 저장 · 파트너 는 조인트 것만 · 사진은 90일 뒤 지우고 품목은 남김."""
    import base64
    import time
    from datetime import date, timedelta
    from fastapi.testclient import TestClient
    from server import app as web, receipts
    con = setup(tmp_path)
    load_all(con)
    today = date.today()
    own = con.execute("SELECT id FROM assets WHERE shared = 0 LIMIT 1").fetchone()[0]
    batch = con.execute("SELECT id FROM batches LIMIT 1").fetchone()[0]
    cols = [r[1] for r in con.execute("PRAGMA table_info(assets)") if r[1] not in ("id", "shared")]
    con.execute(f"INSERT INTO assets (id, shared, {', '.join(cols)}) SELECT 'jt', 1, {', '.join(cols)} FROM assets WHERE id = ?", (own,))

    def tx(asset, days, amount):
        return con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES (?, ?, ?, 'SHOP', 'expense', '장보기', ?, ?)",
                           (asset, (today - timedelta(days=days)).isoformat(), amount, batch, f"inbox{asset}{days}{amount}")).lastrowid
    mine, old, other, joint = tx(own, 1, -7.77), tx(own, 30, -7.77), tx(own, 1, -9.99), tx("jt", 1, -7.77)
    secret = bytes(range(48))
    for name in ("OWNER", "PARTNER"):
        monkeypatch.setenv(f"PORTFOLIO_{name}_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(secret).decode().rstrip("="))
    monkeypatch.setattr(web, "_db", con)
    monkeypatch.setattr(web, "RECEIPT_JOBS", {})
    monkeypatch.setattr(receipts, "DIR", tmp_path / "receipts")
    good = {"store": "S", "date": (today - timedelta(days=1)).isoformat(), "total": 7.77, "items": [{"name": "우유", "amount": 8}, {"name": "할인", "amount": -.23}]}
    reply = {"r": good}
    monkeypatch.setattr(receipts, "analyze", lambda p: receipts.check(reply["r"]))
    jpg = "data:image/jpeg;base64," + base64.b64encode(bytes([255, 216, 255]) + b"0" * 20).decode()

    with TestClient(web.app, base_url="https://testserver") as client:
        login = lambda who: client.cookies.set(web.COOKIE_NAME, web.make_session(who, secret))

        def upload(scope):
            rid = client.post("/api/receipts", json={"image": jpg, "scope": scope}).json()["id"]
            for _ in range(200):
                item = next(i for i in client.get(f"/api/receipts?scope={scope}").json()["items"] if i["id"] == rid)
                if not item["reading"]:
                    return item
                time.sleep(.02)
        login("me")
        a = upload("me")
        assert {t["id"] for t in a["same"]} == {mine, joint} and other in {t["id"] for t in a["near"]}  # 30일 전 같은 금액은 빠짐
        attach = lambda rid, tx_id, save=True: client.post(f"/api/receipts/{rid}/attach", json={"txId": tx_id, "save": save})
        assert attach(a["id"], other).status_code == 400  # 금액이 다르면 바로 저장 안 함
        r = attach(a["id"], mine)
        assert r.status_code == 200 and [i["amount"] for i in r.json()["tx"]["items"]] == [8, -.23]
        assert attach(a["id"], mine).status_code == 400 and client.get("/api/receipts?scope=me").json()["items"] == []
        b = upload("me")
        assert [t["id"] for t in b["same"]] == [joint]  # 이미 영수증이 붙은 거래는 안 권함
        assert attach(b["id"], mine).status_code == 400  # 있던 품목을 덮어쓰지 않음
        reply["r"] = {**good, "date": "2021-01-02"}  # 날짜를 잘못 읽어도 짝을 찾고, 직접 고를 목록도 나옴
        d = upload("me")
        assert [t["id"] for t in d["same"]] == [joint, old] and other in {t["id"] for t in d["near"]}
        client.post(f"/api/receipts/{d['id']}/delete", json={})
        reply["r"] = {**good, "total": 9.99}
        c = upload("me")
        assert c["result"]["diff"] != 0 and c["same"][0]["id"] == other and attach(c["id"], other).status_code == 400
        assert attach(c["id"], other, save=False).json()["tx"]["items"] == []  # 열어서 확인은 됨
        reply["r"] = good

        login("partner")
        assert client.get("/api/receipts?scope=me").json()["items"] == []  # 내 보관함은 안 보임
        assert client.get(f"/api/receipts/{b['file']}").status_code == 404
        assert attach(b["id"], joint).status_code == 400 and client.post(f"/api/receipts/{b['id']}/analyze", json={}).status_code == 400
        client.post(f"/api/receipts/{b['id']}/delete", json={})
        assert con.execute("SELECT 1 FROM receipts WHERE id = ?", (b["id"],)).fetchone()
        j = upload("joint")
        assert [t["id"] for t in j["same"]] == [joint] and attach(j["id"], mine).status_code == 400
        assert attach(j["id"], joint).status_code == 200

    blank = receipts.save(con, mine, jpg)  # 91일 된 사진들
    unread = receipts.save(con, 0, jpg, "me")
    con.execute("UPDATE receipts SET created_at = datetime('now', '-91 days') WHERE id IN (?, ?, ?)", (a["id"], blank["id"], unread["id"]))
    assert receipts.purge(con) == 2 and receipts.purge(con) == 0
    assert not receipts.path_of(a["file"]).exists() and receipts.path_of(b["file"]).exists()
    assert receipts.path_of(unread["file"]).exists()  # 못 읽은 영수증은 사진이 유일한 기록이라 남김
    assert con.execute("SELECT COUNT(*) FROM tx_items WHERE tx_id = ?", (mine,)).fetchone()[0] == 2
    receipts.delete(con, a["id"])  # 사진이 이미 없어도 지우기 됨


def test_setup_checklist_and_joint_checkbox(tmp_path, monkeypatch):
    """시작하기 카드: 빈 DB = 다 안 됨 → 거래·급여·조인트 체크가 하나씩 켜짐. 자산 창의 '같이 쓰는 계좌'는 저장·수정 때 유지."""
    import base64
    from fastapi.testclient import TestClient
    from server import app as web

    secret = bytes(range(48))
    monkeypatch.setenv("PORTFOLIO_OWNER_HASH", web.hash_password("pw", salt=b"2" * 16, iterations=200_000))
    monkeypatch.delenv("PORTFOLIO_PARTNER_HASH", raising=False)
    monkeypatch.delenv("AKAHU_APP_TOKEN", raising=False)
    monkeypatch.setenv("PORTFOLIO_SESSION_SECRET", base64.urlsafe_b64encode(secret).decode().rstrip("="))
    monkeypatch.setattr(web, "_db", db.connect(tmp_path / "setup.db"))
    with TestClient(web.app, base_url="https://testserver") as client:
        client.cookies.set(web.COOKIE_NAME, web.make_session("me", secret))
        setup = lambda: client.get("/api/setup").json()
        assert not any(setup()[k] for k in ("transactions", "salary", "joint", "akahu", "partner"))
        client.post("/api/assets", json=dict(id="asb", group="cash", institution="ASB", name="Everyday", value=0))
        client.post("/api/import/commit", json={"files": [{"name": "Export1.csv", "text": ASB, "assetId": "asb"}]})
        assert setup()["transactions"] and setup()["salary"]  # 예시 규칙이 ACME PAYROLL 을 급여로
        client.post("/api/assets", json=dict(id="jt", group="cash", institution="ANZ", name="Joint", value=0, shared=True))
        assert setup()["joint"]
        client.post("/api/assets", json=dict(id="jt", group="cash", institution="ANZ", name="Joint 2", value=0, shared=True))
        jt = next(a for a in client.get("/api/assets").json()["assets"] if a["id"] == "jt")
        assert jt["shared"] and jt["name"] == "Joint 2"
        client.post("/api/assets", json=dict(id="jt", group="cash", institution="ANZ", name="Joint 2", value=0, shared=False))
        assert not setup()["joint"]
