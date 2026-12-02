const el = (id) => document.getElementById(id);
const number = (v) => Number.isFinite(v) ? v.toLocaleString("ko-KR", {maximumFractionDigits: 4}) : "미기록";
function node(tag, value) {
  const item = document.createElement(tag);
  item.textContent = value;
  return item;
}
function table(id, headers, rows) {
  const target = el(id);
  target.replaceChildren();
  if (!rows.length) { target.textContent = "기록 없음"; return; }
  const element = document.createElement("table");
  const head = element.createTHead().insertRow();
  for (const title of headers) head.append(node("th", title));
  const body = element.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.append(node("td", value ?? "미기록"));
  }
  target.append(element);
}
const statuses = {FILLED:"체결", PARTIAL:"부분 체결", LIMIT_NOT_REACHED:"지정가 미도달",
  NO_LIQUIDITY:"유동성 부족", INSUFFICIENT_CASH:"현금 부족", NO_POSITION:"미보유",
  ALREADY_LONG:"이미 보유", SAME_ISSUER:"동일 발행사", NO_NEXT_BAR:"다음 봉 없음", STALE_SIGNAL:"신호 만료",
  RISK_POSITION_COUNT:"종목 수 한도", RISK_DRAWDOWN:"낙폭 한도", RISK_SESSION_LOSS:"당일 손실 한도"};
function render({result:r, candidate_id, dataset_id}) {
  el("candidate").textContent = candidate_id;
  const kind = {SYNTHETIC:"합성 자료", REGISTERED_CSV:"등록 CSV"}[r.source_kind] ?? "출처 분류 미기록";
  el("source").textContent = [kind, dataset_id, r.currency, "연구 전용"].join(" · ");
  const metrics = [["초기 자산",r.initial_cash],["종료 자산",r.ending_equity],["주문 가능 현금",r.final_settled_cash],
    ["미결제 매도대금",r.final_unsettled_sale_proceeds],["미수 배당",r.final_dividend_receivable],
    ["총손익",r.ending_equity-r.initial_cash],["청산 손익",r.realized_net_pnl],
    ["수수료",r.fills.reduce((a,f)=>a+(f.commission??0),0)],["슬리피지 비용",r.fills.some(f=>f.price && f.slippage_cost===undefined) ? null : r.fills.reduce((a,f)=>a+(f.slippage_cost??0),0)]];
  if (r.home_valuation?.curve.length) metrics.push(["종료 평가액 · KRW",r.home_valuation.curve.at(-1).marked_equity]);
  el("metrics").replaceChildren(...metrics.map(([k,v])=>{const d=node("div",""); d.append(node("dt",k),node("dd",number(v)));return d;}));
  const values = r.equity_curve.map(p=>p.equity);
  const min = values.reduce((a,b)=>Math.min(a,b),Infinity), max=values.reduce((a,b)=>Math.max(a,b),-Infinity);
  const line=document.createElementNS("http://www.w3.org/2000/svg","polyline");
  line.setAttribute("points", values.map((v,i)=>[2+596*i/Math.max(1,values.length-1),max===min?50:96-92*(v-min)/(max-min)].join(",")).join(" "));
  line.setAttribute("fill","none");line.setAttribute("stroke","#196d59");line.setAttribute("stroke-width","2");
  el("chart").replaceChildren(line);
  table("positions",["종목","수량","평가가"],r.open_positions.map(p=>[p.symbol,p.quantity,number(p.last_price)]));
  const fillIds = new Set(r.fills.map(f=>f.signal_id));
  table("fills",["신호","종목","처리","구분","수량","가격"],[...r.fills,...r.unfilled_signals.filter(f=>!fillIds.has(f.signal_id))].map(f=>[f.signal_id,f.symbol,statuses[f.status]??f.status,{BUY:"매수",SELL:"매도"}[f.side]??"—",f.quantity,number(f.price)]));
  table("trades",["종목","청산 시각 UTC","수량","청산 순손익"],r.trades.map(t=>[t.symbol,t.exit_at_utc,t.quantity,number(t.realized_net_pnl)]));
  table("actions",["종목","내용","결과"],[
    ...(r.stock_splits??[]).map(s=>[s.symbol,"주식분할",s.quantity_before+" → "+s.quantity_after+"주"]),
    ...(r.cash_dividends??[]).map(d=>[d.symbol,d.paid?"배당 지급":"배당 미수",number(d.amount)]),
    ...(r.cash_mergers??[]).map(m=>[m.symbol,"현금합병",number(m.proceeds)])
  ]);
  const groups = {year:"연도", symbol:"종목", regime:"시장 국면"};
  const contributions = Object.entries(r.contributions??{}).flatMap(([key, group])=>
    Object.entries(group.net_pnl).map(([label,value])=>[groups[key],label,number(value)]));
  table("contributions",["구분","항목","청산 손익"],contributions);
  el("coverage").textContent="오래된 종가 사용 "+r.stale_mark_count+"건 · 관측된 장중 봉 간격 이상 "+number(r.intraday_gap_count)+"건 · 독립 성과 검증 대기";
}
async function get(path) {
  const response = await fetch(path,{cache:"no-store"});
  if (!response.ok) throw new Error();
  return response.json();
}
let generation=0;
async function load() {
  const request=++generation;
  el("report").hidden=true;
  el("status").textContent="실행 파일 검증 중";
  try {
    const data=await get("/api/runs/"+encodeURIComponent(el("run").value));
    if(request!==generation) return;
    render(data);el("report").hidden=false;el("status").textContent="실행 파일 해시 확인 완료";
  } catch {
    if(request===generation) el("status").textContent="선택한 실행을 검증할 수 없습니다.";
  }
}
el("run").addEventListener("change",load);
try {
  const names=await get("/api/runs");
  for(const name of names) el("run").add(new Option(name,name));
  if(names.length) await load();
  else el("status").textContent="저장된 실행이 없습니다. 프로젝트에서 automated-trading replay를 실행하세요.";
} catch {
  el("status").textContent="프로젝트에서 automated-trading dashboard로 로컬 서버를 시작하세요.";
}
