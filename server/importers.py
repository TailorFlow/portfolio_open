"""은행 CSV · 급여명세서 PDF 읽기. DB를 건드리지 않고 dict 목록만 돌려준다."""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime

ACCOUNT_RE = re.compile(r"(?<!\d)(\d{2})[- ]?(\d{4})[- ]?(\d{7})[- ]?(\d{2,3})(?!\d)")  # "FC06-0229-…" 도 잡게 \b 안 씀


def account_key(text: str) -> str | None:
    """'12-3456- 0123456-00' / '01-0123-0456789-01' / '12-3456-0123456-000' → '12-3456-0123456-0' 같은 비교용 키."""
    match = ACCOUNT_RE.search(text.replace("- ", "-"))
    if not match:
        return None
    bank, branch, number, suffix = match.groups()
    return f"{bank}-{branch}-{number}-{int(suffix)}"


def all_account_keys(text: str) -> list[str]:
    return [f"{b}-{br}-{n}-{int(s)}" for b, br, n, s in ACCOUNT_RE.findall(text.replace("- ", "-"))]


def _money(raw: str) -> float:
    return round(float(raw.replace("$", "").replace(",", "").strip()), 2)


def _with_fingerprints(rows: list[dict], key: str) -> list[dict]:
    """고유번호가 없는 은행용: 같은 날 같은 내용이 여러 번이면 순번을 붙여 구분."""
    seen: dict[str, int] = {}
    for row in rows:
        base = f"{key}|{row['date']}|{row['amount']:.2f}|{row['description']}"
        seen[base] = seen.get(base, 0) + 1
        row["fingerprint"] = f"{base}|{seen[base]}"
    return rows


def parse_asb(text: str) -> dict:
    """ASB 계좌·카드 Export…csv. 머리줄(계좌번호·기간·잔액) + 표."""
    lines = text.lstrip("﻿").splitlines()
    head = "\n".join(lines[:8])
    start = next(i for i, line in enumerate(lines) if line.startswith("Date"))
    table = csv.DictReader(line for line in lines[start:] if line.strip())
    card = re.search(r"Card Number \S*?(\d{4})\b", head)
    if card:
        key, label = f"card-{card.group(1)}", f"ASB 카드 …{card.group(1)}"
    else:
        found = re.search(r"Bank (\d+); Branch (\d+); Account (\d+)-(\d+) \(([^)]*)\)", head)
        bank, branch, number, suffix, name = found.groups()
        key, label = f"{bank}-{branch}-{number}-{int(suffix)}", f"ASB {name} …{number[-4:]}"
    balance = re.search(r"Ledger Balance : (-?[\d,.]+) as of (\d{8})", head)
    span = re.search(r"From date (\d{8}).*?To date (\d{8})", head, re.S)
    rows = []
    for raw in table:
        date = datetime.strptime(raw.get("Date of Transaction") or raw["Date"], "%Y/%m/%d").date().isoformat()
        amount = _money(raw["Amount"])
        if card:
            amount = -amount  # 카드 CSV는 사용 = +, 납부 = − → 계좌 기준(나가면 −)으로 뒤집음
        parts = [raw.get("Tran Type"), raw.get("Payee"), raw.get("Memo"), raw.get("Description")]
        description = " ".join(p.strip() for p in parts if p and p.strip())
        rows.append({"date": date, "amount": amount, "description": description,
                     "fingerprint": f"{key}|{raw['Unique Id']}"})
    return {
        "source": "asb-card" if card else "asb",
        "key": key,
        "label": label,
        "rows": rows,
        "closing_balance": _money(balance.group(1)) if balance and not card else None,
        "balance_date": datetime.strptime(balance.group(2), "%Y%m%d").date().isoformat() if balance and not card else None,
        "period": tuple(datetime.strptime(d, "%Y%m%d").date().isoformat() for d in span.groups()) if span else None,
    }


