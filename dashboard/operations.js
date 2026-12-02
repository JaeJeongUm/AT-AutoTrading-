const mode = document.querySelector("main").dataset.mode;
const status = document.querySelector("#state");
const metrics = document.querySelector("#details");
const selector = document.querySelector("#account");
const number = new Intl.NumberFormat("ko-KR", {maximumFractionDigits: 4});
const format = value => value == null ? "미기록" : number.format(value);

function element(tag, value) {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

function show(values) {
  metrics.replaceChildren(...values.map(([label,value]) => {
    const item = document.createElement("div");
    item.append(element("dt",label),element("dd",value));
    return item;
  }));
}

async function get(path) {
  const response = await fetch(path, {cache:"no-store"});
  if (!response.ok) throw new Error();
  return response.json();
}

async function refresh() {
  try {
    if (mode === "live") {
      const data = await get("/api/live-status");
      status.textContent = data.trading_allowed && data.live_enabled && data.order_submission_enabled
        ? "실전 상태 확인" : "실전 주문 차단";
      show([["릴리스 상태", data.release_status], ["활성 릴리스", data.active_release_id ?? "미설정"]]);
      return;
    }

    const names = await get("/api/paper");
    const previous = selector.value;
    selector.replaceChildren(...names.map(name => new Option(name)));
    if (names.includes(previous)) selector.value = previous;
    if (!selector.value) {
      status.textContent = "모의 실행 기록을 기다리는 중";
      show([]);
      document.querySelector("#fills").replaceChildren();
      return;
    }

    const {state, strategy, fills} = await get("/api/paper/" + encodeURIComponent(selector.value));
    status.textContent = state ? "최근 시세 수신 " + state.observed_at : "정규장 시세를 기다리는 중";
    show([["종목",strategy.symbol],["가상 현금",format(state?.cash ?? strategy.initial_cash)],
      ["보유 주식",format(state?.quantity ?? 0)],["가상 평가액",format(state?.equity ?? strategy.initial_cash)],
      ["실현 손익",format(state?.realized_pnl ?? 0)],["누적 비용",format(state?.fees ?? 0)]]);
    document.querySelector("#fills").replaceChildren(...fills.map(fill => {
      const row = document.createElement("tr");
      const values = [fill.quote_at,fill.action === "BUY" ? "매수" : "매도",fill.fill_quantity,
        format(fill.fill_price),format(fill.fill_fee)];
      row.append(...values.map(value => element("td",value)));
      return row;
    }));
  } catch {
    status.textContent = "실행 상태를 조회할 수 없습니다.";
    metrics.replaceChildren();
    document.querySelector("#fills")?.replaceChildren();
  }
}

let timer;
async function update() {
  clearTimeout(timer);
  if (selector) selector.disabled = true;
  await refresh();
  if (selector) selector.disabled = false;
  timer = setTimeout(update,5000);
}
selector?.addEventListener("change", update);
update();
