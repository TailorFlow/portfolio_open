# AI 질문 연결 (PC 의 Claude 앱 → 자산관리 서버, 읽기 전용)

준비: `pip install mcp` (이 연결만 쓰는 패키지)

- `portfolio_mcp.py` : Claude 가 쓰는 도구 모음 (overview · cashflow · plan · transactions · spending_by_category · project · goal_eta · reminders)
- 서버는 `PORTFOLIO_READ_TOKEN` (서버 `server/.env`) 으로 **GET 6개**(assets · prices · cashflow · plan · transactions · reminders)만 열어 준다. 쓰기·백업·영수증 사진·화면은 막힘.
- 이 도구가 읽은 숫자와 가게 이름은 Claude 로 전달된다 (거래 설명 속 계좌·카드 번호는 가림).
- Claude Code 에 등록: `claude mcp add --scope user portfolio -e PORTFOLIO_URL=... -e PORTFOLIO_READ_TOKEN=... -- python ai/portfolio_mcp.py`. 확인: `claude mcp list`
- 연결 시험: `PORTFOLIO_READ_TOKEN=... python ai/portfolio_mcp.py --check`
- 토큰 바꾸기: 서버 `.env` 의 값을 바꾸고 재시작 → `claude mcp remove --scope user portfolio` 후 새 값으로 다시 `claude mcp add`.
- 끄기: `claude mcp remove --scope user portfolio` (서버 `.env` 에서 줄을 지우면 토큰도 무효)