def parse_anz(text: str, filename: str) -> dict:
    """ANZ 06-…-01_Transactions_….csv. 계좌번호는 파일 이름에만 있다. 잔액·고유번호 없음."""
    key = account_key(filename)
    if not key:
        raise ValueError("ANZ 파일 이름에서 계좌번호를 찾지 못했습니다. 은행에서 받은 이름 그대로 올려 주세요.")
    rows = []
    for raw in csv.DictReader(io.StringIO(text.lstrip("﻿"))):
        parts = [raw["Type"], raw["Details"], raw["Particulars"], raw["Code"], raw["Reference"]]
        rows.append({
            "date": datetime.strptime(raw["Date"], "%d/%m/%Y").date().isoformat(),
            "amount": _money(raw["Amount"]),
            "description": " ".join(p.strip() for p in parts if p and p.strip()),
        })
    rows.reverse()  # ANZ는 최신이 위 → 날짜 순으로
    span = re.search(r"_(\d{4}-\d{2}-\d{2})_(\d{4}-\d{2}-\d{2})", filename)
    return {"source": "anz", "key": key, "label": f"ANZ …{key.split('-')[2][-4:]}-{key.split('-')[3]:0>2}",
            "rows": _with_fingerprints(rows, key), "closing_balance": None, "balance_date": None,
            "period": span.groups() if span else None}


def parse_bank_file(filename: str, text: str) -> dict:
    first = text.lstrip("﻿")[:200]
    if first.startswith("Created date"):
        return parse_asb(text)
    if first.startswith("Type,Details,Particulars"):
        return parse_anz(text, filename)
    raise ValueError("알 수 없는 파일 형식입니다. ASB Export…csv 또는 ANZ …_Transactions_….csv 를 올려 주세요.")


def parse_payslip(pdf_bytes: bytes) -> dict:
    """급여명세서 PDF(글자 있는 PDF)에서 숫자만 뽑는다. IRD 번호·주소는 버린다."""
    from pypdf import PdfReader

    pages = PdfReader(io.BytesIO(pdf_bytes)).pages
    if len(pages) > 5:  # 급여명세서는 1~2쪽 · 큰 PDF 로 서버를 붙잡지 못하게
        raise ValueError("급여명세서 PDF 는 5쪽까지만 읽어요.")
    text = "\n".join(page.extract_text() or "" for page in pages)
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    def find(pattern: str) -> float | None:
        match = re.search(pattern, text)
        return _money(match.group(1)) if match else None

    period = re.search(r"\b(\d{2}/\d{2}/\d{4})\b", text)
    summary = text[text.find("Summary this pay"):]
    result = {
        "period_end": datetime.strptime(period.group(1), "%d/%m/%Y").date().isoformat() if period else None,
        "gross": _money(m.group(1)) if (m := re.search(r"Taxable Payments \$([\d,.]+)", summary)) else None,
        "total_deductions": find(r"Total Deductions \$([\d,.]+)"),
        "net": find(r"Net Pay \$([\d,.]+)"),
        "paye": None,
        "ks_employee": None,
        "ks_employer_ytd": None,
    }
    # 공제 항목: 입금 계좌 줄 바로 뒤에 이름들이 나오고, 이어서 같은 순서로 금액이 나온다.
    deposit = next((i for i, line in enumerate(lines) if re.fullmatch(r"\d{2}-\d{4}-\d{7}-\d{2,3}", line)), None)
    if deposit is not None:
        names, amounts, i = [], [], deposit + 1
        while i < len(lines) and not lines[i].startswith("$"):
            names.append(lines[i]); i += 1
        while i < len(lines) and lines[i].startswith("$") and len(amounts) < len(names):
            amounts.append(_money(lines[i])); i += 1
        for name, amount in zip(names, amounts):
            if name.lower().startswith("kiwisaver"):
                result["ks_employee"] = amount
            elif name.startswith("P.A.Y.E"):
                result["paye"] = amount
    # 연간 누계: "PAYE $x" 다음 세 줄 = Taxable Deductions, KiwiSaver Employer, KiwiSaver Employee
    # ponytail: 이 회사 양식 순서에 기댐. 양식이 바뀌면 None → 화면에서 직접 입력.
    paye_ytd = next((i for i, line in enumerate(lines) if line.startswith("PAYE $")), None)
    if paye_ytd is not None and paye_ytd + 2 < len(lines) and lines[paye_ytd + 2].startswith("$"):
        result["ks_employer_ytd"] = _money(lines[paye_ytd + 2])
    known = [result["ks_employee"], result["paye"]]
    result["other_deductions"] = (
        round(result["total_deductions"] - sum(known), 2)
        if result["total_deductions"] is not None and None not in known else None
    )
    result["ok"] = None not in (result["period_end"], result["gross"], result["net"], result["paye"], result["ks_employee"])
    return result
