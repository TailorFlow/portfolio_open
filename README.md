# 개인 자산관리 웹 (뉴질랜드용) · Personal finance web app for NZ

[English below](#english)

내 서버에 직접 띄워서 혼자(또는 파트너와 둘이) 쓰는 가계부·자산관리 웹이에요.
데이터는 **내 서버의 SQLite 파일 하나**에만 저장돼요. 이 앱을 만든 사람은 아무 데이터도 받지 않아요.

> ⚠️ 이 앱은 기록·계산 도구예요. 투자·금융 조언이 아니에요. 어떤 종목도 추천하지 않아요.

## 할 수 있는 것

- **2주 급여 주기 가계부**: 급여일 기준으로 수입·지출·저축률을 계산해요. 월 숫자는 26/12로 환산해요.
- **은행 거래 가져오기**: ASB·ANZ CSV를 올리거나, Akahu 개인 앱으로 자동으로 받아와요.
- **급여명세서 PDF**: KiwiSaver 등 공제 항목을 읽어요. 일부 형식만 지원해요.
- **조인트(커플) 가계부**: 파트너 계정은 조인트 가계부만 볼 수 있어요.
- **영수증 사진 읽기**: Groq 무료 API 키가 있을 때만 돼요. 이 기능을 켜면 **영수증 사진이 Groq 서버로 보내져서** 읽혀요. 싫으면 키를 넣지 마세요.
- **세금 탭**: 은행 대출 서류 정리(최근 3개월 생활비를 은행 양식 칸으로, 빚 목록, 은행이 물어볼 거래), 자영업 연말 정리("부업" 카테고리를 IRD IR3B 칸으로, GST 3/23, 재택 사무실·차량 비율, 영수증 없는 비용), 기부금 환급(조건을 맞추면 최대 1/3 예상액, 4년 기한)을 한국어·영어 zip 으로 내려받아요. 세금 조언이 아니고 IRD 에 아무것도 내지 않아요. IRD 는 사업 기록을 영어로 두라고 해서 기록에는 영어판을 쓰세요.
- **자산·목표**: 자산 목록과 순자산, 목표 날짜 계산, 시나리오 계산기, 주간 저축 챌린지가 있어요.
- **코인 시세 자동 반영**: CoinGecko 공개 시세를 써요.
- **AI 질문 연결**: 선택 기능이고, 읽기 전용이에요. Claude 앱에서 내 가계부에 질문할 수 있어요. `ai/README.md`에 설명이 있어요.

## 필요한 것

- Python 3.11 이상
- 계속 켜 둘 서버. 무료 클라우드 VM 등을 쓸 수 있어요. 내 PC에서 시험만 해 볼 수도 있어요.
- HTTPS. 로그인 쿠키가 `Secure`라서, 서버에 띄울 때는 nginx 같은 HTTPS가 꼭 필요해요. `localhost`에서는 그냥 돼요.

## 내 PC에서 먼저 켜 보기

> 💡 어렵다면 ChatGPT·Claude 같은 AI 에게 이 저장소 주소를 주고 "내 PC에 설치해 줘"라고 해 보세요.

**Windows (PowerShell)** — [python.org](https://www.python.org/downloads/) 에서 Python 설치 때 "Add python.exe to PATH" 체크. 이 페이지의 초록 **Code → Download ZIP** 으로 받아 압축을 풀고, 그 폴더에서 오른쪽 클릭 → **터미널에서 열기**:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1      # 막히면: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r server/requirements.txt
Copy-Item server\.env.example server\.env
python -m server.hash_password    # 비밀번호 두 번 → 나온 값을 PORTFOLIO_OWNER_HASH 에
python -c "import secrets; print(secrets.token_urlsafe(48))"   # 나온 값을 PORTFOLIO_SESSION_SECRET 에
notepad server\.env               # 위 두 값 넣고, PORTFOLIO_PUBLIC_PREFIX= 는 빈 값으로
uvicorn server.app:app --port 8450 --env-file server/.env
```

**Mac / Linux**

```bash
git clone https://github.com/TailorFlow/portfolio_open portfolio && cd portfolio
python3 -m venv .venv   # 맥은 python3 (가상환경 안에서는 python)
source .venv/bin/activate
pip install -r server/requirements.txt

cp server/.env.example server/.env
python -m server.hash_password      # 비밀번호를 두 번 입력 → 나온 값을 .env 의 PORTFOLIO_OWNER_HASH 에
python -c "import secrets; print(secrets.token_urlsafe(48))"   # 나온 값을 PORTFOLIO_SESSION_SECRET 에
```

`server/.env` 에서 `PORTFOLIO_PUBLIC_PREFIX=` (빈 값)으로 바꾸고, 파트너를 안 쓰면 파트너 세 줄을 지우세요. 그다음:

```bash
uvicorn server.app:app --port 8450 --env-file server/.env
```

Windows·Mac·Linux 모두 이 한 줄이면 돼요. 셸로 `.env`를 직접 읽지 마세요. 비밀번호 해시에 있는 `$` 글자가 망가져요.

브라우저에서 http://localhost:8450 → `.env` 의 `PORTFOLIO_OWNER`(기본 `me`)와 내 비밀번호로 로그인.
처음 들어가면 개요 맨 위 **🚀 시작하기** 카드가 다음 할 일을 알려 줘요.

## 서버에 띄우기 (Ubuntu + nginx 예시)

1. 저장소를 `/home/ubuntu/portfolio` 에 받고, 위처럼 `.venv` 와 `server/.env` 를 만드세요. `chmod 600 server/.env`.
2. `server/nginx-portfolio.conf` 를 기존 HTTPS `server { }` 블록 안에 넣고 `sudo nginx -t && sudo systemctl reload nginx`.
3. `server/portfolio.service` 를 `/etc/systemd/system/` 에 복사 → `sudo systemctl daemon-reload && sudo systemctl enable --now portfolio`.
4. `https://내도메인/portfolio/` 로 로그인되는지, 로그아웃되는지 확인하세요.

- 워커는 1개로 둬요. 로그인 시도 제한(5번)을 메모리에 기억하기 때문이에요.
- `PORTFOLIO_SESSION_SECRET` 을 바꾸면 모든 로그인이 풀려요.
- **백업** = `server/data/portfolio.db` 파일을 복사하면 돼요. 앱의 가져오기 화면에서도 받을 수 있어요. 영수증 사진은 `server/data/receipts/` 폴더에 따로 있으니(90일 보관) 사진도 남기려면 그 폴더도 복사하세요.

## 선택 기능 설정

모든 값은 `server/.env` 에 넣어요. **키·토큰은 절대 git 에 올리지 마세요.** `.gitignore` 가 `.env` 를 막아 줘요.

| 기능 | 설정 | 얻는 곳 |
|---|---|---|
| 은행 자동 연결 | `AKAHU_APP_TOKEN`, `AKAHU_USER_TOKEN` | https://my.akahu.nz/developers → 개인 앱(Personal App). 내 계좌만 읽어요 |
| 영수증 읽기 | `GROQ_API_KEY` | https://console.groq.com (무료 키) |
| 파트너 로그인 | `PORTFOLIO_PARTNER`, `PORTFOLIO_PARTNER_HASH`, `PORTFOLIO_PARTNER_LABEL` | 해시는 `python -m server.hash_password` 로 따로 하나 더 |
| 조인트 카드 구분 | `PORTFOLIO_MY_CARDS` | 조인트 계좌에서 내 카드 끝 4자리 |
| 조인트 2주 플랜 | `PORTFOLIO_JOINT_PLAN` | `.env.example` 의 예시 JSON 참고 |
| 코인 목록 | `PORTFOLIO_COINS` | CoinGecko id (예: `bitcoin,ethereum`) |
| 주식 라이브 추정 | `PORTFOLIO_STOCK_PROXY` | 자산 id → 같은 지수를 따르는 ETF 기호(야후) |
| AI 질문 연결 | `PORTFOLIO_READ_TOKEN` | 아무 긴 무작위 값. `ai/README.md` 참고 |

은행 CSV 는 ASB·ANZ 인터넷뱅킹에서 내려받은 파일을 가져오기 화면에 끌어다 놓으면 돼요. 다른 은행은 `server/importers.py` 에 형식을 추가해야 해요.

## 테스트

```bash
pip install pytest httpx2   # 테스트에만 필요
python -m pytest server/
```

## 라이선스

MIT. `LICENSE` 파일을 보세요. 이 소프트웨어는 "있는 그대로" 제공돼요. 숫자가 틀려서 생긴 손해에 만든 사람은 책임지지 않아요.

---

<a id="english"></a>
## English

A self-hosted budgeting and net-worth web app for New Zealand, for one person or a couple.
All data lives in **one SQLite file on your own server**. The author receives nothing.

> ⚠️ This is a record-keeping and calculation tool, not financial or investment advice. It does not recommend any product.

**Features:** a fortnightly (pay-cycle) budget with savings rate; ASB/ANZ CSV import or automatic Akahu sync (Personal App); payslip PDF parsing (some formats); a joint/couple budget where the partner login sees only the joint view; receipt photo reading (optional, free Groq key — photos are sent to Groq); a Tax tab (loan application pack from the last 3 months of spending in lender categories, sole trader year-end grouped into IRD IR3B boxes with GST 3/23 and home office/vehicle shares, donation tax credit estimates, up to one third) downloadable as English or Korean zip files — not tax advice, nothing is filed with Inland Revenue; assets, goals, a scenario calculator and a savings challenge; live crypto prices from CoinGecko; an optional read-only Claude MCP connector (`ai/README.md`).

**Quick start (local):** Python 3.11+.

1. `pip install -r server/requirements.txt`
2. `cp server/.env.example server/.env`
3. Set `PORTFOLIO_OWNER_HASH` (from `python -m server.hash_password`) and `PORTFOLIO_SESSION_SECRET` (from `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
4. Set `PORTFOLIO_PUBLIC_PREFIX=` to empty.
5. Run `uvicorn server.app:app --port 8450 --env-file server/.env`. Don't source `.env` in your shell, because the `$` signs in the hash would break.
6. Open http://localhost:8450. The **Get started** card walks you through the rest.

**Deploy:** you need HTTPS, because the session cookie is `Secure`. Use `server/nginx-portfolio.conf` inside your HTTPS server block and `server/portfolio.service` for systemd. Keep one worker, because login throttling is in memory. To back up, copy `server/data/portfolio.db` (and `server/data/receipts/` if you want receipt photos).

**Optional settings:** all go in `server/.env` and are listed in `.env.example`. Never commit keys or tokens.

**Tests:** `pip install pytest httpx2`, then `python -m pytest server/`

**License:** MIT, provided "as is" without warranty.
