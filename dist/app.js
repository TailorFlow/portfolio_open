let FX = { NZD: 1, USD: 1.65, AUD: 1.1 }; // 서버가 실제 환율로 바꿔 줌
const GROUPS = {
  cash: { name: '현금·예금', color: 'var(--cash)' },
  income: { name: '안정수익', color: 'var(--income)' },
  growth: { name: '장기성장', color: 'var(--growth)' },
  crypto: { name: '크립토', color: 'var(--crypto)' },
  debt: { name: '부채', color: 'var(--debt)', debt: true },
};
const PRICE_IDS = {};  // 옛 자산 id → CoinGecko id (예: { btc: 'bitcoin' }). 새 자산은 priceId 를 직접 가짐
// 투자 계획 (선택): [{ id: '자산 id', tone: 'growth', target: .30, monthly: '4주마다 $150' }] · 비워 두면 주식 표·매수 알림 없음
const STOCK_PLAN = [];
const STOCK_TOTAL = {};  // 자산 id → 처음 계획 금액
const BUY_DAY0 = '2026-01-02';  // 4주마다 매수하는 첫날 (BUY_EACH 가 있을 때만)
const addDays = (d, n) => { const x = new Date(`${d}T00:00:00Z`); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const buyDay = i => addDays(BUY_DAY0, 28 * i);
const BUY_EACH = {};  // 4주마다 살 금액: 자산 id → NZD
let buyDone = [];
function buyFor(i) {
  if (i < 1 || !Object.keys(BUY_EACH).length) return null;
  return { label: '4주 적립', deposit: Object.values(BUY_EACH).reduce((s, v) => s + v, 0), items: BUY_EACH };
}
// 알림 띄울 날: 그날이 됐고 아직 '다 샀어요' 안 누른 날
function dueBuys() {
  const t = today(), out = [];
  if (!buyFor(1)) return out;
  for (let i = 1; buyDay(i) <= t; i++) {
    const day = buyDay(i);
    if (!buyDone.includes(day)) out.push({ day, ...buyFor(i) });
  }
  return out;
}
// 표의 '매수 계획' 칸에 쓰는 다음 매수 (아직 안 한 가장 이른 날)
function nextBuyOf(id) {
  for (let i = 1; i < 30 && buyFor(i); i++) {
    if (buyDone.includes(buyDay(i))) continue;
    const amt = buyFor(i).items[id];
    if (amt) return { day: buyDay(i), amt };
  }
  return null;
}
async function loadBuyDone() { try { buyDone = (await call('api/buy-done')).months; render(); } catch {} }
function renderBuyCard() {
  const due = dueBuys();
  $('#buyCard').hidden = !due.length;
  if (!due.length) return;
  const name = id => state.assets.find(a => a.id === id)?.name || id;
  $('#buyCard').innerHTML = due.map(b => {
    const total = Object.values(b.items).reduce((s, v) => s + v, 0);
    const late = today() > b.day;
    return `<div class="buy-row"><div><p class="eyebrow">${late ? '지난 매수' : '다가오는 매수'} · ${md(b.day)}</p><h2>📅 ${esc(b.label)} · ${money(total)}</h2>
      <p class="kind">투자 계좌로 ${money(b.deposit)} 입금</p>
      <div class="buy-chips">${Object.entries(b.items).map(([id, v]) => `<span><b>${esc(name(id))}</b> ${money(v)} · ${pct(v / total)}</span>`).join('')}</div></div>
      <button class="primary-btn" data-buy-done="${b.day}">다 샀어요 ✓</button></div>`;
  }).join('');
}
// 처음 켠 사람용 '시작하기' 카드: 무엇이 됐는지 서버에 묻고 남은 것만 안내 (닫으면 이 브라우저에선 다시 안 뜸)
const SETUP_STEPS = [
  ['transactions', '💳 은행 거래 넣기', '은행 앱에서 거래를 CSV 로 내려받아 끌어다 놓으세요. .env 에 Akahu 개인 앱 토큰을 넣으면 매일 자동으로 들어와요.', 'import', '가져오기'],
  ['salary', '💼 급여 입금 표시', "거래 탭에서 월급 들어온 줄을 '수입 · 급여'로 고르세요. 같은 회사 입금은 앞으로 자동이고, 급여일이 가계부 2주 주기의 기준이 돼요.", 'transactions', '거래 보기'],
  ['joint', '🤝 조인트 계좌 (선택)', "같이 쓰는 통장이 있으면 자산에서 그 계좌를 열고 '같이 쓰는 계좌'에 체크하세요. 조인트 가계부가 따로 생겨요.", 'assets', '자산 보기'],
  ['partner', '👥 파트너 로그인 (선택)', '.env 에 PORTFOLIO_PARTNER_HASH 를 넣으면 파트너는 조인트 가계부만 보는 계정으로 들어와요. (python -m server.hash_password 로 만들기)'],
  ['receipts', '📷 영수증 읽기 (선택)', '.env 에 GROQ_API_KEY (console.groq.com 무료 키)를 넣으면 영수증 사진의 품목을 읽어요.'],
];
async function loadSetup() {
  if (localStorage.getItem('portfolio-setup-hidden')) return;
  let done;
  try { done = await call('api/setup'); } catch { return; }
  const box = $('#setupCard'), left = SETUP_STEPS.filter(([k]) => !done[k] && !(k === 'transactions' && done.akahu));
  box.hidden = !left.length;
  if (!left.length) return;
  box.innerHTML = `<div class="section-head"><div><p class="eyebrow">GET STARTED</p><h2>🚀 시작하기 · ${SETUP_STEPS.length - left.length}/${SETUP_STEPS.length}</h2></div><button class="secondary-btn" id="setupHide">닫기</button></div>
    <ol class="setup-steps">${SETUP_STEPS.map(([k, title, text, view, label]) => {
      const ok = done[k] || (k === 'transactions' && done.akahu);
      return `<li class="${ok ? 'done' : ''}"><div><strong>${ok ? '✅' : '⬜'} ${title}</strong>${ok ? '' : `<small>${esc(text)}</small>`}</div>${!ok && view ? `<button class="secondary-btn" data-go-view="${view}">${label}</button>` : ''}</li>`;
    }).join('')}</ol>`;
  $('#setupHide').onclick = () => { localStorage.setItem('portfolio-setup-hidden', '1'); box.hidden = true; };
}
const SEED = [  // 서버 DB 가 비어 있을 때 처음 한 번 넣는 시작 목록 — 자산 화면에서 고치거나 지우세요
  asset('cash', 'cash', '은행', '생활비 통장', 'NZD', 0, 'manual', new Date().toISOString().slice(0, 10), 30),
  asset('savings', 'cash', '은행', '저축 통장', 'NZD', 0, 'manual', new Date().toISOString().slice(0, 10), 30),
  asset('kiwisaver', 'growth', 'KiwiSaver', 'KiwiSaver', 'NZD', 0, 'manual', new Date().toISOString().slice(0, 10), 90),
];
const STORAGE_KEY = 'portfolio-mockup-v2'; // 옛 시안이 브라우저에 저장한 자산 (서버가 비어 있을 때 한 번 옮김)
const PREF_KEY = 'portfolio-prefs';         // 글자 크기·테마·잔액 숨김만 브라우저에
const KIND = { income: '수입', expense: '지출', transfer: '내 계좌 이동', saving: '투자로 이동', debt: '빚 갚기' };
const state = { assets: [], activity: [], ...loadPrefs() };
let activeView = 'overview';
let manageMode = false;
const openGroups = new Set();
document.addEventListener('toggle', e => { const g = e.target.dataset?.g; if (g) e.target.open ? openGroups.add(g) : openGroups.delete(g); }, true);
let toastTimer;
let marketPrices = {};
let flowBy = 'cycle';
let txFilter = { unclassified: false };
let pendingFiles = [];
let categories = [];
let reminders = []; // 올릴 자료 (서버가 계산)

// 처음 서버로 옮길 때 쓰는 시작 목록(SEED)용
function asset(id, group, institution, name, currency, value, source, updated, cadence) {
  return { id, group, institution, name, currency, value, updated, cadence, note: '', archived: false, history: [{ date: updated || '2026-11-18', value, note: '시작 값' }] };
}
function crypto(id, symbol, name, institution, quantity, value) {
  return { ...asset(id, 'crypto', institution, name, 'USD', value, 'manual', '2026-11-18', 0), symbol, quantity, priceId: PRICE_IDS[id] || null };
}
function loadPrefs() {
  try { return { fontSize: 17, theme: '', hidden: false, ...JSON.parse(localStorage.getItem(PREF_KEY) || '{}') }; }
  catch { return { fontSize: 17, theme: '', hidden: false }; }
}
function savePrefs() {
  try { localStorage.setItem(PREF_KEY, JSON.stringify({ fontSize: state.fontSize, theme: state.theme, hidden: state.hidden })); } catch {}
}
function oldBrowserAssets() {
  try { return JSON.parse(localStorage.getItem(STORAGE_KEY))?.assets || null; } catch { return null; }
}

async function call(path, body) {
  const options = body === undefined
    ? { headers: { Accept: 'application/json' } }
    : { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify(body) };
  const response = await fetch(path, options);
  if (response.redirected && response.url.includes('/login')) { location.href = response.url; throw new Error('로그인이 필요합니다.'); }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || '서버 오류가 났습니다.');
  return data;
}

async function refreshAssets() {
  let data = await call('api/assets');
  if (!data.assets.length) {
    await call('api/assets/bootstrap', { assets: oldBrowserAssets() || SEED });
    data = await call('api/assets');
    showToast('자산 목록을 서버로 옮겼습니다. 이제 어디서 로그인해도 같은 값이 보입니다.');
  }
  const prices = Object.fromEntries(state.assets.filter(a => a.marketPrice).map(a => [a.id, a.marketPrice]));
  state.assets = data.assets.map(item => ({ ...item, priceId: item.priceId || PRICE_IDS[item.id] || null, quantity: item.quantity ?? 0, marketPrice: prices[item.id] }));
  state.assets.filter(a => a.group === 'crypto' && a.marketPrice).forEach(a => { a.value = a.quantity * a.marketPrice; });
  state.activity = data.activity.map(row => ({ ...row, at: `${row.at.replace(' ', 'T')}Z` }));
  render();
}

const JOINT_PAGE = !document.getElementById('view-overview');  // 조인트 전용 계정: 서버가 가계부 말고 다른 화면은 빼고 보냄
const $ = selector => document.querySelector(selector) || (JOINT_PAGE ? document.createElement('div') : null);
const $$ = selector => [...document.querySelectorAll(selector)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));
const today = () => new Date().toLocaleDateString('sv-SE');
const nzd = item => item.value * (FX[item.currency] || 1);
const money = (value, currency = 'NZD') => `${{ NZD: 'NZ$', USD: 'US$', AUD: 'A$' }[currency] || `${currency} `}${Number(value).toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const round0 = value => `NZ$${Math.round(value).toLocaleString('en-NZ')}`;
const pct = value => value == null ? '—' : `${(value * 100).toFixed(1)}%`;
const daysAgo = date => date ? Math.max(0, Math.floor((new Date(`${today()}T00:00:00`) - new Date(`${date}T00:00:00`)) / 864e5)) : Infinity;
const isDue = item => item.group !== 'crypto' && item.cadence > 0 && daysAgo(item.updated) >= item.cadence && !item.archived;
const activeAssets = () => state.assets.filter(item => !item.archived);
const groupTotal = group => activeAssets().filter(item => item.group === group).reduce((sum, item) => sum + nzd(item), 0);
const assetsTotal = () => activeAssets().filter(item => !GROUPS[item.group].debt).reduce((sum, item) => sum + nzd(item), 0);
const netWorth = () => assetsTotal() - groupTotal('debt');
const lockedTotal = () => activeAssets().filter(item => item.liquid === false).reduce((sum, item) => sum + nzd(item), 0);

function showToast(message) {
  const toast = $('#toast');
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('show'), 3200);
}
const fail = error => showToast(error.message || String(error));

async function loadPrices(showMessage = false) {
  const button = $('#syncCrypto');
  button.disabled = true;
  try {
    const result = await call('api/prices');
    if (result.fx) FX = { NZD: 1, ...FX, ...result.fx };
    marketPrices = result.prices || {};
    state.assets.filter(item => item.group === 'crypto' && item.priceId).forEach(item => {
      const quote = marketPrices[item.priceId];
      if (quote) { item.marketPrice = quote.usd; item.value = item.quantity * quote.usd; }
    });
    render();
    const fetched = new Date(result.fetchedAt * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' });
    $('#priceSummary').textContent = `${result.source} · ${fetched}${result.stale ? ' · 지연 시세' : ''} · 1 USD = NZ$${(FX.USD).toFixed(3)}${result.fxDate ? ` (${result.fxDate})` : ''}`;
    if (showMessage) showToast('공개 시세를 갱신했습니다.');
  } catch {
    $('#priceSummary').textContent = '공개 시세 확인 실패';
    if (showMessage) showToast('시세를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.');
  } finally {
    button.disabled = false;
  }
}

function navigate(view) {
  activeView = view;
  if (view === 'overview' && !JOINT_PAGE) loadSetup();
  const copy = {
    overview: ['WEALTH OVERVIEW', '내 자산', '전체 자산의 현재 상태를 한눈에 확인합니다.'],
    assets: ['ASSET LEDGER', '보유 자산', '수기 자산은 금액을 누르면 바로 갱신됩니다.'],
    stocks: ['STOCKS & ETF', '주식', '투자 계좌에서 산 종목을 내가 정한 비율과 비교합니다.'],
    crypto: ['DIGITAL ASSETS', '크립토', '보유 수량은 직접 수정하고 평가액은 공개 시세로 자동 계산합니다.'],
    updates: ['UPDATE INBOX', '갱신 작업', '오래된 수기 자산을 한 화면에서 처리합니다.'],
    plan: ['GOALS & BUDGET', '목표', '최근 급여 주기 평균으로 목표까지 남은 기간, 만약의 상황, 카테고리별 한도를 봅니다.'],
    cashflow: ['CASH FLOW', '현금흐름', '급여가 들어온 날부터 다음 급여 전날까지, 얼마를 벌고 쓰고 모았는지.'],
    ledger: ['MONTHLY LEDGER', '가계부', '한 달 단위로 돈이 어디로 나가는지 — 고정·생활·가끔·줄이기·부업으로 나눠 보고, 아낄 곳을 찾습니다.'],
    transactions: ['TRANSACTIONS', '거래', '분류를 누르면 고칠 수 있고, "앞으로 자동으로"를 켜면 같은 거래는 다음부터 알아서 분류됩니다.'],
    tax: ['TAX & PAPERWORK', '세금', '은행 대출 서류, 자영업 연말 자료, 기부금 영수증을 칸에 맞춰 모으고 한국어·영어로 내려받습니다. 세금 조언이 아니고, IRD 에 아무것도 내지 않습니다.'],
    import: ['IMPORT', '가져오기', '은행에서 받은 CSV 와 급여명세서 PDF 를 올립니다. 같은 파일을 또 올려도 중복되지 않습니다.'],
  }[view];
  $$('.view').forEach(panel => panel.classList.toggle('active', panel.id === `view-${view}`));
  $$('.nav-item').forEach(button => button.classList.toggle('active', button.dataset.view === view));
  $('#eyebrow').textContent = copy[0];
  $('#pageTitle').textContent = copy[1];
  $('#pageSubtitle').textContent = copy[2];
  $('#addAsset').hidden = !['overview', 'assets'].includes(view);
  if (view === 'cashflow') loadCashflow().catch(fail);
  if (view === 'ledger') loadLedger().catch(fail);
  if (view === 'plan') loadPlan().catch(fail);
  if (view === 'transactions') { loadTransactions().catch(fail); loadHelper().catch(fail); }
  if (view === 'import') loadBatches().catch(fail);
  if (view === 'tax') loadTax().catch(fail);
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function render() {
  document.documentElement.dataset.font = String(state.fontSize);
  if (state.theme) document.documentElement.dataset.theme = state.theme;
  else delete document.documentElement.dataset.theme;
  document.body.classList.toggle('balances-hidden', state.hidden);
  $('#hideBalances').textContent = state.hidden ? '잔액 보기' : '잔액 숨기기';
  $('#themeToggle').textContent = isDark() ? '라이트 모드' : '다크 모드';
  renderOverview();
  renderAssets();
  renderActivity();
  renderCrypto();
  renderStocks();
  renderUpdates();
}

/* 순자산 흐름: 각 달 마지막 날 기준 각 자산의 그때 평가액 (크립토는 그때 저장된 값) */
function valueAt(item, date) {
  const row = item.history.find(h => h.date <= date) || item.history.at(-1); // 첫 기록 전에는 첫 값으로 봄
  return row ? row.value * (FX[item.currency] || 1) * (GROUPS[item.group].debt ? -1 : 1) : 0;
}
function netSeries() {
  const points = [];
  const now = new Date(`${today()}T00:00:00`);
  for (let back = 6; back >= 1; back -= 1) {
    const end = new Date(now.getFullYear(), now.getMonth() - back + 1, 0).toLocaleDateString('sv-SE');
    points.push(activeAssets().reduce((sum, item) => sum + valueAt(item, end), 0));
  }
  points.push(netWorth());
  return points;
}

function renderOverview() {
  const total = netWorth();
  const series = netSeries();
  // 변화는 쓸 수 있는 돈(KiwiSaver 뺌)으로만. 지난달 말에 기록이 없던 자산이 있으면 '기록 시작 대비'로 이름을 바꿈
  const now = new Date(`${today()}T00:00:00`);
  const monthEnd = new Date(now.getFullYear(), now.getMonth(), 0).toLocaleDateString('sv-SE');
  const liquid = activeAssets().filter(item => item.liquid !== false);
  const spendable = total - lockedTotal();
  const previous = liquid.reduce((sum, item) => sum + valueAt(item, monthEnd), 0);
  const delta = spendable - previous;
  const starts = liquid.map(item => item.history.at(-1)?.date).filter(d => d && d > monthEnd).sort();
  const since = starts.length ? `${Number(starts[0].slice(5, 7))}/${Number(starts[0].slice(8))} 기록 시작 대비` : '지난달 말 대비';
  $('#netValue').textContent = money(total);
  $('#netChange').innerHTML = `쓸 수 있는 순자산(KiwiSaver 제외) <strong>${money(spendable)}</strong> · ${since} <strong class="${delta < 0 ? 'neg' : ''}">${delta >= 0 ? '+' : '−'}${money(Math.abs(delta))}${previous ? ` (${(delta / previous * 100).toFixed(1)}%)` : ''}</strong>`;
  const lo = Math.min(...series), hi = Math.max(...series);
  const xy = series.map((v, i) => [i / (series.length - 1) * 720, 140 - (v - lo) / (hi - lo || 1) * 120]);
  const line = xy.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(1)} ${y.toFixed(1)}`).join(' ');
  $('#chartLine').setAttribute('d', line);
  $('#chartArea').setAttribute('d', `${line} L720 150 L0 150Z`);
  $('#assetCount').textContent = activeAssets().filter(item => !GROUPS[item.group].debt).length;

  const totalAssets = assetsTotal() || 1;
  const segments = ['growth', 'cash', 'income', 'crypto'];
  let cursor = 0;
  $('#donutSegments').innerHTML = segments.map(group => {
    const percent = groupTotal(group) / totalAssets * 100;
    const circle = `<circle class="donut-${group}" cx="21" cy="21" r="15.9" pathLength="100" stroke-dasharray="${percent} ${100 - percent}" stroke-dashoffset="${-cursor}"/>`;
    cursor += percent;
    return circle;
  }).join('');
  // 그룹 한 줄 + 그 아래 세부(주식은 주식 한 줄로, 크립토는 거래소별로)
  const pct = v => `${(v / totalAssets * 100).toFixed(1)}%`;
  $('#legend').innerHTML = segments.map(group => {
    const parts = {};
    activeAssets().filter(item => item.group === group).forEach(item => {
      const key = item.id.startsWith('stk-') ? '주식' : group === 'crypto' ? item.institution : item.name;
      parts[key] = (parts[key] || 0) + nzd(item);
    });
    const subs = Object.entries(parts).filter(([, v]) => v >= 1).sort((a, b) => b[1] - a[1])
      .map(([k, v]) => `<div class="legend-sub"><span>${esc(k)}</span><small>${money(v)}</small><b>${pct(v)}</b></div>`).join('');
    return `<div class="legend-group"><div class="legend-row"><i class="tone-${group}"></i><span>${GROUPS[group].name}</span><small>${money(groupTotal(group))}</small><strong>${pct(groupTotal(group))}</strong></div>${subs}</div>`;
  }).join('');

  $('#metrics').innerHTML = ['cash', 'income', 'growth', 'crypto', 'debt'].map(group => `<article class="card metric"><div class="metric-top"><span>${GROUPS[group].name}</span><i class="swatch tone-${group}"></i></div><strong class="money">${GROUPS[group].debt ? '−' : ''}${money(groupTotal(group))}</strong><small>${GROUPS[group].debt ? '순자산에서 차감' : `${(groupTotal(group) / totalAssets * 100).toFixed(1)}%`}</small></article>`).join('');

  renderBuyCard();
  const due = [...reminders.map(r => r.title), ...activeAssets().filter(isDue).map(item => `${item.institution} ${item.name}`)];
  $('#attentionCard').hidden = due.length === 0;
  $('#attentionTitle').textContent = `확인 필요 ${due.length}건`;
  $('#attentionText').textContent = due.length ? `${due.slice(0, 2).join(', ')}${due.length > 2 ? ` 외 ${due.length - 2}건` : ''}` : '';

  // 주식 종목들은 한 줄로 묶어서 (라이브 추정 · 넣은 돈 · 손익) → 누르면 주식 탭
  const stocks = activeAssets().filter(item => item.id.startsWith('stk-'));
  const stockNow = stocks.reduce((s, i) => s + (liveValue(i) ?? i.value), 0), stockPaid = stocks.reduce((s, i) => s + (i.invested || 0), 0);
  const stockRow = stocks.length ? [{ stockRow: true, value: stockNow }] : [];
  const coins = activeAssets().filter(item => item.group === 'crypto' && nzd(item) >= 1);
  const coinRow = coins.length ? [{ coinRow: true, value: coins.reduce((s, i) => s + nzd(i), 0) }] : [];
  const preview = [...activeAssets().filter(item => item.group !== 'crypto' && !item.id.startsWith('stk-')), ...stockRow, ...coinRow].sort((a, b) => (b.stockRow || b.coinRow ? b.value : nzd(b)) - (a.stockRow || a.coinRow ? a.value : nzd(a))).slice(0, 7);
  $('#accountPreview').innerHTML = preview.map(item => item.coinRow
    ? `<div class="account-row stock-link" data-go-view="crypto"><div class="account-name"><span class="inst-icon">₿</span><div><strong>크립토 (${coins.length}개 코인)</strong><small>공개 시세로 자동 계산</small></div></div><span class="source-badge sync">시세</span><strong class="money">${money(item.value)}</strong></div>`
    : item.stockRow
    ? `<div class="account-row stock-link" data-go-view="stocks"><div class="account-name"><span class="inst-icon">▲</span><div><strong>주식·ETF (${stocks.length}종목)</strong><small>투자 중 · 넣은 돈 ${money(stockPaid)} · 손익 ${signed(stockNow - stockPaid)}${stockPaid ? ` (${pct((stockNow - stockPaid) / stockPaid)})` : ''}</small></div></div>${stocks.some(i => liveValue(i) != null) ? '<span class="source-badge sync">라이브 추정</span>' : '<span class="source-badge">수기</span>'}<strong class="money">${money(stockNow)}</strong></div>`
    : `<div class="account-row"><div class="account-name"><span class="inst-icon">${esc(item.institution[0])}</span><div><strong>${esc(item.name)}</strong><small>${esc(item.institution)} · ${esc(GROUPS[item.group].name)}</small></div></div><span class="source-badge">${item.number ? '파일 연결' : '수기'}</span><strong class="money">${money(item.value, item.currency)}</strong></div>`).join('');
}

