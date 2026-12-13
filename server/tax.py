"""세금 탭: 대출 서류 준비 · 자영업 연말 정리 (IR3B) · 기부금 환급 (IR526).

정리·계산 도구다. IRD 에 아무것도 내지 않고, 세금 조언도 하지 않는다.
숫자 규칙 출처: IRD IR3B 2026 · IR378 현금출납부 · GST 3/23 · 기부금 1/3 · 재택 m² 단가 (SQM_RATES).
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import date

from . import finance, receipts

# ── 공통 ──────────────────────────────────────────────

YEARLY = {"yearend": {"opening_stock", "closing_stock", "asset_gain", "home", "vehicle_pct"}, "donation": {"taxable_income"}}  # 해마다 다른 값


def _load(con, key: str) -> dict:
    row = con.execute("SELECT value FROM tax_settings WHERE section = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else {}


def get_settings(con, section: str, fy: int | None = None) -> dict:
    """공통 값 + 그 세금 연도 값 (재고·재택·차량 비율·과세 소득은 연도별로 따로 저장)."""
    return {**_load(con, section), **(_load(con, f"{section}:{fy}") if fy else {})}


def _num(value, lo: float, hi: float) -> float | str:
    """빈 값은 '' 로 · 숫자가 아니거나 범위 밖이면 거절 (저장된 값이 탭을 깨뜨리지 않게)."""
    if value in ("", None):
        return ""
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError("숫자를 넣어 주세요.") from None
    if not lo <= number <= hi:
        raise ValueError(f"{lo:g} ~ {hi:g} 사이로 넣어 주세요.")
    return number


def _text(value, limit: int = 80) -> str:
    return str(value or "")[:limit]


def _clean(section: str, values: dict) -> dict:
    """칸마다 받는 열쇠만 · 크기·종류 확인."""
    out = {}
    for key, value in values.items():
        if section == "loan" and key == "map" and isinstance(value, dict) and len(value) <= 300:
            out[key] = {_text(k, 60): v for k, v in value.items() if v in LOAN_KEYS or v == ""}
        elif section == "loan" and key == "liabilities" and isinstance(value, list) and len(value) <= 50:
            out[key] = [{f: _text(x.get(f)) for f in LIAB_FIELDS} for x in value if isinstance(x, dict)]
        elif section == "yearend" and key == "map" and isinstance(value, dict) and len(value) <= 300:
            out[key] = {_text(k, 60): v for k, v in value.items() if (v in BOX and v not in MANUAL_BOXES) or v == ""}
        elif section == "yearend" and key == "gst":
            out[key] = bool(value) and value not in ("0", "false")
        elif section == "yearend" and key == "gst_period":
            out[key] = 6 if str(value) == "6" else 2
        elif section == "yearend" and key == "vehicle_pct":
            out[key] = _num(value, 0, 100)
        elif section == "yearend" and key in ("opening_stock", "closing_stock"):
            out[key] = _num(value, 0, 1e9)
        elif section == "yearend" and key == "asset_gain":
            out[key] = _num(value, -1e9, 1e9)
        elif section == "yearend" and key == "home" and isinstance(value, dict):
            out[key] = {k: (v if v in ("area", "sqm") else "area") if k == "method" else _num(v, 0, 1e7)
                        for k, v in value.items() if k in HOME_FIELDS}
        elif section == "donation" and key == "status" and isinstance(value, dict) and len(value) <= 5000:
            out[key] = {str(int(k)): v for k, v in value.items() if str(k).isdigit() and v in STATUS}
        elif section == "donation" and key == "excluded" and isinstance(value, dict) and len(value) <= 5000:
            out[key] = {str(int(k)): bool(v) for k, v in value.items() if str(k).isdigit()}
        elif section == "donation" and key == "taxable_income":
            out[key] = _num(value, 0, 1e9)
        elif section == "donation" and key == "cats" and isinstance(value, list) and len(value) <= 20:
            out[key] = [_text(x, 60) for x in value]
        else:
            raise ValueError("저장할 수 없는 값이에요.")
    return out


def save_settings(con, section: str, values: dict, fy: int | None = None) -> None:
    if section not in ("loan", "yearend", "donation"):
        raise ValueError("알 수 없는 칸이에요.")
    clean = _clean(section, values)
    yearly = {k: v for k, v in clean.items() if k in YEARLY.get(section, ())}
    if yearly and not fy:
        raise ValueError("세금 연도가 필요해요.")
    for key, part in ((section, {k: v for k, v in clean.items() if k not in yearly}), (f"{section}:{fy}", yearly)):
        if part:
            _store(con, key, part)


def _store(con, row_key: str, values: dict) -> None:
    merged = _load(con, row_key)
    if isinstance(merged.get("excluded"), list):  # 옛 형식 → {id: True}
        merged["excluded"] = {str(k): True for k in merged["excluded"]}
    for key, value in values.items():
        if key in ("map", "home", "status", "excluded"):  # 바꾼 칸만 보내도 됨 (빠르게 여러 칸을 바꿔도 앞 값이 안 지워짐)
            merged[key] = {k: v for k, v in {**merged.get(key, {}), **value}.items() if v != ""} if key == "map" else {**merged.get(key, {}), **value}
        else:
            merged[key] = value
    con.execute("INSERT INTO tax_settings (section, value) VALUES (?, ?) ON CONFLICT(section) DO UPDATE SET value = excluded.value",
                (row_key, json.dumps(merged, ensure_ascii=False)))


def tax_year(day: date | None = None) -> int:
    """NZ 세금 연도는 4월 1일 ~ 3월 31일 · 끝나는 해 이름으로 부름 (2026 = 2025-04-01 ~ 2026-03-31)."""
    day = day or date.today()
    return day.year + 1 if day.month >= 4 else day.year


def fy_range(fy: int) -> tuple[str, str]:
    return f"{fy - 1}-04-01", f"{fy}-03-31"


def _rows(con, start: str, end: str):
    return con.execute("""SELECT t.id, t.date, t.amount, t.description, t.kind, t.category, a.name AS account, a.shared,
                                 (SELECT COUNT(*) FROM receipts r WHERE r.tx_id = t.id) AS receipts
                          FROM transactions t JOIN assets a ON a.id = t.asset_id
                          WHERE t.date BETWEEN ? AND ? ORDER BY t.date, t.id""", (start, end)).fetchall()


def _csv(header: list[str], rows: list[list]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(header)
    writer.writerows([[f"'{c}" if isinstance(c, str) and c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in row] for row in rows])  # 엑셀 수식 실행 막기
    return out.getvalue()


def _head(cols: list[tuple[str, str]], lang: str) -> list[str]:
    """영어판 = 영어 열 이름 (IRD 기록은 영어·마오리어) · 한국어판 = '한국어 (English)'."""
    return [en if lang == "en" else f"{ko} ({en})" for en, ko in cols]


def _name(item: tuple, lang: str) -> str:  # (키, 영어, 한국어)
    return item[1] if lang == "en" else f"{item[2]} ({item[1]})"


DISCLAIMER = {
    "loan": ("This pack summarises your own transactions in the categories lenders commonly use. Lenders assess applications using "
             "bank-issued statements and their own criteria; this summary does not replace those documents. It is not advice on "
             "whether to borrow or which loan to choose.",
             "이 묶음은 내 거래를 은행 양식 칸에 맞춰 정리한 요약입니다. 대출 심사는 은행이 발행한 거래내역서와 은행 자체 기준으로 "
             "이루어지며, 이 요약은 증빙 서류를 대신하지 않습니다. 대출 가능 여부나 어떤 대출을 고를지에 대한 조언이 아닙니다."),
    "yearend": ("This pack organises your records into Inland Revenue IR3B boxes and applies formulas published by Inland Revenue "
                "(GST 3/23, home office square metre rate). It is not tax advice and nothing is filed with Inland Revenue. Confirm "
                "deductibility and final figures with a registered tax agent or chartered accountant. Inland Revenue "
                "expects business records in English or Māori, so use the English version for your records; the Korean version is a "
                "reading copy. Keep original receipts for 7 years.",
                "이 자료는 내 기록을 IRD 양식(IR3B) 칸에 맞춰 정리하고 IRD가 공개한 공식(GST 3/23, 재택 단가)을 적용한 것입니다. "
                "세금 조언이 아니며, 앱은 IRD에 아무것도 신고하지 않습니다. 공제 가능 여부와 최종 금액은 등록 세무 대리인이나 공인 "
                "회계사와 확인하세요. IRD는 사업 기록을 영어나 마오리어로 두라고 하니 기록에는 영어판을 쓰고, 한국어판은 읽기용으로 쓰세요. 영수증 원본은 7년 보관하세요."),
    "donation": ("The estimated credit is a reference figure using Inland Revenue's published rules (up to one third of eligible "
                 "donations of $5 or more to approved donee organisations, with a receipt, capped at taxable income). This app does not "
                 "check whether an organisation is an approved donee. Inland Revenue decides the actual credit. Claim it yourself in myIR or "
                 "with an IR526; this app does not submit anything to Inland Revenue.",
                 "예상 환급액은 IRD가 공개한 규칙(영수증이 있는 IRD 승인 단체 기부금 중 5달러 이상의 최대 1/3, 과세 소득 상한)으로 계산한 참고 숫자입니다. 앱은 승인 단체인지 확인하지 않습니다. 실제 "
                 "환급 여부와 금액은 IRD가 결정합니다. 청구는 myIR이나 IR526으로 직접 하세요. 이 앱은 IRD에 제출하지 않습니다."),
}

# ── 1. 대출 서류 준비 ─────────────────────────────────
# BNZ Statement of Position · ASB 정책 안내의 생활비 칸
LOAN_LINES = [
    ("groceries", "Food and groceries", "식료품"),
    ("dining", "Dining out and takeaway", "외식·배달"),
    ("alcohol", "Alcohol and tobacco", "술·담배"),
    ("utilities", "Utilities (power, internet, phone)", "공과금·통신"),
    ("rates", "Rates", "지방세"),
    ("transport", "Motor vehicle and transport", "차량·교통"),
    ("insurance", "Insurances", "보험"),
    ("clothing", "Clothing and personal care", "의류·미용"),
    ("childcare", "Childcare and education", "자녀·교육"),
    ("hobbies", "Sports, hobbies and subscriptions", "운동·취미·구독"),
    ("rent", "Rent or board", "월세·하숙비"),
    ("household", "Share of joint household costs", "공동 생활비 분담"),
    ("child_support", "Child support", "양육비"),
    ("other", "Other regular expenses", "의료·기타"),
    ("excluded", "Excluded (not living expense)", "제외"),
]
LOAN_KEYS = {k for k, *_ in LOAN_LINES}
LIAB_FIELDS = ("type", "provider", "limit", "balance", "repayment", "frequency")
LOAN_DEFAULT = {"장보기": "groceries", "외식": "dining", "술·담배": "alcohol", "통신": "utilities", "교통·주유": "transport",
                "차량 정비": "transport", "보험": "insurance", "쇼핑": "clothing", "교육": "childcare", "구독": "hobbies",
                "여가": "hobbies", "건강·운동": "hobbies", "주거": "rent", "생활비 분담": "household",
                "부업": "excluded", "AI 부업": "excluded"}
FLAGS = [  # (종류 영어, 한국어, 맞으면 경고) — 숨기지 말고 은행에 설명할 준비
    ("Gambling", "도박", lambda t: t["category"] == "도박" or re.search(r"\b(tab|lotto|lotteries|casino|skycity|betting)\b", t["description"], re.I)),
    ("Buy now pay later", "후불결제", lambda t: re.search(r"afterpay|laybuy|zip ?pay|zipmoney|humm|genoapay|klarna", t["description"], re.I)),
    ("Dishonour / overdraft fee", "연체·초과 수수료", lambda t: re.search(r"dishonou?r|overdrawn|unarranged|late fee|declined", t["description"], re.I)),
    ("Cash withdrawal", "현금 인출", lambda t: t["category"] == "현금 인출"),
    ("Large deposit to explain", "설명할 큰 입금", lambda t: t["amount"] >= 1000 and t["kind"] == "transfer"),
]


def loan_period(end: date | None = None) -> tuple[str, str]:
    """끝난 달 기준 최근 3개월 (은행이 보통 달라는 '연속 3개월')."""
    end = end or date.today()
    last_month_end = date(end.year, end.month, 1).toordinal() - 1
    last = date.fromordinal(last_month_end)
    y, m = last.year, last.month - 2
    if m < 1:
        y, m = y - 1, m + 12
    return f"{y:04d}-{m:02d}-01", last.isoformat()


def loan(con, end: date | None = None) -> dict:
    start, stop = loan_period(end)
    s = get_settings(con, "loan")
    mapping = {**LOAN_DEFAULT, **s.get("map", {})}
    rows = [dict(r) for r in _rows(con, start, stop) if not r["shared"]]  # 내 계좌만 · 조인트 계좌는 '공동 생활비 분담' 으로 들어간 만큼만 셈 (두 번 세지 않게)
    lines = {k: {"key": k, "en": en, "ko": ko, "total": 0.0, "count": 0, "cats": set()} for k, en, ko in LOAN_LINES}
    for t in rows:
        if t["kind"] == "expense":
            line = lines[mapping.get(t["category"], "other")]
            line["total"] -= t["amount"]
            line["count"] += 1
            line["cats"].add(t["category"])
    out_lines = [{**v, "total": round(v["total"], 2), "monthly": round(v["total"] / 3, 2), "cats": sorted(v["cats"])} for v in lines.values()]
    income = [t for t in rows if t["kind"] == "income"]
    repay = {}
    for t in rows:
        if t["kind"] == "debt":
            repay[t["category"]] = repay.get(t["category"], 0) - t["amount"]
    flags = [{**t, "flag": en, "flagKo": ko} for t in rows for en, ko, hit in FLAGS if hit(t)]
    living = sum(v["total"] for v in out_lines if v["key"] != "excluded")
    income_total = sum(t["amount"] for t in income)
    return {"from": start, "to": stop, "lines": out_lines, "income": round(income_total, 2), "incomeMonthly": round(income_total / 3, 2),
            "living": round(living, 2), "livingMonthly": round(living / 3, 2),
            "repayments": [{"category": k, "total": round(v, 2), "monthly": round(v / 3, 2)} for k, v in sorted(repay.items())],
            "liabilities": s.get("liabilities", []), "flags": flags, "incomeRows": income,
            "categories": sorted({t["category"] for t in rows if t["kind"] == "expense"}), "map": mapping,
            "lineNames": [{"key": k, "en": en, "ko": ko} for k, en, ko in LOAN_LINES]}


def loan_files(con, lang: str) -> dict[str, str]:
    d = loan(con)
    names = {k: (k, en, ko) for k, en, ko in LOAN_LINES}
    files = {
        "01_summary.csv": _csv(_head([("Item", "항목"), ("Amount_3m", "3개월 합계"), ("Monthly_avg", "월평균")], lang), [
            [("Period " if lang == "en" else "기간 (Period) ") + f"{d['from']} ~ {d['to']}", "", ""],
            ["Income" if lang == "en" else "수입 (Income)", d["income"], d["incomeMonthly"]],
            ["Living expenses" if lang == "en" else "생활비 (Living expenses)", d["living"], d["livingMonthly"]],
            ["Debt repayments" if lang == "en" else "빚 상환 (Debt repayments)", sum(r["total"] for r in d["repayments"]), sum(r["monthly"] for r in d["repayments"])],
            ["Flags to explain" if lang == "en" else "설명할 거래 (Flags)", len(d["flags"]), ""],
        ]),
        "02_living_expenses.csv": _csv(_head([("Category", "칸"), ("App_categories", "앱 카테고리"), ("Amount_3m", "3개월 합계"),
                                              ("Monthly_avg", "월평균"), ("Transactions", "건수")], lang),
                                       [[_name(names[l["key"]], lang), " / ".join(l["cats"]), l["total"], l["monthly"], l["count"]] for l in d["lines"] if l["count"]]),
        "03_liabilities.csv": _csv(_head([("Type", "종류"), ("Provider", "기관"), ("Limit", "한도"), ("Balance", "잔액"),
                                          ("Repayment", "상환액"), ("Frequency", "주기")], lang),
                                   [[x.get("type", ""), x.get("provider", ""), x.get("limit", ""), x.get("balance", ""), x.get("repayment", ""), x.get("frequency", "")] for x in d["liabilities"]]
                                   + [["Repayments seen in statements" if lang == "en" else "거래에 보인 상환 (Repayments seen)", r["category"], "", "", r["monthly"], "monthly"] for r in d["repayments"]]),
        "04_income.csv": _csv(_head([("Date", "날짜"), ("Account", "계좌"), ("Description", "내용"), ("Amount", "금액"), ("Category", "카테고리")], lang),
                              [[t["date"], t["account"], t["description"], t["amount"], t["category"]] for t in d["incomeRows"]]),
        "05_flags.csv": _csv(_head([("Date", "날짜"), ("Account", "계좌"), ("Description", "내용"), ("Amount", "금액"), ("Flag_type", "경고 종류"), ("Explanation", "설명")], lang),
                             [[t["date"], t["account"], t["description"], t["amount"], t["flag"] if lang == "en" else f"{t['flagKo']} ({t['flag']})", ""] for t in d["flags"]]),
        "06_document_checklist.csv": _csv(_head([("Document", "서류"), ("Have", "준비됨")], lang), [[x, ""] for x in (
            ["Bank-issued PDF statements, last 3 consecutive months, every account and credit card",
             "Payslips (2-3 most recent)", "Statements for every loan, card, hire purchase and BNPL account",
             "Deposit / savings evidence", "Self-employed: accountant-prepared financials (2 years) or IR3"] if lang == "en" else
            ["은행 발행 PDF 거래내역서 — 최근 연속 3개월, 모든 계좌·신용카드", "급여명세서 최근 2~3장", "모든 대출·카드·할부·후불결제 명세서",
             "계약금·저축 증빙", "자영업: 회계사가 만든 재무제표 2년 또는 IR3"])]),
    }
    return files

# ── 2. 자영업 연말 정리 (IR3B) ─────────────────────────
IR3B = [  # (칸, 영어, 한국어)
    ("1", "Sales", "매출"), ("2", "Opening stock", "기초 재고"), ("3", "Purchases", "매입(재료·상품)"),
    ("4", "Closing stock", "기말 재고"), ("7", "Other income", "기타 수입"),
    ("9", "ACC levies", "ACC 부담금"), ("10", "Advertising", "광고"), ("11", "Bad debts", "못 받은 돈"),
    ("12", "Communication", "통신"), ("13", "Depreciation", "감가상각"), ("14", "Entertainment", "접대"),
    ("15", "Home office", "재택 사무실"), ("16", "Insurance", "보험"), ("17", "Interest", "이자"),
    ("18", "Legal and accounting", "법률·회계"), ("19", "Motor vehicle", "차량"), ("20", "Power", "전기"),
    ("21", "Rent and rates", "임대료·지방세"), ("22", "Repairs and maintenance", "수리·유지"),
    ("23", "Salary and wages", "급여"), ("24", "Travel and accommodation", "출장·숙박"), ("25", "Other expenses", "기타 비용"),
    ("28", "Gain or loss on disposal of assets", "자산 처분 손익"),
    ("none", "Not business", "사업 아님"),
]
BOX = {b: (b, en, ko) for b, en, ko in IR3B}
SQM_RATES = {2025: 55.60, 2026: 57.30}  # IRD 재택 m² 단가 (세금 연도 끝나는 해) · 새 해 단가가 나오면 여기 추가
HOME_COSTS = ("rates", "insurance", "power", "mortgage_interest", "rent")
HOME_FIELDS = HOME_COSTS + ("total_m2", "business_m2", "method")
MANUAL_BOXES = ("2", "4", "28")  # 손으로 넣는 칸 (재고 · 자산 처분)
EXPENSE_BOXES = tuple(str(b) for b in range(9, 26))


def _is_business(t: dict, groups: dict) -> bool:
    return groups.get(t["category"]) == "business" or finance.INCOME_GROUPS.get(t["category"]) == "side"


INCOME_BOXES = ("1", "7")


def year_end(con, fy: int | None = None) -> dict:
    fy = fy or tax_year() - 1  # 기본 = 막 끝난 세금 연도
    start, stop = fy_range(fy)
    s = get_settings(con, "yearend", fy)
    groups = finance.group_map(con)
    mapping = s.get("map", {})
    gst = bool(s.get("gst"))
    vehicle_pct = float(s.get("vehicle_pct") or 0)
    sqm_rate = SQM_RATES.get(fy)
    rows = [dict(r) for r in _rows(con, start, stop) if _is_business(dict(r), groups)]
    boxes = {b: 0.0 for b, *_ in IR3B}
    lines, warn = [], []
    for t in rows:
        box = mapping.get(t["category"]) or ("1" if t["kind"] == "income" else "25")  # 들어온 돈 = 매출, 나간 돈 = 기타 비용 (카테고리 이름이 아니라 방향으로)
        signed = t["amount"] if box in INCOME_BOXES else -t["amount"]  # 비용 칸에 들어온 환불은 비용을 줄임
        pct = vehicle_pct if box == "19" else 100.0
        no_gst = box in ("9", "17", "23", "none") or finance.INCOME_GROUPS.get(t["category"]) == "invest"  # ACC·이자·급여·투자 수익엔 GST 없음
        gst_part = 0.0 if not gst or no_gst else round(signed * 3 / 23 * pct / 100, 2)  # 차량은 사업 비율만큼만 GST 공제
        claim = round(signed * pct / 100 - gst_part, 2)
        boxes[box] += claim
        lines.append({**t, "box": box, "gst": gst_part, "pct": pct, "claim": claim})
        if box not in INCOME_BOXES + ("none",) and t["amount"] < 0:
            if not t["receipts"]:
                warn.append(("no_receipt", t))
            if -t["amount"] > 1000:
                warn.append(("asset", t))
    home = s.get("home", {})
    total_m2, biz_m2 = float(home.get("total_m2") or 0), float(home.get("business_m2") or 0)
    share = biz_m2 / total_m2 if total_m2 else 0
    costs = {k: float(home.get(k) or 0) for k in HOME_COSTS}
    home_area = round(sum(costs.values()) * share, 2)
    home_sqm = round((costs["mortgage_interest"] + costs["rates"] + costs["rent"]) * share + biz_m2 * sqm_rate, 2) if sqm_rate else None
    home_method = "sqm" if home.get("method") == "sqm" and sqm_rate else "area"
    boxes["15"] += home_sqm if home_method == "sqm" else home_area
    for b, key in zip(MANUAL_BOXES, ("opening_stock", "closing_stock", "asset_gain")):
        boxes[b] = float(s.get(key) or 0)
    sales = boxes["1"]
    cost_of_sales = boxes["2"] + boxes["3"] - boxes["4"]  # IR3B 5칸
    net = round(sales - cost_of_sales + boxes["7"] - sum(boxes[b] for b in EXPENSE_BOXES) + boxes["28"], 2)  # 29칸
    notes = []
    if home.get("method") == "sqm" and not sqm_rate:
        notes.append(("sqm", f"{fy} 세금 연도의 m² 단가를 앱이 몰라서 면적 비율 방식으로 계산했어요."))
    if any(l["box"] == "19" for l in lines) and not vehicle_pct:
        notes.append(("vehicle", "차량 비용이 있는데 사업 비율이 0% 예요. 로그북 비율을 넣거나, 로그북이 없으면 최대 25% 예요."))
    if not gst and sales > 60000:
        notes.append(("gst", "1년 매출이 $60,000 를 넘었어요. GST 등록 의무 기준이에요 (IRD)."))
    if net > 0 and net * 0.17 > 5000:
        notes.append(("provisional", "남은 세금이 $5,000 를 넘을 수 있어요. 다음 해 중간예납(provisional tax) 대상인지 회계사와 확인하세요."))
    return {"fy": fy, "from": start, "to": stop, "gst": gst, "gstPeriod": s.get("gst_period", 2), "vehiclePct": vehicle_pct,
            "stock": {k: s.get(k, "") for k in ("opening_stock", "closing_stock", "asset_gain")}, "costOfSales": round(cost_of_sales, 2),
            "home": {**home, "share": round(share * 100, 1), "area": home_area, "sqm": home_sqm, "method": home_method, "rate": sqm_rate},
            "boxes": [{"box": b, "en": en, "ko": ko, "amount": round(boxes[b], 2)} for b, en, ko in IR3B if b != "none"],
            "net": net, "lines": lines, "notes": notes,
            "noReceipt": [t for k, t in warn if k == "no_receipt"], "assets": [t for k, t in warn if k == "asset"],
            "gstPeriods": gst_periods(lines, fy, int(s.get("gst_period", 2))) if gst else [],
            "categories": sorted({t["category"] for t in rows}), "map": mapping,
            "boxNames": [{"box": b, "en": en, "ko": ko} for b, en, ko in IR3B if b not in MANUAL_BOXES]}


def gst_periods(lines: list[dict], fy: int, months: int) -> list[dict]:
    """대차대조일 3월 31일 기준 · 2개월(5·7·9·11·1·3월 끝) 또는 6개월(9·3월 끝). 기한 = 다음 달 28일 (11월→1/15, 3월→5/7)."""
    ends = [(fy - 1, 5), (fy - 1, 7), (fy - 1, 9), (fy - 1, 11), (fy, 1), (fy, 3)] if months == 2 else [(fy - 1, 9), (fy, 3)]
    out, prev = [], f"{fy - 1}-04-01"
    for y, m in ends:
        last = date.fromordinal(date(y + (m == 12), m % 12 + 1, 1).toordinal() - 1).isoformat()
        inside = [l for l in lines if prev <= l["date"] <= last and l["box"] != "none"]
        sales = sum(l["amount"] for l in inside if l["box"] in INCOME_BOXES and l["gst"])
        buys = sum(-l["amount"] * l["pct"] / 100 for l in inside if l["box"] not in INCOME_BOXES and l["gst"])
        gst_net = sum(l["gst"] for l in inside if l["box"] in INCOME_BOXES) - sum(l["gst"] for l in inside if l["box"] not in INCOME_BOXES)
        due = date.fromisoformat({11: f"{y + 1}-01-15", 3: f"{y}-05-07"}.get(m) or date(y + (m == 12), m % 12 + 1, 28).isoformat())
        if due.weekday() >= 5:  # 주말이면 다음 월요일 (공휴일은 직접 확인)
            due = date.fromordinal(due.toordinal() + 7 - due.weekday())
        out.append({"end": last, "box5": round(sales, 2), "box11": round(buys, 2), "box15": round(gst_net, 2), "due": due.isoformat()})
        prev = date.fromordinal(date.fromisoformat(last).toordinal() + 1).isoformat()
    return out


def _receipt_files(con, tx_ids: list[int]) -> list[tuple[str, str]]:
    if not tx_ids:
        return []
    marks = ",".join("?" * len(tx_ids))
    out = []
    for r in con.execute(f"""SELECT r.id, r.file, t.date, t.description, t.amount FROM receipts r JOIN transactions t ON t.id = r.tx_id
                             WHERE r.tx_id IN ({marks})""", tx_ids):
        path = receipts.DIR / r["file"]
        if path.exists():
            payee = re.sub(r"[^A-Za-z0-9]+", "-", r["description"])[:30].strip("-") or "receipt"
            out.append((f"receipts/{r['date']}_{payee}_{abs(r['amount']):.2f}_{r['id']}{path.suffix}", str(path)))
    return out


def year_end_files(con, lang: str, fy: int | None = None) -> tuple[dict[str, str], list[tuple[str, str]]]:
    d = year_end(con, fy)
    files = {
        "01_ir3b_summary.csv": _csv(_head([("Box", "칸"), ("Box_name", "칸 이름"), ("Amount", "금액"), ("GST_basis", "GST")], lang),
                                    [[b["box"], b["en"] if lang == "en" else f"{b['ko']} ({b['en']})", b["amount"],
                                      "excl GST" if d["gst"] else "incl GST"] for b in d["boxes"]]
                                    + [["29", "Net income" if lang == "en" else "순소득 (Net income)", d["net"], ""]]),
        "02_cashbook.csv": _csv(_head([("Date", "날짜"), ("Account", "계좌"), ("Description", "내용"), ("Bank_amount", "통장 금액"),
                                       ("GST", "GST"), ("Business_pct", "사업 비율"), ("Claim_amount", "청구액"), ("IR3B_box", "IR3B 칸"),
                                       ("App_category", "앱 카테고리"), ("Receipt", "영수증")], lang),
                                [[l["date"], l["account"], l["description"], l["amount"], l["gst"], l["pct"], l["claim"],
                                  _name(BOX[l["box"]], lang), l["category"], "yes" if l["receipts"] else "MISSING"] for l in d["lines"]]),
        "03_xero_bank.csv": _csv(["Date", "Amount", "Payee", "Description", "Reference"],
                                 [[date.fromisoformat(l["date"]).strftime("%d/%m/%Y"), l["amount"], l["description"][:50], l["description"], l["category"]] for l in d["lines"]]),
        "04_home_office.csv": _csv(_head([("Item", "항목"), ("Value", "값")], lang), [
            ["Total_m2", d["home"].get("total_m2", "")], ["Business_m2", d["home"].get("business_m2", "")], ["Business_share_pct", d["home"]["share"]],
            *[[k, d["home"].get(k, "")] for k in HOME_COSTS],
            ["Claim_floor_area_method", d["home"]["area"]], [f"Claim_square_metre_method (rate {d['home']['rate'] or 'unknown'})", d["home"]["sqm"] if d["home"]["sqm"] is not None else ""],
            ["Method_chosen", d["home"]["method"]]]),
        "05_vehicle.csv": _csv(_head([("Item", "항목"), ("Value", "값")], lang), [["Business_pct", d["vehiclePct"]],
                               ["Note", "Logbook: 90 consecutive days, valid 3 years unless use changes by more than 20%. No logbook: max 25%."]]),
        "06_check_these.csv": _csv(_head([("Type", "종류"), ("Date", "날짜"), ("Description", "내용"), ("Amount", "금액")], lang),
                                   [["No receipt" if lang == "en" else "영수증 없음 (No receipt)", t["date"], t["description"], t["amount"]] for t in d["noReceipt"]]
                                   + [["Over $1,000 - asset?" if lang == "en" else "$1,000 초과 - 자산? (Asset?)", t["date"], t["description"], t["amount"]] for t in d["assets"]]),
        "07_accountant_questions.csv": _csv(_head([("Question", "질문"), ("Answer", "답")], lang), [[q, ""] for q in (
            ["Closing balance of every account at 31 March", "Opening and closing stock / work in progress", "Money owed to you and by you at 31 March",
             "Assets bought (over $1,000) or sold this year", "Business costs paid from a personal account", "Private use share of shared costs",
             "Cash sales not banked", "ACC invoices and levies paid", "Provisional tax and GST paid", "Income protection insurance premiums",
             "Has the business changed this year?"] if lang == "en" else
            ["3월 31일 모든 계좌 잔액", "기초·기말 재고 / 진행 중인 일", "3월 31일 받을 돈·줄 돈", "올해 산($1,000 초과)·판 자산",
             "개인 계좌로 낸 사업 비용", "같이 쓰는 비용의 개인 사용 비율", "통장에 안 넣은 현금 매출", "ACC 고지서·낸 부담금",
             "낸 중간예납세·GST", "소득보장보험료", "올해 사업에 바뀐 게 있나요?"])]),
    }
    if d["gst"]:
        files["08_gst_periods.csv"] = _csv(_head([("Period_end", "기간 끝"), ("Box5_sales_incl", "5칸 매출"), ("Box11_purchases_incl", "11칸 매입"),
                                                  ("Box15_gst_to_pay_or_refund", "15칸 낼 GST(음수=환급)"), ("Due_date", "기한")], lang),
                                           [[p["end"], p["box5"], p["box11"], p["box15"], p["due"]] for p in d["gstPeriods"]])
    return files, _receipt_files(con, [l["id"] for l in d["lines"] if l["receipts"]])

# ── 3. 기부금 환급 (IR526) ─────────────────────────────
DONATION_CATS = ["헌금·기부"]


def donations(con, fy: int | None = None) -> dict:
    fy = fy or tax_year() - 1
    start, stop = fy_range(fy)
    s = get_settings(con, "donation", fy)
    cats = s.get("cats") or DONATION_CATS
    status = s.get("status", {})
    old = s.get("excluded", {})
    excluded = {str(k) for k in old} if isinstance(old, list) else {k for k, v in old.items() if v}  # 12-14 전 저장 형식(목록)도 읽음
    rows = []
    for r in _rows(con, start, stop):
        t = dict(r)
        if t["category"] in cats and t["amount"] < 0:
            eligible = abs(t["amount"]) >= 5 and str(t["id"]) not in excluded
            rows.append({**t, "eligible": eligible, "status": status.get(str(t["id"]), "not_claimed")})
    total = sum(abs(t["amount"]) for t in rows if t["eligible"])
    with_receipt = sum(abs(t["amount"]) for t in rows if t["eligible"] and t["receipts"])  # 영수증이 있어야 청구됨
    income = s.get("taxable_income", "")
    capped_total = min(with_receipt, float(income)) if income != "" else with_receipt  # 0 도 상한
    return {"fy": fy, "from": start, "to": stop, "rows": rows, "total": round(total, 2), "withReceipt": round(with_receipt, 2),
            "credit": round(capped_total / 3, 2), "capped": capped_total < with_receipt, "taxableIncome": s.get("taxable_income", ""), "deadline": f"{fy + 4}-03-31", "cats": cats,
            "noReceipt": sum(1 for t in rows if t["eligible"] and not t["receipts"])}


STATUS = {"not_claimed": ("Not claimed", "미청구"), "submitted": ("Submitted in myIR", "제출함"), "refunded": ("Refunded", "환급받음")}


def donation_files(con, lang: str, fy: int | None = None) -> tuple[dict[str, str], list[tuple[str, str]]]:
    d = donations(con, fy)
    files = {
        "01_donations.csv": _csv(_head([("Date", "날짜"), ("Organisation", "단체"), ("Amount", "금액"), ("Eligible", "대상"),
                                        ("Receipt", "영수증"), ("myIR_status", "청구 상태"), ("Claim_deadline", "기한")], lang),
                                 [[t["date"], t["description"], abs(t["amount"]), "yes" if t["eligible"] else "no",
                                   "yes" if t["receipts"] else "MISSING", _name((0, *STATUS[t["status"]]), lang), d["deadline"]] for t in d["rows"]]),
        "02_summary.csv": _csv(_head([("Tax_year", "세금 연도"), ("Eligible_total", "대상 합계"), ("With_receipt", "영수증 있는 합계"), ("Estimated_credit", "예상 환급")], lang),
                               [[f"{d['from']} ~ {d['to']}", d["total"], d["withReceipt"], d["credit"]]]),
    }
    return files, _receipt_files(con, [t["id"] for t in d["rows"] if t["receipts"]])

# ── 내려받기 ─────────────────────────────────────────

def build_zip(con, section: str, lang: str, fy: int | None = None) -> tuple[str, bytes]:
    if lang not in ("en", "ko"):
        raise ValueError("언어는 en 이나 ko 예요.")
    if section == "loan":
        files, photos, name = loan_files(con, lang), [], f"loan_pack_{date.today():%Y%m%d}"
    elif section == "yearend":
        files, photos = year_end_files(con, lang, fy)
        name = f"year_end_FY{fy or tax_year() - 1}"
    elif section == "donation":
        files, photos = donation_files(con, lang, fy)
        name = f"donations_FY{fy or tax_year() - 1}"
    else:
        raise ValueError("알 수 없는 칸이에요.")
    en, ko = DISCLAIMER[section]
    readme = en if lang == "en" else f"{ko}\n\n(English) {en}\n\n이 한국어판은 읽기용이에요. 기록에는 영어판을 쓰세요."
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", "﻿" + readme if lang == "ko" else readme)
        for fname, text in files.items():
            z.writestr(fname, text if fname.startswith("03_xero") else "\ufeff" + text)  # 엑셀 한글 깨짐 방지 · Xero 용은 BOM 없음
        for arc, path in photos:
            z.write(path, arc)
    return f"{name}_{lang}.zip", buf.getvalue()
