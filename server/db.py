"""SQLite 파일 하나. 평가액(valuations)과 활동 기록(activity)은 덧붙이기만 한다."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(os.getenv("PORTFOLIO_DB") or Path(__file__).resolve().parent / "data" / "portfolio.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS assets (
  id TEXT PRIMARY KEY,
  grp TEXT NOT NULL,                 -- cash | income | growth | crypto | debt
  institution TEXT NOT NULL,
  name TEXT NOT NULL,
  currency TEXT NOT NULL DEFAULT 'NZD',
  number TEXT,                       -- 은행 계좌 비교용 키 (importers.account_key) 또는 card-1234
  symbol TEXT, price_id TEXT,        -- 크립토
  cadence INTEGER NOT NULL DEFAULT 0,
  liquid INTEGER NOT NULL DEFAULT 1, -- KiwiSaver = 0
  note TEXT NOT NULL DEFAULT '',
  archived INTEGER NOT NULL DEFAULT 0,
  sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS valuations (
  id INTEGER PRIMARY KEY,
  asset_id TEXT NOT NULL REFERENCES assets(id),
  as_of TEXT NOT NULL,
  value REAL NOT NULL,               -- 자산 통화 기준
  quantity REAL,
  note TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY,
  at TEXT NOT NULL DEFAULT (datetime('now')),
  action TEXT NOT NULL, asset_id TEXT, detail TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY,
  asset_id TEXT NOT NULL REFERENCES assets(id),
  filename TEXT NOT NULL, rows_new INTEGER NOT NULL, rows_dup INTEGER NOT NULL,
  date_from TEXT, date_to TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  undone INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS transactions (
  id INTEGER PRIMARY KEY,
  asset_id TEXT NOT NULL REFERENCES assets(id),
  date TEXT NOT NULL,
  amount REAL NOT NULL,              -- 들어오면 +, 나가면 −
  description TEXT NOT NULL,
  kind TEXT NOT NULL,                -- income | expense | transfer | saving | debt
  category TEXT NOT NULL DEFAULT '미분류',
  manual INTEGER NOT NULL DEFAULT 0, -- 사용자가 직접 고침 → 규칙 다시 적용 안 함
  batch_id INTEGER NOT NULL REFERENCES batches(id),
  fingerprint TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS tx_date ON transactions(date);
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY,
  pattern TEXT NOT NULL,             -- 설명에 들어 있으면 (대소문자 무시)
  kind TEXT NOT NULL,                -- income | expense | transfer | saving | debt | auto(부호로)
  category TEXT,
  priority INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS goals (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  target REAL,                       -- 금액 목표 (비상자금이면 NULL → 월 지출 × months)
  months INTEGER,                    -- 비상자금: 몇 달치
  asset_ids TEXT NOT NULL DEFAULT '[]', -- 이 목표에 세는 자산들 (JSON)
  monthly REAL NOT NULL DEFAULT 0,   -- 매달 더 넣을 돈
  rate REAL NOT NULL DEFAULT 0,      -- 가정 연 수익률 %
  sort INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS loans (
  category TEXT PRIMARY KEY,          -- 이 카테고리의 'debt' 거래 = 이 할부 납부
  annual_rate REAL NOT NULL,          -- 연 이율 %
  anchor_date TEXT NOT NULL,          -- 명세서 날짜
  anchor_balance REAL NOT NULL        -- 그날 잔액 (그 전 납부까지 반영된 값)
);
CREATE TABLE IF NOT EXISTS budgets (
  category TEXT PRIMARY KEY,
  per_cycle REAL NOT NULL            -- 급여 주기(2주)당 한도
);
CREATE TABLE IF NOT EXISTS budget_log (     -- 한도를 언제 얼마에서 얼마로 바꿨나
  at TEXT NOT NULL DEFAULT (datetime('now')), category TEXT NOT NULL, old REAL, new REAL
);
CREATE TABLE IF NOT EXISTS challenges (     -- 주간 저축 챌린지 (마지막 줄이 지금 것)
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, weekly REAL NOT NULL, start TEXT NOT NULL,
  accounts TEXT NOT NULL DEFAULT '[]'       -- 저축 통장 — 이 계좌가 한 주에 늘어난 만큼 셈
);
CREATE TABLE IF NOT EXISTS buy_done (       -- 매달 1일 매수 알림: 다 샀다고 누른 달 ('2026-12')
  month TEXT PRIMARY KEY, at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS payslips (
  period_end TEXT PRIMARY KEY,
  gross REAL NOT NULL, paye REAL NOT NULL, ks_employee REAL NOT NULL,
  ks_employer REAL NOT NULL, ks_employer_ytd REAL, ks_employer_estimated INTEGER NOT NULL DEFAULT 0,
  other_deductions REAL NOT NULL DEFAULT 0, net REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tx_items (       -- 11-20 영수증 품목: 거래 하나를 품목별로 · 잘 씀(good)/아까움(bad)
  id INTEGER PRIMARY KEY, tx_id INTEGER NOT NULL, name TEXT NOT NULL, amount REAL NOT NULL, verdict TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS receipts (       -- 11-20 영수증 사진 (파일은 data/receipts/) · parsed = 읽은 품목 JSON
  id INTEGER PRIMARY KEY, tx_id INTEGER NOT NULL, file TEXT NOT NULL, parsed TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS tax_settings (   -- 세금 탭: 칸 연결·직접 입력값 (section → JSON)
  section TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS ledger_goals (   -- 11-20 다음 달 카테고리 목표 (내 가계부 · 조인트 따로)
  scope TEXT NOT NULL, month TEXT NOT NULL, category TEXT NOT NULL, amount REAL NOT NULL, PRIMARY KEY (scope, month, category)
);
CREATE TABLE IF NOT EXISTS categories (     -- 11-20 내가 만든 카테고리 · 기본 카테고리의 종류 바꾸기 · 지운 것(hidden)
  name TEXT PRIMARY KEY, grp TEXT NOT NULL, hidden INTEGER NOT NULL DEFAULT 0
);
"""