function renderAssets() {
  const status = $('#assetStatus').value;
  const items = state.assets.filter(item => item.group !== 'crypto' && (status === 'archived' ? item.archived : !item.archived));
  const groups = ['cash', 'income', 'growth', 'debt'].filter(group => items.some(item => item.group === group));
  $('#assetGroups').classList.toggle('managing', manageMode);
  $('#toggleManage').textContent = manageMode ? '관리 끝' : '관리 모드';
  $('#assetGroups').innerHTML = groups.length ? groups.map(group => {
    const rows = items.filter(item => item.group === group);
    const sum = rows.reduce((value, item) => value + nzd(item), 0);
    return `<details class="card asset-group" data-g="${group}"${openGroups.has(group) ? ' open' : ''}><summary class="group-head"><div class="group-title"><i class="tone-${group}"></i><h2>${GROUPS[group].name}</h2></div><div class="group-total"><strong class="money">${GROUPS[group].debt ? '−' : ''}${money(sum)}</strong><small>${rows.length}개 항목</small></div></summary>${rows.map(assetRow).join('')}</details>`;
  }).join('') + (status === 'active' && groupTotal('crypto') ? `<details class="card asset-group" data-g="crypto"${openGroups.has('crypto') ? ' open' : ''}><summary class="group-head"><div class="group-title"><i class="tone-crypto"></i><h2>${GROUPS.crypto.name}</h2></div><div class="group-total"><strong class="money">${money(groupTotal('crypto'))}</strong><small>${activeAssets().filter(i => i.group === 'crypto' && nzd(i) >= 1).length}개 코인</small></div></summary><div class="asset-row stock-link" data-go-view="crypto"><div class="asset-main"><strong>코인별 보기 · 수량 고치기 →</strong><small>공개 시세 × 보유 수량으로 자동 계산</small></div></div></details>` : '') : '<div class="empty-state card"><span>◇</span><h2>표시할 자산이 없습니다</h2><p>상태 필터를 바꾸거나 자산을 추가하세요.</p></div>';
}

function assetRow(item) {
  const age = daysAgo(item.updated);
  const freshness = item.updated ? (age === 0 ? '오늘 갱신' : `${age}일 전`) : '기록 없음';
  return `<div class="asset-row"><div class="asset-main"><button class="name-btn" data-edit-name="${esc(item.id)}" title="이름·메모 수정"><strong>${esc(item.name)}</strong></button><small>${esc(item.institution)} · ${esc(item.currency)}${item.liquid === false ? ' · 인출 제한' : ''}</small>${item.note ? `<small class="asset-note">📝 ${esc(item.note)}</small>` : ''}</div><span class="source-badge">${item.number ? '파일 연결' : '수기'}</span><span class="updated ${isDue(item) ? 'stale' : ''}">${isDue(item) ? '갱신 필요 · ' : ''}${freshness}</span><button class="value-btn manual money" data-value-id="${esc(item.id)}" title="금액 수정">${money(item.value, item.currency)}</button><button class="manage-btn manage-only" data-detail-id="${esc(item.id)}">${item.archived ? '복원' : '관리'}</button></div>`;
}

function renderActivity() {
  const rows = state.activity || [];
  $('#activityCount').textContent = `${rows.length}개 기록`;
  $('#activityEmpty').hidden = rows.length > 0;
  $('#activityList').innerHTML = rows.map(row => `<div class="activity-row"><time datetime="${esc(row.at)}">${esc(new Date(row.at).toLocaleString('ko-KR', { dateStyle: 'medium', timeStyle: 'short' }))}</time><strong>${esc(row.action)}</strong><div><span>${esc(row.asset || '전체')}${row.institution ? ` · ${esc(row.institution)}` : ''}</span><small>${esc(row.detail)}</small></div></div>`).join('');
}

let stockQuotes = { quotes: {}, proxy: {}, fx: {} };
async function loadStockPrices() {
  try { stockQuotes = await call('api/stock-prices'); render(); } catch {}
}
// 라이브 추정: 마지막에 직접 넣은 금액 × (지금 같은 지수 ETF 시세 ÷ 그때 시세), NZD 기준
function liveValue(item) {
  const q = stockQuotes.quotes[stockQuotes.proxy[item.id]];
  return item.ref && q && stockQuotes.fx.USD ? item.value * q.usd * stockQuotes.fx.USD / item.ref : null;
}
const signed = v => `${v >= 0 ? '+' : '−'}${money(Math.abs(v))}`;

function stockCurve(items) {
  const dates = [...new Set(items.flatMap(i => i.history.map(h => h.date)))].sort();
  const at = (i, d) => i.history.find(h => h.date <= d);
  const pts = dates.map(d => ({ d, v: items.reduce((s, i) => s + (at(i, d)?.value || 0), 0), c: items.reduce((s, i) => s + (at(i, d)?.invested || 0), 0) }));
  const live = items.reduce((s, i) => s + (liveValue(i) ?? i.value), 0);
  if (pts.length) pts.push({ d: '지금', v: live, c: pts.at(-1).c });
  const shown = pts.filter(p => p.v || p.c);
  if (shown.length < 2) return '<p class="kind">금액과 넣은 돈을 두 번 이상 기록하면 곡선이 그려져요.</p>';
  const hi = Math.max(...shown.flatMap(p => [p.v, p.c])) * 1.05, W = 720, H = 160;
  const x = k => k / (shown.length - 1) * W, y = v => H - v / hi * (H - 10);
  const line = key => shown.map((p, k) => `${k ? 'L' : 'M'}${x(k).toFixed(1)} ${y(p[key]).toFixed(1)}`).join(' ');
  return `<svg class="stock-curve" viewBox="0 0 ${W} ${H + 18}" preserveAspectRatio="none" role="img" aria-label="지금 금액과 넣은 돈 곡선"><path class="sc-c" d="${line('c')}"/><path class="sc-v" d="${line('v')}"/><text x="0" y="${H + 16}">${esc(shown[0].d)}</text><text x="${W}" y="${H + 16}" text-anchor="end">지금</text></svg><div class="sc-legend"><span><i class="sc-v-dot"></i>지금 금액</span><span><i class="sc-c-dot"></i>넣은 돈</span></div>`;
}

function renderStocks() {
  const byId = id => state.assets.find(a => a.id === id);
  const rows = STOCK_PLAN.map(p => ({ ...p, item: byId(p.id) })).filter(r => r.item).map(r => ({ ...r, now: liveValue(r.item) ?? r.item.value, paid: r.item.invested || 0 }));
  const held = rows.reduce((s, r) => s + r.now, 0), paid = rows.reduce((s, r) => s + r.paid, 0);
  const waiting = byId('invest-cash'), cash = waiting ? nzd(waiting) : 0;
  const anyLive = rows.some(r => liveValue(r.item) != null);
  $('#stockTotal').textContent = money(held + cash);
  $('#stockSub').textContent = `주식 ${money(held)}${anyLive ? ' (라이브 추정)' : ''} · 넣은 돈 ${money(paid)} · 손익 ${signed(held - paid)}${paid ? ` (${pct((held - paid) / paid)})` : ''} · 대기 현금 ${money(cash)}`;
  $('#stockBar').innerHTML = held ? rows.map(r => `<i class="c-${r.tone}" title="${esc(r.item.name)}"></i>`).join('') : '<i class="c-line" title="아직 산 종목 없음"></i>';
  if (held) $$('#stockBar i').forEach((el, i) => { el.style.flex = rows[i].now; }); // CSP: style 속성 대신 JS 로
  $('#stockCurve').innerHTML = stockCurve(rows.map(r => r.item));
  $('#stockRows').innerHTML = rows.map(r => {
    const lv = liveValue(r.item), gain = r.now - r.paid, left = Math.max(0, (STOCK_TOTAL[r.item.id] || 0) - r.paid);
    return `<tr><td><div class="coin-cell"><span class="coin-symbol c-${r.tone}">${esc(r.item.symbol)}</span><div><strong>${esc(r.item.name)}</strong><small>계획 ${(r.target * 100).toFixed(0)}%${held ? ` · 지금 ${pct(r.now / held)}` : ''}</small></div></div></td>`
      + `<td data-l="넣은 돈"><button class="value-btn manual money" data-invest-id="${esc(r.item.id)}" title="넣은 돈 합계 수정">${money(r.paid)}</button></td>`
      + `<td data-l="내가 정한 계획" class="plan-cell"><strong>${money(STOCK_TOTAL[r.item.id] || 0)} · ${(r.target * 100).toFixed(0)}%</strong><small class="kind">${(nb => nb ? `다음 ${md(nb.day)} ${money(nb.amt)}` : '')(nextBuyOf(r.item.id))}</small><small class="kind">3회차 뒤 ${esc(r.monthly)}</small></td>`
      + `<td data-l="평가 금액"><button class="value-btn manual money" data-value-id="${esc(r.item.id)}" title="투자 앱에 보이는 금액 입력">${money(r.item.value)}</button><small class="kind">${r.item.updated ? `${esc(r.item.updated)} 입력` : ''}</small></td>`
      + `<td data-l="라이브 추정 · 손익" class="money"><strong>${lv != null ? money(lv) : '—'}</strong><small class="kind">${r.paid ? `${signed(gain)} (${pct(gain / r.paid)})` : ''}</small></td>`
      + `<td data-l="남은 매수" class="money">${left ? money(left) : '✅ 끝'}</td></tr>`;
  }).join('') + (waiting ? `<tr><td><div class="coin-cell"><span class="coin-symbol">$</span><div><strong>대기 현금</strong><small>아직 안 산 돈 · 비율 계산에서 뺌</small></div></div></td><td data-l="넣은 돈">—</td><td data-l="내가 정한 계획">—</td><td data-l="평가 금액"><button class="value-btn manual money" data-value-id="invest-cash" title="금액 수정">${money(waiting.value)}</button></td><td data-l="라이브 추정 · 손익">—</td><td data-l="남은 매수">—</td></tr>` : '');
  const t = stockQuotes.fetchedAt ? new Date(stockQuotes.fetchedAt * 1000).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit' }) : null;
  $('#stockSource').textContent = t ? `${stockQuotes.source} · ${t}` : '시세 불러오는 중';
}

async function updateInvested(item, raw) {
  const invested = toNumber(raw);
  if (!Number.isFinite(invested) || invested < 0) { showToast('0 이상의 올바른 금액을 입력해 주세요.'); render(); return; }
  const value = Math.round((liveValue(item) ?? item.value) * 100) / 100; // 금액은 지금 추정값으로 같이 기록
  try {
    await call(`api/assets/${encodeURIComponent(item.id)}/valuation`, { value, invested, note: '넣은 돈 수정' });
    await refreshAssets();
    showToast(`${item.name} 넣은 돈을 ${money(invested)} 로 기록했습니다.`);
  } catch (error) { fail(error); render(); }
}

function renderCrypto() {
  const coins = activeAssets().filter(item => item.group === 'crypto');
  const total = coins.reduce((sum, item) => sum + item.value, 0);
  $('#cryptoTotal').textContent = `${money(total, 'USD')} ≈ ${money(total * FX.USD)}`;
  $('#cryptoRows').innerHTML = coins.map(item => `<tr><td><div class="coin-cell"><span class="coin-symbol">${esc(item.symbol)}</span><div><strong>${esc(item.name)}</strong><small>${esc(item.id.toUpperCase())}</small></div></div></td><td data-l="보관처">${esc(item.institution)}</td><td data-l="수량" class="quantity-cell"><button class="quantity-btn" data-quantity-id="${esc(item.id)}" title="보유 수량 수정">${Number(item.quantity).toLocaleString('en-NZ', { maximumFractionDigits: 10 })}</button></td><td data-l="평가액" class="money"><strong>${money(item.value, 'USD')}</strong>${item.marketPrice ? `<small>개당 ${money(item.marketPrice, 'USD')}</small>` : ''}</td><td data-l="상태"><span class="source-badge${item.marketPrice ? ' sync' : ''}">${item.marketPrice ? '공개 시세' : '시세 확인 중'}</span></td></tr>`).join('');
}

function renderUpdates() {
  const due = activeAssets().filter(isDue).sort((a, b) => daysAgo(b.updated) - daysAgo(a.updated));
  $('#taskCount').textContent = `${due.length}건`;
  $('#updatesEmpty').hidden = due.length + reminders.length > 0;
  $('#uploadTasks').hidden = reminders.length === 0;
  $('#uploadList').innerHTML = reminderRows();
  $('#updateList').innerHTML = due.map(item => `<article class="card update-row"><div class="update-name"><strong>${esc(item.institution)} · ${esc(item.name)}</strong><small>${daysAgo(item.updated)}일 전 갱신 · ${item.cadence === 90 ? '분기' : item.cadence === 30 ? '매월' : `${item.cadence}일`} 갱신</small></div><span class="source-badge">${esc(item.currency)} · 수기</span><label>새 평가액<input data-update-input="${esc(item.id)}" inputmode="decimal" value="${item.value}"></label><div class="update-actions"><button class="secondary-btn" data-unchanged="${esc(item.id)}">변경 없음</button><button class="primary-btn" data-update-save="${esc(item.id)}">저장</button></div></article>`).join('');
}

function inlineEdit(button, initial, onSave) {
  const input = document.createElement('input');
  input.className = 'quick-input';
  input.inputMode = 'decimal';
  input.value = initial;
  button.replaceWith(input);
  input.select();
  let finished = false;
  const finish = save => {
    if (finished) return;
    finished = true;
    if (save && String(input.value) !== String(initial)) onSave(input.value);
    else render();
  };
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') finish(true);
    if (event.key === 'Escape') finish(false);
  });
  input.addEventListener('blur', () => finish(true));
}

const toNumber = raw => Number(String(raw).replace(/[,$\s]/g, ''));

async function updateValue(item, rawValue, note) {
  const value = toNumber(rawValue);
  if (!Number.isFinite(value) || value < 0) { showToast('0 이상의 올바른 금액을 입력해 주세요.'); render(); return; }
  try {
    await call(`api/assets/${encodeURIComponent(item.id)}/valuation`, { value, note });
    await refreshAssets();
    showToast(`${item.name} 평가액을 갱신했습니다.`);
  } catch (error) { fail(error); render(); }
}

async function updateQuantity(item, rawValue) {
  const quantity = toNumber(rawValue);
  if (!Number.isFinite(quantity) || quantity < 0) { showToast('0 이상의 올바른 수량을 입력해 주세요.'); render(); return; }
  const value = item.marketPrice != null ? quantity * item.marketPrice : (item.quantity ? item.value / item.quantity * quantity : 0);
  try {
    await call(`api/assets/${encodeURIComponent(item.id)}/valuation`, { value, quantity, note: '보유 수량 수정' });
    await refreshAssets();
    showToast(`${item.name} 보유 수량을 수정했습니다.`);
  } catch (error) { fail(error); render(); }
}

function openAssetForm(item = null) {
  $('#assetDialogTitle').textContent = item ? '자산 정보 수정' : '자산 추가';
  $('#editId').value = item?.id || '';
  $('#assetGroup').value = item?.group || 'cash';
  $('#assetCurrency').value = item?.currency || 'NZD';
  $('#assetInstitution').value = item?.institution || '';
  $('#assetName').value = item?.name || '';
  $('#assetValue').value = item?.value ?? '';
  $('#assetCadence').value = String(item?.cadence ?? 30);
  $('#assetNote').value = item?.note || '';
  $('#assetShared').checked = !!item?.shared;
  $('#assetDialog').showModal();
}

function openDetail(item) {
  $('#detailTitle').textContent = item.name;
  $('#detailBody').innerHTML = `<div class="detail-summary"><small>${esc(item.institution)} · ${esc(GROUPS[item.group].name)} · ${esc(item.currency)}${item.number ? ` · 계좌 ${esc(item.number)}` : ''}</small><strong class="money">${money(item.value, item.currency)}</strong><small>${item.cadence ? `${item.cadence}일마다 갱신` : '갱신 알림 없음'} · ${item.updated || '기록 없음'}</small></div><div class="section-head"><h2>평가 이력</h2><span class="source-badge">${item.history.length}개 기록</span></div><div class="history-list">${item.history.map(row => `<div class="history-row"><span>${esc(row.date)}</span><span>${esc(row.note || '평가액 갱신')}</span><strong>${money(row.value, item.currency)}</strong></div>`).join('')}</div><div class="detail-actions"><button class="secondary-btn" data-edit-detail="${esc(item.id)}">정보 수정</button><button class="secondary-btn ${item.archived ? '' : 'danger'}" data-archive="${esc(item.id)}">${item.archived ? '활성 자산으로 복원' : '자산 보관'}</button></div>`;
  $('#detailDialog').showModal();
}

function isDark() {
  return state.theme === 'dark' || (!state.theme && matchMedia('(prefers-color-scheme: dark)').matches);
}

