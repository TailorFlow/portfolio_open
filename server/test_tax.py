"""세금 탭 계산 확인. 실행: python -m pytest server/test_tax.py"""
import io
import zipfile
from datetime import date

from server import db, finance, tax


def _con(tmp_path):
    con = db.connect(tmp_path / "t.db")
    finance.save_asset(con, {"id": "biz", "group": "cash", "institution": "ANZ", "name": "Everyday", "number": "01-0001-0000001-00"}, "2026-01-01")
    con.execute("INSERT INTO batches (id, asset_id, filename, rows_new, rows_dup) VALUES (1, 'biz', 'x.csv', 0, 0)")
    rows = [("2025-05-10", 2300.0, "CLIENT PAYMENT", "income", "부업"),
            ("2025-06-01", -115.0, "SOFTWARE CO", "expense", "AI 부업"),
            ("2025-06-02", 15.0, "SOFTWARE CO REFUND", "expense", "AI 부업"),
            ("2025-06-03", -500.0, "MARKET STALL FEE", "expense", "부업"),
            ("2025-06-04", 400.0, "AI CLIENT", "income", "AI 부업"),
            ("2025-07-01", -60.0, "RED CROSS", "expense", "헌금·기부"),
            ("2025-07-02", -3.0, "STREET APPEAL", "expense", "헌금·기부"),
            ("2025-12-20", -40.0, "TAB NZ", "expense", "도박"),
            ("2025-12-21", -200.0, "SUPERMARKET", "expense", "장보기"),
            ("2026-01-05", 3000.0, "SALARY", "income", "급여")]
    for i, (d, amt, desc, kind, cat) in enumerate(rows):
        con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES ('biz', ?, ?, ?, ?, ?, 1, ?)",
                    (d, amt, desc, kind, cat, f"f{i}"))
    return con


def test_tax_year_and_loan_window():
    assert tax.tax_year(date(2026, 3, 31)) == 2026 and tax.tax_year(date(2026, 4, 1)) == 2027
    assert tax.loan_period(date(2026, 2, 15)) == ("2025-11-01", "2026-01-31")


def test_year_end_boxes_gst_and_refund(tmp_path):
    con = _con(tmp_path)
    d = tax.year_end(con, 2026)
    box = {b["box"]: b["amount"] for b in d["boxes"]}
    assert box["1"] == 2700 and box["25"] == 600  # 방향으로 나눔 · 환불 15 는 비용을 줄임 · 급여·장보기는 사업 아님
    assert d["net"] == 2100
    tax.save_settings(con, "yearend", {"gst": "1"})
    d = tax.year_end(con, 2026)
    box = {b["box"]: b["amount"] for b in d["boxes"]}
    assert round(box["1"], 2) == 2347.83 and round(box["25"], 2) == 521.74  # 3/23 뺀 금액
    p = next(p for p in d["gstPeriods"] if p["end"] == "2025-05-31")
    assert p["box15"] == 300 and p["due"] == "2025-06-30"  # 6/28 토요일 → 월요일
    assert [p["due"] for p in d["gstPeriods"] if p["end"].endswith(("11-30", "03-31"))] == ["2026-01-15", "2026-05-07"]


def test_loan_flags_and_donations(tmp_path):
    con = _con(tmp_path)
    # 조인트 계좌 지출은 빼고, 내가 조인트로 보낸 '생활비 분담' 만 셈
    finance.save_asset(con, {"id": "joint", "group": "cash", "institution": "ANZ", "name": "Joint", "number": "01-0001-0000002-00"}, "2026-01-01")
    con.execute("UPDATE assets SET shared = 1 WHERE id = 'joint'")
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES ('joint', '2025-12-10', -999, 'JOINT SHOP', 'expense', '장보기', 1, 'j1')")
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES ('biz', '2025-12-11', -300, 'TO JOINT', 'expense', '생활비 분담', 1, 'j2')")
    loan = tax.loan(con, date(2026, 2, 1))
    assert [f["flag"] for f in loan["flags"]] == ["Gambling"]
    assert next(l for l in loan["lines"] if l["key"] == "groceries")["total"] == 200
    assert next(l for l in loan["lines"] if l["key"] == "household")["total"] == 300
    assert tax.donations(con, 2026)["credit"] == 0  # 영수증 없으면 0
    tx = con.execute("SELECT id FROM transactions WHERE description = 'RED CROSS'").fetchone()[0]
    con.execute("INSERT INTO receipts (tx_id, file) VALUES (?, 'r.jpg')", (tx,))
    don = tax.donations(con, 2026)
    assert don["total"] == 60 and don["credit"] == 20 and don["deadline"] == "2030-03-31"  # $3 는 $5 미만이라 제외