# 처음 한 번 넣는 분류 규칙. 사용자가 거래 화면에서 고치면 우선순위 높은 규칙이 더해진다.
DEFAULT_RULES = [
    ("PAYMENT RECEIVED THANK YOU", "transfer", "카드 대금"),
    ("TO CARD ", "transfer", "카드 대금"),
    ("Wise", "expense", "해외 송금"),
    ("Credit Interest Paid", "income", "이자"),
    ("Withholding Tax", "income", "이자"),
    ("Insurance", "expense", "보험"),
    ("Bank Fee", "expense", "수수료"),
    ("Debit Interest", "expense", "수수료"),
    ("Atm Debit", "expense", "현금 인출"),
    ("Netflix", "expense", "구독"),
    ("YouTube", "expense", "구독"),
    ("Spotify", "expense", "구독"),
]


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(path or DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    try:  # 11-18 에 만든 챌린지 표에 '저축 통장' 칸 더하기 (이미 있으면 그냥 넘어감)
        con.execute("ALTER TABLE challenges ADD COLUMN accounts TEXT NOT NULL DEFAULT '[]'")
    except sqlite3.OperationalError:
        pass
    try:  # 11-19 조인트처럼 같이 쓰는 계좌: 내 가계부에서 빼고 '조인트 가계부'로
        con.execute("ALTER TABLE assets ADD COLUMN shared INTEGER NOT NULL DEFAULT 0")
    except sqlite3.OperationalError:
        pass
    for column in ("note", "verdict"):  # 11-20 거래마다 메모 · 돌아보기(good/ok/bad)
        try:
            con.execute(f"ALTER TABLE transactions ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
        except sqlite3.OperationalError:
            pass
    try:  # 12-11 영수증 보관함: 아직 거래에 안 붙은 사진은 tx_id = 0 · scope = 어느 가계부에서 올렸나
        con.execute("ALTER TABLE receipts ADD COLUMN scope TEXT NOT NULL DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    for column in ("invested", "ref"):  # 11-19 주식: 넣은 돈 합계 · 저장 때 기준 시세(NZD)
        try:
            con.execute(f"ALTER TABLE valuations ADD COLUMN {column} REAL")
        except sqlite3.OperationalError:
            pass
    if not con.execute("SELECT 1 FROM rules LIMIT 1").fetchone():
        con.executemany("INSERT INTO rules (pattern, kind, category) VALUES (?, ?, ?)", DEFAULT_RULES)
        con.commit()
    return con