/* ---------- 현금흐름 ---------- */
async function loadCashflow() {
  const data = await call(`api/cashflow?by=${flowBy}`);
  $$('[data-flow]').forEach(b => b.classList.toggle('on', b.dataset.flow === flowBy));
  const periods = data.periods || [];
  const closed = periods.filter(p => !p.open && p.income > 0).slice(0, flowBy === 'cycle' ? 6 : 3);
  const avg = key => closed.length ? closed.reduce((s, p) => s + p[key], 0) / closed.length : 0;
  const avgRate = closed.length && avg('income') ? avg('saved') / avg('income') : null;
  const span = flowBy === 'cycle' ? `최근 급여 ${closed.length}번` : `최근 ${closed.length}달`;
  $('#flowSummary').innerHTML = [
    ['평균 수입', round0(avg('income')), span],
    ['평균 지출', round0(avg('expense')), span],
    ['평균 저축', round0(avg('saved')), span],
    ['평균 저축률', pct(avgRate), `${span} · 진행 중인 기간 제외`],
  ].map(([label, value, note]) => `<article class="card metric"><div class="metric-top"><span>${label}</span></div><strong class="money">${value}</strong><small>${note}</small></article>`).join('');
  const incomeName = { salary: '급여', side: '부업', invest: '이자·투자', other: '기타' };
  $('#flowRows').innerHTML = periods.length ? periods.map((p, i) => {
    const label = flowBy === 'cycle' ? `${p.start} ~ ${p.end}` : p.period;
    const flags = [p.open ? '진행 중' : '', p.salaryCount > 1 ? `급여 ${p.salaryCount}번` : '', p.missing.length ? `파일 빠짐: ${p.missing.join(', ')}` : ''].filter(Boolean).join(' · ');
    const rateClass = p.rate == null ? '' : p.rate >= 0.2 ? 'good' : p.rate < 0 ? 'bad' : '';
    const detail = `<tr class="flow-detail" data-detail-for="${i}" hidden><td colspan="6">
      <div class="chips"><span><b>수입</b></span>${Object.entries(p.incomeBy).map(([k, v]) => `<span>${incomeName[k] || k} <b class="money">${round0(v)}</b></span>`).join('')}</div>
      <div class="chips"><span><b>지출</b></span>${Object.entries(p.expenseBy).map(([k, v]) => `<span><a href="#" data-flow-category="${esc(k)}" data-flow-from="${p.start}" data-flow-to="${p.end}">${esc(k)}</a> <b class="money">${round0(v)}</b></span>`).join('')}</div>
      <div class="chips"><span>투자 계좌로 보냄 <b class="money">${round0(p.movedToInvest)}</b></span><span>할부 <b class="money">${round0(p.debtRepaid)}</b> (빚이 줄어든 몫 · 이자 포함)</span><span>KiwiSaver 본인+회사 <b class="money">${round0(p.kiwisaver)}</b>${p.kiwisaver ? '' : ' (급여명세서 없음)'}</span></div></td></tr>`;
    return `<tr class="flow-row" data-flow-row="${i}"><td>${label}${flags ? `<small>${esc(flags)}</small>` : ''}</td><td class="money">${round0(p.income)}</td><td class="money">${round0(p.expense)}</td><td class="money">${round0(p.saved)}</td><td class="rate ${rateClass}">${pct(p.rate)}</td><td>${pct(p.rateWithKs)}</td></tr>${detail}`;
  }).join('') : '<tr><td colspan="6">아직 거래가 없습니다. "가져오기"에서 은행 파일을 올려 주세요.</td></tr>';
}

/* ---------- 가계부 (월) ---------- */
let ledgerMonth = null;
let ledgerData = null;
let ledgerScope = 'me';  // 'joint' = 조인트 계좌에서 쓴 것만 (내 가계부엔 조인트로 보낸 돈이 '생활비 분담' 한 줄로 들어 있음)
const won = v => round0(v);
async function loadLedger(month = ledgerMonth) {
  [ledgerData, catData] = await Promise.all([call(`api/ledger?scope=${ledgerScope}${month ? `&month=${month}` : ''}`), catData || call('api/categories')]);
  document.querySelectorAll('#ledgerScope button').forEach(b => b.classList.toggle('active', b.dataset.scope === ledgerScope));
  ledgerMonth = ledgerData.month;
  const L = ledgerData;
  const [y, m] = L.month.split('-');
  $('#ledgerMonth').textContent = `${y}년 ${Number(m)}월`;
  $('#ledgerPrev').disabled = L.month <= L.first;
  $('#ledgerNext').disabled = !L.next;
  $('#ledgerMissing').textContent = L.missing.length ? `은행 파일이 이 달을 다 덮지 않음: ${L.missing.join(', ')}` : '';
  ledgerDay = null;
  drawLedgerTop(L);
  drawCats(L);
  drawPie(L);
  drawReview(L);
  drawWhere(L);
  drawLedgerCal(L);
  drawHistory(L);
  if ($('#lgFeedBox').open) loadFeed().catch(fail);
  loadInbox().catch(fail);

  $('#ledgerTips').innerHTML = L.tips.length ? L.tips.map(t => `<li>${esc(t)}</li>`).join('') : '<li>평소보다 크게 늘어난 칸이 없어요 👍</li>';
  drawCalendar(L);
  const total = L.fixedItems.reduce((s, i) => s + i.amount, 0);
  $('#ledgerBills').innerHTML = `<div class="bill head"><span>날짜</span><span>무엇</span><span>한 달</span><span>이번 달</span></div>` + L.fixedItems.map(i => {
    const done = i.paid >= 0.9 * i.amount;
    return `<div class="bill"><span>${i.day}일</span><span>${esc(i.name)}<small>${esc(i.category)}</small></span><b class="money">${won(i.amount)}</b>
      <span class="${done ? 'ok' : 'kind'}">${done ? `✓ ${i.paidDates.map(d => Number(d.slice(8))).join('·')}일` : i.paid > 0 ? `${won(i.paid)} 나감 · 남은 ${won(i.amount - i.paid)}` : '예정'}</span></div>`;
  }).join('') + `<div class="bill total"><span></span><span>합계 (1년 ${won(total * 12)})</span><b class="money">${won(total)}</b><span></span></div>`;
}


/* 무엇에 썼나 — 파이 (색 = 종류, 같은 종류 안에서는 진하기로 구분) */
const SHADES = [100, 70, 48, 32];
function drawPie(L) {
  const parts = [];
  SPEND.forEach(([k]) => L.groups.find(g => g.key === k).rows.filter(r => r.this > 0).sort((a, b) => b.this - a.this)
    .forEach((r, i) => parts.push({ k, name: r.category, v: r.this, shade: SHADES[Math.min(i, SHADES.length - 1)] })));
  const total = parts.reduce((s, p) => s + p.v, 0);
  const R = 92, r = 56, cx = 100, cy = 100;
  let a = -Math.PI / 2;
  const pt = (rad, ang) => `${(cx + rad * Math.cos(ang)).toFixed(2)} ${(cy + rad * Math.sin(ang)).toFixed(2)}`;
  const arcs = parts.map((p, i) => {
    const sweep = p.v / total * Math.PI * 2, a2 = a + Math.min(sweep, Math.PI * 2 - 0.0001), big = sweep > Math.PI ? 1 : 0;
    const d = `M ${pt(R, a)} A ${R} ${R} 0 ${big} 1 ${pt(R, a2)} L ${pt(r, a2)} A ${r} ${r} 0 ${big} 0 ${pt(r, a)} Z`;
    a = a2;
    return `<path d="${d}" class="pie-seg" data-pie="${i}" data-pie-name="${esc(p.name)}" data-tip="${esc(p.name)} ${won(p.v)} · ${(p.v / total * 100).toFixed(0)}%"/>`;
  }).join('');
  $('#lgPie').innerHTML = total ? `${arcs}<text x="100" y="98" class="donut-total" text-anchor="middle">${won(total)}</text><text x="100" y="118" class="tick" text-anchor="middle">쓴 돈 합계</text>`
    : '<text x="100" y="104" class="tick" text-anchor="middle">아직 지출이 없어요</text>';
  const top = parts.map((p, i) => ({ ...p, i })).sort((x, y) => y.v - x.v), shown = top.slice(0, 8), rest = top.slice(8);
  $('#lgPieLegend').innerHTML = shown.map(p => `<div data-pie-row data-pie-name="${esc(p.name)}"><i data-pie="${p.i}"></i><span>${emo(p.name)} ${esc(p.name)}</span><small>${Math.round(p.v / total * 100)}%</small><b class="money">${won(p.v)}</b></div>`).join('')
    + (rest.length ? `<div class="kind">그 밖 ${rest.length}개 · ${won(rest.reduce((s, p) => s + p.v, 0))}</div>` : '');
  $$('#lgPie [data-pie], #lgPieLegend [data-pie]').forEach(el => {
    const p = parts[el.dataset.pie], c = `color-mix(in srgb, var(--g-${p.k}) ${p.shade}%, var(--surface))`;
    if (el.tagName === 'path') el.style.fill = c; else el.style.background = c;
  });
}

/* 거래 하나 고치기: 분류 · 메모 (+ 앞으로 자동) */
let catData = null, lgTx = null;
const mark = t => (t.verdict === 'bad' || t.items.some(i => i.verdict === 'bad') ? ' 😣' : t.verdict === 'good' ? ' 😊' : '') + (t.items.length ? ' 🧾' : '') + ((t.receipts || []).some(r => r.file) ? ' 📷' : '');
const txChip = t => `<button class="lg-tx" data-lg-tx="${t.id}">${Number(t.date.slice(8))}일 ${won(-t.amount)}${mark(t)}${t.note ? ` · 📝 ${esc(t.note.slice(0, 24))}` : ''}</button>`;
const GROUP_NAMES = { fixed: '고정', living: '생활', occasional: '가끔', cut: '줄이기', business: '부업' };
const groupOptions = sel => Object.entries(GROUP_NAMES).map(([k, n]) => `<option value="${k}" ${k === sel ? 'selected' : ''}>${n}</option>`).join('');
async function openLgTx(id, tx = null) {
  catData ||= await call('api/categories');
  lgTx = tx || (ledgerData?.tx || []).find(t => t.id === id) || (ledgerData?.inflow || []).find(t => t.id === id) || (heroView?.tx || []).find(t => t.id === id) || (heroView?.inflow || []).find(t => t.id === id) || (feedData?.items || []).find(t => t.id === id);
  if (!lgTx) return;
  lgTx.items ||= []; lgTx.receipts ||= []; lgTx.shop ||= ''; lgTx.note ||= ''; lgTx.verdict ||= '';
  $('#lgTxDesc').innerHTML = `<b>${esc(lgTx.date)} · ${lgTx.amount > 0 ? '+' : ''}${won(Math.abs(lgTx.amount))}</b><br><small>${esc(lgTx.description)}</small>`;
  renderReceipts(); rcpMsg('');
  const byGroup = {};
  catData.categories.forEach(c => (byGroup[c.grp] ||= []).push(c.name));
  if (!catData.categories.some(c => c.name === lgTx.category)) (byGroup.living ||= []).push(lgTx.category);
  $('#lgTxCat').innerHTML = Object.entries(GROUP_NAMES).filter(([k]) => byGroup[k]).map(([k, n]) =>
    `<optgroup label="${n}">${byGroup[k].map(c => `<option ${c === lgTx.category ? 'selected' : ''}>${esc(c)}</option>`).join('')}</optgroup>`).join('')
    + '<option value="__new">＋ 새 카테고리 만들기…</option>';
  $('#lgTxGrp').innerHTML = groupOptions('living');
  $('#lgTxNote').value = lgTx.note || '';
  $$('[name=lgVerdict]').forEach(r => { r.checked = r.value === lgTx.verdict; });
  $('#lgItems').innerHTML = lgTx.items.map(itemRow).join('');
  itemsSum();
  $('#lgTxShop').textContent = `'${lgTx.shop}'`;
  $('#lgTxRemember').checked = false;
  $('#lgTxRememberWrap').hidden = lgTx.shop.length < 4 || shopOf(lgTx).startsWith('→');  // 계좌 이체는 가게 이름이 없어 규칙으로 못 씀
  toggleNewCat();
  $('#lgTxDialog').showModal();
}
function toggleNewCat() {
  const isNew = $('#lgTxCat').value === '__new';
  $('#lgTxNewWrap').hidden = $('#lgTxGrpWrap').hidden = !isNew;
  $('#lgTxNew').required = isNew;
}
$('#lgTxCat').addEventListener('change', toggleNewCat);
$('#lgTxForm').addEventListener('submit', async event => {
  event.preventDefault();
  try {
    let category = $('#lgTxCat').value;
    if (category === '__new') {
      category = $('#lgTxNew').value.trim();
      await call('api/categories', { name: category, grp: $('#lgTxGrp').value });
      catData = null;
    }
    const items = $$('#lgItems .lg-item').map(row => ({ name: row.querySelector('[data-i=name]').value, amount: toNumber(row.querySelector('[data-i=amount]').value) || 0, verdict: row.querySelector('[data-i=verdict]').value }));
    const verdict = ($$('[name=lgVerdict]').find(r => r.checked) || {}).value || '';
    const r = await call(`api/transactions/${lgTx.id}`, { category, note: $('#lgTxNote').value, verdict, items, remember: $('#lgTxRemember').checked ? lgTx.shop : '' });
    $('#lgTxDialog').close('saved');
    await loadLedger(ledgerMonth);
    if ($('#lgFeedBox').open) await loadFeed();
    if (reviewing) openNextUnreviewed();
    showToast(r.changed ? `저장했어요. 같은 가게 ${r.changed}건도 같이 바뀌었어요.` : '저장했어요.');
  } catch (error) { fail(error); }
});
document.addEventListener('click', event => {
  const b = event.target.closest('[data-lg-tx]');
  if (b) { event.preventDefault(); openLgTx(Number(b.dataset.lgTx)).catch(fail); }
});


/* 영수증 품목 */
const itemRow = (i = {}) => `<div class="lg-item"><input data-i="name" maxlength="60" placeholder="품목 (예: 과자)" value="${esc(i.name || '')}"><input data-i="amount" inputmode="decimal" placeholder="$" value="${i.amount ?? ''}">
  <select data-i="verdict"><option value="">판정</option><option value="good" ${i.verdict === 'good' ? 'selected' : ''}>😊 잘 씀</option><option value="bad" ${i.verdict === 'bad' ? 'selected' : ''}>😣 아까움</option></select><button type="button" class="manage-btn" data-item-del aria-label="품목 지우기">×</button></div>`;
function itemsSum() {
  const sum = $$('#lgItems [data-i=amount]').reduce((s, el) => s + (toNumber(el.value) || 0), 0), paid = -lgTx.amount;
  $('#lgItemsSum').textContent = sum ? `품목 합계 ${money(sum)} / 결제 ${money(paid)} · 나머지 ${money(Math.round((paid - sum) * 100) / 100 || 0)}` : '여러 개 산 거래는 품목별로 잘 씀·아까움을 나눠요';
}
$('#lgItemAdd').addEventListener('click', () => { $('#lgItems').insertAdjacentHTML('beforeend', itemRow()); $('#lgItems .lg-item:last-child input').focus(); itemsSum(); });
$('#lgItems').addEventListener('input', itemsSum);
$('#lgItems').addEventListener('click', event => { if (event.target.closest('[data-item-del]')) { event.target.closest('.lg-item').remove(); itemsSum(); } });

/* 돌아보기: 아까운 돈 · 잘 쓴 돈 · 안 본 거래 → 다음 달 목표 */
let reviewing = false;
const isReviewed = t => t.verdict || t.items.some(i => i.verdict);
const nextMonthOf = m => { const [y, mo] = m.split('-').map(Number); return mo === 12 ? `${y + 1}-01` : `${y}-${String(mo + 1).padStart(2, '0')}`; };
function drawReview(L) {
  const R = L.review, regret = Object.entries(R.byCategory).sort((a, b) => b[1] - a[1]);
  $('#lgReview').innerHTML = `<div class="lg-review-tiles"><div class="bad"><small>😣 아까운 돈</small><b class="money">${won(R.bad)}</b></div><div class="good"><small>😊 잘 쓴 돈</small><b class="money">${won(R.good)}</b></div>
    <div><small>아직 안 본 거래</small><b>${R.unreviewed}건</b></div></div>`
    + (regret.length ? `<div class="lg-regret">${regret.map(([c, v]) => `<span>${emo(c)} ${esc(c)} <b class="money">${won(v)}</b></span>`).join('')}</div>` : '')
    + `<button class="secondary-btn" id="lgGoalOpen">📌 ${Number(nextMonthOf(L.month).slice(5))}월 목표 정하기</button>`;
  $('#lgReviewNext').disabled = !R.unreviewed;
}
function openNextUnreviewed() {
  const t = ledgerData.tx.find(x => !isReviewed(x) && GROUP_KEY(ledgerData, x.category) !== 'business');
  reviewing = !!t;
  if (t) openLgTx(t.id).catch(fail); else showToast('이 달 거래를 다 봤어요 👍');
}
$('#lgReviewNext').addEventListener('click', openNextUnreviewed);
$('#lgTxDialog').addEventListener('close', () => { if ($('#lgTxDialog').returnValue !== 'saved') reviewing = false; $('#lgTxDialog').returnValue = ''; });
let goalMonth = null;
async function openGoals() {
  const L = ledgerData, next = nextMonthOf(L.month), open = isOpenMonth(L);
  const nextData = await call(`api/ledger?scope=${ledgerScope}&month=${next}`);
  const have = Object.fromEntries(nextData.groups.flatMap(g => g.rows).filter(r => r.goal != null).map(r => [r.category, r.goal]));
  goalMonth = next;
  $('#lgGoalTitle').textContent = `📌 ${Number(next.slice(5))}월 목표`;
  $('#lgGoalList').innerHTML = L.groups.filter(g => ['living', 'occasional', 'cut'].includes(g.key)).map(g => {
    const rows = g.rows.filter(r => r.this > 0 || r.avg3 > 0 || have[r.category] != null);
    return rows.length ? `<h3 class="lg-group"><span class="swatch g-${g.key}"></span>${esc(g.name)}</h3>` + rows.map(r => {
      const base = open ? Math.max(r.this, r.avg3) : r.this, suggest = Math.max(0, Math.round(base - r.regret));
      return `<label class="lg-goal-row"><span>${emo(r.category)} ${esc(r.category)}<small>이번 달 ${won(r.this)}${r.regret ? ` · 😣 ${won(r.regret)}` : ''} · 평소 ${won(r.avg3)}</small></span>
        <input data-goal="${esc(r.category)}" inputmode="decimal" value="${have[r.category] ?? suggest}"></label>`;
    }).join('') : '';
  }).join('');
  $('#lgGoalDialog').showModal();
}
document.addEventListener('click', event => { if (event.target.closest('#lgGoalOpen')) openGoals().catch(fail); });
$('#lgGoalForm').addEventListener('submit', async event => {
  event.preventDefault();
  try {
    const goals = $$('#lgGoalList [data-goal]').map(el => ({ category: el.dataset.goal, amount: el.value.trim() === '' ? '' : toNumber(el.value) }));
    await call('api/ledger-goals', { scope: ledgerScope, month: goalMonth, goals });
    $('#lgGoalDialog').close();
    showToast(`${Number(goalMonth.slice(5))}월 목표를 저장했어요. 그 달 가계부에 목표선이 보여요.`);
  } catch (error) { fail(error); }
});

/* 파이 칸·범례를 누르면 그 카테고리로 */
document.addEventListener('click', event => {
  const el = event.target.closest('#lgPie [data-pie], #lgPieLegend [data-pie-row]');
  if (!el) return;
  const name = el.dataset.pieName, d = $$('#lgCats [data-cat]').find(x => x.dataset.cat === name);
  if (!d) return;
  d.open = true;
  d.scrollIntoView({ behavior: 'smooth', block: 'center' });
  d.classList.add('flash');
  setTimeout(() => d.classList.remove('flash'), 1600);
});



