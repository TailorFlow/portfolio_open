"""PC 의 Claude 앱이 내 자산관리 서버 숫자를 '읽기만' 하는 연결 (MCP, 표준입출력).

서버에서 계산한 숫자만 돌려주고, 모든 결과에 기간·출처·갱신일을 붙인다. 쓰기·백업 다운로드는 서버가 막는다.
설정 (Claude 등록 때 환경변수로):
  PORTFOLIO_URL         예: http://127.0.0.1:8450
  PORTFOLIO_READ_TOKEN  서버 .env 의 같은 값
실행 확인: python portfolio_mcp.py --check
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date

from mcp.server.fastmcp import FastMCP

BASE = os.getenv("PORTFOLIO_URL", "http://127.0.0.1:8450").rstrip("/")
GROUPS = {"cash": "현금·예금", "income": "안정수익", "growth": "장기성장", "crypto": "크립토", "debt": "부채"}
ACCOUNT = re.compile(r"\b\d{2}-\d{4}-\s?(\d{7})-\d{2,3}\b")

mcp = FastMCP("portfolio", instructions="""
사용자의 개인 자산관리 서버(뉴질랜드, NZD)를 읽기만 하는 도구입니다.
- 숫자는 절대 추측하지 말고 반드시 이 도구들의 결과만 근거로 답하세요. 계산이 필요하면 project / goal_eta 도구를 쓰세요.
- 모든 답 끝에 근거를 붙이세요: 기간, 출처(도구 이름), 갱신일(as_of), 계산 가정.
- 저축률 = (수입 − 지출) ÷ 수입. 내 계좌끼리 옮긴 돈, 카드 대금, 투자 계좌로 보낸 돈은 지출이 아닙니다.
- 급여는 2주마다라서 '급여 주기'가 기본 단위입니다. 월은 26/12 로 환산합니다.
- 특정 종목·코인을 사라/팔라는 투자 권유는 하지 말고, 지출·저축·목표 같은 가계 관리 범위에서 답하세요.
- 한국어로, 짧고 쉽게 답하세요.
""")


def get(path: str, **params) -> dict:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
    request = urllib.request.Request(f"{BASE}/api/{path}{'?' + query if query else ''}", headers={
        "Authorization": f"Bearer {os.environ['PORTFOLIO_READ_TOKEN']}", "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=20) as response:
        if "/login" in response.url:
            raise RuntimeError("서버가 읽기 토큰을 거부했습니다. PORTFOLIO_READ_TOKEN 을 확인하세요.")
        return json.loads(response.read())


def mask(text: str) -> str:
    return ACCOUNT.sub(lambda m: f"계좌…{m.group(1)[-4:]}", text)


def valued_assets() -> tuple[list[dict], dict]:
    """자산마다 NZD 평가액. 크립토는 수량 × 공개 시세, 외화는 서버가 받은 환율."""
    assets = get("assets")["assets"]
    prices = get("prices")
    fx = {"NZD": 1, **(prices.get("fx") or {})}
    out = []
    for a in assets:
        if a["archived"]:
            continue
        value = a["value"] or 0
        quote = (prices.get("prices") or {}).get(a.get("priceId") or "")
        if a["group"] == "crypto" and quote and a.get("quantity") is not None:
            value = a["quantity"] * quote["usd"]
        out.append({"id": a["id"], "group": GROUPS[a["group"]], "name": f"{a['institution']} {a['name']}", "currency": a["currency"],
                    "value": round(value, 2), "nzd": round(value * fx.get(a["currency"], 1), 2),
                    "liquid": a.get("liquid", True), "updated": a["updated"], "debt": a["group"] == "debt"})
    return out, {"fx": fx, "fxDate": prices.get("fxDate"), "pricesFetched": prices.get("fetchedAt")}


@mcp.tool()
def overview() -> dict:
    """지금 순자산·쓸 수 있는 순자산(KiwiSaver 제외)·자산군별 합계·자산 목록과 갱신일."""
    assets, meta = valued_assets()
    by_group: dict[str, float] = defaultdict(float)
    for a in assets:
        by_group[a["group"]] += a["nzd"]
    debt = sum(a["nzd"] for a in assets if a["debt"])
    gross = sum(a["nzd"] for a in assets if not a["debt"])
    locked = sum(a["nzd"] for a in assets if not a["liquid"] and not a["debt"])
    return {"netWorth": round(gross - debt, 2), "spendableNetWorth": round(gross - debt - locked, 2),
            "byGroup": {k: round(v, 2) for k, v in by_group.items()}, "assets": assets, **meta,
            "as_of": date.today().isoformat(), "source": "overview (서버 자산 원장 + CoinGecko 시세 + ECB 환율)"}


@mcp.tool()
def cashflow(by: str = "cycle", count: int = 6) -> dict:
    """급여 주기(by='cycle', 2주) 또는 월(by='month')별 수입·지출·저축·저축률·카테고리별 지출. 최신이 먼저."""
    data = get("cashflow", by=by)
    return {"periods": data["periods"][:max(1, min(count, 60))], "source": f"cashflow(by={by})",
            "note": "open=true 는 아직 진행 중인 기간. missing 은 그 기간을 다 덮지 못한 은행 파일."}


@mcp.tool()
def plan() -> dict:
    """최근 급여 6번 평균(월 환산), 이번 주기 카테고리별 지출과 예산 한도, 목표별 현재 금액·목표 금액·예상 달성 달."""
    data = get("plan")
    assets = {a["id"]: a for a in valued_assets()[0]}
    goals = []
    for g in data["goals"]:
        target = g["target"] if g["target"] is not None else data["perMonth"]["expense"] * (g["months"] or 6)
        current = sum(assets[i]["nzd"] for i in g["asset_ids"] if i in assets)
        goals.append({"name": g["name"], "target": round(target, 2), "current": round(current, 2), "monthly": g["monthly"],
                      "annualRatePct": g["rate"], "monthsToGoal": goal_eta(current, target, g["monthly"], g["rate"])["months"],
                      "basis": f"생활비 {g['months']}달치 × 한 달 지출" if g["months"] else "금액 목표"})
    return {**data, "goals": goals, "source": "plan (최근 끝난 급여 주기 평균)", "as_of": date.today().isoformat()}


@mcp.tool()
def transactions(search: str = "", category: str = "", kind: str = "", date_from: str = "", date_to: str = "", limit: int = 50) -> dict:
    """거래 찾기. kind: income|expense|transfer|saving|debt. 날짜 YYYY-MM-DD. 금액은 들어오면 +, 나가면 −. 계좌번호는 가림."""
    data = get("transactions", q=search, category=category, kind=kind, **{"from": date_from, "to": date_to})
    rows = data["transactions"]
    total = round(sum(r["amount"] for r in rows), 2)
    shown = [{"date": r["date"], "account": r["account"], "description": mask(r["description"]), "amount": r["amount"],
              "kind": r["kind"], "category": r["category"]} for r in rows[:max(1, min(limit, 200))]]
    return {"count": len(rows), "total": total, "truncated": len(rows) >= 1000, "rows": shown,
            "source": "transactions (은행 CSV 에서 가져온 거래)"}


@mcp.tool()
def spending_by_category(date_from: str, date_to: str) -> dict:
    """기간 안의 지출을 카테고리별로 합산 (환불·조인트에서 돌려받은 돈은 빠짐). 큰 순서."""
    rows = get("transactions", kind="expense", **{"from": date_from, "to": date_to})["transactions"]
    by_cat: dict[str, float] = defaultdict(float)
    for r in rows:
        by_cat[r["category"]] -= r["amount"]
    ordered = sorted(((k, round(v, 2)) for k, v in by_cat.items()), key=lambda kv: -kv[1])
    return {"from": date_from, "to": date_to, "total": round(sum(by_cat.values()), 2), "byCategory": dict(ordered),
            "truncated": len(rows) >= 1000, "source": "transactions(kind=expense)"}


@mcp.tool()
def project(monthly: float, years: float, annual_rate_pct: float = 0.0, start: float = 0.0) -> dict:
    """매달 monthly 를 넣고 연 annual_rate_pct% 로 불어날 때 years 년 뒤 금액 (월 복리). 가정일 뿐 보장 아님."""
    r = annual_rate_pct / 100 / 12
    value = start
    for _ in range(round(years * 12)):
        value = value * (1 + r) + monthly
    paid = start + monthly * round(years * 12)
    return {"futureValue": round(value, 2), "contributed": round(paid, 2), "growth": round(value - paid, 2),
            "assumption": f"월 {monthly:,.0f} · {years}년 · 연 {annual_rate_pct}% 월복리"}


@mcp.tool()
def goal_eta(current: float, target: float, monthly: float, annual_rate_pct: float = 0.0) -> dict:
    """지금 current 에서 매달 monthly 를 넣으면 target 까지 몇 달인지. 50년 안에 못 닿으면 months=None."""
    if current >= target:
        return {"months": 0}
    r = annual_rate_pct / 100 / 12
    value = current
    for month in range(1, 601):
        value = value * (1 + r) + monthly
        if value >= target:
            return {"months": month}
    return {"months": None}


@mcp.tool()
def reminders() -> dict:
    """지금 올려야 할 은행 파일·급여명세서 (마지막 파일 뒤 2주 지난 것)."""
    return {**get("reminders"), "source": "reminders"}


if __name__ == "__main__":
    if "--check" in sys.argv:
        o = overview()
        print("연결 OK · 순자산", o["netWorth"], "· 자산", len(o["assets"]), "개 · 최근 주기", cashflow(count=1)["periods"][0]["start"])
    else:
        mcp.run()