def test_downloads_have_both_languages(tmp_path):
    con = _con(tmp_path)
    for section in ("loan", "yearend", "donation"):
        for lang in ("en", "ko"):
            name, data = tax.build_zip(con, section, lang, 2026)
            z = zipfile.ZipFile(io.BytesIO(data))
            readme = z.read("README.txt").decode("utf-8-sig")
            assert name.endswith(f"_{lang}.zip") and tax.DISCLAIMER[section][lang == "ko"] in readme
    z = zipfile.ZipFile(io.BytesIO(tax.build_zip(con, "yearend", "en", 2026)[1]))
    assert z.read("03_xero_bank.csv").decode().startswith("Date,Amount,Payee")  # Xero 용은 BOM 없음


def test_codex_review_cases(tmp_path):
    """코덱스 교차 검증(12-14)에서 나온 경우들."""
    import pytest
    con = _con(tmp_path)
    # 재고 반영: 매출원가 = 기초 + 매입 − 기말
    tax.save_settings(con, "yearend", {"opening_stock": "10000", "closing_stock": "2000"}, 2026)
    assert tax.year_end(con, 2026)["net"] == 2100 - 8000
    # 재택 m² 단가는 연도별 (2025 = 55.60)
    assert tax.year_end(con, 2025)["net"] == 0  # 재고는 그 연도에만
    home = {"total_m2": "100", "business_m2": "10", "method": "sqm"}
    tax.save_settings(con, "yearend", {"opening_stock": "", "closing_stock": "", "home": home}, 2026)
    tax.save_settings(con, "yearend", {"home": home}, 2025)
    tax.save_settings(con, "yearend", {"home": home}, 2030)
    assert tax.year_end(con, 2025)["home"]["sqm"] == 556 and tax.year_end(con, 2026)["home"]["sqm"] == 573
    assert tax.year_end(con, 2030)["home"]["method"] == "area"  # 모르는 해는 면적 방식
    # 빠르게 다른 칸을 바꿔도 앞 값 유지
    tax.save_settings(con, "yearend", {"home": {"rates": "3000"}}, 2026)
    assert tax.get_settings(con, "yearend", 2026)["home"]["business_m2"] == 10
    with pytest.raises(ValueError):
        tax.save_settings(con, "yearend", {"home": {"rates": "1"}})  # 연도 없이 연도별 값은 안 받음
    # 차량 GST 는 사업 비율만큼
    tax.save_settings(con, "yearend", {"gst": "1", "vehicle_pct": "25"}, 2026)
    tax.save_settings(con, "yearend", {"map": {"AI 부업": ""}})
    tax.save_settings(con, "yearend", {"map": {"부업": "19"}})
    car = [l for l in tax.year_end(con, 2026)["lines"] if l["description"] == "MARKET STALL FEE"][0]
    assert car["gst"] == 16.30 and car["claim"] == 108.70  # 500 × 25% = 125 → GST 16.30
    # 잘못된 입력은 저장 안 됨
    for bad in ({"vehicle_pct": "abc"}, {"vehicle_pct": 200}, {"junk": 1}):
        with pytest.raises(ValueError):
            tax.save_settings(con, "yearend", bad, 2026)
    tax.save_settings(con, "yearend", {"map": {"x": "99"}})  # 없는 칸은 버림
    assert "x" not in tax.get_settings(con, "yearend")["map"]
    tax.year_end(con, 2026)  # 여전히 열림
    # 기부금: 영수증 있는 것만 · 과세 소득 0 이면 0 · 체크 하나씩 바꿔도 앞 것 유지
    assert tax.donations(con, 2026)["credit"] == 0
    tx = [r[0] for r in con.execute("SELECT id FROM transactions WHERE category = '헌금·기부' ORDER BY id")]
    tax.save_settings(con, "donation", {"excluded": {str(tx[0]): True}})
    tax.save_settings(con, "donation", {"excluded": {str(tx[1]): True}})
    assert [r["eligible"] for r in tax.donations(con, 2026)["rows"]] == [False, False]
    # CSV 수식 막기
    assert tax._csv(["a"], [["=HYPERLINK(1)"], [-5]]) == "a\n'=HYPERLINK(1)\n-5\n"


def test_gst_refund_and_weekend_due(tmp_path):
    con = _con(tmp_path)
    tax.save_settings(con, "yearend", {"gst": "1"})
    periods = {p["end"]: p for p in tax.year_end(con, 2026)["gstPeriods"]}
    con.execute("INSERT INTO transactions (asset_id, date, amount, description, kind, category, batch_id, fingerprint) VALUES ('biz', '2025-07-15', -230, 'TOOLS', 'expense', '부업', 1, 'tools')")
    periods = {p["end"]: p for p in tax.year_end(con, 2026)["gstPeriods"]}
    assert periods["2025-07-31"]["box15"] < 0  # 매입만 있는 기간 = 환급
    assert tax.gst_periods([], 2027, 2)[0]["due"] == "2026-06-29"  # 2026-06-28 일요일 → 월요일