/* 맨 위 세 칸 계산 내역: 무엇이 더해지고 빠져서 그 숫자가 됐는지 */
const pm = v => `${v > 0 ? '+' : v < 0 ? '−' : ''}${won(Math.abs(v))}`;
const calcRow = (t, name) => `<button class="lg-calc-row" data-lg-tx="${t.id}"><span>${Number(t.date.slice(5, 7))}/${Number(t.date.slice(8))} ${esc(name)}<small>${esc(t.account || '')}${t.category ? ` · ${esc(t.category)}` : ''}</small></span><b class="money ${t.amount > 0 ? 'ok' : ''}">${pm(t.amount)}</b></button>`;
const calcGroup = (title, total, rows, note = '') => `<div class="lg-calc-group"><div class="lg-calc-head"><b>${title}</b><b class="money">${pm(total)}</b></div>${note ? `<p class="kind">${note}</p>` : ''}${rows}</div>`;
async function openCalc(kind) {
  if (kind === 'left' && heroView?.carry != null && heroView.open && feedData?.scope !== ledgerScope) await loadFeed();
  const L = ledgerData, V = heroView, joint = L.scope === 'joint', sum = list => list.reduce((s, t) => s + t.amount, 0);
  const inName = joint ? '넣은 돈' : '들어온 돈';
  let title = '', body = '';
  if (kind === 'in') {
    title = `${V.label} ${inName} ${won(V.income)} 계산`;
    if (joint) {
      body = [['me', esc(NAMES.me), '내 계좌에서 조인트로 넣은 돈 − 조인트에서 내 계좌로 도로 뺀 돈'], ['partner', esc(NAMES.partner), `${esc(NAMES.partner)} 가 넣은 돈 − ${esc(NAMES.partner)} 계좌로 간 돈`], ['other', '그 밖', '이자·환불 같은 다른 입금']].map(([k, n, note]) => {
        const list = V.inflow.filter(t => t.who === k);
        return list.length ? calcGroup(`${n}`, sum(list), list.map(t => calcRow(t, t.description)).join(''), note) : '';
      }).join('');
    } else {
      const cats = {};
      V.inflow.forEach(t => (cats[t.category] ||= []).push(t));
      body = Object.entries(cats).sort((a, b) => sum(b[1]) - sum(a[1])).map(([c, list]) => calcGroup(esc(c), sum(list), list.map(t => calcRow(t, t.description)).join(''))).join('');
    }
    body += `<div class="lg-calc-total">${inName} 합계 <b class="money">${won(V.income)}</b></div><p class="kind">${joint ? '내 계좌끼리 옮긴 돈처럼 + 는 들어온 것, − 는 도로 나간 것이에요.' : '내 계좌끼리 옮긴 돈·카드 대금은 들어온 돈이 아니라서 빠져요.'}</p>`;
  }
  if (kind === 'out') {
    title = `${V.label} 쓴 돈 ${won(V.spent)} 계산`;
    const list = V.tx.filter(t => GROUP_KEY(L, t.category) !== 'business'), cats = {};
    list.forEach(t => (cats[t.category] ||= []).push(t));
    body = Object.entries(cats).sort((a, b) => sum(a[1]) - sum(b[1])).map(([c, l]) => calcGroup(`${emo(c)} ${esc(c)}`, sum(l), l.map(t => calcRow(t, shopOf(t))).join(''))).join('');
    const gap = Math.round((V.spent + sum(list)) * 100) / 100;  // 거래 목록에 없는 몫 = 할부에서 이자만 떼어 넣은 것
    if (Math.abs(gap) >= 0.01) body += calcGroup('💳 할부 이자 (계산값)', -gap, '', '할부 갚은 돈 중 이자 몫만 쓴 돈으로 세요 (원금은 빚 줄이기라서 빠짐).');
    body += `<div class="lg-calc-total">쓴 돈 합계 <b class="money">${won(V.spent)}</b></div><p class="kind">− 는 나간 돈, + 는 돌려받은 돈(환불·같이 낸 돈 받은 것)이라 쓴 돈에서 빠져요. 부업 비용은 따로 봐서 여기 없어요.</p>`;
  }
  if (kind === 'left') {
    const left = V.income - V.spent;
    title = `${V.label} 남은 돈 ${won(left)} 계산`;
    body = `<div class="lg-calc-formula"><span>${inName}</span><b class="money">${won(V.income)}</b><span>− 쓴 돈</span><b class="money">${won(V.spent)}</b><span>= 남은 돈</span><b class="money ${left < 0 ? 'err' : 'ok'}">${won(left)}</b></div>
      <p>'남은 돈'은 계좌 잔액이 아니라 <b>${heroMode === 'cycle' ? '이 급여 주기 안에서만' : '이 달 안에서만'}</b> 따진 ${inName} − 쓴 돈이에요.</p>
      <p>${left < 0 ? `이 기간에 ${inName}보다 <b>${won(-left)}</b> 더 썼다는 뜻이에요. 모자란 만큼은 지난달까지 계좌에 남아 있던 돈에서 나갔어요.` : `이 기간에 ${inName}보다 <b>${won(left)}</b> 덜 썼어요. 그만큼 계좌에 남아요.`}</p>`
      + (V.open ? `<p class="kind">아직 이 기간이 안 끝났어요. ${joint ? '다음 급여일에 두 사람이 넣으면 바뀌어요.' : '월급이 더 들어오면 바뀌어요.'}</p>` : '')
      + (V.carry != null ? (() => {
        const total = V.carry + left, bank = (L.balances || []).reduce((s, b) => s + b.value, 0), asOf = (L.balances || []).map(b => b.as_of).sort().pop();
        const gap = Math.round((bank - total) * 100) / 100;
        return `<div class="lg-calc-formula"><span>이월 (기간 시작 때 계좌에 있던 돈)</span><b class="money">${won(V.carry)}</b><span>+ 남은 돈</span><b class="money">${pm(left)}</b><span>= 총합</span><b class="money">${won(total)}</b></div>
          <p class="kind">이월은 옛 ASB 조인트 명세서 첫 잔액부터 모든 거래를 더한 값이에요. 앞 기간들에서 남거나 모자란 돈이 쌓인 거예요.</p>`
          + (V.open && L.balances?.length ? `<div class="lg-calc-group"><div class="lg-calc-head"><b>은행 잔액과 맞춰 보기</b></div>
            <div class="lg-calc-row static"><span>앱 계산 총합</span><b class="money">${won(total)}</b></div>
            <div class="lg-calc-row static"><span>은행 잔액<small>${esc(asOf)} Akahu 기준 · 카드 대기 거래까지 빠진 값</small></span><b class="money">${won(bank)}</b></div>
            <div class="lg-calc-row static"><span>차이</span><b class="money">${pm(gap)}</b></div>
            ${(() => { const pend = feedData?.scope === ledgerScope ? (feedData.pending || []) : null, ps = (pend || []).reduce((s, t) => s + t.amount, 0), rest = Math.round((gap - ps) * 100) / 100;
              return pend ? `<div class="lg-calc-row static"><span>⏳ 은행 대기 중 거래 ${pend.length}건<small>은행에서 아직 확정 안 됨 · 확정되면 앱에 들어와요</small></span><b class="money">${pm(ps)}</b></div>
                <div class="lg-calc-row static"><span>설명 안 되는 차이<small>${Math.abs(rest) < 0.01 ? '대기 중 거래로 다 설명돼요 ✅' : '대기 중으로도 설명 안 되는 몫 — 알려 주세요'}</small></span><b class="money ${Math.abs(rest) < 0.01 ? 'ok' : 'err'}">${pm(rest)}</b></div>`
                : `<p class="kind">대기 중 거래를 은행에서 못 가져와서 차이를 설명하지 못했어요.</p>`; })()}</div>` : '');
      })() : '')
      + `<p class="kind">들어온 돈·쓴 돈 칸을 누르면 거래 하나하나를 볼 수 있어요.</p>`;
  }
  $('#lgCalcTitle').textContent = title;
  $('#lgCalcBody').innerHTML = body;
  $('#lgCalcDialog').showModal();
}
$('#lgHero').addEventListener('click', event => { const b = event.target.closest('[data-calc]'); if (b) openCalc(b.dataset.calc).catch(fail); });

/* 은행에서 들어온 거래 (Akahu 그대로) */
let feedData = null;
const isoDaysAgo = n => { const d = new Date(); d.setDate(d.getDate() - n); return d.toLocaleDateString('sv-SE'); };
function feedStatus(t) {
  if (t.kind === 'expense' && t.category === '미분류') return ['q', '❓ 미분류 — 눌러서 분류'];
  if (t.kind === 'expense') return ['ok', `✅ 가계부 · ${t.category}`];
  if (t.kind === 'income') return ['in', `💰 들어온 돈 · ${t.category}`];
  if (t.kind === 'transfer') return ['tr', `↔ ${ledgerScope === 'joint' ? '넣고 뺀 돈' : '내 계좌끼리'} (쓴 돈 아님)`];
  if (t.kind === 'saving') return ['tr', `📈 투자·저축 · ${t.category}`];
  if (t.kind === 'debt') return ['tr', `💳 빚 갚기 · ${t.category}`];
  return ['tr', t.category];
}
async function loadFeed() {
  feedData = await call(`api/bank-feed?scope=${ledgerScope}&since=${isoDaysAgo(21)}`);
  feedData.scope = ledgerScope;
  const pend = feedData.pending || [], pendSum = pend.reduce((s, t) => s + t.amount, 0);
  const items = feedData.items, unc = items.filter(t => t.kind === 'expense' && t.category === '미분류').length;
  const nzTime = v => v ? new Date(v.replace(' ', 'T') + 'Z').toLocaleString('ko-KR', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';  // DB 는 UTC
  const at = nzTime(feedData.checked);
  $('#lgFeedMeta').textContent = `${items.length}건 · 미분류 ${unc}건${pend.length ? ` · ⏳ 대기 ${pend.length}건` : ''} · 잔액 마지막 갱신 ${at}`;
  const byDay = {};
  items.forEach(t => (byDay[t.date] ||= []).push(t));
  const pendHtml = pend.length ? `<div class="lg-feed-day">⏳ 대기 중 · 은행에서 아직 확정 안 됨 (${pend.length}건 · ${pm(pendSum)}) — 확정되면 아래 목록으로 들어와요</div>`
    + pend.map(t => `<div class="lg-feed-row pending"><span class="d">${esc(t.description)}<small>${esc(t.account)} · ${md(t.date)}</small></span><b class="money ${t.amount > 0 ? 'ok' : ''}">${pm(t.amount)}</b><em>⏳ 대기 중 · 가계부 합계에는 아직 안 들어감</em></div>`).join('')
    : feedData.pending === null ? '<p class="kind">대기 중 거래를 은행에서 못 가져왔어요 (잠시 뒤 다시 펼쳐 보세요).</p>' : '';
  $('#lgFeed').innerHTML = pendHtml + Object.entries(byDay).map(([d, list]) => `<div class="lg-feed-day">${Number(d.slice(5, 7))}월 ${Number(d.slice(8))}일</div>` + list.map(t => {
    const [cls, label] = feedStatus(t);
    return `<button class="lg-feed-row ${cls}" data-lg-tx="${t.id}"><span class="d">${esc(t.description)}<small>${esc(t.account)} · 들어온 시각 ${esc(nzTime(t.imported))}${t.note ? ` · 📝 ${esc(t.note)}` : ''}</small></span>
      <b class="money ${t.amount > 0 ? 'ok' : ''}">${t.amount > 0 ? '+' : ''}${won(Math.abs(t.amount))}</b><em>${esc(label)}${mark(t)}</em></button>`;
  }).join('')).join('') || '<p class="kind">최근 3주 동안 은행 API 로 들어온 거래가 없어요.</p>';
}
$('#lgFeedBox').addEventListener('toggle', () => { if ($('#lgFeedBox').open) loadFeed().catch(fail); });
$('#lgFeedSync').addEventListener('click', async () => {
  const b = $('#lgFeedSync');
  b.disabled = true; b.textContent = '가져오는 중…';
  try {
    const r = await call('api/akahu/sync', {});
    await loadLedger(ledgerMonth);
    await loadFeed();
    showToast(`은행에서 가져왔어요 · 새 거래 ${(r.accounts || []).reduce((n, a) => n + (a.new || 0), 0)}건. Akahu 는 은행 자료를 하루 한 번 새로 받아와요.`);
  } catch (error) { fail(error); } finally { b.disabled = false; b.textContent = '지금 가져오기'; }
});

/* 영수증 사진: 줄여서 올리기 → 저장 → (키가 있을 때만) 품목 읽기 */
let canReadReceipts = false;
let NAMES = { me: '나', partner: '파트너' };  // 서버 .env 의 PORTFOLIO_OWNER_LABEL / PARTNER_LABEL
call('api/me').then(m => { canReadReceipts = !!m.receiptRead; if (m.names) NAMES = m.names; const w = document.getElementById('whoAmI'); if (w) w.textContent = m.user || ''; }).catch(() => {});
function renderReceipts() {
  $('#lgRcpList').innerHTML = (lgTx.receipts || []).map(r => !r.file ? '<p class="kind">🗑 사진은 3개월이 지나 지웠어요. 품목은 아래에 남아 있어요.</p>' : `<div class="lg-rcp"><a href="api/receipts/${esc(r.file)}" target="_blank" rel="noopener"><img src="api/receipts/${esc(r.file)}" alt="영수증 사진"></a>
    ${canReadReceipts ? `<button type="button" class="secondary-btn" data-rcp-read="${r.id}">🔍 품목 읽기</button>` : ''}<button type="button" class="manage-btn" data-rcp-del="${r.id}">지우기</button></div>`).join('');
}
async function shrinkImage(file) {
  const url = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(file); });
  const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(new Error('사진을 열지 못했어요. JPG·PNG 로 올려 주세요.')); i.src = url; });
  const k = Math.min(1, 2000 / Math.max(img.width, img.height));
  const c = document.createElement('canvas');
  c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
  c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
  return c.toDataURL('image/jpeg', 0.85);
}
function rcpMsg(text, warn = false) {
  const el = $('#lgRcpMsg');
  el.textContent = text; el.hidden = !text; el.classList.toggle('warn', warn);
}
async function readReceipt(id) {
  const txId = lgTx.id, here = () => $('#lgTxDialog').open && lgTx.id === txId;
  rcpMsg('⏳ 영수증을 읽는 중이에요. 여러 장이면 한 장씩 읽어요. 창을 닫았다가 나중에 다시 눌러도 돼요.');
  let r;
  try {
    while ((r = await call(`api/receipts/${id}/analyze`, {})).reading) {
      await new Promise(ok => setTimeout(ok, 3000));
      if (!here()) return;  // 다른 거래를 열었으면 그 거래에 적지 않음 (결과는 서버에 남음)
    }
  } catch (error) { if (here()) rcpMsg(`⚠️ ${error.message}`, true); return; }
  if (here()) fillItems(r);
}
function fillItems(r) {
  const paid = -lgTx.amount;
  if (!r.items.length) { rcpMsg('⚠️ 품목을 읽지 못했어요. 더 밝게, 똑바로 다시 찍어 주세요.', true); return; }
  if ($$('#lgItems .lg-item').length && !confirm('이미 적힌 품목을 읽은 내용으로 바꿀까요?')) { rcpMsg(''); return; }
  $('#lgItems').innerHTML = r.items.map(i => itemRow({ name: i.name, amount: i.amount })).join('');
  itemsSum();
  const off = [];
  if (Math.abs(r.diff) > 0.011) off.push(`품목 합이 영수증 합계 ${money(r.total)} 보다 ${money(Math.abs(r.diff))} ${r.diff > 0 ? '많아요' : '적어요'}. 빠진 줄·두 번 읽힌 줄·할인(−)을 사진과 맞춰 고치거나, 더 밝고 똑바로 다시 찍어 올려 주세요.`);
  if (Math.abs(r.total - paid) > 0.011) off.push(`영수증 합계 ${money(r.total)} 와 결제한 돈 ${money(paid)} 이 달라요.`);
  rcpMsg(off.length ? `⚠️ ${off.join(' ')}` : `✅ ${r.store || '영수증'} · 품목 ${r.items.length}개 · 합계 ${money(r.total)} 가 결제한 돈과 맞아요. 훑어보고 저장하세요.`, off.length > 0);
}
$('#lgRcpFile').addEventListener('change', async event => {
  const file = event.target.files[0];
  event.target.value = '';
  if (!file) return;
  try {
    showToast('사진을 올리는 중이에요…');
    const saved = await call(`api/transactions/${lgTx.id}/receipt`, { image: await shrinkImage(file) });
    (lgTx.receipts ||= []).push(saved);
    renderReceipts();
    if (canReadReceipts) await readReceipt(saved.id); else showToast('사진을 저장했어요. 품목은 사진을 보면서 아래에 적어 주세요.');
  } catch (error) { fail(error); }
});
$('#lgRcpList').addEventListener('click', async event => {
  const read = event.target.closest('[data-rcp-read]'), del = event.target.closest('[data-rcp-del]');
  try {
    if (read) await readReceipt(read.dataset.rcpRead);
    if (del && confirm('이 사진을 지울까요?')) {
      await call(`api/receipts/${del.dataset.rcpDel}/delete`, {});
      lgTx.receipts = lgTx.receipts.filter(r => String(r.id) !== del.dataset.rcpDel);
      renderReceipts();
    }
  } catch (error) { fail(error); }
});

/* 영수증 보관함: 올려 두면 서버가 읽고, 금액이 같은 은행 거래를 찾아 줌 */
let rcpInbox = [], rcpTimer = null;
const rcpPick = {};  // 고른 거래 — 새로 그려도 그대로
async function loadInbox() {
  clearTimeout(rcpTimer);
  const scope = ledgerScope, data = await call(`api/receipts?scope=${scope}`);
  if (scope !== ledgerScope) return;
  rcpInbox = data.items;
  $('#rcpList').innerHTML = rcpInbox.map(rcpRow).join('');
  if (rcpInbox.some(r => r.reading)) rcpTimer = setTimeout(() => { if ($('#view-ledger').classList.contains('active')) loadInbox().catch(() => {}); }, 4000);
}
function rcpRow(r) {
  const x = r.result, photo = r.file ? `<a href="api/receipts/${esc(r.file)}" target="_blank" rel="noopener"><img src="api/receipts/${esc(r.file)}" alt="영수증 사진" loading="lazy"></a>` : '<span class="rcp-none">사진<br>지움</span>';
  const del = `<button class="manage-btn" data-rcp-drop="${r.id}">지우기</button>`;
  if (r.reading) return `<div class="rcp-row">${photo}<div><b>⏳ 읽는 중이에요</b><p class="kind">한 장씩 차례로 읽어요. 화면을 닫아도 계속 읽어요.</p></div></div>`;
  if (!x) return `<div class="rcp-row">${photo}<div><b>⚠️ 못 읽었어요</b><p class="kind">${esc(r.error)}</p><div class="rcp-acts"><button class="secondary-btn" data-rcp-again="${r.id}">다시 읽기</button>${del}</div></div></div>`;
  const good = Math.abs(x.diff) <= 0.011, pick = rcpPick[r.id] ?? r.same[0]?.id ?? '';
  const opt = (t, tag) => `<option value="${t.id}" ${t.id === pick ? 'selected' : ''}>${tag} ${md(t.date)} · ${money(-t.amount)} · ${esc(t.description.slice(0, 40))} (${esc(t.account)})</option>`;
  return `<div class="rcp-row">${photo}<div><b>${esc(x.store || '영수증')} · ${money(x.total)}</b> <small class="kind">${x.date ? md(x.date) + ' · ' : ''}품목 ${x.items.length}개</small>
    <p class="kind">${r.same.length ? '✅ 금액이 같은 거래를 찾았어요. 이 거래가 맞나요?' : '⏳ 금액이 같은 은행 거래가 아직 없어요. 은행에서 확정되면(보통 며칠 안) 여기에 나와요.'}${good ? '' : `<br>⚠️ 품목 합이 합계보다 ${money(Math.abs(x.diff))} ${x.diff > 0 ? '많아요' : '적어요'}. 열어서 사진과 맞춰 보세요.`}</p>
    <details><summary class="kind">읽은 품목 보기</summary><ul>${x.items.map(i => `<li><span>${esc(i.name)}</span><b>${money(i.amount)}</b></li>`).join('')}</ul></details>
    <select data-rcp-pick="${r.id}" aria-label="붙일 거래"><option value="">거래 직접 고르기…</option>${r.same.map(t => opt(t, '✅')).join('')}${r.near.map(t => opt(t, t.used ? '🧾' : '·')).join('')}</select>
    <div class="rcp-acts">${good && r.same.length ? `<button class="primary-btn" data-rcp-save="${r.id}">맞아요, 저장</button>` : ''}<button class="secondary-btn" data-rcp-open="${r.id}">열어서 확인</button>${good || !r.file ? '' : `<button class="secondary-btn" data-rcp-again="${r.id}">다시 읽기</button>`}${del}</div></div></div>`;
}
$('#rcpFiles').addEventListener('change', async event => {
  const files = [...event.target.files], box = $('#rcpUp'), failed = [];
  event.target.value = '';
  box.classList.remove('warn');
  for (const [n, file] of files.entries()) {
    box.hidden = false; box.textContent = `사진을 올리는 중이에요… ${n + 1}/${files.length}`;
    try { await call('api/receipts', { image: await shrinkImage(file), scope: ledgerScope }); } catch (error) { failed.push(`${file.name}: ${error.message}`); }
  }
  box.hidden = !failed.length; box.textContent = failed.length ? `⚠️ 못 올린 사진이 있어요. ${failed.join(' · ')}` : ''; box.classList.toggle('warn', failed.length > 0);
  if (files.length) loadInbox().catch(fail);
});
$('#rcpList').addEventListener('change', event => { const s = event.target.closest('[data-rcp-pick]'); if (s) rcpPick[s.dataset.rcpPick] = Number(s.value) || ''; });
$('#rcpList').addEventListener('click', async event => {
  const b = event.target.closest('button');
  if (!b) return;
  const { rcpDrop, rcpAgain, rcpSave, rcpOpen } = b.dataset, id = rcpDrop || rcpAgain || rcpSave || rcpOpen;
  if (rcpDrop && !confirm('이 영수증을 사진과 읽은 품목까지 지울까요?')) return;
  b.disabled = true;  // 두 번 누르기 막기
  try {
    if (rcpDrop) await call(`api/receipts/${id}/delete`, {});
    if (rcpAgain) await call(`api/receipts/${id}/analyze`, { again: true });
    if (rcpSave || rcpOpen) {
      const txId = Number($(`[data-rcp-pick="${id}"]`).value);
      if (!txId) throw new Error('먼저 붙일 거래를 골라 주세요.');
      const r = await call(`api/receipts/${id}/attach`, { txId, save: !!rcpSave });
      await loadLedger(ledgerMonth);
      if (rcpSave) showToast('저장했어요. 거래에 🧾 표시가 붙었어요.');
      else { await openLgTx(txId, r.tx); if (r.result) fillItems(r.result); }
      return;
    }
    await loadInbox();
  } catch (error) { fail(error); } finally { b.disabled = false; }
});

