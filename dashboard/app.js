import { demo, periods } from "./demo-data.js";

const money = (value, digits = 2) =>
  `${value < 0 ? "−" : ""}$${Math.abs(value).toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
const totalCosts = () =>
  demo.costs.commission + demo.costs.slippage + demo.costs.other;
const marketValue = () =>
  demo.positions.reduce((sum, item) => sum + item.quantity * item.price, 0);
const openPnl = () =>
  demo.positions.reduce(
    (sum, item) => sum + item.quantity * (item.price - item.average),
    0,
  );
const equity = () => demo.cash + demo.unsettled + marketValue();
const totalPnl = () => demo.realizedPnl + openPnl();

const positionsBody = document.querySelector("#positions-body");
const historyBody = document.querySelector("#history-body");
const dialog = document.querySelector("#action-dialog");
const dialogTitle = document.querySelector("#dialog-title");
const dialogMessage = document.querySelector("#dialog-message");
const dialogConfirm = document.querySelector("#dialog-confirm");
const dialogActions = document.querySelector("#dialog-actions");

function renderPositions() {
  positionsBody.innerHTML = demo.positions
    .map((item) => {
      const value = item.quantity * item.price;
      const pnl = item.quantity * (item.price - item.average);
      const weight = equity() ? (value / equity()) * 100 : 0;
      const letters = item.symbol.slice(0, 2);
      return `<tr>
      <td><div class="symbol-cell"><span class="ticker-mark">${letters}</span><span class="ticker-name"><strong>${item.symbol}</strong><small>${item.name}</small></span></div></td>
      <td class="numeric table-number">${item.quantity.toLocaleString("en-US")}</td>
      <td class="numeric table-number">${money(item.average)}</td>
      <td class="numeric table-number">${money(item.price)}</td>
      <td class="numeric table-number">${money(value)}</td>
      <td class="numeric table-number ${pnl >= 0 ? "positive-text" : "negative-text"}">${pnl >= 0 ? "+" : "−"}${money(Math.abs(pnl))}</td>
      <td><span class="weight-cell"><span class="weight-track"><i style="width:${Math.min(100, weight * 2.5)}%"></i></span><span class="table-number">${weight.toFixed(1)}%</span></span></td>
    </tr>`;
    })
    .join("");
  document.querySelector("#position-count").textContent = demo.positions.length;
  document.querySelector("#positions-empty").hidden =
    demo.positions.length !== 0;
  positionsBody.closest(".table-scroll").hidden = demo.positions.length === 0;
}

function renderHistory() {
  historyBody.innerHTML = demo.trades
    .slice(0, 8)
    .map((item) => {
      const date = new Date(item.time);
      const stamp = new Intl.DateTimeFormat("ko-KR", {
        timeZone: "America/New_York",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(date);
      const pnl =
        item.pnl == null
          ? "—"
          : `${item.pnl >= 0 ? "+" : "−"}${money(Math.abs(item.pnl))}`;
      return `<tr>
      <td><span class="table-number">${item.symbol}</span></td>
      <td><span class="side-label ${item.side === "매수" ? "buy" : "sell"}">${item.side}</span></td>
      <td><span class="table-number">${stamp} 미 동부</span></td>
      <td class="numeric table-number">${item.quantity}</td>
      <td class="numeric table-number">${money(item.price)}</td>
      <td class="numeric table-number">${money(item.cost)}</td>
      <td class="numeric table-number ${item.pnl == null ? "" : item.pnl >= 0 ? "positive-text" : "negative-text"}">${pnl}</td>
    </tr>`;
    })
    .join("");
  document.querySelector("#history-empty").hidden = demo.trades.length !== 0;
  historyBody.closest(".table-scroll").hidden = demo.trades.length === 0;
}

function renderMetrics() {
  const accountValue = equity();
  const pnlValue = totalPnl();
  const pnlPercent = (pnlValue / (accountValue - pnlValue)) * 100;
  document.querySelector("#total-equity").textContent = money(accountValue);
  document.querySelector("#positions-value").textContent = money(marketValue());
  document.querySelector("#cash-balance").textContent = money(demo.cash);
  document.querySelector("#unsettled-cash").textContent = money(demo.unsettled);
  document.querySelector("#total-pnl").textContent =
    `${pnlValue >= 0 ? "+" : "−"}${money(Math.abs(pnlValue))}`;
  document
    .querySelector("#total-pnl")
    .classList.toggle("positive", pnlValue >= 0);
  document
    .querySelector("#total-pnl")
    .classList.toggle("negative-text", pnlValue < 0);
  const pnlDetail = document.querySelector("#pnl-detail");
  pnlDetail.textContent = `평가 ${openPnl() >= 0 ? "+" : "−"}${money(Math.abs(openPnl()))} · 실현 ${demo.realizedPnl >= 0 ? "+" : "−"}${money(Math.abs(demo.realizedPnl))}`;
  document.querySelector("#pnl-percent").textContent =
    `${pnlValue >= 0 ? "+" : "−"}${Math.abs(pnlPercent).toFixed(2)}%`;
  document
    .querySelector("#pnl-percent")
    .classList.toggle("positive-text", pnlValue >= 0);
  document
    .querySelector("#pnl-percent")
    .classList.toggle("negative-text", pnlValue < 0);
  document.querySelector("#total-costs").textContent = money(totalCosts());
  document.querySelector("#cost-card-total").textContent = money(totalCosts());
  document.querySelector("#commission-cost").textContent = money(
    demo.costs.commission,
  );
  document.querySelector("#slippage-cost").textContent = money(
    demo.costs.slippage,
  );
  document.querySelector("#chart-value").textContent = money(accountValue, 0);
  const change = document.querySelector("#chart-change");
  change.classList.toggle("positive-text", pnlValue >= 0);
  change.classList.toggle("negative-text", pnlValue < 0);
  document.querySelector("#sell-all-button").disabled =
    demo.positions.length === 0 ||
    document
      .querySelector("#simulation-switch")
      .getAttribute("aria-checked") !== "true";
}

function drawChart(period = "3M") {
  const svg = document.querySelector("#equity-chart");
  const { points, labels } = periods[period];
  const left = 42,
    right = 770,
    top = 12,
    bottom = 210;
  const min = Math.floor(Math.min(...points) / 1000) * 1000;
  const max = Math.ceil(Math.max(...points) / 1000) * 1000;
  const y = (value) =>
    bottom - ((value - min) / Math.max(1, max - min)) * (bottom - top);
  const x = (index) => left + (index * (right - left)) / (points.length - 1);
  const path = points
    .map(
      (value, index) =>
        `${index ? "L" : "M"}${x(index).toFixed(1)},${y(value).toFixed(1)}`,
    )
    .join(" ");
  const area = `${path} L${right},${bottom} L${left},${bottom} Z`;
  const grid = Array.from({ length: 4 }, (_, index) => {
    const value = max - (index * (max - min)) / 3;
    const lineY = top + (index * (bottom - top)) / 3;
    return `<line class="chart-grid-line" x1="${left}" y1="${lineY}" x2="${right}" y2="${lineY}"/><text class="chart-axis" x="0" y="${lineY + 3}">${money(value / 1000, 0)}k</text>`;
  }).join("");
  const dates = labels
    .map(
      (label, index) =>
        `<text class="chart-axis" text-anchor="${index === 0 ? "start" : index === labels.length - 1 ? "end" : "middle"}" x="${left + (index * (right - left)) / (labels.length - 1)}" y="239">${label}</text>`,
    )
    .join("");
  const baseY = y(points[0]);
  const periodChange = (points.at(-1) / points[0] - 1) * 100;
  const change = document.querySelector("#chart-change");
  change.textContent = `${periodChange >= 0 ? "+" : "−"}${Math.abs(periodChange).toFixed(2)}% 선택 기간 변동`;
  change.classList.toggle("positive-text", periodChange >= 0);
  change.classList.toggle("negative-text", periodChange < 0);
  svg.innerHTML = `${grid}<path class="baseline-path" d="M${left},${baseY} H${right}"/><path class="equity-area" d="${area}"/><path class="equity-path" d="${path}"/><circle class="chart-point" cx="${right}" cy="${y(points.at(-1))}" r="4.5"/>${dates}`;
}

function render() {
  renderPositions();
  renderHistory();
  renderMetrics();
}

document.querySelector("#today-label").textContent =
  new Intl.DateTimeFormat("ko-KR", {
    timeZone: "America/New_York",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date()) + " 미 동부";
drawChart();
render();

document.querySelectorAll("[data-period]").forEach((button) =>
  button.addEventListener("click", () => {
    document.querySelectorAll("[data-period]").forEach((item) => {
      const selected = item === button;
      item.classList.toggle("selected", selected);
      item.setAttribute("aria-pressed", String(selected));
    });
    drawChart(button.dataset.period);
  }),
);

const simulationSwitch = document.querySelector("#simulation-switch");
simulationSwitch.addEventListener("click", () => {
  const enabled = simulationSwitch.getAttribute("aria-checked") !== "true";
  simulationSwitch.setAttribute("aria-checked", String(enabled));
  document.querySelector("#simulation-caption").textContent = enabled
    ? "예시 자료 표시 · 엔진 미연결"
    : "예시 포지션 정리 기능 비활성";
  renderMetrics();
});

document.querySelector("#live-switch").addEventListener("click", () => {
  dialog.classList.add("dialog-live");
  dialogTitle.textContent = "실제 매매는 사용할 수 없습니다";
  dialogMessage.textContent =
    "현재 증권사 주문 어댑터와 계좌 연결이 없습니다. 이 화면에서 실제 매매를 켜거나 주문을 전송할 수 없습니다.";
  dialogActions.hidden = true;
  dialog.showModal();
});

document.querySelector("#sell-all-button").addEventListener("click", () => {
  if (
    simulationSwitch.getAttribute("aria-checked") !== "true" ||
    demo.positions.length === 0
  )
    return;
  dialog.classList.remove("dialog-live");
  dialogTitle.textContent = "백테스트 예시 포지션 전체 매도";
  dialogMessage.textContent = `화면의 예시 포지션 ${demo.positions.length}개만 정리합니다. 실제 주문이나 백테스트 엔진에는 반영되지 않습니다.`;
  dialogActions.hidden = false;
  dialogConfirm.textContent = "예시 포지션 정리";
  dialog.showModal();
});

dialog.addEventListener("close", () => {
  if (
    dialog.returnValue !== "confirm" ||
    dialog.classList.contains("dialog-live")
  )
    return;
  const soldAt = new Date().toISOString();
  for (const item of demo.positions) {
    const gross = item.quantity * item.price;
    const fee = 0;
    const netPnl = gross - fee - item.quantity * item.average;
    demo.cash += gross - fee;
    demo.realizedPnl += netPnl;
    demo.costs.slippage += fee;
    demo.trades.unshift({
      symbol: item.symbol,
      side: "매도",
      time: soldAt,
      quantity: item.quantity,
      price: item.price,
      cost: fee,
      pnl: netPnl,
    });
  }
  demo.positions = [];
  render();
});

const sidebar = document.querySelector("#sidebar");
const menuButton = document.querySelector("#menu-button");
const mobileSidebar = window.matchMedia("(max-width: 700px)");

function setSidebarOpen(open, { returnFocus = false } = {}) {
  const isOpen = open && mobileSidebar.matches;
  sidebar.classList.toggle("is-open", isOpen);
  sidebar.inert = mobileSidebar.matches && !isOpen;
  menuButton.setAttribute("aria-expanded", String(isOpen));
  menuButton.setAttribute("aria-label", isOpen ? "메뉴 닫기" : "메뉴 열기");

  if (isOpen) sidebar.querySelector(".nav-link")?.focus();
  else if (returnFocus && mobileSidebar.matches) menuButton.focus();
}

setSidebarOpen(false);
mobileSidebar.addEventListener("change", () => setSidebarOpen(false));
menuButton.addEventListener("click", () => {
  const open = !sidebar.classList.contains("is-open");
  setSidebarOpen(open, { returnFocus: !open });
});
document.querySelectorAll(".nav-link").forEach((link) =>
  link.addEventListener("click", () => {
    document
      .querySelectorAll(".nav-link")
      .forEach((item) => item.classList.toggle("is-active", item === link));
    const returnFocus = mobileSidebar.matches;
    setSidebarOpen(false);
    if (returnFocus) requestAnimationFrame(() => menuButton.focus());
  }),
);
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && sidebar.classList.contains("is-open")) {
    setSidebarOpen(false, { returnFocus: true });
  }
});