/* 카테고리 관리: 추가 · 종류 바꾸기 · 지우기 */
function renderCatList() {
  $('#lgCatGrp').innerHTML = groupOptions('living');
  $('#lgCatList').innerHTML = Object.entries(GROUP_NAMES).map(([k, n]) => {
    const cats = catData.categories.filter(c => c.grp === k);
    return cats.length ? `<h3 class="lg-group"><span class="swatch g-${k}"></span>${n}</h3>` + cats.map(c => `<div class="lg-cat-row"><span>${emo(c.name)} ${esc(c.name)} <small>${c.count}건</small></span>
      <select data-cat-grp="${esc(c.name)}">${groupOptions(c.grp)}</select>${c.name === '미분류' ? '<span></span>' : `<button class="manage-btn" data-cat-del="${esc(c.name)}" data-count="${c.count}">지우기</button>`}</div>`).join('') : '';
  }).join('');
}
async function reloadCats() {
  catData = await call('api/categories');
  renderCatList();
  await loadLedger(ledgerMonth);
}
$('#lgCatManage').addEventListener('click', async () => {
  try { catData = await call('api/categories'); renderCatList(); $('#lgCatDialog').showModal(); } catch (error) { fail(error); }
});
$('#lgCatAdd').addEventListener('submit', async event => {
  event.preventDefault();
  try { await call('api/categories', { name: $('#lgCatName').value, grp: $('#lgCatGrp').value }); $('#lgCatName').value = ''; await reloadCats(); showToast('카테고리를 만들었어요.'); }
  catch (error) { fail(error); }
});
$('#lgCatList').addEventListener('change', async event => {
  const s = event.target.closest('[data-cat-grp]');
  if (!s) return;
  try { await call('api/categories', { name: s.dataset.catGrp, grp: s.value }); await reloadCats(); showToast(`'${s.dataset.catGrp}' 종류를 바꿨어요.`); } catch (error) { fail(error); }
});
$('#lgCatList').addEventListener('click', async event => {
  const b = event.target.closest('[data-cat-del]');
  if (!b || !confirm(`'${b.dataset.catDel}' 카테고리를 지울까요?\n거래 ${b.dataset.count}건과 이 카테고리 규칙은 '미분류'로 옮겨져요.`)) return;
  try { const r = await call('api/categories/delete', { name: b.dataset.catDel }); await reloadCats(); showToast(`지웠어요. 거래 ${r.moved}건 → 미분류`); } catch (error) { fail(error); }
});

/* 가계부 그래프 — 색은 종류(고정·생활·가끔·줄이기)를 따라감, 순서 고정 */
const SPEND = [['fixed', '고정'], ['living', '생활'], ['occasional', '가끔'], ['cut', '줄이기']];
const niceMax = v => { const p = 10 ** Math.floor(Math.log10(Math.max(v, 1))); return Math.ceil(v / p) * p; };

const EMO = { '생활비 분담': '🤝', '주거': '🏠', '보험': '🛡️', '통신': '📱', '건강·운동': '💪', '할부 이자': '💳', '구독': '🔁', '교통·주유': '⛽', '장보기': '🛒', '외식': '🍜', '쇼핑': '🛍️', '여가': '🎮', '술·담배': '🍺', '여행': '✈️', '벌금·행정': '📄', '개인 송금': '💸', '파트너': '💕', '해외 송금': '🌏', '현금 인출': '🏧', '도박': '🎰', '부업': '💼', 'AI 부업': '🤖', '수수료': '🧾', '차량 정비': '🔧', '병원': '🏥', '미분류': '❓' };
const emo = c => EMO[c] || '📦';
const OWN_ACCTS = {};  // 계좌번호 가운데 7자리 → 보여 줄 이름 (예: { '0123456': '내 월급 통장' })
const shopOf = t => {
  const k = Object.keys(OWN_ACCTS).find(n => t.description.replace(/[\s-]/g, '').includes(n));
  if (k) return `→ ${OWN_ACCTS[k]}`;
  const name = t.shop.replace(/\s+auckland$/, '');
  return (name || t.shop).replace(/\b\w/g, c => c.toUpperCase());
};
const GROUP_KEY = (L, c) => (L.groups.find(g => g.rows.some(r => r.category === c)) || {}).key || 'living';
const spendTx = L => L.tx.filter(t => GROUP_KEY(L, t.category) !== 'business');
let ledgerDay = null;
const isOpenMonth = L => L.projection != null;

let heroMode = 'month', heroCycle = null, heroView = null;
const md = d => `${Number(d.slice(5, 7))}/${Number(d.slice(8))}`;
function heroViewOf(L) {
  const joint = L.scope === 'joint';
  if (heroMode === 'cycle' && L.cycles?.length) {
    const c = L.cycles.find(x => x.start === heroCycle) || L.cycles[L.cycles.length - 1];
    heroCycle = c.start;
    return { joint, cycle: c, label: `${md(c.start)} ~ ${md(c.end)}`, open: c.open, income: c.income, spent: c.spent, groupTotal: k => c.groups[k] || 0,
      spentBy: c.spentBy, contrib: c.contrib, inflow: c.inflow, tx: c.tx, carry: c.carry };
  }
  return { joint, label: `${Number(L.month.slice(5))}월`, open: isOpenMonth(L), income: L.income, spent: L.spent, groupTotal: k => L.groups.find(g => g.key === k).this,
    spentBy: L.spentBy, contrib: L.contrib, inflow: L.inflow, tx: L.tx, carry: L.carry };
}
function drawLedgerTop(L) {
  const V = heroView = heroViewOf(L), joint = V.joint, left = V.income - V.spent, inName = joint ? '넣은 돈' : '들어온 돈';
  $$('#lgHeroMode button').forEach(b => b.classList.toggle('active', b.dataset.mode === heroMode));
  $('#lgHeroTitle').textContent = `${joint ? '조인트 계좌' : '내 돈'} 한눈에`;
  const cyc = $('#lgCycles');
  cyc.hidden = heroMode !== 'cycle';
  cyc.innerHTML = (L.cycles || []).map(c => `<button class="lg-tx ${c.start === heroCycle ? 'on' : ''}" data-cycle="${c.start}">${md(c.start)} ~ ${md(c.end)}${c.open ? ' (진행 중)' : ''}</button>`).join('')
    || '<span class="kind">이 달에 걸친 급여 주기를 찾지 못했어요 (급여 입금이 있어야 끊을 수 있어요).</span>';
  let sub;
  if (heroMode === 'cycle') sub = `급여 주기 ${V.label} · 급여일부터 다음 급여 전날까지${V.open ? ' · 진행 중' : ''}`;
  else {
    const day = V.open ? Math.min(L.daily.length, new Date().getDate()) : L.daily.length;
    sub = V.open ? `${V.label} 1일 ~ ${day}일 · 진행 중 · 월말 예상 ${won(L.projection)}` : `${V.label} 한 달 전체`;
  }
  $('#lgHeroSub').textContent = sub;
  let spentNote;
  if (heroMode === 'month' && V.open) {
    const day = Math.min(L.daily.length, new Date().getDate()), lastSame = L.dailyLast[Math.min(day, L.dailyLast.length) - 1] || 0, diff = L.spent - lastSame;
    spentNote = `지난달 이맘때보다 <span class="${diff > 0 ? 'err' : 'ok'}">${diff > 0 ? '▲' : '▼'} ${won(Math.abs(diff))}</span>`;
  } else spentNote = heroMode === 'month' ? `지난달 ${won(L.lastSpent)}` : `${V.tx.length}건`;
  $('#lgHero').innerHTML = [
    [joint ? `넣은 돈 (${esc(NAMES.me)} + ${esc(NAMES.partner)})` : '들어온 돈', won(V.income), joint ? (L.plan?.each ? `급여일마다 각자 ${won(L.plan.each)} · 2주마다` : '둘이 조인트 계좌에 넣은 돈') : '급여·부업·그 밖'],
    ['쓴 돈', won(V.spent), spentNote],
    ['남은 돈', `<span class="${left < 0 ? 'err' : 'ok'}">${won(left)}</span>`, V.carry == null ? `${inName} − 쓴 돈`
      : `+ 이월 ${won(V.carry)} = <strong class="lg-total money">${won(V.carry + left)}</strong>${V.open ? ' (지금 계좌에 있어야 할 돈)' : ' (기간 끝 잔액)'}`],
  ].map(([a, b, c], i) => `<button class="lg-hero-tile" data-calc="${['in', 'out', 'left'][i]}"><small>${a} <span class="lg-calc-hint">ⓘ 계산 보기</span></small><b class="money">${b}</b><em>${c}</em></button>`).join('');
  const parts = SPEND.map(([k, n]) => ({ k, n, v: V.groupTotal(k) }));
  $('#lgStack').innerHTML = parts.filter(p => p.v > 0).map(p => `<i class="g-${p.k}" data-flex="${p.v}">${p.v / V.spent > .12 ? p.n : ''}</i>`).join('');
  $$('#lgStack [data-flex]').forEach(el => { el.style.flex = el.dataset.flex; });
  $('#lgLegend').innerHTML = parts.map(p => `<span><span class="swatch g-${p.k}"></span>${p.n} <b class="money">${won(p.v)}</b> · ${V.spent ? Math.round(p.v / V.spent * 100) : 0}%</span>`).join('');
  $('#lgWho').innerHTML = V.spentBy ? `<div class="lg-who">${[['me', `${esc(NAMES.me)} 카드`, V.spentBy.me], ['partner', `${esc(NAMES.partner)} 카드`, V.spentBy.partner], ['shared', '같이 (렌트·이체 등)', V.spentBy.shared]]
    .map(([c, n, v]) => `<div class="who-${c}"><small>${n}</small><b class="money">${won(v)}</b></div>`).join('')}</div>
    <p class="kind">넣은 돈: ${esc(NAMES.me)} ${won(V.contrib.me)} · ${esc(NAMES.partner)} ${won(V.contrib.partner)}${V.contrib.other ? ` · 그 밖 ${won(V.contrib.other)}` : ''}</p>` : '';
  drawJointPlan(L);
}
// 새 조인트 플랜 카드: 생활비 2주 목표(렌트 빼고) · 시작일부터 아낀 돈이 목표를 넘으면 반씩 나눔 · 비상금
function drawJointPlan(L) {
  const P = L.plan, box = $('#lgPlan');
  box.hidden = !P;
  if (!P) return;
  const c = (L.cycles || [])[L.cycles.length - 1];
  const living = c ? c.tx.filter(t => t.category !== P.rent_cat).reduce((s, t) => s - t.amount, 0) : 0;
  const bar = (v, goal, over) => `<div class="bar-track"><div class="bar-fill ${over ? 'over' : v >= goal ? 'done' : ''}" data-width="${Math.min(100, Math.max(0, v / goal * 100)).toFixed(1)}"></div></div>`;
  const saved = Math.max(0, P.saved), em = P.emergencyBalance;
  box.innerHTML = `<div class="section-head"><div><p class="eyebrow">JOINT PLAN</p><h2>🏠 조인트 플랜</h2></div><span class="kind">${md(P.since)} 부터 · 각자 2주 ${won(P.each)}</span></div>
    <div class="lg-plan-grid">
      <div><small>🛒 생활비 (렌트 빼고) · ${c ? `${md(c.start)}~${c.open ? ' 진행 중' : md(c.end)}` : ''}</small><b class="money ${living > P.living ? 'err' : ''}">${won(living)} / ${won(P.living)}</b>${bar(living, P.living, living > P.living)}
        <em>목표 둘이 주 ${won(P.living / 2)} · ${living > P.living ? `${won(living - P.living)} 넘었어요` : `${won(P.living - living)} 남음`}</em></div>
      <div><small>💰 아낀 돈 (조인트에 쌓인 돈)</small><b class="money">${won(saved)} / ${won(P.split_at)}</b>${bar(saved, P.split_at)}
        <em>${saved >= P.split_at ? `🎉 ${won(P.split_at)} 넘었어요! 각자 ${won(P.split_at / 2)}씩 나눠요` : P.saved < 0 ? `시작일보다 ${won(-P.saved)} 줄었어요` : `${won(P.split_at - saved)} 더 모이면 각자 ${won(P.split_at / 2)}`}</em></div>
      <div><small>🛟 비상금</small><b class="money">${won(em)} / ${won(P.emergency_target)}</b>${bar(em, P.emergency_target)}
        <em>${esc(NAMES.me)} ${won(P.emergencyWho.me)} / ${won(P.emergency_target / 2)} · ${esc(NAMES.partner)} ${won(P.emergencyWho.partner)} / ${won(P.emergency_target / 2)}</em></div>
    </div>
    <p class="kind">아낀 돈 = 지금 조인트 잔액 − ${md(P.since)} 시작 잔액 (앱에 확정된 거래 기준 · 대기 중 거래는 아직 안 빠짐) · 나눠서 빼면 그만큼 다시 줄어요.</p>`;
  setBarWidths('#lgPlan');
}
$('#lgHeroMode').addEventListener('click', event => {
  const b = event.target.closest('[data-mode]');
  if (b && b.dataset.mode !== heroMode) { heroMode = b.dataset.mode; heroCycle = null; drawLedgerTop(ledgerData); }
});
$('#lgCycles').addEventListener('click', event => {
  const b = event.target.closest('[data-cycle]');
  if (b) { heroCycle = b.dataset.cycle; drawLedgerTop(ledgerData); }
});

function drawCats(L) {
  const open = isOpenMonth(L), list = spendTx(L);
  const groups = L.groups.filter(g => g.key !== 'business' && g.rows.some(r => r.this > 0 || r.avg3 > 5));
  const scale = Math.max(1, ...groups.flatMap(g => g.rows.map(r => Math.max(r.this, r.avg3, r.goal || 0))));
  $('#lgCats').innerHTML = groups.map(g => {
    const rows = g.rows.filter(r => r.this > 0 || r.avg3 > 5).sort((a, b) => b.this - a.this);
    return `<div class="lg-group"><span class="swatch g-${g.key}"></span>${esc(g.name)} · ${esc(g.note)}<b class="money">${won(g.this)}</b></div>` + rows.map(r => {
      const shops = {};
      list.filter(t => t.category === r.category).forEach(t => {
        const s = shops[shopOf(t)] ||= { n: 0, v: 0, d: [] };
        s.n++; s.v -= t.amount; s.d.push(t);
      });
      const shopRows = Object.entries(shops).sort((a, b) => b[1].v - a[1].v).map(([k, s]) =>
        `<div class="lg-shop"><span>${esc(k)}</span><small>${s.n}번</small><b class="money">${won(s.v)}</b><em>${s.d.map(txChip).join('')}</em></div>`).join('')
        || `<p class="kind">이 달 거래가 없어요 (평소 ${won(r.avg3)})</p>`;
      const d = r.this - r.avg3;
      const goalTag = r.goal == null ? '' : r.this > r.goal ? `<small class="err">목표 ${won(r.goal)} · ${won(r.this - r.goal)} 넘음</small>` : `<small class="ok">목표 ${won(r.goal)} · ${won(r.goal - r.this)} 남음</small>`;
      const regretTag = r.regret > 0 ? `<small>😣 아까움 ${won(r.regret)}</small>` : '';
      const tag = goalTag ? goalTag + regretTag : (!open && r.avg3 > 0 && Math.abs(d) > Math.max(20, r.avg3 * .15)
        ? `<small class="${d > 0 ? 'err' : 'ok'}">평소보다 ${d > 0 ? '+' : '−'}${won(Math.abs(d))}</small>` : `<small>평소 한 달 ${won(r.avg3)}</small>`) + regretTag;
      return `<details class="lg-cat" data-cat="${esc(r.category)}"><summary><span class="emo">${emo(r.category)}</span>
        <span class="name">${esc(r.category)}<small>${L.spent ? Math.round(r.this / L.spent * 100) : 0}%</small></span>
        <span class="amt money">${won(r.this)}${tag}</span>
        <span class="lg-bar"><i class="g-${g.key}" data-width="${(r.this / scale * 100).toFixed(1)}"></i>${r.avg3 > 0 ? `<u data-left="${(Math.min(r.avg3, scale) / scale * 100).toFixed(1)}"></u>` : ''}${r.goal != null ? `<s data-left="${(Math.min(r.goal, scale) / scale * 100).toFixed(1)}" title="목표 ${won(r.goal)}"></s>` : ''}</span>
      </summary><div class="lg-shops">${shopRows}</div></details>`;
    }).join('');
  }).join('') || '<p class="kind">이 달 지출이 없어요.</p>';
  setBarWidths('#lgCats');
  $$('#lgCats [data-left]').forEach(el => { el.style.left = `${el.dataset.left}%`; });
  const biz = L.groups.find(g => g.key === 'business');
  $('#lgBiz').textContent = L.scope === 'me' && biz.this ? `💼 부업은 따로: 비용 ${won(biz.this)} · 수입 ${won(biz.income)} · 이익 ${won(biz.profit)}` : '';
}

function drawWhere(L) {
  const where = {};
  spendTx(L).forEach(t => { const s = where[shopOf(t)] ||= { v: 0, c: t.category }; s.v -= t.amount; });
  const top = Object.entries(where).filter(([, s]) => s.v > 0).sort((a, b) => b[1].v - a[1].v).slice(0, 12), max = top.length ? top[0][1].v : 1;
  $('#lgWhere').innerHTML = top.map(([k, s]) => `<div><span>${emo(s.c)} ${esc(k)}</span><span class="lg-track"><i class="g-${GROUP_KEY(L, s.c)}" data-width="${(s.v / max * 100).toFixed(1)}"></i></span><b class="money">${won(s.v)}</b></div>`).join('')
    || '<p class="kind">이 달 지출이 없어요.</p>';
  setBarWidths('#lgWhere');
}

function drawLedgerCal(L) {
  const list = spendTx(L), days = {};
  list.forEach(t => { const d = Number(t.date.slice(8)); days[d] = (days[d] || 0) - t.amount; });
  const [y, m] = L.month.split('-').map(Number), first = new Date(y, m - 1, 1).getDay(), n = new Date(y, m, 0).getDate();
  const today = isOpenMonth(L) ? new Date().getDate() : 99, max = Math.max(1, ...Object.values(days));
  let html = '일월화수목금토'.split('').map(d => `<div class="h">${d}</div>`).join('') + '<div class="d empty"></div>'.repeat(first);
  for (let d = 1; d <= n; d++) {
    const v = days[d] || 0;
    html += `<button class="d ${ledgerDay === d ? 'sel' : ''} ${d > today ? 'future' : ''}" data-lg-day="${d}" ${v ? `data-heat="${Math.round(12 + 55 * Math.sqrt(v / max))}"` : ''}><span>${d}</span><b>${v ? won(v) : ''}</b></button>`;
  }
  $('#lgCal').innerHTML = html;
  $$('#lgCal [data-heat]').forEach(el => { el.style.background = `color-mix(in srgb, var(--g-living) ${el.dataset.heat}%, var(--surface-soft))`; });
  const sel = ledgerDay ? list.filter(t => Number(t.date.slice(8)) === ledgerDay) : [];
  $('#lgDay').innerHTML = ledgerDay ? `<b>${m}월 ${ledgerDay}일 · ${won(sel.reduce((s, t) => s - t.amount, 0))}</b>` + (sel.map(t =>
    `<button class="lg-shop lg-row" data-lg-tx="${t.id}"><span>${emo(t.category)} ${esc(shopOf(t))}</span><small>${esc(t.category)} ✎</small><b class="money">${won(-t.amount)}</b>${t.note ? `<em>📝 ${esc(t.note)}</em>` : ''}</button>`).join('') || '<p class="kind">이날은 쓴 돈이 없어요</p>') : '';
}

function drawHistory(L) {
  const W = 640, H = 270, left = 58, right = 10, top = 14, bottom = 46, h = L.history;
  const totals = h.map(m => SPEND.reduce((s, [k]) => s + m[k], 0));
  const earn = L.scope === 'joint' ? '넣은 돈' : '번 돈';  // 조인트는 버는 게 아니라 둘이 넣는 돈
  const openMonth = isOpenMonth(L) ? L.month : null;  // 아직 안 끝난 달은 흐리게 — 다른 달과 바로 비교하면 안 됨
  const max = niceMax(Math.max(1, ...totals, ...h.map(m => m.income)));
  const Y = v => H - bottom - v / max * (H - top - bottom), slot = (W - left - right) / h.length, bw = Math.min(56, slot * .55);
  const grid = [0, .25, .5, .75, 1].map(f => `<line x1="${left}" x2="${W - right}" y1="${Y(max * f)}" y2="${Y(max * f)}" class="grid"/><text x="${left - 8}" y="${Y(max * f) + 4}" class="tick" text-anchor="end">${won(max * f)}</text>`).join('');
  const bars = h.map((m, i) => {
    const x = left + slot * i + (slot - bw) / 2;
    let base = 0;
    const present = SPEND.filter(([k]) => m[k] > 0);
    const segs = present.map(([k], j) => {
      const y0 = Y(base), y1 = Y(base + m[k]);
      base += m[k];
      return `<rect x="${x}" y="${y1}" width="${bw}" height="${Math.max(0, y0 - y1 - 2)}" rx="${j === present.length - 1 ? 4 : 1}" class="g-${k}${m.month === openMonth ? ' partial' : ''}"/>`;
    }).join('');
    const tip = `${m.month} · ${earn} ${won(m.income)} · 쓴 돈 ${won(totals[i])} (${SPEND.map(([k, n]) => `${n} ${won(m[k])}`).join(', ')}) · 남은 돈 ${won(m.income - totals[i])}`;
    return `${segs}<text x="${x + bw / 2}" y="${H - 26}" class="tick ${m.month === L.month ? 'now' : ''}" text-anchor="middle">${Number(m.month.slice(5))}월${m.month === openMonth ? ' (진행 중)' : ''}</text>
      <text x="${x + bw / 2}" y="${H - 8}" class="label" text-anchor="middle">${won(totals[i])}</text>
      <rect x="${left + slot * i}" y="${top}" width="${slot}" height="${H - top - bottom}" class="hit" data-tip="${esc(tip)}"/>`;
  }).join('');
  const cx = i => left + slot * i + slot / 2;
  const income = `<polyline points="${h.map((m, i) => `${cx(i)},${Y(m.income)}`).join(' ')}" class="line income"/>` + h.map((m, i) => `<circle cx="${cx(i)}" cy="${Y(m.income)}" r="5" class="income-dot"/>`).join('');
  $('#ledgerHistory').innerHTML = grid + bars + income;
  $('#historyLegend').innerHTML = SPEND.map(([k, n]) => `<span class="swatch g-${k}"></span>${n}`).join(' ') + ` <span class="dot income"></span>${earn}${L.scope === 'joint' ? ` (${esc(NAMES.me)} + ${esc(NAMES.partner)} 입금)` : ' (수입)'}`;
  $('#historyTitle').textContent = `6달 흐름 — ${earn} vs 쓴 돈`;
}

function drawCalendar(L) {
  const W = 640, left = 14, right = 14, days = L.daily.length, X = d => left + (d - 1) * (W - left - right) / (days - 1);
  const today = L.projection != null ? new Date().getDate() : null;
  const stack = {};
  const dots = L.fixedItems.map(i => {
    const level = stack[i.day] = (stack[i.day] ?? -1) + 1;
    const done = i.paid >= 0.9 * i.amount;
    return `<circle cx="${X(i.day)}" cy="${30 + level * 18}" r="${5 + Math.min(4, i.amount / 150)}" class="bill-dot ${done ? 'paid' : 'due'}" data-tip="${i.day}일 · ${esc(i.name)} · ${won(i.amount)} · ${done ? '나감' : '예정'}"/>`;
  }).join('');
  const ticks = [1, 5, 10, 15, 20, 25, days].map(d => `<text x="${X(d)}" y="84" class="tick" text-anchor="middle">${d}일</text>`).join('');
  $('#ledgerCalendar').innerHTML = `<line x1="${left}" x2="${W - right}" y1="70" y2="70" class="grid"/>${ticks}
    ${today ? `<line x1="${X(today)}" x2="${X(today)}" y1="6" y2="72" class="today"/><text x="${X(today) + 4}" y="12" class="tick now">오늘</text>` : ''}${dots}`;
}

// 그래프 위 말풍선 (data-tip 이 붙은 막대·점·칸)
document.addEventListener('pointermove', event => {
  const el = event.target.closest?.('.viz [data-tip]');
  const tip = $('#vizTip');
  if (!el) { tip.hidden = true; return; }
  tip.textContent = el.dataset.tip;
  tip.hidden = false;
  tip.style.left = `${Math.max(8, Math.min(window.innerWidth - tip.offsetWidth - 8, event.clientX + 14))}px`;
  tip.style.top = `${event.clientY + 16}px`;
});

/* ---------- 주간 저축 챌린지 ---------- */
function renderChallenge() {
  const c = planData?.challenge;
  const card = $('#challengeCard');
  if (!c) {
    const suggest = Math.max(50, Math.round((planData?.perMonth.saved || 0) * 12 / 52 / 10) * 10);
    card.innerHTML = `<div class="section-head"><div><p class="eyebrow">CHALLENGE</p><h2>🎮 주간 저축 챌린지</h2></div><button class="primary-btn" id="challengeNew">시작하기</button></div>
      <p class="kind">급여 2주마다 저축 통장·투자 계좌가 목표만큼 늘면 클리어! 연속 기록(🔥)과 레벨, 배지가 쌓여요. 지금 평균 저축으로 보면 한 주 ${won(suggest)} 정도가 알맞아요.</p>`;
    return;
  }
  const now = c.weeks[c.weeks.length - 1];
  const ratio = Math.max(0, Math.min(1, (now?.saved || 0) / c.target));
  const icon = { clear: '✓', miss: '·', wait: '…', now: '▶' };
  const levelFrom = (c.level - 1) * 1000;
  const md = d => `${Number(d.slice(5, 7))}/${Number(d.slice(8))}`;
  card.innerHTML = `<div class="section-head"><div><p class="eyebrow">CHALLENGE · 급여 2주마다 ${won(c.target)} (주 ${won(c.weekly)})</p><h2>🎮 ${esc(c.name)}</h2></div><button class="text-btn" id="challengeNew">목표 바꾸기</button></div>
    <div class="challenge-stats">
      <div><span class="kind">연속</span><strong>🔥 ${c.streak * 2}주</strong><small class="kind">최고 ${c.best * 2}주</small></div>
      <div><span class="kind">레벨</span><strong>Lv.${c.level}</strong><div class="bar-track"><div class="bar-fill done" data-width="${Math.max(0, (c.total - levelFrom) / 1000 * 100).toFixed(1)}"></div></div><small class="kind">다음 레벨까지 ${won(c.nextLevel - c.total)}</small></div>
      <div><span class="kind">이번 2주 (${now ? `${md(now.start)}~` : ''})</span><strong class="money">${won(now?.saved || 0)} / ${won(c.target)}</strong><div class="bar-track"><div class="bar-fill ${ratio >= 1 ? 'done' : ''}" data-width="${(ratio * 100).toFixed(1)}"></div></div><small class="kind">${ratio >= 1 ? '클리어! 🎉' : `${won(c.target - (now?.saved || 0))} 남음`}</small></div>
      <div><span class="kind">모은 돈</span><strong class="money">${won(c.total)}</strong><small class="kind">클리어 ${c.clears}번 / ${c.weeks.length}번 (2주씩)</small></div>
    </div>
    <div class="weeks">${c.weeks.map(w => `<span class="week ${w.status}" title="${md(w.start)}~${md(w.end)} · ${won(w.saved)}">${icon[w.status]}</span>`).join('')}</div>
    <div class="badges">${c.badges.map(b => `<span class="badge ${b.got ? 'got' : ''}">${b.got ? '🏅' : '🔒'} ${esc(b.name)}</span>`).join('')}</div>
    <small class="kind">2주에 모은 돈 = ${c.accountNames.length ? `저축 통장(${esc(c.accountNames.join(', '))})이 늘어난 만큼 + ` : ''}투자 계좌로 보낸 돈${c.accountNames.length ? ' · 송금·꺼내 쓴 돈은 빠지고, 할부는 빚 갚기라 빼지 않아요' : ''} · "…" = 은행 파일이 아직 그 2주를 다 덮지 않음 (${c.dataUntil}까지 있음)</small>`;
  setBarWidths('#challengeCard');
}

/* ---------- 목표 · 시나리오 · 예산 ---------- */
let budgetEditing = false;
let planData = null;
function monthsToGoal(current, target, monthly, rate) {
  if (current >= target) return 0;
  const r = rate / 100 / 12;
  let value = current;
  for (let m = 1; m <= 600; m += 1) { value = value * (1 + r) + monthly; if (value >= target) return m; }
  return null;
}
function futureValue(current, monthly, rate, years) {
  const r = rate / 100 / 12;
  let value = current;
  for (let m = 0; m < Math.round(years * 12); m += 1) value = value * (1 + r) + monthly;
  return value;
}
const monthLabel = months => { const d = new Date(); d.setMonth(d.getMonth() + months); return `${d.getFullYear()}년 ${d.getMonth() + 1}월`; };
const goalTarget = g => g.target ?? (planData.perMonth.expense * (g.months || 6));
const goalCurrent = g => g.asset_ids.reduce((sum, id) => { const a = state.assets.find(x => x.id === id); return sum + (a && !a.archived ? nzd(a) : 0); }, 0);

async function loadPlan() {
  planData = await call('api/plan');
  renderPlan();
}

function renderPlan() {
  if (!planData) return;
  const m = planData.perMonth;
  const rate = m.income > 0 ? m.saved / m.income : null;
  $('#planSummary').innerHTML = [
    ['한 달 평균 수입', round0(m.income)], ['한 달 평균 지출', round0(m.expense)], ['한 달 평균 저축', round0(m.saved)], ['저축률', pct(rate)],
  ].map(([label, value]) => `<article class="card metric"><div class="metric-top"><span>${label}</span></div><strong class="money">${value}</strong><small>최근 끝난 급여 ${planData.cycles}번 평균 · 월 환산</small></article>`).join('');

  $('#goalList').innerHTML = planData.goals.length ? planData.goals.map(g => {
    const target = goalTarget(g), current = goalCurrent(g);
    const months = monthsToGoal(current, target, g.monthly, g.rate);
    const ratio = Math.min(1, Math.max(0, current / (target || 1)));
    const eta = months === 0 ? '<span class="ok">달성!</span>' : months == null ? '<span class="warn">이대로는 못 닿아요 — 매달 넣을 돈을 정해 주세요</span>' : `<b>${monthLabel(months)}</b> 예상 (${months}개월)`;
    return `<div class="goal"><div class="goal-top"><strong>${esc(g.name)}</strong><span class="money">${round0(current)} / ${round0(target)}</span></div>
      <div class="bar-track"><div class="bar-fill ${ratio >= 1 ? 'done' : ''}" data-width="${(ratio * 100).toFixed(1)}"></div></div>
      <div class="goal-top"><small>${g.months ? `생활비 ${g.months}달치 (한 달 지출 ${round0(m.expense)} 기준) · ` : ''}매달 ${round0(g.monthly)}${g.rate ? ` · 연 ${g.rate}%` : ''} → ${eta}</small><button class="text-btn" data-goal-edit="${g.id}">수정</button></div></div>`;
  }).join('') : '<p class="kind">아직 목표가 없어요. 예: "비상자금 6달치"를 만들면 지금 한 달 지출 기준으로 언제 모이는지 계산해 드려요.</p>';

  renderScenarios();
  renderChallenge();
  setBarWidths('#goalList');

  const cur = planData.current;
  $('#budgetPeriod').textContent = cur ? `이번 주기 ${cur.start} ~ ${cur.end}` : '';
  $('#budgetRows').innerHTML = planData.categories.filter(c => c.avgPerCycle >= 1 || c.budget != null || c.thisCycle > 0).map(c => {
    const hasBudget = c.budget != null;  // 0 도 한도 (= 쓰면 안 됨)
    const ratio = !hasBudget ? 0 : c.budget > 0 ? c.thisCycle / c.budget : (c.thisCycle > 0 ? 2 : 0);
    return `<tr><td>${esc(c.category)}</td><td class="money">${round0(c.avgPerCycle)}</td><td class="money">${round0(c.thisCycle)}</td>
      <td>${budgetEditing ? `<input data-budget="${esc(c.category)}" data-old="${c.budget ?? ''}" inputmode="decimal" placeholder="없음" value="${c.budget ?? ''}">` : `<span class="money locked">${c.budget == null ? '<span class="kind">없음</span>' : round0(c.budget)}</span>`}</td>
      <td>${hasBudget ? `<div class="bar-track"><div class="bar-fill ${ratio > 1 ? 'over' : ''}" data-width="${Math.min(100, ratio * 100).toFixed(1)}"></div></div><small class="kind">${c.budget > 0 ? `${(ratio * 100).toFixed(0)}%` : (c.thisCycle > 0 ? '한도 0' : '0원 지킴')}${ratio > 1 ? ' · 초과' : ''}</small>` : ''}</td></tr>`;
  }).join('') || '<tr><td colspan="5">아직 지출 자료가 없어요.</td></tr>';
  setBarWidths('#budgetRows');
  $('#budgetEdit').textContent = budgetEditing ? '저장' : '✎ 예산 수정';
  $('#budgetEdit').classList.toggle('primary-btn', budgetEditing);
  $('#budgetCancel').hidden = !budgetEditing;
  const fmt = v => v == null ? '없음' : round0(v);
  $('#budgetLog').innerHTML = planData.budgetLog.length
    ? planData.budgetLog.map(l => `<div class="batch-row"><div><strong>${esc(l.category)}</strong><small>${esc(l.at.slice(0, 16))} UTC</small></div><span>${fmt(l.old)} → <b>${fmt(l.new)}</b></span><span class="${l.old != null && (l.new == null || l.new > l.old) ? 'warn' : 'ok'}">${l.old != null && (l.new == null || l.new > l.old) ? '올림' : '정함·내림'}</span></div>`).join('')
    : '<p class="kind">아직 기록이 없어요.</p>';
}

// 이 사이트 보안 설정(CSP)은 HTML 안의 style="…" 를 막는다 → 너비는 스크립트로 넣는다
function setBarWidths(scope) {
  $$(`${scope} [data-width]`).forEach(el => { el.style.width = `${el.dataset.width}%`; });
}

function renderScenarios() {
  if (!planData) return;
  const n = sel => toNumber($(sel).value) || 0;
  const fv = futureValue(0, n('#sMonthly'), n('#sRate'), n('#sYears'));
  const paid = n('#sMonthly') * Math.round(n('#sYears') * 12);
  $('#sFv').innerHTML = `${n('#sYears')}년 뒤 <b class="money">${round0(fv)}</b><br><small class="kind">넣은 돈 ${round0(paid)} + 불어난 돈 ${round0(fv - paid)}</small>`;
  const crypto = activeAssets().filter(a => a.group === 'crypto').reduce((s, a) => s + nzd(a), 0);
  const loss = crypto * n('#sDrop') / 100;
  $('#sCrypto').innerHTML = `크립토 ${round0(crypto)} → <b class="money">−${round0(loss)}</b><br>순자산 ${round0(netWorth())} → <b class="money">${round0(netWorth() - loss)}</b> (${(-loss / (netWorth() || 1) * 100).toFixed(1)}%)`;
  const m = planData.perMonth, cut = n('#sCut');
  const newRate = m.income > 0 ? (m.saved + cut) / m.income : null;
  $('#sSave').innerHTML = `저축률 ${pct(m.income > 0 ? m.saved / m.income : null)} → <b>${pct(newRate)}</b><br>1년이면 <b class="money">+${round0(cut * 12)}</b> 더 모임`;
}

function openGoalForm(goal = null) {
  $('#goalDialogTitle').textContent = goal ? '목표 수정' : '목표 추가';
  $('#goalId').value = goal?.id || '';
  $('#goalName').value = goal?.name || '';
  $('#goalType').value = goal?.months ? 'emergency' : 'amount';
  $('#goalTarget').value = goal?.target ?? '';
  $('#goalMonths').value = goal?.months || 6;
  $('#goalMonthly').value = goal?.monthly ?? Math.max(0, Math.round(planData?.perMonth.saved || 0));
  $('#goalRate').value = goal?.rate ?? 0;
  const chosen = new Set(goal?.asset_ids || []);
  $('#goalAssets').innerHTML = activeAssets().filter(a => a.group !== 'debt').map(a => `<label><input type="checkbox" value="${esc(a.id)}" ${chosen.has(a.id) ? 'checked' : ''}> ${esc(a.institution)} ${esc(a.name)} <small class="kind">${round0(nzd(a))}</small></label>`).join('');
  $('#goalDelete').hidden = !goal;
  toggleGoalType();
  $('#goalDialog').showModal();
}
function toggleGoalType() {
  const emergency = $('#goalType').value === 'emergency';
  $('#goalTargetWrap').hidden = emergency;
  $('#goalMonthsWrap').hidden = !emergency;
}

/* ---------- 거래 ---------- */
async function loadTransactions() {
  const params = new URLSearchParams();
  [['from', '#txFrom'], ['to', '#txTo'], ['asset', '#txAsset'], ['kind', '#txKind'], ['category', '#txCategory'], ['q', '#txSearch']]
    .forEach(([key, sel]) => { if ($(sel).value) params.set(key, $(sel).value); });
  if (txFilter.unclassified) params.set('category', '미분류');
  if (txFilter.unpaired) params.set('unpaired', '1');
  const data = await call(`api/transactions?${params}`);
  categories = data.categories;
  const keep = (sel, options, first) => { const v = $(sel).value; $(sel).innerHTML = first + options; $(sel).value = v; };
  keep('#txCategory', categories.map(c => `<option>${esc(c)}</option>`).join(''), '<option value="">모든 카테고리</option>');
  keep('#txAsset', state.assets.filter(a => a.number).map(a => `<option value="${esc(a.id)}">${esc(a.institution)} ${esc(a.name)}</option>`).join(''), '<option value="">모든 계좌</option>');
  $('#txUnclassified').classList.toggle('on', !!txFilter.unclassified);
  $('#txUnpaired').classList.toggle('on', !!txFilter.unpaired);
  const rows = txFilter.unpaired ? data.unpaired.map(u => ({ ...u, kind: 'transfer', category: '내 계좌 이동' })) : data.transactions;
  $('#txTitle').textContent = txFilter.unpaired ? '짝 없는 이체 — 반대쪽 계좌에서 같은 금액을 못 찾음' : '거래';
  $('#txCount').textContent = `${rows.length}건${rows.length >= 1000 ? ' (최근 1000건까지)' : ''}`;
  $('#txRows').innerHTML = rows.length ? rows.map(t => `<tr><td>${t.date}</td><td>${esc(t.account)}</td><td>${esc(t.description)}</td><td data-tx-cell="${t.id}"><button class="cat-btn ${t.category === '미분류' ? 'unclassified' : ''}" data-tx="${t.id}" data-kind="${t.kind}" data-category="${esc(t.category)}" data-desc="${esc(t.description)}"><span class="kind">${KIND[t.kind] || t.kind}${t.manual ? ' · 직접 고침' : ''}</span>${esc(t.category)}</button></td><td class="money ${t.amount > 0 ? 'amount-in' : ''}">${t.amount > 0 ? '+' : ''}${money(t.amount)}</td></tr>`).join('')
    : '<tr><td colspan="5">조건에 맞는 거래가 없습니다.</td></tr>';
}

const COMMON_CATEGORIES = ['장보기', '외식', '카페', '교통·주유', '차량 정비', '주거', '공과금', '통신', '쇼핑', '구독', '건강·운동', '미용', '여가', '여행', '선물', '교육', '보험', '수수료', '현금 인출', '생활비 분담', '해외 송금', '개인 송금', '기타 지출', '부업', '판매 대금', '보험금', 'ACC 보상', '기타 수입'];

async function loadHelper() {
  const data = await call('api/unclassified');
  $('#helperSummary').textContent = data.count ? `· 남은 미분류 ${data.count}건 (${data.groupCount}묶음) · 쓴 돈 ${round0(data.spent)}` : '· 모두 분류했어요 🎉';
  $('#helperCategories').innerHTML = [...new Set([...COMMON_CATEGORIES, ...categories.filter(c => c !== '미분류')])].map(c => `<option>${esc(c)}</option>`).join('');
  $('#helperList').innerHTML = data.groups.map((g, i) => `<div class="helper-row" data-helper="${i}">
    <div><strong>${esc(g.key)}</strong><small>${g.first} ~ ${g.last} · 예: ${esc(g.sample)}</small></div>
    <span class="money ${g.total > 0 ? 'amount-in' : ''}"><small class="kind">${g.count}번 합계</small>${g.total > 0 ? '+' : ''}${round0(g.total)}${g.count > 1 ? `<small class="kind">1번 평균 ${round0(g.total / g.count)}</small>` : ''}</span>
    <select data-helper-kind>${Object.entries(KIND).map(([k, v]) => `<option value="${k}" ${k === (g.total > 0 ? 'income' : 'expense') ? 'selected' : ''}>${v}</option>`).join('')}</select>
    <input data-helper-category list="helperCategories" placeholder="카테고리 (예: 장보기)">
    <label class="pattern">규칙 글자<input data-helper-pattern value="${esc(g.key)}"></label>
    <button class="primary-btn" data-helper-save>저장</button></div>`).join('');
}

async function saveHelper(row) {
  const category = row.querySelector('[data-helper-category]').value.trim();
  const kind = row.querySelector('[data-helper-kind]').value;
  if (!category && kind !== 'transfer') { showToast('카테고리를 적어 주세요.'); row.querySelector('[data-helper-category]').focus(); return; }
  try {
    const { changed } = await call('api/rules', { pattern: row.querySelector('[data-helper-pattern]').value, kind, category: category || '내 계좌 이동' });
    showToast(`${changed}건을 "${category || KIND[kind]}"(으)로 분류했어요. 같은 거래는 앞으로도 자동입니다.`);
    await Promise.all([loadHelper(), loadTransactions()]);
  } catch (error) { fail(error); }
}

function suggestPattern(description) {
  // 숫자·카드 가림 부분을 빼고 앞쪽 가게 이름만
  return description.replace(/\b(DEBIT|CREDIT|EFTPOS|Eft-Pos|Visa Purchase|Payment|Direct Credit|Direct Debit|D\/C|BILLPAY|Automatic Payment)\b/gi, ' ')
    .replace(/[\d*]{4,}[\w*-]*/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 30);
}

function openTxEditor(button) {
  const cell = button.closest('td');
  const { tx, kind, category, desc } = button.dataset;
  cell.innerHTML = `<div class="tx-edit">
    <div class="row"><select data-edit-kind>${Object.entries(KIND).map(([k, v]) => `<option value="${k}" ${k === kind ? 'selected' : ''}>${v}</option>`).join('')}</select>
    <input data-edit-category list="categoryList" value="${category === '미분류' ? '' : esc(category)}" placeholder="카테고리 (예: 식비)"></div>
    <label><input type="checkbox" data-edit-remember checked> 앞으로 이 글자가 들어 있으면 자동으로:</label>
    <input data-edit-pattern value="${esc(suggestPattern(desc))}">
    <div class="row"><button class="secondary-btn" data-edit-cancel>취소</button><button class="primary-btn" data-edit-save="${tx}">저장</button></div>
    <datalist id="categoryList">${categories.map(c => `<option>${esc(c)}</option>`).join('')}</datalist></div>`;
  cell.querySelector('[data-edit-category]').focus();
}

async function saveTx(button) {
  const box = button.closest('.tx-edit');
  const body = { kind: box.querySelector('[data-edit-kind]').value, category: box.querySelector('[data-edit-category]').value.trim() || '미분류' };
  if (box.querySelector('[data-edit-remember]').checked) body.remember = box.querySelector('[data-edit-pattern]').value.trim();
  try {
    const result = await call(`api/transactions/${button.dataset.editSave}`, body);
    showToast(body.remember ? `저장했습니다. 같은 규칙으로 ${result.changed}건이 함께 바뀌었습니다.` : '저장했습니다.');
    await loadTransactions();
  } catch (error) { fail(error); }
}

/* ---------- 가져오기 ---------- */
async function readFiles(fileList) {
  const files = await Promise.all([...fileList].map(file => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error(`${file.name} 을 읽지 못했습니다.`));
    if (file.name.toLowerCase().endsWith('.pdf')) {
      reader.onload = () => resolve({ name: file.name, base64: reader.result.split(',')[1] });
      reader.readAsDataURL(file);
    } else {
      reader.onload = () => resolve({ name: file.name, text: reader.result });
      reader.readAsText(file);
    }
  })));
  const result = await call('api/import/preview', { files });
  pendingFiles = result.files.map((preview, i) => ({ ...files[i], preview }));
  renderPreview();
}

function renderPreview() {
  const options = selected => state.assets.filter(a => a.group !== 'crypto' && !a.archived)
    .map(a => `<option value="${esc(a.id)}" ${a.id === selected ? 'selected' : ''}>${esc(a.institution)} ${esc(a.name)}${a.number ? ' (연결됨)' : ''}</option>`).join('');
  $('#previewList').innerHTML = pendingFiles.map((f, i) => {
    const p = f.preview;
    if (p.kind === 'error') return `<article class="card pad"><strong>${esc(p.filename)}</strong><p class="err">${esc(p.error)}</p></article>`;
    if (p.kind === 'payslip') {
      const s = p.payslip;
      const field = (key, label) => `<label>${label}<input data-slip="${i}" data-key="${key}" value="${s[key] ?? ''}"></label>`;
      return `<article class="card pad"><div class="preview-head"><div><strong>급여명세서 · ${esc(p.filename)}</strong><div class="stats">${s.ok ? '<span class="ok">숫자를 모두 읽었습니다</span>' : '<span class="warn">일부를 못 읽었습니다 — 빈칸을 채워 주세요</span>'}<span>PDF 원본은 저장하지 않습니다 (IRD 번호·주소 제외)</span></div></div></div>
        <div class="slip-grid">${field('period_end', '마감일 (YYYY-MM-DD)')}${field('gross', '세전')}${field('paye', 'PAYE 세금')}${field('ks_employee', 'KiwiSaver 본인')}${field('other_deductions', '기타 공제')}${field('net', '실수령액')}${field('ks_employer_ytd', 'KiwiSaver 회사 (연간 누계)')}</div></article>`;
    }
    const sample = p.rows.slice(-12).reverse();
    return `<article class="card pad"><div class="preview-head"><div><strong>${esc(p.label)}</strong> <span class="source-badge">${esc(p.filename)}</span>
      <div class="stats"><span>기간 <b>${p.from} ~ ${p.to}</b></span><span>전체 <b>${p.total}</b>건</span><span>새 거래 <b>${p.new}</b>건</span><span>이미 있음 <b>${p.duplicate}</b>건</span>${p.unclassified ? `<span class="warn">미분류 ${p.unclassified}건 (저장 뒤 "거래"에서 분류)</span>` : ''}</div></div></div>
      <div class="preview-controls"><label>이 파일의 계좌 <small class="kind">모르면 그대로 두세요 — 거래 분석용 계좌가 자동으로 만들어지고, 잔액(순자산)은 바뀌지 않습니다</small><select data-asset-for="${i}"><option value="__new__">＋ 새로 만들기: ${esc(p.label)}</option>${options(p.assetId)}</select></label>
      ${p.closingBalance != null ? `<span class="source-badge">파일 잔액 ${money(p.closingBalance)} (${p.balanceDate})</span>` : ''}</div>
      ${sample.length ? `<div class="table-wrap"><table class="tx-table"><thead><tr><th>날짜</th><th>설명</th><th>분류</th><th></th><th>금액</th></tr></thead><tbody>${sample.map(r => `<tr><td>${r.date}</td><td>${esc(r.description)}</td><td><span class="kind">${KIND[r.kind]}</span>${esc(r.category)}</td><td></td><td class="money ${r.amount > 0 ? 'amount-in' : ''}">${money(r.amount)}</td></tr>`).join('')}</tbody></table><small class="kind">새 거래 중 최근 ${sample.length}건만 미리 보여 줍니다.</small></div>` : '<p class="kind">새로 들어갈 거래가 없습니다.</p>'}</article>`;
  }).join('');
  $('#importActions').hidden = !pendingFiles.some(f => f.preview.kind !== 'error');
}

async function commitImport() {
  const files = [];
  for (const [i, f] of pendingFiles.entries()) {
    if (f.preview.kind === 'error') continue;
    if (f.preview.kind === 'payslip') {
      const slip = { ...f.preview.payslip };
      $$(`[data-slip="${i}"]`).forEach(input => { slip[input.dataset.key] = input.dataset.key === 'period_end' ? input.value.trim() : (input.value.trim() === '' ? null : toNumber(input.value)); });
      files.push({ kind: 'payslip', name: f.name, payslip: slip });
      continue;
    }
    files.push({ kind: 'bank', name: f.name, text: f.text, assetId: $(`[data-asset-for="${i}"]`).value });
  }
  try {
    const { results } = await call('api/import/commit', { files });
    const added = results.reduce((s, r) => s + (r.new || 0), 0);
    const bad = results.filter(r => r.check && !r.check.ok);
    pendingFiles = [];
    renderPreview();
    await refreshAssets();
    await loadBatches();
    reminders = (await call('api/reminders')).items;
    render();
    downloadBackup();
    showToast(bad.length ? `저장했지만 잔액이 안 맞습니다: 예상 ${money(bad[0].check.expected)} / 실제 ${money(bad[0].check.actual)} — 빠진 기간이 있는지 확인해 주세요.` : `새 거래 ${added}건을 저장했습니다. 백업 파일도 받았어요(다운로드 폴더).`);
  } catch (error) { fail(error); }
}

function downloadBackup() {
  // 업로드가 끝날 때마다 DB 전체를 이 PC 다운로드 폴더로 (서버에도 최근 10개 보관)
  const link = Object.assign(document.createElement('a'), { href: 'api/backup', download: '' });
  document.body.append(link);
  link.click();
  link.remove();
}

async function loadBatches() {
  const { batches } = await call('api/import/batches');
  $('#batchList').innerHTML = batches.length ? batches.map(b => `<div class="batch-row"><div><strong>${esc(b.account)}</strong><small>${esc(b.filename)} · ${b.date_from || ''} ~ ${b.date_to || ''} · ${esc(b.created_at)} UTC</small></div><span>새 ${b.rows_new} · 중복 ${b.rows_dup}</span>${b.undone ? '<span class="kind">취소됨</span>' : `<button class="secondary-btn" data-undo="${b.id}">취소</button>`}</div>`).join('')
    : '<p class="kind">아직 가져온 파일이 없습니다.</p>';
}

/* ---------- 이벤트 ---------- */
$$('.nav-item').forEach(button => button.addEventListener('click', () => navigate(button.dataset.view)));
$$('[data-go]').forEach(button => button.addEventListener('click', () => navigate(button.dataset.go)));
$$('[data-close]').forEach(button => button.addEventListener('click', () => document.getElementById(button.dataset.close).close()));
$('#addAsset').addEventListener('click', () => openAssetForm());
$('#toggleManage').addEventListener('click', () => { manageMode = !manageMode; renderAssets(); });
$('#assetStatus').addEventListener('change', renderAssets);
$('#fontDown').addEventListener('click', () => { state.fontSize = Math.max(15, state.fontSize - 1); savePrefs(); render(); });
$('#fontUp').addEventListener('click', () => { state.fontSize = Math.min(21, state.fontSize + 1); savePrefs(); render(); });
$('#hideBalances').addEventListener('click', () => { state.hidden = !state.hidden; savePrefs(); render(); });
$('#themeToggle').addEventListener('click', () => { state.theme = isDark() ? 'light' : 'dark'; savePrefs(); render(); });
$('#syncCrypto').addEventListener('click', () => loadPrices(true));
$$('[data-flow]').forEach(b => b.addEventListener('click', () => { flowBy = b.dataset.flow; loadCashflow().catch(fail); }));
['#txFrom', '#txTo', '#txAsset', '#txKind', '#txCategory'].forEach(sel => $(sel).addEventListener('change', () => loadTransactions().catch(fail)));
let searchTimer;
$('#txSearch').addEventListener('input', () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => loadTransactions().catch(fail), 300); });
$('#txUnclassified').addEventListener('click', () => { txFilter = { unclassified: !txFilter.unclassified }; loadTransactions().catch(fail); });
$('#txUnpaired').addEventListener('click', () => { txFilter = { unpaired: !txFilter.unpaired }; loadTransactions().catch(fail); });
$('#fileInput').addEventListener('change', event => { readFiles(event.target.files).catch(fail); event.target.value = ''; });
$('#importCommit').addEventListener('click', commitImport);
$('#addGoal').addEventListener('click', () => openGoalForm());
$('#goalType').addEventListener('change', toggleGoalType);
['#sMonthly', '#sYears', '#sRate', '#sDrop', '#sCut'].forEach(sel => $(sel).addEventListener('input', renderScenarios));
$('#goalForm').addEventListener('submit', async event => {
  event.preventDefault();
  const emergency = $('#goalType').value === 'emergency';
  try {
    await call('api/goals', {
      id: $('#goalId').value || null, name: $('#goalName').value.trim(),
      target: emergency ? null : toNumber($('#goalTarget').value), months: emergency ? toNumber($('#goalMonths').value) : null,
      monthly: toNumber($('#goalMonthly').value) || 0, rate: toNumber($('#goalRate').value) || 0,
      asset_ids: $$('#goalAssets input:checked').map(i => i.value),
    });
    $('#goalDialog').close();
    await loadPlan();
    showToast('목표를 저장했어요.');
  } catch (error) { fail(error); }
});
$('#goalDelete').addEventListener('click', async () => {
  if (!confirm('이 목표를 지울까요?')) return;
  try { await call(`api/goals/${$('#goalId').value}/delete`, {}); $('#goalDialog').close(); await loadPlan(); } catch (error) { fail(error); }
});
// 한도는 평소 잠김 → 「예산 수정」을 눌러야 칸이 열리고, 「저장」 한 번에 바뀐 것만 보냄 (바꾼 기록이 남음)
$('#budgetEdit').addEventListener('click', async () => {
  if (!budgetEditing) { budgetEditing = true; renderPlan(); return; }
  const items = $$('[data-budget]').filter(i => i.value.trim() !== i.dataset.old)
    .map(i => ({ category: i.dataset.budget, perCycle: i.value.trim() === '' ? null : toNumber(i.value) }));
  try {
    if (items.length) await call('api/budgets/batch', { items });
    budgetEditing = false;
    await loadPlan();
    showToast(items.length ? `한도 ${items.length}개를 바꿨어요. 기록에 남았어요.` : '바뀐 한도가 없어요.');
  } catch (error) { fail(error); }
});
$('#budgetCancel').addEventListener('click', () => { budgetEditing = false; renderPlan(); });
$('#ledgerScope').addEventListener('click', event => {
  const b = event.target.closest('[data-scope]');
  if (b && b.dataset.scope !== ledgerScope) { ledgerScope = b.dataset.scope; loadLedger().catch(fail); }
});
$('#lgCal').addEventListener('click', event => {
  const d = event.target.closest('[data-lg-day]');
  if (d) { ledgerDay = Number(d.dataset.lgDay) === ledgerDay ? null : Number(d.dataset.lgDay); drawLedgerCal(ledgerData); }
});
$('#ledgerPrev').addEventListener('click', () => loadLedger(ledgerData.prev).catch(fail));
$('#ledgerNext').addEventListener('click', () => ledgerData.next && loadLedger(ledgerData.next).catch(fail));

$('#backupNow').addEventListener('click', () => { downloadBackup(); showToast('백업 파일을 받는 중입니다 (다운로드 폴더).'); });
$('#importCancel').addEventListener('click', () => { pendingFiles = []; renderPreview(); });
const drop = $('#dropZone');
drop.addEventListener('dragover', event => { event.preventDefault(); drop.classList.add('over'); });
drop.addEventListener('dragleave', () => drop.classList.remove('over'));
drop.addEventListener('drop', event => { event.preventDefault(); drop.classList.remove('over'); readFiles(event.dataTransfer.files).catch(fail); });

$('#assetForm').addEventListener('submit', async event => {
  event.preventDefault();
  const existing = state.assets.find(item => item.id === $('#editId').value);
  const value = toNumber($('#assetValue').value);
  if (!Number.isFinite(value) || value < 0) { showToast('0 이상의 올바른 금액을 입력해 주세요.'); return; }
  try {
    await call('api/assets', {
      id: existing?.id, group: $('#assetGroup').value, currency: $('#assetCurrency').value,
      institution: $('#assetInstitution').value.trim(), name: $('#assetName').value.trim(), value,
      cadence: Number($('#assetCadence').value), note: $('#assetNote').value.trim(), valueNote: '정보 수정',
      number: existing?.number, shared: $('#assetShared').checked, liquid: existing ? existing.liquid : true, symbol: existing?.symbol, priceId: existing?.priceId,
    });
    $('#assetDialog').close();
    await refreshAssets();
    showToast(existing ? '자산 정보를 수정했습니다.' : '새 자산을 추가했습니다.');
  } catch (error) { fail(error); }
});

document.addEventListener('click', async event => {
  const target = event.target;
  const find = sel => target.closest(sel);
  const byId = id => state.assets.find(item => item.id === id);
  if (find('[data-quantity-id]')) { const item = byId(find('[data-quantity-id]').dataset.quantityId); inlineEdit(find('[data-quantity-id]'), item.quantity, raw => updateQuantity(item, raw)); }
  if (find('[data-go-view]')) navigate(find('[data-go-view]').dataset.goView);
  if (find('[data-buy-done]')) {
    const month = find('[data-buy-done]').dataset.buyDone;
    try { await call('api/buy-done', { month }); buyDone.push(month); render(); showToast(`${md(month)} 매수 완료! 주식 탭에서 넣은 돈·평가 금액도 고쳐 주세요.`); } catch (error) { fail(error); }
  }
  if (find('[data-invest-id]')) { const item = byId(find('[data-invest-id]').dataset.investId); inlineEdit(find('[data-invest-id]'), item.invested || 0, raw => updateInvested(item, raw)); }
  if (find('[data-value-id]')) { const item = byId(find('[data-value-id]').dataset.valueId); inlineEdit(find('[data-value-id]'), item.value, raw => updateValue(item, raw, '빠른 금액 수정')); }
  if (find('[data-detail-id]')) openDetail(byId(find('[data-detail-id]').dataset.detailId));
  if (find('[data-edit-name]')) openAssetForm(byId(find('[data-edit-name]').dataset.editName));
  if (find('[data-edit-detail]')) { $('#detailDialog').close(); openAssetForm(byId(find('[data-edit-detail]').dataset.editDetail)); }
  if (find('[data-archive]')) {
    const item = byId(find('[data-archive]').dataset.archive);
    try {
      await call(`api/assets/${encodeURIComponent(item.id)}/archive`, { archived: !item.archived });
      $('#detailDialog').close();
      await refreshAssets();
      showToast(item.archived ? '자산을 복원했습니다.' : '자산을 보관했습니다. 과거 기록은 유지됩니다.');
    } catch (error) { fail(error); }
  }
  if (find('[data-unchanged]')) { const item = byId(find('[data-unchanged]').dataset.unchanged); updateValue(item, item.value, '변경 없음 확인'); }
  if (find('[data-update-save]')) { const item = byId(find('[data-update-save]').dataset.updateSave); updateValue(item, $(`[data-update-input="${CSS.escape(item.id)}"]`).value, '정기 평가액 갱신'); }
  if (find('[data-flow-row]')) { const row = $(`[data-detail-for="${find('[data-flow-row]').dataset.flowRow}"]`); row.hidden = !row.hidden; }
  if (find('[data-flow-category]')) {
    event.preventDefault();
    const link = find('[data-flow-category]');
    navigate('transactions');
    $('#txFrom').value = link.dataset.flowFrom; $('#txTo').value = link.dataset.flowTo;
    txFilter = {};
    await loadTransactions().catch(fail);
    $('#txCategory').value = link.dataset.flowCategory;
    loadTransactions().catch(fail);
  }
  if (find('[data-ledger-cat]')) {
    const m = ledgerData.month, last = new Date(Number(m.slice(0, 4)), Number(m.slice(5, 7)), 0).getDate();
    navigate('transactions');
    $('#txFrom').value = `${m}-01`; $('#txTo').value = `${m}-${String(last).padStart(2, '0')}`;
    txFilter = {};
    await loadTransactions().catch(fail);
    $('#txCategory').value = find('[data-ledger-cat]').dataset.ledgerCat;
    loadTransactions().catch(fail);
  }
  if (find('#challengeNew')) {
    const c = planData.challenge;
    const raw = prompt('한 주에 투자 계좌로 보낼 금액은? (NZD)', c ? c.weekly : 250);
    if (raw !== null) {
      try { await call('api/challenge', { weekly: toNumber(raw), name: '주간 저축 챌린지', start: c?.start }); await loadPlan(); showToast('챌린지를 저장했어요. 이번 주부터 세요!'); }
      catch (error) { fail(error); }
    }
  }
  if (find('[data-tx]')) openTxEditor(find('[data-tx]'));
  if (find('[data-helper-save]')) saveHelper(find('[data-helper]'));
  if (find('[data-goal-edit]')) openGoalForm(planData.goals.find(g => String(g.id) === find('[data-goal-edit]').dataset.goalEdit));
  if (find('[data-edit-cancel]')) loadTransactions().catch(fail);
  if (find('[data-edit-save]')) saveTx(find('[data-edit-save]'));
  if (find('[data-undo]') && confirm('이 업로드로 들어온 거래를 모두 지울까요? (다시 올리면 복구됩니다)')) {
    try { const r = await call(`api/import/${find('[data-undo]').dataset.undo}/undo`, {}); showToast(`${r.removed}건을 지웠습니다.`); loadBatches(); }
    catch (error) { fail(error); }
  }
});

render();
navigate('overview');
function labelTables() {
  $$('.table-wrap table').forEach(table => {
    const heads = [...table.querySelectorAll('thead th')].map(th => th.textContent.trim());
    table.classList.add('mtable');
    table.querySelectorAll('tbody tr').forEach(tr => [...tr.children].forEach((td, i) => { if (i && heads[i] && !td.dataset.l && td.colSpan === 1) td.dataset.l = heads[i]; }));
  });
}
let labelTimer;
new MutationObserver(() => { clearTimeout(labelTimer); labelTimer = setTimeout(labelTables, 50); }).observe(document.querySelector('main'), { childList: true, subtree: true });
function reminderRows() {
  return reminders.map(r => `<div class="batch-row"><div><strong>${r.type === 'payslip' ? '🧾' : '🏦'} ${esc(r.title)}</strong><small>${esc(r.detail)}</small></div><span class="task-count">${r.days}일 지남</span><span></span></div>`).join('');
}
async function loadReminders() {
  reminders = (await call('api/reminders')).items;
  render();
  let shown = null;
  try { shown = localStorage.getItem('portfolio-reminder-shown'); } catch {}
  if (reminders.length && shown !== today()) {
    $('#reminderList').innerHTML = reminderRows();
    $('#reminderDialog').showModal();
  }
}
$('#reminderDialog').addEventListener('close', () => {
  try { localStorage.setItem('portfolio-reminder-shown', today()); } catch {}
  if ($('#reminderDialog').returnValue === 'go') navigate('import');
});

if (JOINT_PAGE) {  // 파트너 계정: 조인트 가계부만
  ledgerScope = 'joint';
  document.getElementById('ledgerScope').hidden = true;
  document.getElementById('lgFeedSync').hidden = true;
  navigate('ledger');
} else {
  refreshAssets().then(() => Promise.all([loadPrices(), loadReminders()])).catch(fail);
  setInterval(loadPrices, 300000);
  loadStockPrices();
  setInterval(loadStockPrices, 300000);
  loadBuyDone();
  loadSetup();
}
document.addEventListener('keydown', event => {
  if (event.key === 'Enter' && event.target.matches('[data-helper-category],[data-helper-pattern]')) saveHelper(event.target.closest('[data-helper]'));
});


/* ── 세금 탭: 대출 서류 · 자영업 연말 정리(IR3B) · 기부금 환급 ── */
let taxSection = 'loan', taxData = null, taxFy = null;
const TAX_NOTE = {
  loan: '대출기관마다 다르지만, 보통 은행이 발행한 PDF 거래내역서(최근 연속 3개월, 계좌·카드마다)를 증빙으로 봐요. 이 요약은 그 옆에 같이 내는 정리표예요. 카드·마이너스통장은 한도 전체를, 후불결제(BNPL)는 빚으로 보는 곳이 많아요.',
  yearend: 'IR3B 칸에 맞춘 정리예요. IRD 는 사업 기록을 영어로 두라고 하니 기록에는 영어판을 쓰고 한국어판은 읽기용으로 쓰세요. 공제 여부와 최종 금액은 회계사와 확인하세요. 영수증은 7년 보관.',
  donation: '조건(영수증, IRD 승인 단체, $5 이상)을 맞추면 기부금의 최대 1/3 을 돌려받을 수 있어요. 앱은 승인 단체인지 확인하지 않아요. myIR 에 영수증을 올리거나 IR526 으로 청구하고, 세금 연도가 끝나고 4년 안에 해야 해요. 실제 금액은 IRD 가 정해요.',
};
const taxSave = body => call(`api/tax/${taxSection}${taxData?.fy ? `?fy=${taxData.fy}` : ''}`, body).then(loadTax);  // 재고·재택 등은 보고 있는 연도에 저장
const opt = (value, label, on) => `<option value="${esc(value)}"${on ? ' selected' : ''}>${esc(label)}</option>`;
const metric = (label, value, note = '') => `<article class="card metric"><div class="metric-top"><span>${label}</span></div><strong class="money">${value}</strong><small>${note}</small></article>`;
const txTable = (rows, cols) => rows.length ? `<div class="table-wrap"><table><thead><tr>${cols.map(c => `<th>${c[0]}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${cols.map(c => `<td>${c[1](r)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : '<p class="kind">없어요.</p>';

async function loadTax() {
  const section = taxSection, fy = taxFy, q = fy && section !== 'loan' ? `?fy=${fy}` : '';
  const data = await call(`api/tax/${section}${q}`);
  if (section !== taxSection || fy !== taxFy) return;  // 그사이 다른 칸·연도를 눌렀으면 늦게 온 답은 버림
  taxData = data;
  $$('[data-tax]').forEach(b => b.classList.toggle('on', b.dataset.tax === taxSection));
  const dl = lang => `api/tax/${taxSection}/download?lang=${lang}${q ? `&fy=${taxData.fy}` : ''}`;
  $('#taxDlKo').href = dl('ko'); $('#taxDlEn').href = dl('en');
  $('#taxNote').textContent = TAX_NOTE[taxSection];
  $('#taxBody').innerHTML = { loan: taxLoan, yearend: taxYearEnd, donation: taxDonation }[taxSection](taxData);
}

function taxLoan(d) {
  const repay = d.repayments.reduce((s, r) => s + r.monthly, 0);
  const lineOpts = cat => d.lineNames.map(l => opt(l.key, l.ko, d.map[cat] === l.key || (!d.map[cat] && l.key === 'other'))).join('');
  return `<div class="metric-grid">${metric('월평균 수입', round0(d.incomeMonthly), `${d.from} ~ ${d.to}`)}${metric('월평균 생활비', round0(d.livingMonthly), '은행 양식 칸 합계')}${metric('월평균 빚 상환', round0(repay), '거래에 보인 것')}${metric('설명할 거래', d.flags.length, '도박·후불결제·수수료·현금·큰 입금')}</div>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">LIVING EXPENSES</p><h2>생활비 (은행 양식 칸)</h2></div></div>
    ${txTable(d.lines.filter(l => l.count), [['칸', l => `${esc(l.ko)} <small class="kind">${esc(l.en)}</small>`], ['앱 카테고리', l => esc(l.cats.join(', '))], ['3개월', l => money(l.total)], ['월평균', l => money(l.monthly)]])}
    <details><summary class="kind">카테고리 → 칸 연결 바꾸기</summary>${txTable(d.categories, [['앱 카테고리', c => esc(c)], ['은행 양식 칸', c => `<select data-loan-map="${esc(c)}">${lineOpts(c)}</select>`]])}</details></article>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">LIABILITIES</p><h2>빚 목록 — 한도·잔액은 직접</h2></div></div>
    ${txTable(d.liabilities.map((x, i) => ({ ...x, i })), [['종류', x => esc(x.type)], ['기관', x => esc(x.provider)], ['한도', x => esc(x.limit)], ['잔액', x => esc(x.balance)], ['상환액', x => `${esc(x.repayment)} / ${esc(x.frequency)}`], ['', x => `<button class="text-btn danger" data-liab-del="${x.i}">지우기</button>`]])}
    <form id="liabForm" class="form-grid tax-grid7">
      <select name="type">${['Credit card', 'Overdraft', 'Buy now pay later', 'Personal loan', 'Car loan / hire purchase', 'Student loan', 'Mortgage', 'Family loan', 'Other'].map(t => opt(t, t)).join('')}</select>
      <input name="provider" placeholder="기관" required><input name="limit" inputmode="decimal" placeholder="한도"><input name="balance" inputmode="decimal" placeholder="잔액">
      <input name="repayment" inputmode="decimal" placeholder="상환액"><select name="frequency">${['weekly', 'fortnightly', 'monthly'].map(f => opt(f, f, f === 'monthly')).join('')}</select><button class="secondary-btn">＋ 추가</button></form></article>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">FLAGS</p><h2>은행이 물어볼 수 있는 거래</h2></div><span class="kind">숨기지 말고 설명을 준비하세요</span></div>
    ${txTable(d.flags, [['날짜', t => t.date], ['내용', t => esc(t.description)], ['종류', t => esc(t.flagKo)], ['금액', t => money(t.amount)]])}</article>`;
}

function taxYearEnd(d) {
  const boxOpts = cat => d.boxNames.map(b => opt(b.box, b.box === 'none' ? '사업 아님' : `${b.box} ${b.ko}`, (d.map[cat] || '') === b.box)).join('');
  const h = d.home;
  const homeIn = (k, label) => `<label>${label}<input data-home="${k}" inputmode="decimal" value="${esc(h[k] ?? '')}"></label>`;
  return `<div class="toolbar card"><div><strong>세금 연도 ${d.fy - 1}-04-01 ~ ${d.fy}-03-31</strong><span>"부업" 묶음 카테고리만 모아요. 기한: 직접 신고는 7월 7일 (세무 대리인이 있으면 더 늦어요).</span></div>
    <div class="toolbar-actions"><button class="secondary-btn" data-fy="${d.fy - 1}">◀ ${d.fy - 1}</button><button class="secondary-btn" data-fy="${d.fy + 1}">${d.fy + 1} ▶</button></div></div>
  ${d.notes.map(([, n]) => `<div class="card attention-card"><div><span class="attention-icon">!</span><p>${esc(n)}</p></div></div>`).join('')}
  <div class="metric-grid">${metric('매출 (1칸)', round0(d.boxes.find(b => b.box === '1').amount))}${metric('비용 합계 (9~25칸)', round0(d.boxes.filter(b => +b.box >= 9 && +b.box <= 25).reduce((s, b) => s + b.amount, 0)))}${metric('순소득 (29칸 → IR3 24칸)', round0(d.net), d.costOfSales ? `매출원가 ${round0(d.costOfSales)} 반영` : '감가상각은 회계사와')}${metric('영수증 없는 비용', d.noReceipt.length, '$1,000 넘는 것 ' + d.assets.length + '건 (자산?)')}</div>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">IR3B</p><h2>칸별 합계</h2></div><span class="kind">${d.gst ? 'GST 뺀 금액' : 'GST 포함 금액 (미등록)'}</span></div>
    ${txTable(d.boxes.filter(b => b.amount), [['칸', b => b.box], ['이름', b => `${esc(b.ko)} <small class="kind">${esc(b.en)}</small>`], ['금액', b => money(b.amount)]])}
    <details><summary class="kind">카테고리 → IR3B 칸 연결 바꾸기</summary>${txTable(d.categories, [['앱 카테고리', c => esc(c)], ['IR3B 칸', c => `<select data-ye-map="${esc(c)}">${opt('', '자동 (수입→1, 비용→25)', !d.map[c])}${boxOpts(c)}</select>`]])}</details></article>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">SETTINGS</p><h2>직접 넣는 값</h2></div></div>
    <div class="form-grid tax-grid3">
      <label>GST 등록<select data-ye="gst">${opt('', '안 함', !d.gst)}${opt('1', '등록함', d.gst)}</select></label>
      <label>GST 신고 주기<select data-ye="gst_period">${opt(2, '2개월', d.gstPeriod != 6)}${opt(6, '6개월', d.gstPeriod == 6)}</select></label>
      <label>차량 사업 비율 % (로그북 · 없으면 최대 25)<input data-ye="vehicle_pct" inputmode="decimal" value="${d.vehiclePct || ''}"></label>
      <label>기초 재고 (2칸)<input data-ye="opening_stock" inputmode="decimal" value="${esc(d.stock.opening_stock)}"></label>
      <label>기말 재고 (4칸)<input data-ye="closing_stock" inputmode="decimal" value="${esc(d.stock.closing_stock)}"></label>
      <label>자산 처분 손익 (28칸, 손실은 −)<input data-ye="asset_gain" inputmode="decimal" value="${esc(d.stock.asset_gain)}"></label>
    </div>
    <h3>재택 사무실</h3><div class="form-grid tax-grid4">
      ${homeIn('total_m2', '집 전체 m²')}${homeIn('business_m2', '사업 공간 m²')}${homeIn('rates', '지방세 (1년)')}${homeIn('insurance', '집 보험 (1년)')}
      ${homeIn('power', '전기·가스 (1년)')}${homeIn('mortgage_interest', '대출 이자 (원금 빼고)')}${homeIn('rent', '월세 (1년)')}
      <label>계산 방법<select data-home="method">${opt('area', `면적 비율 → ${money(h.area)}`, h.method !== 'sqm')}${h.rate ? opt('sqm', `m² 단가 $${h.rate} → ${money(h.sqm)}`, h.method === 'sqm') : ''}</select></label></div>
    <p class="kind">사업 공간 비율 ${h.share}% · m² 단가 방식을 고르면 다른 재택 비용·감가상각은 못 넣어요.</p></article>
  ${d.gst ? `<article class="card pad"><div class="section-head"><div><p class="eyebrow">GST</p><h2>신고 기간별 (참고)</h2></div><span class="kind">GST = 포함 금액 × 3/23 · 주말 기한은 월요일로 · 공휴일은 직접 확인</span></div>${txTable(d.gstPeriods, [['기간 끝', p => p.end], ['기한', p => p.due], ['매출 (5칸)', p => money(p.box5)], ['매입 (11칸)', p => money(p.box11)], ['15칸', p => p.box15 < 0 ? `환급 예상 ${money(-p.box15)}` : `낼 GST ${money(p.box15)}`]])}</article>` : ''}
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">CHECK</p><h2>영수증 없는 비용</h2></div><span class="kind">거래 화면에서 영수증 사진을 붙일 수 있어요</span></div>
    ${txTable(d.noReceipt, [['날짜', t => t.date], ['내용', t => esc(t.description)], ['카테고리', t => esc(t.category)], ['금액', t => money(t.amount)]])}</article>`;
}

function taxDonation(d) {
  return `<div class="toolbar card"><div><strong>세금 연도 ${d.from} ~ ${d.to}</strong><span>카테고리: ${esc(d.cats.join(', '))} · 청구 기한 ${d.deadline}</span></div>
    <div class="toolbar-actions"><button class="secondary-btn" data-fy="${d.fy - 1}">◀ ${d.fy - 1}</button><button class="secondary-btn" data-fy="${d.fy + 1}">${d.fy + 1} ▶</button></div></div>
  <div class="metric-grid">${metric('대상 기부금', money(d.total), '$5 이상')}${metric('예상 환급 (최대 1/3)', money(d.credit), `영수증 있는 ${money(d.withReceipt)} 기준${d.capped ? ' · 과세 소득 상한' : ''}`)}${metric('영수증 없음', d.noReceipt, '영수증이 있어야 청구돼요')}${metric('기한', d.deadline, '4년')}</div>
  <article class="card pad"><div class="section-head"><div><p class="eyebrow">DONATIONS</p><h2>기부 내역</h2></div><label class="kind">과세 소득 (상한 계산, 선택)<input id="donIncome" inputmode="decimal" value="${esc(d.taxableIncome)}"></label></div>
    ${txTable(d.rows, [['날짜', t => t.date], ['단체', t => esc(t.description)], ['영수증', t => t.receipts ? '✓' : '<span class="danger">없음</span>'], ['대상', t => `<input type="checkbox" data-don-ok="${t.id}"${t.eligible ? ' checked' : ''}${Math.abs(t.amount) < 5 ? ' disabled' : ''}>`],
      ['청구 상태', t => `<select data-don-status="${t.id}">${['not_claimed', 'submitted', 'refunded'].map((k, i) => opt(k, ['미청구', '제출함', '환급받음'][i], t.status === k)).join('')}</select>`], ['금액', t => money(-t.amount)]])}
    <p class="kind">대가가 있는 기부(행사표·복권)와 급여에서 바로 낸 기부는 체크를 끄세요.</p></article>`;
}

$('#view-tax')?.addEventListener('click', async event => {
  const tab = event.target.closest('[data-tax]'), fy = event.target.closest('[data-fy]'), del = event.target.closest('[data-liab-del]');
  if (tab) { taxSection = tab.dataset.tax; taxFy = null; loadTax().catch(fail); }
  if (fy) { taxFy = Number(fy.dataset.fy); loadTax().catch(fail); }
  if (del) taxSave({ liabilities: taxData.liabilities.filter((_, i) => i !== Number(del.dataset.liabDel)) }).catch(fail);
});
$('#view-tax')?.addEventListener('submit', event => {
  if (event.target.id !== 'liabForm') return;
  event.preventDefault();
  taxSave({ liabilities: [...taxData.liabilities, Object.fromEntries(new FormData(event.target))] }).then(() => showToast('빚 목록에 넣었어요.')).catch(fail);
});
$('#view-tax')?.addEventListener('change', event => {
  const el = event.target, d = taxData, ds = el.dataset;
  const save = body => taxSave(body).then(() => showToast('저장했어요.')).catch(fail);
  if (ds.loanMap) save({ map: { [ds.loanMap]: el.value } });
  if (ds.yeMap) save({ map: { [ds.yeMap]: el.value } });  // '' = 자동으로 되돌림
  if (ds.ye) save({ [ds.ye]: el.value });
  if (ds.home) save({ home: { [ds.home]: el.value } });
  if (ds.donStatus) save({ status: { [ds.donStatus]: el.value } });
  if (ds.donOk) save({ excluded: { [ds.donOk]: !el.checked } });
  if (el.id === 'donIncome') save({ taxable_income: el.value });
});
