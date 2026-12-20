"use strict";
/* 파이어사이트 프런트엔드 — 외부 라이브러리는 지도(Leaflet)만 쓰고, 불러오지 못하면 내장 SVG 지도로 대신한다. */
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = n => (n == null || isNaN(n)) ? "-" : Number(n).toLocaleString("ko-KR");
const pct = (x, d = 1) => (x == null || isNaN(x)) ? "-" : (x * 100).toFixed(d) + "%";
const num = (x, d = 2) => (x == null || isNaN(x)) ? "-" : Number(x).toFixed(d);
async function api(path, params) {
  const q = params ? "?" + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== "")) : "";
  const r = await fetch(path + q);
  return r.json();
}
const SHORT = { casualty: "인명피해", heavy_prop: "대형 재산피해", large_burn: "대규모 소실(확대)", long_supp: "장기 진화" };
const STATUS_CLS = { "재현": "t-ok", "방향 유지(비유의)": "t-warn", "소멸": "t-gray", "반대로 나타남": "t-bad", "표본부족": "t-gray" };
const STATUS_COLOR = { "재현": "#1f8a5b", "방향 유지(비유의)": "#d9a400", "소멸": "#8a96a3", "반대로 나타남": "#c0392b", "표본부족": "#b9c2cc" };
const SIDO_CODE = { "11": "서울특별시", "21": "부산광역시", "22": "대구광역시", "23": "인천광역시", "24": "광주광역시", "25": "대전광역시", "26": "울산광역시", "29": "세종특별자치시", "31": "경기도", "32": "강원특별자치도", "33": "충청북도", "34": "충청남도", "35": "전북특별자치도", "36": "전라남도", "37": "경상북도", "38": "경상남도", "39": "제주특별자치도" };
const SIDO_XY = { "서울특별시": [37.56, 126.98], "부산광역시": [35.18, 129.07], "대구광역시": [35.87, 128.6], "인천광역시": [37.46, 126.7], "광주광역시": [35.16, 126.85], "대전광역시": [36.35, 127.38], "울산광역시": [35.54, 129.31], "세종특별자치시": [36.48, 127.29], "경기도": [37.45, 127.2], "강원특별자치도": [37.8, 128.3], "충청북도": [36.75, 127.75], "충청남도": [36.5, 126.85], "전북특별자치도": [35.72, 127.15], "전라남도": [34.85, 126.95], "경상북도": [36.45, 128.7], "경상남도": [35.35, 128.25], "제주특별자치도": [33.4, 126.55] };
const SIDO_SHORT = n => n.replace("특별자치도", "").replace("특별자치시", "").replace("특별시", "").replace("광역시", "").replace("청북도", "북").replace("청남도", "남").replace("라북도", "북").replace("라남도", "남").replace("상북도", "북").replace("상남도", "남").replace("경기도", "경기").replace("도", "");
let META = null;
const app = $("#app");

/* ---------- 라우터 ---------- */
const ROUTES = { "/": pageMap };   // 자료실(/info)과 예전 주소들은 pages2.js에서 등록
const HUB_PATHS = ["/info", "/special", "/facilities", "/wildfire", "/research-record", "/lab", "/sources"];
function goMap(o = {}) {   // 자료실 등에서 지도로 건너갈 때: 종류·기준·지역을 주소 해시로 넘긴다
  const p = new URLSearchParams({ k: o.k || "building", m: o.m || "n", y: o.y || MS.year, z: 7, c: "36.3,127.8" });
  if (o.g) p.set("g", o.g); else if (o.s) p.set("s", o.s);
  go("/#" + p);
}
function go(path) { history.pushState({}, "", path); render(); }
document.addEventListener("click", e => {
  const a = e.target.closest("a[data-link]");
  if (a) { e.preventDefault(); go(a.getAttribute("href")); }
});
window.addEventListener("popstate", render);
async function render() {
  const path = location.pathname.replace(/\/$/, "") || "/";
  $$("nav a").forEach(a => a.classList.toggle("on", a.dataset.nav === (HUB_PATHS.includes(path) ? "/info" : path)));
  document.title = (path === "/" ? "파이어사이트 · 전국 화재 지도" : "자료실 · 파이어사이트");
  (ROUTES[path] || pageMap)();
}
async function boot() {
  for (let i = 0; i < 120; i++) {
    const s = await api("/api/status");
    if (s.error) { $("#loading").textContent = "서버 오류: " + s.error; return; }
    if (s.ready) break;
    await new Promise(r => setTimeout(r, 1500));
  }
  META = await api("/api/meta");
  $("#loading").hidden = true;
  render();
}

/* ---------- 작은 차트 ---------- */
function hbars(rows, opts = {}) {
  const max = Math.max(...rows.map(r => r.v), 1e-9);
  return `<div>${rows.map(r => `<div style="display:flex;align-items:center;gap:8px;margin:3px 0;font-size:14px">
    <span style="width:${opts.w || 90}px;flex:none">${esc(r.l)}</span>
    <span style="flex:1;background:#eef2f6;border-radius:4px;height:14px;position:relative"><i style="display:block;height:100%;width:${(r.v / max * 100).toFixed(1)}%;background:${r.c || "#2c6fa8"};border-radius:4px"></i>
    ${r.lo != null ? `<i style="position:absolute;top:5px;height:4px;left:${(r.lo / max * 100).toFixed(1)}%;width:${((r.hi - r.lo) / max * 100).toFixed(1)}%;background:#14324b88"></i>` : ""}</span>
    <span style="width:${opts.vw || 70}px;text-align:right;flex:none">${esc(r.t ?? r.v)}</span></div>`).join("")}</div>`;
}
function scatter(points) {
  const W = 380, H = 300, m = 38, lo = 0.4, hi = 30;
  const sx = v => m + (Math.log(v / lo) / Math.log(hi / lo)) * (W - m - 10);
  const sy = v => H - m - (Math.log(Math.min(Math.max(v, lo), hi) / lo) / Math.log(hi / lo)) * (H - m - 10);
  const ticks = [0.5, 1, 2, 5, 10, 20];
  let s = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;max-width:${W}px;background:#fff;border:1px solid #e3e8ee;border-radius:8px">`;
  ticks.forEach(t => { s += `<line x1="${sx(t)}" x2="${sx(t)}" y1="10" y2="${H - m}" stroke="#eef1f4"/><line y1="${sy(t)}" y2="${sy(t)}" x1="${m}" x2="${W - 10}" stroke="#eef1f4"/><text x="${sx(t)}" y="${H - m + 14}" font-size="10" text-anchor="middle" fill="#6b7886">${t}</text><text x="${m - 5}" y="${sy(t) + 3}" font-size="10" text-anchor="end" fill="#6b7886">${t}</text>`; });
  s += `<line x1="${sx(lo)}" y1="${sy(lo)}" x2="${sx(hi)}" y2="${sy(hi)}" stroke="#14324b" stroke-dasharray="4 3"/><line x1="${sx(1)}" x2="${sx(1)}" y1="10" y2="${H - m}" stroke="#c0392b55"/><line y1="${sy(1)}" y2="${sy(1)}" x1="${m}" x2="${W - 10}" stroke="#c0392b55"/>`;
  points.forEach(p => { s += `<circle cx="${sx(p.x)}" cy="${sy(p.y)}" r="3" fill="${STATUS_COLOR[p.s] || "#999"}" fill-opacity=".7"/>`; });
  s += `<text x="${(W + m) / 2}" y="${H - 6}" font-size="11" text-anchor="middle" fill="#33414f">훈련 기간 상대위험도</text><text transform="translate(11 ${H / 2}) rotate(-90)" font-size="11" text-anchor="middle" fill="#33414f">검증 연도 상대위험도</text></svg>`;
  return s;
}
const optList = (arr, sel) => arr.map(v => `<option ${v === sel ? "selected" : ""}>${esc(v)}</option>`).join("");
const placeOptions = () => `<option value="전체">전체 장소</option>` + META.places.map(p => `<option>${esc(p)}</option>`).join("");
const tag = (s, cls) => `<span class="tag ${cls || STATUS_CLS[s] || "t-gray"}">${esc(s)}</span>`;

/* ---------- 전국 지도 ---------- */
const MS = { kind: "building", metric: "n", kstats: {}, year: 2025, sido: null, summary: null, map: null, layers: [], fallback: false, geo: null };
async function pageMap() {
  MS.sido = null; MS.sgg = null; MS.pres = null;
  const startState = readStartState();
  app.innerHTML = `<div class="map-page">
    <div class="side" id="side"></div>
    <div class="mapbox"><div id="map"></div><div class="maptip" id="maptip">시도별 화재 건수 · 색이 진할수록 건수가 많습니다</div>
    <div class="reportpane" id="reportPane" hidden></div></div></div>`;
  MS.map = null;
  await loadKind(MS.kind);
  await sideHome();
  await drawMap();
  await restoreSelection(startState);
}
async function sideHome() {
  MS.summary = await api("/api/summary", { year: MS.year });
  const s = MS.summary, mapStats = await loadKind(MS.kind);
  const ranks = Object.entries(provinceRows()).sort((a, b) => b[1].n - a[1].n);
  $("#side").innerHTML = `<div class="eyebrow">NATIONAL FIRE ATLAS</div><h1>전국 화재 지도</h1><div class="muted">지역 통계와 건물 조건별 분석 리포트</div>
  <details class="howto" ${howtoClosed() ? "" : "open"}><summary><b>처음이라면</b> <span class="muted small">이렇게 써 보세요</span></summary>
   <ol class="small" style="margin:6px 0 4px 18px;padding:0;line-height:1.6"><li>지도의 <b>색</b>은 화재가 많은 곳일수록 진합니다. 확대하면 시도 → 시군구 → 읍면동 → 건물 순으로 세밀해집니다.</li><li>시군구를 누르면 <b>그 지역의 건수·추정 등급·화재 종류별 비교</b>가 열립니다.</li><li>16단계 이상 확대해 <b>건물을 누르면</b> 점검 우선순위 리포트가 나옵니다.</li></ol>
   <div class="sharebar"><button class="btn" id="exSgg" type="button">세종시 열어 보기</button><button class="btn" id="exPres" type="button">▶ 발표 모드</button><a class="btn" href="/info#rank" data-link style="text-decoration:none">시군구 순위 ›</a></div></details>
  <form class="search" id="sf"><input id="sq" placeholder="시도·시군구 검색" autocomplete="off"><button class="primary">찾기</button></form>
  <div id="sres" class="small muted"></div>
  <div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px"><b>지역별 화재 현황</b>
    <select id="ysel">${META.years.slice().reverse().map(y => `<option ${y === MS.year ? "selected" : ""} value="${y}">${y}년</option>`).join("")}</select></div>
  <div class="hero-card"><div class="muted small" style="color:#cfe0ee">${MS.year}년 전국 ${esc(mapStats.meta.label)} · 지도 집계</div><div class="big">${ranks.length ? fmt(ranks.reduce((n, [, r]) => n + r.n, 0)) : "—"}<small style="font-size:18px"> 건</small></div>
    <div class="row"><span>같은 해 전체 화재 ${fmt(s.fires)}건</span></div></div>
  <div style="display:flex;justify-content:space-between"><b>시도별 탐색</b><span class="muted small">발생 건수순</span></div>
  <ul class="rank">${ranks.map(([name, r], i) => `<li data-s="${esc(name)}"><span class="no">${String(i + 1).padStart(2, "0")}</span><span class="nm">${esc(name)}</span><span>${fmt(r.n)}건</span><span class="muted">›</span></li>`).join("")}</ul>
  <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">
  ${reportForm()}`;
  $("#ysel").onchange = async e => { MS.year = +e.target.value; await sideHome(); await drawMap(); };
  $$("#side .rank li").forEach(li => li.onclick = () => selectSido(li.dataset.s));
  $("#sf").onsubmit = async e => { e.preventDefault(); await doSearch($("#sq").value.trim()); };
  bindReportForm();
  const hw = $("#side .howto"); if (hw) hw.addEventListener("toggle", () => { try { localStorage.setItem("howto", hw.open ? "" : "closed"); } catch (e) { /* 저장 안 돼도 무방 */ } });
  $("#exSgg").onclick = async () => { const f = await findSgg("세종특별자치시|세종시"); if (f) showSgg(f); };
  $("#exPres").onclick = () => { if (!MS.pres) presStart(); };
}
function howtoClosed() { try { return localStorage.getItem("howto") === "closed"; } catch (e) { return false; } }
async function doSearch(q) {
  const out = $("#sres");
  if (!q) { out.textContent = ""; return; }
  const hit = Object.keys(SIDO_XY).find(n => n.includes(q) || SIDO_SHORT(n) === q);
  if (hit) { out.textContent = ""; return selectSido(hit); }
  const keys = Object.keys(sggRows());
  const exact = keys.filter(key => key.split("|")[1] === q || key.replace("|", " ") === q);
  const matches = exact.length ? exact : keys.filter(key => key.replace("|", " ").includes(q));
  const openDistrict = async district => {
    const feature = await findSgg(district);
    if (feature) return showSgg(feature);
    return selectSido(district.split("|")[0]);
  };
  if (matches.length === 1) return openDistrict(matches[0]);
  if (matches.length > 1) {
    out.replaceChildren(document.createTextNode("같은 이름의 지역이 있습니다. 시도·시군구를 선택해 주세요."));
    matches.forEach(key => {
      const button = document.createElement("button");
      button.type = "button"; button.className = "btn"; button.textContent = key.replace("|", " ");
      button.onclick = () => openDistrict(key);
      out.appendChild(button);
    });
    return;
  }
  out.textContent = "일치하는 시도·시군구를 찾지 못했습니다. 도로명·건물 검색은 V-World 키를 연결해야 합니다.";
}
async function selectSido(name, { focus = true } = {}) {
  closeTips();
  MS.sido = name; MS.sgg = null;
  const r = await api("/api/region", { year: MS.year, sido: name });
  const { meta, rows } = await loadKind(MS.kind);
  const districts = Object.entries(rows).filter(([key]) => key.startsWith(name + "|")).sort((a, b) => b[1].n - a[1].n);
  const fireCount = districts.reduce((n, [, row]) => n + row.n, 0);
  const side = $("#side");
  side.scrollTop = 0;
  const box = document.createElement("div");
  box.innerHTML = `<button class="btn" id="backAll">‹ 전국 보기</button>
  <div class="eyebrow" style="margin-top:10px">${MS.year}년</div><h2 style="margin:2px 0 8px">${esc(name)}</h2>
  <div class="hero-card"><div class="muted small" style="color:#cfe0ee">${esc(meta.label)} · 지도 집계</div><div class="big">${fmt(fireCount)}<small style="font-size:18px"> 건</small></div><div class="row"><span>같은 해 전체 화재 ${fmt(r.fires)}건</span></div></div>
  ${shareBar()}
  <b>시군구별 ${esc(meta.label)} 건수</b>${hbars(districts.slice(0, 15).map(([key, row]) => ({ l: key.split("|")[1], v: row.n, t: fmt(row.n) })), { w: 80 })}
  <b>건축·구조물 장소 분포</b>${hbars(r.places.map(x => ({ l: x.name, v: x.fires, t: fmt(x.fires), c: "#ee7a35" })))}
  <b>건축·구조물 주요 발화요인</b>${hbars(r.causes.map(x => ({ l: x.name, v: x.fires, t: fmt(x.fires), c: "#1f8a5b" })))}
  <hr style="border:0;border-top:1px solid var(--line);margin:14px 0">${reportForm()}`;
  side.innerHTML = "";
  side.appendChild(box);
  $("#backAll").onclick = async () => { MS.sido = null; await sideHome(); focusKorea(); };
  bindReportForm();
  if (focus) focusSido(name);
}

/* 지도 그리기: Leaflet + 시도 경계(GeoJSON)가 가능하면 사용, 아니면 내장 SVG 버블 지도 */
const GEO_URL = "https://cdn.jsdelivr.net/gh/southkorea/southkorea-maps@master/kostat/2018/json/skorea-provinces-2018-geo.json";
function colorFor(v, max) { const t = Math.sqrt(v / max); const a = [214, 232, 226], b = [20, 62, 86]; return `rgb(${a.map((x, i) => Math.round(x + (b[i] - x) * t)).join(",")})`; }
async function drawMap() {
  const box = $("#map");
  await loadKind(MS.kind);
  if (typeof L === "undefined" || window.__noLeaflet) return drawFallback(box, provinceValues());
  if (!MS.map) {
    box.innerHTML = "";
    MS.map = L.map(box, { zoomControl: true }).setView(MS.startView || [36.3, 127.8], MS.startView ? MS.startView.z : 7);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, maxNativeZoom: 18, keepBuffer: 4, attribution: "© OpenStreetMap" }).addTo(MS.map);
    // 확대하면 같은 지도를 색칠 위에 곱하기 혼합으로 한 번 더 얹어, 시군구·읍면동·리 이름과 도로가 색 위에도 보이게 한다
    MS.map.createPane("labels"); Object.assign(MS.map.getPane("labels").style, { zIndex: 650, pointerEvents: "none", mixBlendMode: "multiply" });
    MS.labelLayer = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, maxNativeZoom: 18, keepBuffer: 4, pane: "labels" });
    initBuildings(); initModeControl();
  }
  MS.layers.forEach(l => MS.map.removeLayer(l)); MS.layers = [];
  const geo = await provinceGeo(MS.year).catch(e => { MS.provErr = String(e); return null; });
  const vals = provinceValues(), br = classBreaks(Object.values(vals).filter(v => v != null));
  MS.provBreaks = br;
  const text = n => vals[n] == null ? "-" : fmtV(vals[n]);
  const label = (n, lat, lng) => L.marker([lat, lng], { interactive: false, icon: L.divIcon({ className: "", iconSize: [0, 0], html: `<div class="plabel">${esc(SIDO_SHORT(n))} <span>${text(n)}</span></div>` }) });
  if (geo) {
    const layer = L.geoJSON(geo, {
      style: f => ({ color: "#3b4d5c", weight: 1.4, fillColor: classColor(vals[nameOf(f)], br), fillOpacity: .8 }),
      onEachFeature: (f, l) => { const n = nameOf(f); l.on("click", () => selectSido(n)); l.bindTooltip(() => `<b>${esc(n)}</b><br>${MS.year}년 ${esc(mapStats().meta.label)} ${text(n)}${MS.metric === "n" && vals[n] != null ? "건" : ""}`, { sticky: true }); }
    }).addTo(MS.map);
    MS.provLayer = layer; MS.layers.push(layer); markSido(MS.sido);
  } else {
    Object.keys(SIDO_XY).forEach(n => { const v = vals[n] || 0; const c = L.circleMarker(SIDO_XY[n], { radius: 10 + 24 * Math.sqrt(v / Math.max(...Object.values(vals), 1)), color: "#26394a", weight: 1, fillColor: classColor(vals[n], br), fillOpacity: .9 }).addTo(MS.map); c.on("click", () => selectSido(n)); MS.layers.push(c); });
  }
  Object.keys(SIDO_XY).forEach(n => { const m = label(n, ...SIDO_XY[n]).addTo(MS.map); MS.layers.push(m); });
  if (MS.sggLayer) MS.sggLayer.setStyle(sggStyle);
  updateLegend();
  MS.overviewOn = true; syncOverview();
  setTimeout(() => MS.map.invalidateSize(), 50);
}
function nameOf(f) {
  const p = f.properties || {};
  const code = String(p.code || p.CTPRVN_CD || "").slice(0, 2);
  if (SIDO_CODE[code]) return SIDO_CODE[code];
  const nm = p.name || p.CTP_KOR_NM || "";
  return Object.keys(SIDO_XY).find(n => n === nm || SIDO_SHORT(n) === SIDO_SHORT(nm)) || nm;
}
function drawFallback(box, values) {
  MS.fallback = true;
  const W = 520, H = 640, X = lon => (lon - 124.4) / (130.2 - 124.4) * W, Y = lat => (38.9 - lat) / (38.9 - 33.0) * H;
  const max = Math.max(1, ...Object.values(values).filter(Number.isFinite));
  box.innerHTML = `<svg class="fb" viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet" style="background:#e4edf3">${Object.keys(SIDO_XY).map(n => {
    const [la, lo] = SIDO_XY[n], value = values[n], v = value ?? 0, r = 9 + 27 * Math.sqrt(v / max);
    return `<g style="cursor:pointer" data-s="${esc(n)}"><circle cx="${X(lo)}" cy="${Y(la)}" r="${r}" fill="${colorFor(v, max)}" stroke="#fff" stroke-width="2" fill-opacity=".9"/><text x="${X(lo)}" y="${Y(la) - 2}" text-anchor="middle" font-size="12" font-weight="700" fill="${Math.sqrt(v / max) > .45 ? "#fff" : "#14324b"}">${esc(SIDO_SHORT(n))}</text><text x="${X(lo)}" y="${Y(la) + 12}" text-anchor="middle" font-size="11" fill="${Math.sqrt(v / max) > .45 ? "#fff" : "#14324b"}">${value == null ? "—" : fmtV(value)}</text></g>`;
  }).join("")}</svg>`;
  $$("g[data-s]", box).forEach(g => g.onclick = () => selectSido(g.dataset.s));
  $("#maptip").textContent = `${MS.year}년 ${mapStats().meta.label} · ${metricFn()[0]} · 시도 간이 지도`;
}
function markSido(name) {   // 선택한 시도의 실제 경계를 굵게 표시(없으면 전체 원상복구)
  if (!MS.provLayer) return;
  MS.provLayer.eachLayer(l => { const on = !!name && nameOf(l.feature) === name; l.setStyle(on ? { weight: 3.4, color: "#101820" } : { weight: 1.4, color: "#3b4d5c" }); if (on) l.bringToFront(); });
}
function focusSido(n) { markSido(n); if (MS.map && SIDO_XY[n]) MS.map.flyTo(SIDO_XY[n], 9); }

/* ---------- 화재 종류·색칠 기준 선택, 5단계 색 구분, 시군구 경계(9~15단계) ---------- */
const SGG_URL = "https://cdn.jsdelivr.net/gh/southkorea/southkorea-maps@master/kostat/2018/json/skorea-municipalities-2018-geo.json";
const CLASS_COL = ["#ffe680", "#ffb04a", "#f2713a", "#d0302b", "#7a0f1b"];   // 연한 노랑 → 진한 적갈색
const KIND_LABEL = { building: "건축·구조물 화재", wild: "산불(임야 화재)", natural: "자연적 요인 화재" };
const METRICS = { n: ["화재 건수", r => r.n, 0], pop: ["인구 10만 명당 건수", r => r.pop ? r.n / r.pop * 1e5 : null, 0], cas: ["인명피해 비율", r => r.cas / r.n, 30], big: ["오래 타거나 크게 번진 비율", r => r.big / r.n, 30] };
MS.kind = "building"; MS.metric = "n"; MS.kstats = {};
const statKey = (kind, year) => `${kind}:${year ?? "all"}`;
const mapStats = () => MS.kstats[statKey(MS.kind, MS.year)];
async function loadKind(kind, year = MS.year) {
  const key = statKey(kind, year);
  if (!MS.kstats[key] || MS.kstats[key].stub) {
    let j = null; try { j = await api("/api/sgg-stats", year == null ? { kind } : { kind, year }); } catch (e) { j = { error: String(e && e.message || e) }; }
    if (j && j.rows) MS.statsErr = null;
    else { MS.statsErr = "시군구 통계를 만들지 못했습니다: " + ((j && j.error) || "응답 없음"); console.error(MS.statsErr); return (MS.kstats[key] = { stub: true, meta: { label: KIND_LABEL[kind], period: String(year ?? ""), big: "", years: 1, pop_note: "" }, rows: {} }); }
    MS.kstats[key] = j;
  }
  return MS.kstats[key];
}
function metricFn() { return METRICS[MS.metric]; }
function provinceRows() {
  const agg = {};
  for (const [k, r] of Object.entries(sggRows())) { const sd = k.split("|")[0], a = agg[sd] || (agg[sd] = { n: 0, cas: 0, big: 0, pop: 0 }); a.n += r.n; a.cas += r.cas; a.big += r.big; a.pop += r.pop; }
  return agg;
}
function provinceValues() {
  const [, fn, minN] = metricFn();
  return Object.fromEntries(Object.entries(provinceRows()).map(([k, a]) => [k, a.n >= minN && (MS.metric !== "pop" || a.pop > 0) ? fn(a) : null]));
}
function classBreaks(vals) {    // 5분위 경계(같은 개수씩 다섯 구간)
  const v = vals.filter(x => x != null && isFinite(x)).sort((a, b) => a - b); if (!v.length) return [0, 0, 0, 0];
  return [1, 2, 3, 4].map(i => v[Math.min(v.length - 1, Math.floor(v.length * i / 5))]);
}
function classColor(x, br) { if (x == null) return "#e3e8ec"; let i = 0; while (i < 4 && x >= br[i]) i++; return CLASS_COL[i]; }
const fmtV = v => MS.metric === "n" ? fmt(Math.round(v)) : MS.metric === "pop" ? v.toFixed(1) : pct(v);
function updateLegend() {
  const el = $("#maplg"); if (!el) return;
  const br = MS.sggActive ? MS.sggBreaks : MS.provBreaks, m = mapStats()?.meta; if (!br || !m) return;
  const name = MS.metric === "big" ? m.big : metricFn()[0];
  const emd = !MS.emdLayer ? "" : MS.emdStats
    ? `<div class="small muted">읍면동은 2018년 참고 경계 · ${esc(MS.emdStats.meta.period)}년 모든 유형의 이름 일치 건수</div>`
    : '<div class="small muted">읍면동은 2018년 참고 경계 · 연결된 집계 파일 없음</div>';
  if (MS.map?.getZoom() >= BLD_MIN_ZOOM) {
    el.innerHTML = "<b>건물 도형</b><div class='small muted'>화재 기록 연결 자료가 있으면 해당 건물을 별도 색으로 표시합니다.</div>" + emd;
    return;
  }
  el.innerHTML = `<b>${esc(m.label)} · ${esc(name)}</b><div class="small muted">${esc(m.period)}년${MS.sggActive ? " · 시군구" : " · 시도"}</div><div class="small muted">${esc(m.boundary_note || "")}</div>` +
    CLASS_COL.map((c, i) => `<div><i style="background:${c}"></i>${i === 0 ? `${fmtV(br[0])} 미만` : i === 4 ? `${fmtV(br[3])} 이상` : `${fmtV(br[i - 1])} ~ ${fmtV(br[i])}`}</div>`).join("") + `<div><i style="background:#e3e8ec"></i>${MS.metric === "n" || MS.metric === "pop" ? "집계 자료 없음" : "기록 없음 또는 30건 미만"}</div>` + emd;
}
function initModeControl() {
  const Ctl = L.Control.extend({ onAdd() {
    const d = L.DomUtil.create("div", "mapkind");
    d.innerHTML = `<button type="button" class="mktoggle" id="mkt" aria-label="범례 접기/펴기">범례 · 설정 ▾</button><div class="mkbody"><label>화재 종류<select id="mk">${Object.entries(KIND_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
      <label style="margin-top:6px;display:block">색칠 기준<select id="mm">${Object.entries(METRICS).map(([k, v]) => `<option value="${k}">${v[0]}</option>`).join("")}</select></label><div id="maplg" class="maplg" style="margin-top:8px;box-shadow:none;padding:0"></div><button class="btn" id="pres" style="margin-top:8px;width:100%">▶ 발표 모드</button></div>`;
    d.querySelector("#mk").value = MS.kind; d.querySelector("#mm").value = MS.metric;
    if (window.innerWidth < 760) d.classList.add("collapsed");
    d.querySelector("#mkt").onclick = () => d.classList.toggle("collapsed");
    L.DomEvent.disableClickPropagation(d); L.DomEvent.disableScrollPropagation(d);
    d.querySelector("#mk").onchange = e => { MS.kind = e.target.value; applyMode(); };
    d.querySelector("#mm").onchange = e => { MS.metric = e.target.value; applyMode(); };
    d.querySelector("#pres").onclick = () => { if (MS.pres) presEnd(); else presStart(); };
    return d; } });
  new Ctl({ position: "topright" }).addTo(MS.map);
}
function modeTip() {
  const m = mapStats()?.meta; if (!m) return "시도별 화재 건수 · 색이 진할수록 많습니다";
  return `${m.label} · ${m.period}년 · ${MS.sggActive ? "시군구" : "시도"}`;
}
async function applyMode() {
  closeTips();
  await drawMap();
  if (MS.sgg) { const f = await findSgg(MS.sgg); if (f) await showSgg(f, { fit: false }); }
  else if (MS.sido) await selectSido(MS.sido, { focus: false });
  else await sideHome();
}
function simplifyRing(r, tol) { const o = [r[0]]; let l = r[0]; for (let i = 1; i < r.length - 1; i++) { if (Math.abs(r[i][0] - l[0]) + Math.abs(r[i][1] - l[1]) >= tol) { o.push(r[i]); l = r[i]; } } o.push(r[r.length - 1]); return o.length >= 4 ? o : r; }
function simplifyGeo(g) {
  const f = rings => rings.map(r => simplifyRing(r, 0.003)).filter(r => r.length >= 4);
  g.features.forEach(ft => { const t = ft.geometry; t.coordinates = t.type === "Polygon" ? f(t.coordinates) : t.coordinates.map(f).filter(p => p.length); });
  return g;
}
function historicalSggKey(f) {
  const p = f.properties || {};
  return (SIDO_CODE[String(p.code).slice(0, 2)] || "") + "|" + p.name;
}
function sggKey(f) {
  return MS.year >= 2023 && String(f.properties.code) === "37310" ? "대구광역시|군위군" : historicalSggKey(f);
}
const SGG_TOPO = "https://cdn.jsdelivr.net/gh/southkorea/southkorea-maps@master/kostat/2018/json/skorea-municipalities-2018-topo.json";
const EMD_TOPO = "https://cdn.jsdelivr.net/gh/southkorea/southkorea-maps@master/kostat/2018/json/skorea-submunicipalities-2018-topo.json";
async function districtTopology() {
  if (!MS.districtTopology) {
    MS.districtTopology = (async () => {
      for (const url of ["/static/geo/municipalities.topo.json", SGG_TOPO]) {
        try {
          const response = await fetch(url);
          if (!response.ok) continue;
          const topology = await response.json();
          if (topology.type === "Topology") return topology;
        } catch (e) { /* 다음 파일로 넘어간다 */ }
      }
      throw new Error("시군구 경계 파일을 불러오지 못했습니다.");
    })().catch(error => { MS.districtTopology = null; throw error; });
  }
  return MS.districtTopology;
}
async function provinceGeo(year) {
  MS.geo ??= await loadTopo(["/static/geo/provinces.topo.json"], GEO_URL);
  if (year < 2023) return MS.geo;
  if (!MS.transferredProvinceGeo) {
    const topology = await districtTopology();
    const districts = Object.values(topology.objects)[0].geometries;
    const codeOf = district => String(district.properties.code);
    const gunwi = districts.find(district => codeOf(district) === "37310");
    if (!gunwi) throw new Error("군위군 경계가 없습니다.");
    const daegu = districts.filter(district => codeOf(district).startsWith("22"));
    const gyeongbuk = districts.filter(district => codeOf(district).startsWith("37") && district !== gunwi);
    MS.transferredProvinceGeo = {
      ...MS.geo,
      features: MS.geo.features.map(feature => {
        const name = nameOf(feature);
        if (name === "대구광역시") return { ...feature, geometry: topojson.merge(topology, [...daegu, gunwi]) };
        if (name === "경상북도") return { ...feature, geometry: topojson.merge(topology, gyeongbuk) };
        return feature;
      }),
    };
  }
  return MS.transferredProvinceGeo;
}
async function loadTopo(urls, geoFallback) {   // 우리 서버에 둔 파일을 먼저, 안 되면 인터넷(CDN)을 시도한다
  let lastErr = null;
  for (const url of [].concat(urls)) {
    try {
      const r = await fetch(url); if (!r.ok) throw new Error(url + " → " + r.status);
      const t = await r.json();
      if (t.type === "Topology") { if (!window.topojson) throw new Error("topojson 도구가 없습니다"); return topojson.feature(t, t.objects[Object.keys(t.objects)[0]]); }
      return t;
    } catch (e) { lastErr = e; }
  }
  if (geoFallback) { try { return await fetch(geoFallback).then(r => r.json()); } catch (e) { lastErr = e; } }
  throw lastErr || new Error("경계 파일을 찾지 못했습니다");
}
function bboxOf(g) { let a = 1e9, b = 1e9, c = -1e9, d = -1e9; const walk = x => { if (typeof x[0] === "number") { if (x[0] < a) a = x[0]; if (x[0] > c) c = x[0]; if (x[1] < b) b = x[1]; if (x[1] > d) d = x[1]; } else x.forEach(walk); }; walk(g.coordinates); return [a, b, c, d]; }
function getSggGeo() {
  if (!MS.sggGeoP) MS.sggGeoP = districtTopology().then(t => {
    const g = topojson.feature(t, Object.values(t.objects)[0]);
    simplifyGeo(g); g.features.forEach(f => { f._bb = bboxOf(f.geometry); });
    MS.sggName = Object.fromEntries(g.features.map(f => [String(f.properties.code), f.properties.name]));
    return g;
  }).catch(e => { console.error("시군구 경계 불러오기 실패", e); MS.sggErr = String(e); MS.sggGeoP = null; return null; });
  return MS.sggGeoP;
}
function sggAt(lng, lat) {   // 점이 들어 있는 시군구 찾기
  const g = MS.sggGeoSync; if (!g) return null;
  for (const f of g.features) {
    const b = f._bb; if (lng < b[0] || lng > b[2] || lat < b[1] || lat > b[3]) continue;
    const polys = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    if (polys.some(p => pointInRing(lng, lat, p[0]) && !p.slice(1).some(ring => pointInRing(lng, lat, ring)))) return f;
  }
  return null;
}
async function ensureSgg() {
  if (MS.sggLayer || MS.sggLoading || !MS.map) return;
  MS.sggLoading = true;
  try {
    const geo = await getSggGeo(); if (!geo) throw new Error("시군구 경계를 불러오지 못했습니다");
    MS.sggGeoSync = geo;
    MS.sggLayer = L.geoJSON(geo, {
      smoothFactor: 1.5, style: f => sggStyle(f),
      onEachFeature: (f, l) => { l.bindTooltip(() => sggTip(f), { sticky: true }); l.on("click", () => showSgg(f)); }
    });
    syncOverview();
  } catch (e) { MS.sggErr = String(e); }
  MS.sggLoading = false;
}
/* 읍·면·동 경계선: 화면에 들어온 것만 가볍게 그린다(통계는 시군구까지만 있어 색칠은 하지 않음) */
const EMD_STYLE = { color: "#5b6b78", weight: 1, opacity: .75, fill: true, fillOpacity: 0, dashArray: "4 3" };
const emdBase = n => String(n).trim().normalize("NFC"); // 번호·접미사가 다른 행정동을 합치지 않는다.
function ensureEmd() {
  if (!MS.emdP) MS.emdP = (async () => {
    try {
      const [g] = await Promise.all([loadTopo(["/static/geo/submunicipalities.topo.json", EMD_TOPO]), getSggGeo()]);
      if (g) { g.features.forEach(f => { f._bb = bboxOf(f.geometry); }); MS.emdFeats = g.features; }
      try { const j = await api("/api/emd-stats"); MS.emdStats = j && j.rows ? j : null; } catch (e) { MS.emdStats = null; }
      indexEmd();
    } catch (e) { MS.emdErr = String(e); MS.emdP = null; }
    refreshEmd();
    return MS.emdFeats;
  })();
  return MS.emdP;
}
function indexEmd() {   // 소방청 읍면동 집계를 지도의 읍면동 경계에 이름으로 연결한다
  const st = MS.emdStats, feats = MS.emdFeats; if (!st || !feats) return;
  const by = {};   // "시도|시군구" -> { 기준이름: {n, dead, inj, used} }
  for (const [k, r] of Object.entries(st.rows)) { const [sd, g, e] = k.split("|"), kk = sd + "|" + g; ((by[kk] = by[kk] || {})[emdBase(e)] = by[kk][emdBase(e)] || { n: 0, dead: 0, inj: 0, used: 0 }); const t = by[kk][emdBase(e)]; t.n += r.n; t.dead += r.dead; t.inj += r.inj; }
  const cnt = {};   // 같은 이름을 가진 경계가 여럿이면 연결을 보류한다.
  const key = f => (SIDO_CODE[String(f.properties.code).slice(0, 2)] || "") + "|" + ((MS.sggName || {})[String(f.properties.code).slice(0, 5)] || "");
  feats.forEach(f => { const k = key(f) + "|" + emdBase(f.properties.name); cnt[k] = (cnt[k] || 0) + 1; });
  let hit = 0; const sgTot = {}, sgHit = {};
  for (const [kk, o] of Object.entries(by)) sgTot[kk] = Object.values(o).reduce((a, x) => a + x.n, 0);
  feats.forEach(f => {
    const name = emdBase(f.properties.name);
    const row = cnt[key(f) + "|" + name] === 1 ? (by[key(f)] || {})[name] : null;
    if (row) sgHit[key(f)] = (sgHit[key(f)] || 0) + row.n;
    f._fire = row ? { n: row.n, dead: row.dead, inj: row.inj } : null;
    if (row) hit += row.n;
  });
  MS.emdUnlinked = Object.fromEntries(Object.keys(sgTot).map(kk => [kk, Math.max(0, Math.round(sgTot[kk] - (sgHit[kk] || 0)))]));
  const total = st.meta.n - (st.meta.unparsed || 0);
  MS.emdCover = total > 0 ? Math.min(1, hit / total) : 0;
  MS.emdBreaks = classBreaks(feats.filter(f => f._fire).map(f => f._fire.n));
}
function emdAt(lng, lat) {
  for (const f of MS.emdFeats || []) {
    const b = f._bb; if (lng < b[0] || lng > b[2] || lat < b[1] || lat > b[3]) continue;
    const polys = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    if (polys.some(p => pointInRing(lng, lat, p[0]) && !p.slice(1).some(ring => pointInRing(lng, lat, ring)))) return f;
  }
  return null;
}
async function emdInfoFor(lng, lat) {   // 건물 리포트용: 이 위치의 읍면동과 그 동네 화재 건수
  await ensureEmd(); if (!MS.emdFeats) return null;
  const f = emdAt(lng, lat); if (!f) return null;
  const sg = (MS.sggName || {})[String(f.properties.code).slice(0, 5)] || "";
  return { name: `${sg} ${f.properties.name}`.trim(), fire: f._fire, has: !!MS.emdStats, period: MS.emdStats && MS.emdStats.meta.period };
}
function emdTipHtml(f) {
  const sg = (MS.sggName || {})[String(f.properties.code).slice(0, 5)] || "", h = `<b>${esc(sg)} ${esc(f.properties.name)}</b>`, p = MS.emdStats && MS.emdStats.meta.period;
  if (!MS.emdStats) return h + "<br>2018년 읍면동 참고 경계 · 연결된 집계 파일 없음";
  if (!f._fire) { const un = (MS.emdUnlinked || {})[(SIDO_CODE[String(f.properties.code).slice(0, 2)] || "") + "|" + sg]; return h + `<br>이 동네 이름으로 연결된 기록 없음<br><span class='muted'>행정동·법정동 이름이 달라 못 찾았을 수 있습니다${un ? ` (이 시군구에서 동네를 못 찾은 기록 ${fmt(un)}건)` : ""}</span>`; }
  return h + `<br>화재 ${fmt(f._fire.n)}건 (${esc(p)}, 모든 종류)${f._fire.dead + f._fire.inj ? `<br>사망 ${f._fire.dead}명 · 부상 ${f._fire.inj}명` : ""}<br><span class='muted'>2018년 경계에 이름으로 연결한 참고 집계</span>`;
}
function refreshEmd() {
  const m = MS.map; if (!m) return;
  const z = m.getZoom(), want = z >= 12 && z < BLD_MIN_ZOOM + 3;
  if (!want) { if (MS.emdLayer) { m.removeLayer(MS.emdLayer); MS.emdLayer = null; MS.emdKey = ""; updateLegend(); } return; }
  if (!MS.emdFeats) { ensureEmd(); return; }
  const emdNote = () => { const t = $("#maptip"); if (t && MS.emdStats && MS.emdLayer) t.textContent = `읍면동 색 = 소방청 ${MS.emdStats.meta.period} 화재 건수(모든 종류) · 이름이 연결된 기록 ${Math.round((MS.emdCover || 0) * 100)}%`; };
  const b = m.getBounds(), w = b.getWest(), e = b.getEast(), so = b.getSouth(), n = b.getNorth();
  const vis = MS.emdFeats.filter(f => !(f._bb[2] < w || f._bb[0] > e || f._bb[3] < so || f._bb[1] > n));
  const key = z + ":" + vis.length + ":" + (vis[0] ? vis[0].properties.code : "");
  if (key === MS.emdKey || vis.length > 700) return;
  MS.emdKey = key;
  if (!MS.emdRenderer) MS.emdRenderer = L.canvas({ padding: 0.3 });
  if (MS.emdLayer) m.removeLayer(MS.emdLayer);
  MS.emdLayer = L.geoJSON(vis, { renderer: MS.emdRenderer, style: f => MS.emdStats && MS.emdBreaks ? Object.assign({}, EMD_STYLE, { fillOpacity: .55, fillColor: f._fire ? classColor(f._fire.n, MS.emdBreaks) : "#e3e8ec" }) : EMD_STYLE, smoothFactor: 1.2, onEachFeature: (f, l) => l.bindTooltip(() => emdTipHtml(f), { sticky: true }) }).addTo(m);
  emdNote(); updateLegend();
}
function sggRows() { return mapStats()?.rows ?? {}; }
function sggBreaksNow() { const [, fn, minN] = metricFn(); return classBreaks(Object.values(sggRows()).filter(r => r.n >= minN).map(fn)); }
function sggStyle(f) {
  const r = sggRows()[sggKey(f)], [, fn, minN] = metricFn();
  const key = statKey(MS.kind, MS.year) + MS.metric;
  if (!MS.sggBreaks || MS.sggBreaksFor !== key) { MS.sggBreaks = sggBreaksNow(); MS.sggBreaksFor = key; }
  return { color: "#4a5b69", weight: 1, fillOpacity: MS.map && MS.map.getZoom() >= 11 ? .5 : .8, fillColor: !r || r.n < minN || (MS.metric === "pop" && !r.pop) ? "#e3e8ec" : classColor(fn(r), MS.sggBreaks) };
}
function sggTip(f) {
  const r = sggRows()[sggKey(f)], p = f.properties, m = mapStats().meta;
  if (!r) return `<b>${esc(p.name)}</b><br>${esc(m.period)}년 ${esc(m.label)} 기록 없음`;
  return `<b>${esc(sggKey(f).replace("|", " "))}</b><br>${esc(m.period)}년 ${esc(m.label)} ${fmt(r.n)}건${r.pop ? ` (인구 10만 명당 ${(r.n / r.pop * 1e5).toFixed(1)}건)` : ""}<br>인명피해 ${pct(r.cas / r.n)}<br>${esc(m.big)} ${pct(r.big / r.n)}${r.n < 30 ? "<br><span class='muted'>30건 미만: 비율은 참고용</span>" : ""}`;
}
function focusKorea() { MS.sgg = null; markSido(null); if (MS.map) MS.map.flyTo([36.3, 127.8], 7); }

/* ---------- 확대하면 건물 하나하나 구분: 행정안전부 건물 도형(Esri Korea 공개 서비스) ---------- */
const ESRI_URL = "https://portal.esrikr.com/arcgis/rest/services/MOIS_KR_Buildings_v2/FeatureServer/0/query";
const ESRI_FIELDS = "objectid,building_id,building_name,buld_nm_dc,bdtyp_cd,gro_flo_co,und_flo_co,sig_cd,emd_cd,li_cd,street_name,house_number,lot_number";
const BLD_MIN_ZOOM = 16, BLD_PAGE = 1000, BLD_MAX_PAGES = 5;
const BLD_STYLE = { color: "#24718b", weight: 1.25, fillColor: "#57a3b6", fillOpacity: .16 };
const BLD_FIRE = { color: "#9c1c10", weight: 2, fillColor: "#ee5a24", fillOpacity: .72 };
const BLD_SEL = { color: "#0b2236", weight: 3.5, fillOpacity: .55 };
const SIG2 = { "11": "서울특별시", "26": "부산광역시", "27": "대구광역시", "28": "인천광역시", "29": "광주광역시", "30": "대전광역시", "31": "울산광역시", "36": "세종특별자치시", "41": "경기도", "42": "강원특별자치도", "51": "강원특별자치도", "43": "충청북도", "44": "충청남도", "45": "전북특별자치도", "52": "전북특별자치도", "46": "전라남도", "47": "경상북도", "48": "경상남도", "50": "제주특별자치도" };
const USE_GROUP = { "01": "단독주택", "02": "공동주택", "03": "제1종 근린생활시설", "04": "제2종 근린생활시설", "05": "문화 및 집회시설", "06": "판매 및 영업시설", "07": "의료시설", "08": "교육연구 및 복지시설", "09": "운동시설", "10": "업무시설", "11": "숙박시설", "12": "위락시설", "13": "공장", "14": "창고시설", "15": "위험물저장처리시설", "16": "자동차관련시설", "17": "동식물관련시설", "18": "분뇨·쓰레기처리시설", "19": "공공용시설" };
/* 화재 기록의 '장소'와 뜻이 분명히 같은 용도만 연결한다. 애매하면 연결하지 않고 전체 장소 기준으로 둔다. */
const PLACE_BY_PREFIX = { "01": "단독주택", "02": "공동주택", "06": "판매시설", "07": "의료시설", "09": "운동시설", "11": "숙박시설", "12": "위락시설", "13": "공장시설", "14": "창고시설", "16": "자동차시설", "17": "동식물시설" };
const PLACE_BY_CODE = { "08101": "학교", "08102": "학교", "08103": "학교", "08104": "학교", "08105": "학교", "08106": "학교", "08199": "학교", "08003": "연구,학원", "08004": "연구,학원", "08800": "노유자시설", "10101": "공공기관", "10102": "공공기관" };
function placeFrom(code) {
  const c = String(code || ""), p = PLACE_BY_CODE[c] || (c.startsWith("10") ? "일반업무" : PLACE_BY_PREFIX[c.slice(0, 2)]);
  return p && META.places.includes(p) ? p : null;
}
function initBuildings() {
  MS.bldLayer = L.layerGroup().addTo(MS.map);
  MS.bldRenderer = L.canvas({ padding: 0.15 });
  MS.bldFeatures = []; MS.bldSeq = 0; MS.sel = null;
  MS.map.on("movestart", () => { MS.bldSeq++; if (MS.bldAbort) MS.bldAbort.abort(); });
  MS.map.on("zoomend", syncOverview);
  MS.map.on("moveend zoomend", () => { setTimeout(repaintVectors, 0); refreshEmd(); saveState(); });
  MS.map.on("zoomstart movestart", closeTips);
  MS.map.on("moveend", () => { clearTimeout(MS.bldTimer); MS.bldTimer = setTimeout(refreshBuildings, 150); });
  fetch("/api/fire-buildings").then(r => r.json()).then(j => { MS.fire = { ids: new Set((j.ids || []).map(String)), pts: j.pts || [], n: j.n || 0, exists: !!j.exists }; refreshBuildings(); }).catch(() => { MS.fire = { ids: new Set(), pts: [], n: 0, exists: false }; });
}
/* 확대·축소·이동 뒤 색칠 면을 현재 배율로 다시 그린다(층을 켜고 끄는 시점과 Leaflet의 SVG 갱신이 어긋나 그림이 크게 남는 문제 방지). */
function repaintVectors() {
  const m = MS.map; if (!m) return;
  const lays = [...MS.layers, MS.sggLayer].filter(l => l && l.eachLayer && m.hasLayer(l)), seen = new Set();
  lays.forEach(l => l.eachLayer(p => { const r = p._renderer; if (r && !seen.has(r)) { seen.add(r); if (r._update) r._update(); } }));
  lays.forEach(l => l.eachLayer(p => { if (p._project) p._project(); if (p._update) p._update(); }));
}
/* 시도 색칠 전체 보기는 10단계 이하에서만 보이게 한다(확대하면 지도 위에 건물이 보이도록). */
function closeTips() {   // 마우스가 올라간 채로 레이어가 바뀌면 말풍선이 남는 문제를 막는다
  if (!MS.map) return;
  try { MS.map.eachLayer(l => { if (l.closeTooltip) l.closeTooltip(); }); const p = MS.map.getPane("tooltipPane"); if (p) p.innerHTML = ""; } catch (e) { /* 무시 */ }
}
function syncOverview() { try { syncOverviewNow(); } catch (e) { console.error("syncOverview", e); } }
function syncOverviewNow() {
  if (!MS.map) return;
  const z = MS.map.getZoom(), want = z <= 8, wantSgg = z >= 9 && z < BLD_MIN_ZOOM;
  MS.layers.forEach(l => { const on = MS.map.hasLayer(l); if (want && !on) l.addTo(MS.map); if (!want && on) MS.map.removeLayer(l); });
  MS.overviewOn = want;
  if (wantSgg && !MS.sggLayer) ensureSgg();
  if (MS.sggLayer) {
    const on = MS.map.hasLayer(MS.sggLayer);
    if (wantSgg && !on) { MS.sggLayer.addTo(MS.map); MS.sggLayer.bringToBack(); }
    if (!wantSgg && on) MS.map.removeLayer(MS.sggLayer);
  }
  const lbl = z >= 9 && MS.labelLayer; if (lbl && !MS.map.hasLayer(MS.labelLayer)) MS.labelLayer.addTo(MS.map); if (!lbl && MS.labelLayer && MS.map.hasLayer(MS.labelLayer)) MS.map.removeLayer(MS.labelLayer);
  if (MS.sggLayer && wantSgg && MS.sggOp !== (z >= 11)) { MS.sggOp = z >= 11; MS.sggLayer.setStyle(sggStyle); }
  if (MS.statsErr) { const t = $("#maptip"); if (t) t.textContent = MS.statsErr; }
  if (wantSgg && MS.sggErr && !MS.sggLayer) { const t = $("#maptip"); if (t) t.textContent = "시군구 경계를 불러오지 못했습니다: " + MS.sggErr; }
  MS.sggActive = wantSgg; if (mapStats()) { if (wantSgg) { MS.sggBreaks = sggBreaksNow(); MS.sggBreaksFor = statKey(MS.kind, MS.year) + MS.metric; } updateLegend(); }
}
async function esriPage(bbox, offset, signal) {
  const qs = new URLSearchParams({ where: "1=1", f: "geojson", geometryType: "esriGeometryEnvelope", geometry: bbox, inSR: "4326", outSR: "4326", spatialRel: "esriSpatialRelIntersects", outFields: ESRI_FIELDS, orderByFields: "objectid ASC", geometryPrecision: "6", resultRecordCount: String(BLD_PAGE), resultOffset: String(offset) });
  try {
    const r = await fetch(ESRI_URL + "?" + qs, { signal });
    if (!r.ok) throw new Error("esri " + r.status);
    return await r.json();
  } catch (e) {
    if (signal.aborted) throw e;
    const r = await fetch("/api/esri-buildings?bbox=" + encodeURIComponent(bbox) + "&offset=" + offset, { signal });   // 브라우저 직접 조회가 막히면 이 PC의 서버를 거쳐 조회
    return await r.json();
  }
}
function ringsOf(f) { const g = f.geometry; return g.type === "Polygon" ? [g.coordinates[0]] : g.coordinates.map(p => p[0]); }
function pointInRing(x, y, ring) { let ins = false; for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) { const [xi, yi] = ring[i], [xj, yj] = ring[j]; if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) ins = !ins; } return ins; }
function isFireBuilding(f) {
  const F = MS.fire; if (!F || !F.n) return false;
  if (F.ids.has(String(f.properties.building_id))) return true;
  if (!F.pts.length) return false;
  const rings = ringsOf(f);
  return F.pts.some(([la, lo]) => rings.some(r => pointInRing(lo, la, r)));
}
function centroidOf(f) { if (f._c) return f._c; const r = ringsOf(f)[0]; let x = 0, y = 0; r.forEach(c => { x += c[0]; y += c[1]; }); return (f._c = [x / r.length, y / r.length]); }
function metersBetween(a, b) { const k = 111320; return Math.hypot((a[0] - b[0]) * k * Math.cos(a[1] * Math.PI / 180), (a[1] - b[1]) * k); }
async function refreshBuildings() {
  const map = MS.map; if (!map) return;
  syncOverview();
  const seq = ++MS.bldSeq; if (MS.bldAbort) MS.bldAbort.abort();
  MS.bldLayer.clearLayers(); MS.bldFeatures = []; MS.sel = null;
  const tip = $("#maptip"), z = map.getZoom();
  if (z < BLD_MIN_ZOOM) { tip.textContent = modeTip() + (z <= 10 ? "" : " · 지도를 더 확대하면 건물이 표시됩니다 (16단계 이상)"); return; }
  const b = map.getBounds(), bbox = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map(n => n.toFixed(6)).join(",");
  const ctl = new AbortController(); MS.bldAbort = ctl;
  const timer = setTimeout(() => ctl.abort(), 30000);
  let total = 0, fires = 0;
  const legend = () => `<span class="lg"><i style="background:#57a3b6"></i>건물<i style="background:#ee5a24"></i>화재 기록 연결 건물</span>` + (MS.fire && MS.fire.n ? "" : `<div class="small muted">화재 기록에는 건물 주소·좌표가 없어, 화재 건물 색 구분은 연결 파일(data/fire_buildings.csv)이 있을 때만 켜집니다.</div>`);
  try {
    for (let off = 0, page = 0; page < BLD_MAX_PAGES; page++) {
      tip.innerHTML = total ? `건물 ${fmt(total)}개 표시 · 추가 조회 중…` : "화면 안 건물 도형 조회 중…";
      const fc = await esriPage(bbox, off, ctl.signal);
      if (seq !== MS.bldSeq) return;
      if (!Array.isArray(fc.features)) throw new Error("건물 응답 없음");
      fc.features.forEach(f => {
        const fire = isFireBuilding(f); if (fire) fires++;
        const layer = L.geoJSON(f, { style: fire ? BLD_FIRE : BLD_STYLE, renderer: MS.bldRenderer, onEachFeature: (_, l) => l.on("click", ev => { L.DomEvent.stopPropagation(ev); onBuilding(f, l, fire); }) });
        layer.addTo(MS.bldLayer); f._fire = fire; f._layer = layer; MS.bldFeatures.push(f);
      });
      total += fc.features.length; off += fc.features.length;
      if (!fc.features.length || !(fc.exceededTransferLimit || (fc.properties && fc.properties.exceededTransferLimit) || fc.features.length === BLD_PAGE)) break;
    }
    if (seq !== MS.bldSeq) return;
    const more = total >= BLD_PAGE * BLD_MAX_PAGES ? " (밀집 지역이라 일부만 표시 · 더 확대하면 모두 보입니다)" : "";
    tip.innerHTML = total ? `현재 화면 건물 ${fmt(total)}개${more} · 건물을 눌러 리포트 보기${fires ? ` · 화재 기록 연결 ${fmt(fires)}동` : ""}<br>${legend()}` : "이 범위에서 조회된 건물이 없습니다";
  } catch (e) {
    if (seq !== MS.bldSeq) return;
    tip.textContent = "건물 조회에 실패했습니다. 인터넷 연결을 확인하고 지도를 살짝 움직여 다시 시도하세요.";
  } finally { clearTimeout(timer); }
}
function buildingAddress(p) {
  const sido = SIG2[String(p.sig_cd || "").slice(0, 2)] || "";
  const road = p.street_name ? `${p.street_name} ${p.house_number || ""}`.trim() : (p.lot_number ? `${p.lot_number}번지` : "");
  return { sido, road, text: [sido, road].filter(Boolean).join(" ") || "주소 정보 없음" };
}
async function onBuilding(f, layer, fire) {
  if (MS.sel) { MS.sel.layer.setStyle(MS.sel.fire ? BLD_FIRE : BLD_STYLE); }
  layer.setStyle(Object.assign({}, fire ? BLD_FIRE : BLD_STYLE, BLD_SEL)); layer.bringToFront && layer.bringToFront();
  MS.sel = { layer, fire };
  const p = f.properties, ad = buildingAddress(p), c = centroidOf(f);
  const nb = MS.bldFeatures.filter(g => g !== f && metersBetween(c, centroidOf(g)) <= 30).length;
  const dens = nb >= 8 ? "높음" : nb >= 3 ? "보통" : "낮음";
  const use = USE_GROUP[String(p.bdtyp_cd || "").slice(0, 2)] || "용도 미상", place = placeFrom(p.bdtyp_cd);
  const fl = `지상 ${p.gro_flo_co ?? "-"}층${p.und_flo_co ? ` · 지하 ${p.und_flo_co}층` : ""}`;
  const name = p.building_name || p.buld_nm_dc || "";
  const head = `<div class="sec"><div class="muted small">선택 건물 주소</div><div id="bAddr" style="font-size:19.5px;font-weight:800;line-height:1.35">${esc(ad.text)}</div>
    ${name ? `<div class="small">${esc(name)}</div>` : ""}
    <table style="margin-top:6px"><tr><td>용도(행안부 분류)</td><td class="n">${esc(use)}</td></tr><tr><td>층수</td><td class="n">${esc(fl)}</td></tr>
    <tr><td>30m 안 이웃 건물</td><td class="n">${nb}개 → 밀집도 ${dens} <span class="muted small">(화면에 불러온 건물 기준)</span></td></tr>
    <tr><td>화재 기록 연결</td><td class="n">${fire ? tag("이 건물에 연결된 화재 기록 있음", "t-bad") : tag(MS.fire && MS.fire.n ? "연결 파일에는 기록 없음" : "이 건물의 이력은 확인 불가", "t-gray")}</td></tr></table>
    <div class="small muted" style="margin-top:4px">${place ? `용도를 화재 기록의 '${esc(place)}'와 같다고 보고 아래 통계를 냅니다.` : "화재 기록의 장소 분류와 뜻이 분명히 맞는 용도가 아니어서 장소 조건 없이 계산합니다."} ${fire ? "" : (MS.fire && MS.fire.n ? "연결 파일에 없다고 해서 불이 난 적이 없다는 뜻은 아닙니다. " : "화재 기록이 건물별로 공개되지 않아 이 건물에서 불이 났는지는 알 수 없습니다. ")}아래 통계는 이 건물의 실제 이력이 아니라 비슷한 조건의 과거 화재 기록입니다.</div></div>`;
  const pane = $("#reportPane"); pane.hidden = false; $(".mapkind")?.classList.add("collapsed");
  pane.innerHTML = head + `<div class="muted small">리포트 계산 중…</div>`;
  const q = {}; if (place) q.place = place; q.density = dens; if (p.gro_flo_co) q.floors = p.gro_flo_co;
  const [r, rg, em] = await Promise.all([api("/api/report", q), regionGradeFor(c[0], c[1]).catch(() => null), emdInfoFor(c[0], c[1]).catch(() => null)]);
  showReport(r, head, rg, em);
  enrichAddress(c, ad);
}
async function enrichAddress(c, ad) {   // 시군구·읍면동 이름은 OpenStreetMap 역지오코딩으로 보충(실패해도 기본 주소는 유지)
  try {
    const j = await (await fetch(`https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=16&accept-language=ko&lat=${c[1]}&lon=${c[0]}`)).json();
    const a = j.address || {}, area = [a.city || a.county, a.city_district, a.borough, a.suburb || a.town, a.village || a.quarter || a.neighbourhood].filter((x, i, arr) => x && arr.indexOf(x) === i).join(" ");
    const el = $("#bAddr"); if (el && area) el.textContent = [ad.sido, area, ad.road].filter(Boolean).join(" ");
  } catch (e) { /* 기본 주소 유지 */ }
}

/* ---------- 건물 리포트 ---------- */
function reportForm() {
  return `<details><summary><b>건물 조건 리포트</b> <span class="muted small">눌러서 펼치기</span></summary>
  <div class="small muted" style="margin:6px 0">지도에서 건물을 누르는 대신, <b>아는 조건을 직접 골라</b> 점검 우선순위를 계산하는 창입니다. 모르는 항목은 「선택 안 함」·「모름」으로 두세요. 고른 조건과 비슷한 과거 화재 기록을 근거로 보여 드립니다.</div>
  <div class="fgrid" style="margin-top:8px" id="rf">
    <label class="f">장소(용도)<select name="place"><option value="">선택 안 함</option>${META.places.map(p => `<option>${esc(p)}</option>`).join("")}</select></label>
    <label class="f">건물 구조<select name="struct"><option value="">선택 안 함</option>${META.structs.map(p => `<option>${esc(p)}</option>`).join("")}</select></label>
    <label class="f">시간대<select name="timeband"><option value="">선택 안 함</option>${["심야(00-06)", "오전(06-12)", "오후(12-18)", "저녁(18-24)"].map(p => `<option>${p}</option>`).join("")}</select></label>
    <label class="f">계절<select name="season"><option value="">선택 안 함</option>${["봄", "여름", "가을", "겨울"].map(p => `<option>${p}</option>`).join("")}</select></label>
    <label class="f">발화 층<select name="floor"><option value="">선택 안 함</option>${["층:지하", "층:1층", "층:2~5층", "층:6층이상"].map(p => `<option value="${p.slice(2)}">${p.slice(2)}</option>`).join("")}</select></label>
    <label class="f">기상<select name="weather"><option value="">보통</option><option value="humid">건조(습도 35% 미만)</option><option value="wind">강풍(9m/s 이상)</option><option value="both">건조 + 강풍</option></select></label>
    <label class="f">사용승인 연도<input name="approval_year" type="number" min="1900" max="2026" placeholder="예: 1995"></label>
    <label class="f">인접 건물 밀집도<select name="density"><option value="">모름</option><option>낮음</option><option>보통</option><option>높음</option></select></label>
    <label class="f">화기 취급 업소<select name="fire_use"><option value="">모름</option><option>예</option><option>아니오</option></select></label>
    <label class="f">스프링클러·소화전<select name="equipment"><option value="">모름</option><option>모두 있음</option><option>일부</option><option>없음</option></select></label>
  </div><div style="margin-top:10px;display:flex;gap:8px"><button class="primary" id="rbtn">리포트 보기</button><button class="btn" id="rreset" type="button">초기화</button></div></details>`;
}
function bindReportForm() {
  const btn = $("#rbtn"); if (!btn) return;
  btn.onclick = async () => {
    const p = {};
    $$("#rf select, #rf input").forEach(el => { if (el.value) p[el.name] = el.value; });
    if (p.weather) { if (p.weather === "humid" || p.weather === "both") p.humid = "건조"; if (p.weather === "wind" || p.weather === "both") p.wind = "강풍"; delete p.weather; }
    btn.textContent = "계산 중…";
    const r = await api("/api/report", p);
    btn.textContent = "리포트 보기";
    showReport(r);
  };
  $("#rreset").onclick = () => $$("#rf select, #rf input").forEach(el => el.value = "");
}
/* ---------- 시군구 패널 · 화면 공유 링크 · 발표 모드 ---------- */
function shareBar() {
  return `<div class="sharebar noprint"><button class="btn" onclick="copyViewLink(this)">이 화면 링크 복사</button><button class="btn" onclick="printSide()">이 지역 인쇄</button></div>
  <div class="small muted noprint" style="margin:-2px 0 6px">링크는 이 사이트를 켜 둔 PC에서 열립니다.</div>`;
}
function stateHash() {
  const m = MS.map, c = m.getCenter(), p = new URLSearchParams({ k: MS.kind, m: MS.metric, y: MS.year, z: m.getZoom(), c: c.lat.toFixed(4) + "," + c.lng.toFixed(4) });
  if (MS.sgg) p.set("g", MS.sgg); else if (MS.sido) p.set("s", MS.sido);
  return "#" + p;
}
function saveState() { if (location.pathname !== "/" || !MS.map) return; try { history.replaceState(history.state, "", "/" + stateHash()); } catch (e) { /* 저장 실패는 무시 */ } }
function copyViewLink(btn) {
  const url = location.origin + "/" + stateHash(), done = () => { const t = btn.textContent; btn.textContent = "복사했습니다 ✓"; setTimeout(() => { btn.textContent = t; }, 1600); };
  if (navigator.clipboard && navigator.clipboard.writeText) navigator.clipboard.writeText(url).then(done, () => prompt("아래 주소를 복사하세요", url)); else prompt("아래 주소를 복사하세요", url);
}
function printSide() { document.body.classList.add("printing-side"); window.print(); setTimeout(() => document.body.classList.remove("printing-side"), 600); }
function readStartState() {   // 주소의 #k=…&m=… 를 읽어 처음 화면을 복원한다
  if (location.pathname !== "/" || !location.hash.startsWith("#k=")) return null;
  const p = new URLSearchParams(location.hash.slice(1)), st = {};
  if (KIND_LABEL[p.get("k")]) MS.kind = p.get("k");
  if (METRICS[p.get("m")]) MS.metric = p.get("m");
  if (META.years.includes(+p.get("y"))) MS.year = +p.get("y");
  const c = (p.get("c") || "").split(",").map(Number), z = +p.get("z");
  if (c.length === 2 && c.every(isFinite) && z >= 5 && z <= 19) st.view = { c, z };
  st.g = p.get("g") || null; st.s = p.get("s") || null;
  return st;
}
async function restoreSelection(st) {
  if (!st) return;
  if (st.g) { const f = await findSgg(st.g); if (f) { await showSgg(f, { fit: !st.view }); } }
  else if (st.s) await selectSido(st.s);
  if (st.view && MS.map) MS.map.setView(st.view.c, st.view.z, { animate: false });
}
async function findSgg(key) { const geo = await getSggGeo(); return geo ? geo.features.find(f => sggKey(f) === key) || null : null; }
async function showSgg(f, opt = {}) {
  closeTips();
  const key = sggKey(f), [sd, gn] = key.split("|");
  MS.sgg = key; MS.sido = sd; markSido(sd);
  const [b, w, n, gm] = await Promise.all([loadKind("building"), loadKind("wild"), loadKind("natural"), ensureGradeMap()]);
  const rb = b.rows[key], rw = w.rows[key], rn = n.rows[key], g = gm[historicalSggKey(f)];
  const active = { building: rb, wild: rw, natural: rn }[MS.kind];
  const line = (label, r) => `<tr><td>${label}</td><td class="n">${r ? fmt(r.n) + "건" : "-"}</td><td class="n">${r ? pct(r.cas / r.n) : "-"}</td><td class="n">${r ? pct(r.big / r.n) : "-"}</td></tr>`;
  const grade = g ? `<div class="gradebox"><span class="gb g${g.grade}">${g.grade}등급</span><div><b>${GRADE_LABEL[g.grade]}</b> <span class="muted small">지역 화재 등급(추정) · 1=양호, 5=취약</span><div class="small muted">인구 10만 명당 건수는 전국 ${g.total}개 시군구 중 ${g.rateRank}위(많은 순)입니다. 소방 공식 등급이 아니라 연구팀의 추정이며, 건물 하나가 아니라 동네 평균입니다.</div></div></div>` : `<div class="small muted">${MS.statsErr ? esc(MS.statsErr) : "이 시군구는 건축·구조물 화재 기록이 없어 등급을 매기지 못했습니다."}</div>`;
  const box = document.createElement("div");
  box.innerHTML = `<button class="btn" id="backAll">‹ 전국 보기</button>
  <div class="eyebrow" style="margin-top:10px">${esc(sd)}</div><h2 style="margin:2px 0 8px">${esc(gn)}</h2>
  <div class="hero-card"><div class="muted small" style="color:#cfe0ee">${MS.year}년 ${esc(mapStats().meta.label)}</div><div class="big">${active ? fmt(active.n) : "-"}<small style="font-size:18px"> 건</small></div>
   <div class="row"><span>인구 ${active?.pop ? fmt(active.pop) + "명" : "-"}</span><span>10만 명당 ${active?.pop ? (active.n / active.pop * 1e5).toFixed(1) : "-"}건</span></div></div>
  ${grade}
  ${shareBar()}
  <b>${MS.year}년 화재 종류별 비교</b>
  <table class="small"><tr><th>종류</th><th class="n">건수</th><th class="n">인명피해</th><th class="n">크게 번진 비율</th></tr>${line("건축·구조물", rb)}${line("산불(임야)", rw)}${line("자연적 요인", rn)}</table>
  <div class="small muted">인명피해는 사망·부상이 있었던 화재의 비율, 크게 번진 비율은 건축·구조물은 소실 100㎡ 이상, 산불·자연 요인은 진화 60분 이상입니다. 건수가 30건 미만이면 비율은 참고용입니다.</div>
  <b style="display:block;margin-top:10px">더 알아보기</b>
  <ul class="rank linklist"><li><a href="/info#wild" data-link><span class="nm">산불·자연발생 화재 자료</span><span class="muted">›</span></a></li><li><a href="/info#fac" data-link><span class="nm">시설별 화재 여건</span><span class="muted">›</span></a></li><li><a href="/info#rec" data-link><span class="nm">연구 기록 · 분석 방법</span><span class="muted">›</span></a></li></ul>
  <div class="small muted" style="margin-top:8px">지도를 16단계 이상 확대해 건물을 누르면 그 건물의 점검 리포트가 열립니다.</div>`;
  const side = $("#side"); side.innerHTML = ""; side.scrollTop = 0; side.appendChild(box);
  $("#backAll").onclick = async () => { MS.sido = null; MS.sgg = null; await sideHome(); focusKorea(); saveState(); };
  if (opt.fit !== false && MS.map) { const lb = L.geoJSON(f).getBounds(); MS.map.fitBounds(lb, { maxZoom: 12, animate: false }); }
  saveState();
}
/* 발표 모드: 전국 → 색칠 기준 바꾸기 → 시도 → 시군구 → 건물 순서로 한 단계씩 넘긴다 */
async function presSteps() {
  const b = await loadKind("building"), rows = Object.entries(b.rows);
  const bySido = {}; rows.forEach(([k, r]) => { const sd = k.split("|")[0]; bySido[sd] = (bySido[sd] || 0) + r.n; });
  const top = Object.entries(bySido).sort((x, y) => y[1] - x[1])[0][0];
  const topG = rows.filter(([k]) => k.startsWith(top + "|")).sort((x, y) => y[1].n - x[1].n)[0][0];
  return [
    { kind: "building", metric: "n", act: "home", text: "전국 시도별 건축·구조물 화재 건수입니다. 색이 진할수록 불이 많이 났습니다. 다만 인구가 많은 곳이 많아 보이는 것이 당연합니다." },
    { kind: "building", metric: "pop", act: "home", text: "선택한 해의 인구 10만 명당 건수로 바꾸면 순위가 달라집니다. 인구 기준은 2025년 12월 주민등록 인구입니다." },
    { kind: "building", metric: "cas", act: "home", text: "인명피해 비율입니다. 불이 난 건 중 사망·부상이 있었던 비율로, 건수와는 다른 지역이 두드러집니다." },
    { kind: "building", metric: "big", act: "home", text: "크게 번진 화재(소실 100㎡ 이상)의 비율입니다." },
    { kind: "building", metric: "n", act: "sido", sido: top, text: `화재 건수가 가장 많은 시도는 ${top}입니다. 왼쪽에서 시군구별 건수, 장소와 원인 분포를 볼 수 있습니다.` },
    { kind: "building", metric: "pop", act: "sgg", key: topG, text: `시군구 화면 예시: ${topG.replace("|", " ")}입니다. 이 단계에서는 지역 화재 등급(추정)과 화재 종류별 비교가 나옵니다.` },
    { kind: "building", metric: "pop", act: "zoom", key: topG, text: "더 확대하면 읍면동 경계가 나오고, 16단계 이상에서는 건물이 보입니다. 건물을 눌러 점검 우선순위 리포트를 확인해 보세요." }
  ];
}
async function presStart() {
  if (MS.pres) return;
  const steps = await presSteps(); MS.pres = { steps, i: 0 };
  const bar = document.createElement("div"); bar.className = "presbar"; bar.id = "presbar";
  bar.innerHTML = `<div class="pt" id="ptext"></div><div class="pb"><span id="pcount" class="muted small"></span><span><button class="btn" id="pprev">‹ 이전</button> <button class="primary" id="pnext">다음 ›</button> <button class="btn" id="pend">종료</button></span></div>`;
  $(".mapbox").appendChild(bar); L.DomEvent.disableClickPropagation(bar);
  $("#pprev").onclick = () => presGo(MS.pres.i - 1); $("#pnext").onclick = () => presGo(MS.pres.i + 1); $("#pend").onclick = presEnd;
  presGo(0);
}
function presEnd() { MS.pres = null; const b = $("#presbar"); if (b) b.remove(); }
async function presGo(i) {
  const P = MS.pres; if (!P || i < 0 || i >= P.steps.length || P.busy) return; P.busy = true;
  try {
    const st = P.steps[i]; P.i = i;
    if (st.kind !== MS.kind || st.metric !== MS.metric) { MS.kind = st.kind; MS.metric = st.metric; const mk = $("#mk"), mm = $("#mm"); if (mk) mk.value = MS.kind; if (mm) mm.value = MS.metric; await applyMode(); }
    if (st.act === "home") { MS.sido = null; MS.sgg = null; await sideHome(); focusKorea(); }
    else if (st.act === "sido") { await selectSido(st.sido); }
    else if (st.act === "sgg" || st.act === "zoom") { const f = await findSgg(st.key); if (f) { await showSgg(f, { fit: st.act === "sgg" }); if (st.act === "zoom") { const c = L.geoJSON(f).getBounds().getCenter(); MS.map.setView(c, 15, { animate: false }); } } }
    $("#ptext").textContent = st.text; $("#pcount").textContent = `${i + 1} / ${P.steps.length}`;
    $("#pprev").disabled = i === 0; $("#pnext").disabled = i === P.steps.length - 1;
    saveState();
  } finally { P.busy = false; }
}
const CLS_COL = { A: "#0e5e55", B: "#ee7a35", C: "#24718b", E: "#8a6bbf", K: "#c8664a" };
function donut(cls) {
  const tot = cls.reduce((a, c) => a + c.n, 0) || 1, R = 70, r = 42, cx = 80, cy = 80; let a0 = -Math.PI / 2, out = "";
  cls.filter(c => c.n > 0).forEach(c => {
    const ang = c.n / tot * Math.PI * 2, a1 = a0 + Math.min(ang, Math.PI * 2 - 1e-4), big = ang > Math.PI ? 1 : 0, col = CLS_COL[c.letter];
    const P = (rad, a) => `${(cx + rad * Math.cos(a)).toFixed(2)} ${(cy + rad * Math.sin(a)).toFixed(2)}`;
    out += `<path d="M${P(R, a0)} A${R} ${R} 0 ${big} 1 ${P(R, a1)} L${P(r, a1)} A${r} ${r} 0 ${big} 0 ${P(r, a0)}Z" fill="${col}"><title>${c.name} ${(c.n / tot * 100).toFixed(1)}% (${c.n}건)</title></path>`;
    if (c.n / tot > 0.05) { const m = (a0 + a1) / 2; out += `<text x="${(cx + (R + r) / 2 * Math.cos(m)).toFixed(1)}" y="${(cy + (R + r) / 2 * Math.sin(m) + 4).toFixed(1)}" text-anchor="middle" font-size="12" font-weight="800" fill="#fff">${c.letter}</text>`; }
    a0 += ang;
  });
  return `<svg viewBox="0 0 160 160" width="190" height="190" role="img" aria-label="화재 급수별 비중">${out}</svg>`;
}
const SCALE_COL = ["#7fb7a6", "#ee9d5b", "#c0392b"];
function mixBlock(r) {
  const m = r.mix; if (!m) return "";
  const top = [...m.classes].sort((a, b) => b.share - a.share);
  return `<div class="sec"><h3>어떤 급수의 화재가 많았나 <span class="muted small">${esc(r.mix_scope)} · ${fmt(m.n)}건</span></h3>
   <div style="display:flex;gap:14px;flex-wrap:wrap;align-items:center">${donut(m.classes)}
    <div style="flex:1;min-width:230px"><table><tr><th>급수</th><th class="n">비중</th><th class="n">인명피해</th><th>규모 구성(소·중·대)</th></tr>${top.map(c => `<tr><td><b style="display:inline-block;width:18px;height:18px;border-radius:4px;background:${CLS_COL[c.letter]};color:#fff;text-align:center;font-size:12.5px;line-height:18px">${c.letter}</b> ${esc(c.name.replace(/^.급/, "").replace(/[()]/g, ""))}</td><td class="n">${pct(c.share)}</td><td class="n">${c.casualty_rate == null ? "-" : pct(c.casualty_rate)}</td><td><div class="sbar" style="height:10px;min-width:90px">${c.scale.map((x, i) => `<i title="${["소", "중", "대"][i]}규모 ${pct(x)}" style="width:${x * 100}%;background:${SCALE_COL[i]}"></i>`).join("")}</div><div class="small muted">대규모 ${pct(c.big_rate)}</div></td></tr>`).join("")}</table></div></div>
   <div class="small muted">급수는 처음 불이 붙은 물질로 나눈 연구팀 기준입니다(A 일반 가연물, B 유류·위험물, C 전기·전자, E 가스, K 식품·식용유). 자료에 금속(D급)에 해당하는 착화물이 없어 만들지 않았고, 착화물이 미상·기타인 화재 ${pct(m.unclassified_share)}는 급수 없이 제외했습니다. 비중은 과거 화재 중 몫이며 이 건물에서 그 화재가 날 확률이 아닙니다.</div>
   <h4 style="margin:10px 0 4px">화재 규모 구성 <span class="muted small">소실면적 기준 · 전체 ${fmt(m.n)}건</span></h4>
   <div class="sbar">${m.scale.map((x, i) => `<i title="${x.name} ${pct(x.share)}" style="width:${x.share * 100}%;background:${SCALE_COL[i]}"></i>`).join("")}</div>
   <div class="legend">${m.scale.map((x, i) => `<span><b style="background:${SCALE_COL[i]}"></b>${x.name}(${x.desc}) ${pct(x.share)} <span class="muted">(${pct(x.lo)}~${pct(x.hi)})</span></span>`).join("")}</div></div>`;
}
/* 지역 화재 등급(추정): 공식 등급 자료가 없어 연구팀이 같은 소방 기록으로 직접 계산한다.
   전국 시군구를 ①인구 10만 명당 연평균 화재 건수(50%) ②인명피해 비율(25%) ③큰 규모 비율(25%)의 순위로 합쳐 5등분한다.
   표본이 작은 시군구는 전국 평균 쪽으로 보정(건수 30건 분량)해 우연히 높아 보이는 것을 줄인다. 1등급=양호, 5등급=취약. */
const GRADE_LABEL = ["", "양호", "다소 양호", "보통", "다소 취약", "취약"];
async function ensureGradeMap() {
  const k = await loadKind("building", null);
  if (MS.gradeMap && MS.gradeFor === k) return MS.gradeMap;
  const ent = Object.entries(k.rows).filter(([, r]) => r.pop > 0 && r.n > 0), yrs = k.meta.years;
  if (!ent.length) return (MS.gradeMap = {});
  const N = ent.reduce((a, [, r]) => a + r.n, 0), p0c = ent.reduce((a, [, r]) => a + r.cas, 0) / N, p0b = ent.reduce((a, [, r]) => a + r.big, 0) / N, K = 30;
  const rows = ent.map(([key2, r]) => ({ key: key2, n: r.n, rate: r.n / yrs / r.pop * 1e5, cas: (r.cas + K * p0c) / (r.n + K), big: (r.big + K * p0b) / (r.n + K) }));
  const pr = fld => { const v = rows.map(x => x[fld]).sort((a, b) => a - b); return x => (v.filter(y => y < x).length + 0.5 * v.filter(y => y === x).length) / v.length; };
  const a2 = pr("rate"), b2 = pr("cas"), c2 = pr("big");
  rows.forEach(x => { x.score = .5 * a2(x.rate) + .25 * b2(x.cas) + .25 * c2(x.big); });
  const sc = rows.map(x => x.score).sort((p, q) => p - q);
  [...rows].sort((p, q) => q.rate - p.rate).forEach((x, i) => { x.rateRank = i + 1; });
  MS.gradeFor = k;
  return (MS.gradeMap = Object.fromEntries(rows.map(x => { const q = sc.filter(y => y < x.score).length / sc.length; return [x.key, Object.assign(x, { grade: Math.min(5, Math.floor(q * 5) + 1), total: rows.length })]; })));
}
async function regionGradeFor(lng, lat) {
  const geo = await getSggGeo(); if (!geo) return null;
  MS.sggGeoSync = geo;
  const f = sggAt(lng, lat); if (!f) return null;
  const key = sggKey(f), gm = await ensureGradeMap(), k = MS.kstats[statKey("building", null)], g = gm[historicalSggKey(f)];
  return g ? Object.assign({ name: key.replace("|", " "), years: k.meta.years }, g) : { name: key.replace("|", " "), none: true };
}
function gradeRow(rg) {
  const head = "② 지역 화재 등급(추정)";
  if (rg === undefined) return `<tr><td>${head}</td><td>${tag("건물 선택 필요", "t-gray")}</td><td class="small muted">지도에서 건물을 직접 선택하면, 그 건물이 있는 시군구의 등급이 계산됩니다.</td></tr>`;
  if (!rg) return `<tr><td>${head}</td><td>${tag("확인 불가", "t-gray")}</td><td class="small muted">이 위치가 어느 시군구인지 알아내지 못했습니다.${MS.sggErr ? ` (경계 자료 오류: ${esc(MS.sggErr)})` : ""}</td></tr>`;
  if (rg.none) return `<tr><td>${head}</td><td>${tag("기록 없음", "t-gray")}</td><td class="small muted">${esc(rg.name)}의 건축·구조물 화재 기록이 없어 등급을 매기지 못했습니다.${MS.statsErr ? " (" + esc(MS.statsErr) + ")" : ""}</td></tr>`;
  const cls = rg.grade >= 4 ? "t-bad" : rg.grade <= 2 ? "t-ok" : "t-blue";
  return `<tr><td>${head}</td><td>${tag(`${rg.grade}등급 · ${GRADE_LABEL[rg.grade]}`, cls)}</td><td class="small muted"><b>${esc(rg.name)}</b> — 전국 ${rg.total}개 시군구 중 화재 발생·피해가 ${rg.grade <= 2 ? "적은" : rg.grade >= 4 ? "많은" : "중간인"} 편입니다(인구 10만 명당 연 ${rg.rate.toFixed(1)}건, 인명피해 ${pct(rg.cas)}, 큰 규모 ${pct(rg.big)}). 1등급=양호, 5등급=취약. 소방 공식 등급이 아니라 연구팀이 같은 기록으로 계산한 추정치이며, 건물 하나의 위험이 아니라 <b>동네 평균</b>입니다.</td></tr>`;
}
function emdRow(em) {
  const head = "④ 이 동네의 화재 기록";
  if (em === undefined) return "";
  if (!em) return `<tr><td>${head}</td><td>${tag("확인 불가", "t-gray")}</td><td class="small muted">이 위치의 읍면동을 알아내지 못했습니다.</td></tr>`;
  if (!em.has) return `<tr><td>${head}</td><td>${tag("자료 없음", "t-gray")}</td><td class="small muted"><b>${esc(em.name)}</b> — 설정 화면에서 읍면동 화재 자료를 받으면 이 동네의 건수가 표시됩니다.</td></tr>`;
  if (!em.fire) return `<tr><td>${head}</td><td>${tag("연결된 기록 없음", "t-gray")}</td><td class="small muted"><b>${esc(em.name)}</b> — 소방청 ${esc(em.period)} 자료에서 이 이름의 동네 기록을 찾지 못했습니다. 불이 없었다는 뜻은 아닙니다(행정동·법정동 이름 차이).</td></tr>`;
  return `<tr><td>${head}</td><td>${tag(`${fmt(em.fire.n)}건 (${em.period})`, "t-blue")}</td><td class="small muted"><b>${esc(em.name)}</b> — 소방청 자료에서 이 읍면동에서 난 화재 수입니다(주거·상업·임야 등 모든 종류, 사망 ${em.fire.dead}명·부상 ${em.fire.inj}명). 이 건물의 이력이 아니라 동네 전체의 기록입니다.</td></tr>`;
}
function showReport(r, head = "", rg, em) {
  const pane = $("#reportPane"); pane.hidden = false; $(".mapkind")?.classList.add("collapsed");
  const pr = r.priority, ev = r.evidence, sp = r.spread, sim = r.similar, nat = r.national;
  const rate = (o, k) => o ? `${pct(o[k].rate)} <span class="muted small">(${pct(o[k].lo)}~${pct(o[k].hi)})</span>` : "-";
  const confirmed = r.physical.items.filter(item => item.pts != null);
  const gradeCard = pr.grade == null
    ? `<div class="score"><div><b>종합 등급 · 판정 보류</b>
      <div class="small muted">확인된 항목 ${confirmed.length}/${r.physical.items.length}개 · ${pr.evidence_ready ? "보정 통과 규칙 있음" : "종합 점수에 쓸 규칙 없음"}</div>
      ${confirmed.length ? `<ul class="score-items">${confirmed.map(item => `<li>${esc(item.name)} ${item.pts}/${item.max}점</li>`).join("")}</ul>` : ""}
      ${pr.missing_physical.length ? `<div class="small"><b>추가 확인</b> · ${esc(pr.missing_physical.join(" · "))}</div>` : ""}
      ${pr.evidence_needed ? `<div class="small">${esc(pr.evidence_needed)}</div>` : ""}</div></div>`
    : `<div class="score"><div class="g">${pr.grade}</div><div style="flex:1"><b>점검 우선순위 · ${esc(pr.label)}</b>
      <div class="bar"><i style="width:${pr.percent * 100}%"></i></div>
      <div class="small">${pr.total}/100점 · 재산피해 규칙 ${ev.points}/60점 + 현장 점검 항목 ${r.physical.points}/40점</div>
      <div class="small muted">연구용 현장 점검 지표 · 두 점수의 산정 기준은 아래에서 확인할 수 있습니다.</div></div></div>`;
  pane.innerHTML = `<div class="rphead" style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:18px">건물 조건 리포트</b><span><button class="btn noprint" onclick="window.print()">인쇄</button> <button class="x" id="rclose">×</button></span></div>
  ${head}
  <div class="muted small">입력: ${esc(r.item_set.join(" · ") || "없음")}${r.input.approval_year ? " · 사용승인 " + esc(r.input.approval_year) : ""}</div>
  <div class="sec">${gradeCard}</div>
  <div class="sec"><h3>건물 조건과 참고 통계</h3>
   <table><tr><th>방법</th><th>이 건물 결과</th><th>무슨 뜻인가요?</th></tr>
   <tr><td>① 주변 건물 밀집도</td><td>${r.input.density ? esc(r.input.density) : "미입력"}</td><td class="small muted">${r.input.density ? "불이 옆 건물로 번지기 쉬운 정도입니다. 반경 30m 안에 이웃 건물이 8개 이상이면 높음, 3개 이상이면 보통, 그 미만이면 낮음입니다." : "건물을 지도에서 선택하면 주변 건물 수로 계산됩니다."}</td></tr>
   ${gradeRow(rg)}
   ${emdRow(em)}
   <tr><td>③ 과거 화재 기록 패턴</td><td>${ev.rule ? `${esc(SHORT[ev.rule.outcome])}<br><b>조합 있음 ${pct(ev.rule.test_rate_with)}</b><br>조합 없음 ${pct(ev.rule.test_rate_without)}` : ev.state === "단일 조건" ? `장소 근거 ${ev.points}점` : "근거 없음"}</td><td class="small muted">${ev.rule ? `${r.validation_basis.test_year}년 이미 발생한 화재 기록 내 비교입니다. ${esc(ev.rule.items.join(" + "))} 조합이 있었던 화재의 피해 비율은 조합이 없었던 화재의 ${num(ev.rule.test_rr)}배였습니다. 이 비율은 개별 건물의 화재 발생 확률을 추정하지 않습니다.` : `${esc(ev.state)} — 비슷한 조건의 기록이 없거나 부족하다는 뜻이며, 위험이 낮다는 뜻은 아닙니다.`}</td></tr></table></div>
   <details class="more"><summary>화재 통계 자세히 <span class="muted small">같은 용도 통계 · 급수 · 확대 위험</span></summary>
  <div class="sec"><h3>유사 용도 화재 통계 (2021~2025, ${esc(r.input.place || "전체 장소")})</h3>
   ${sim ? `<div class="kcards">${["casualty", "heavy_prop", "large_burn", "long_supp"].map(k => { const d = sim[k].rate - nat[k].rate; return `<div class="kc"><div class="muted small">${SHORT[k]}</div><div class="kn" style="color:${k === "casualty" ? "#c8664a" : "#0e5e55"}">${pct(sim[k].rate)}</div><div class="small muted">신뢰구간 ${pct(sim[k].lo)}~${pct(sim[k].hi)}</div><div class="small">전국 ${pct(nat[k].rate)} 대비 ${tag((d >= 0 ? "+" : "") + (d * 100).toFixed(1) + "%p", sim[k].lo > nat[k].rate ? "t-bad" : sim[k].hi < nat[k].rate ? "t-ok" : "t-gray")}</div></div>`; }).join("")}</div>
   <div class="small muted" style="margin-top:4px">${fmt(sim.n)}건 기준 · 전국 건축·구조물 ${fmt(r.national.n)}건</div>
   ${r.floor_stat ? (r.floor_stat.insufficient ? `<div class="small muted" style="margin-top:6px">같은 용도·${esc(r.floor_stat.band)} 화재는 ${r.floor_stat.n}건뿐이라 층수별 통계는 보류합니다.</div>` : `<div class="small" style="margin-top:6px"><b>같은 용도·${esc(r.floor_stat.band)} 건물</b> (${fmt(r.floor_stat.n)}건): 인명피해 ${pct(r.floor_stat.casualty.rate)} · 대형 재산피해 ${pct(r.floor_stat.heavy_prop.rate)} · 대규모 소실 ${pct(r.floor_stat.large_burn.rate)} · 장기 진화 ${pct(r.floor_stat.long_supp.rate)}</div>`) : ""}` : "<div class='small'>장소를 선택하면 표시됩니다.</div>"}</div>
  ${mixBlock(r)}
  <div class="sec"><h3>확대 위험</h3>${sp ? `<div class="small">${esc(sp.scope)}: 소실면적 100㎡ 이상 ${pct(sp.rate)} (${sp.k}/${fmt(sp.n)}건, ${pct(sp.lo)}~${pct(sp.hi)}) — ${tag(sp.verdict, sp.verdict.includes("높음") ? "t-bad" : sp.verdict.includes("보류") ? "t-gray" : "t-blue")}</div><div class="small muted">소실면적은 확대 위험의 대리 지표이며 인접 건물로의 번짐을 직접 뜻하지 않습니다.</div>` : "<div class='small'>장소를 선택하면 표시됩니다.</div>"}</div>
   </details>
   <details class="more"><summary>근거 점수와 규칙 자세히 <span class="muted small">점수 계산 · PCY 규칙 · 점검 항목</span></summary>
  <div class="sec small"><b>종합 등급 산정 기준</b> · 2025년 본페로니 보정을 통과한 대형 재산피해 조합과 물리·공간 4항목을 모두 갖추면 100점으로 계산합니다. 1등급 15점 미만, 2등급 15점 이상, 3등급 30점 이상, 4등급 50점 이상, 5등급 70점 이상입니다.</div>
  <div class="sec"><h3>근거 점수 (최대 60) <span class="lab-chip">${esc(ev.state)}</span></h3>
   ${ev.rule ? `<div class="small">${esc(ev.rule.items.join(" + "))} → ${esc(SHORT[ev.rule.outcome])} · 훈련 ${num(ev.rule.train_rr)}배 / 검증 ${num(ev.rule.test_rr)}배 → <b>${ev.points}점</b> · 본페로니 보정 통과</div><div class="small muted">${esc(ev.formula)}</div>` :
     ev.state === "단일 조건" && r.single ? `<div class="small">조건이 장소 하나뿐이라 조합 규칙은 못 맞춥니다. 대신 <b>${esc(r.single.place)}</b> 화재가 다른 장소보다 피해가 많았는지를 훈련(2021~2024)과 검증(2025) 모두에서 확인했습니다. → <b>${ev.points}점</b> (최대 ${ev.max})</div>
       <table style="margin-top:6px"><tr><th>결과</th><th class="n">훈련 배수</th><th class="n">검증 배수</th></tr>${r.single.rows.map(x => `<tr><td>${SHORT[x.outcome]}</td><td class="n">${num(x.train_rr)}${x.train_lo > 1 ? " ▲" : ""}</td><td class="n">${num(x.test_rr)}${x.test_lo > 1 ? " ▲" : ""}</td></tr>`).join("")}</table>
       <div class="small muted">▲ = 95% 신뢰구간 하한이 1 초과. 조합 규칙보다 약한 근거라 점수 상한을 30점으로 둡니다. 조건(시간대·계절·구조 등)을 더 고르면 조합 규칙으로 계산합니다.</div>` :
     `<div class="small">${esc(pr.evidence_needed || "")}</div>`}</div>
  <div class="sec"><h3>맞는 PCY 규칙 (${r.matched_rules.length}개 중 상위)</h3>${r.matched_rules.length ? `<div class="tw" style="max-height:240px"><table><tr><th>조건</th><th>결과</th><th class="n">훈련</th><th class="n">검증</th><th class="n">같은 용도 안</th><th>판정</th></tr>${r.matched_rules.slice(0, 10).map(m => `<tr><td>${esc(m.items.join(" + "))}</td><td>${SHORT[m.outcome]}</td><td class="n">${num(m.train_rr)}</td><td class="n">${num(m.test_rr)}</td><td class="n">${withinCell(m.within)}</td><td>${tag(m.test_status)}</td></tr>`).join("")}</table></div>` : `<div class="small muted">없음</div>`}
   ${r.conditional_rules.length ? `<div class="small muted" style="margin-top:6px">발화 후에야 알 수 있는 조건과 결합되는 규칙(참고): ${r.conditional_rules.slice(0, 4).map(m => esc(m.items.join(" + "))).join(" / ")}</div>` : ""}</div>
  <div class="sec"><h3>물리·공간 항목 (최대 40, 입력한 항목만 반영)</h3><table>${r.physical.items.map(i => `<tr><td>${esc(i.name)}</td><td class="n">${i.pts == null ? "평가 불가" : i.pts + " / " + i.max}</td><td class="muted small">${esc(i.basis)}</td></tr>`).join("")}</table></div>
  <div class="sec"><h3>연결된 점검 항목</h3>${r.checks.length ? ["위험요인", "소방시설", "피난", "비상대응"].map(c => { const l = r.checks.filter(x => x.category === c); return l.length ? `<div class="small"><b>${c}</b><ul style="margin:2px 0 6px 18px;padding:0">${l.map(x => `<li>${esc(x.check)}</li>`).join("")}</ul></div>` : ""; }).join("") + `<div class="small muted">분류는 연구팀이 정한 것이며 공식 진단 항목의 원문이 아닙니다.</div>` : "<div class='small muted'>연결할 항목이 없습니다.</div>"}</div>
   </details>
  <div class="note">${r.caveats.map(esc).join("<br>")}<br>검증 기준: ${r.validation_basis.train_years?.join("~")}년 자료로 규칙을 찾고 ${r.validation_basis.test_year}년에 확인. 대형 재산피해 기준 ${fmt(Math.round(r.validation_basis.prop_threshold))}천원.</div>`;
  $("#rclose").onclick = () => pane.hidden = true;
}

/* ---------- 패턴 연구실 ---------- */
const LS = { tab: "compare", ana: "patterns" };
async function pageLab(root = app) {
  root.innerHTML = `<div class="lab-grid" id="labGrid"><div>
    <div class="card"><div class="tabs" id="labtabs">${[["compare", "비교 실험"], ["apriori", "Apriori"], ["pcy", "PCY"]].map(([k, t]) => `<button data-k="${k}" class="${LS.tab === k ? "on" : ""}">${t}</button>`).join("")}</div>
      <div id="labintro"></div>
      <div class="ctrls">
        <label class="f">사건 연도<select id="ly"><option value="all">2021~2025 전체</option>${META.years.map(y => `<option>${y}</option>`).join("")}</select></label>
        <label class="f">장소<select id="lp">${placeOptions()}</select></label>
        <label class="f">최소 지지도<select id="ls"><option value="0.01">1%</option><option value="0.005">0.5%</option><option value="0.03">3%</option></select></label>
        <label class="f">항목 구성<select id="lf"><option value="full">장소·구조·시간·원인 등 전체</option><option value="basic">장소·계절·시간대만</option></select></label>
        <label class="f">PCY 버킷 수<select id="lb">${[256, 1024, 4096, 16384].map(b => `<option ${b === 1024 ? "selected" : ""}>${b}</option>`).join("")}</select></label>
        <button class="primary" id="lrun">분석 실행</button> <button class="btn" id="lcsv" type="button">CSV 내려받기</button> <button class="btn" id="lreset" type="button">초기화</button></div>
      <div id="lresult" class="muted">조건을 선택하고 분석을 실행하세요.</div></div>
    <div class="card" style="margin-top:14px" id="anaCard"></div></div>
    <div class="card"><div class="eyebrow2">ANALYSES</div><h3 style="margin:2px 0 8px">주제별 분석</h3><ul class="alist" id="alist">
      ${[["patterns", "복합 패턴 탐색"], ["regional", "지역 차이"], ["linkage", "인명·재산피해 연관성"], ["rare", "희귀 고피해 사례"]].map(([k, t]) => `<li data-k="${k}" class="${LS.ana === k ? "on" : ""}"><span>${t}</span><span>›</span></li>`).join("")}
      <li data-go="#s2"><span>PCY 패턴 검증 (연도 분리)</span><span>›</span></li></ul>
      <div class="note" style="margin-top:12px">모든 분석은 결과를 독립적으로 내려받을 수 있고(CSV), 피해 기준과 범위가 결과에 함께 표시됩니다.</div></div></div>`;
  $$("#labtabs button").forEach(b => b.onclick = () => { LS.tab = b.dataset.k; $$("#labtabs button").forEach(x => x.classList.toggle("on", x === b)); labIntro(); if (LS.last) renderMine(LS.last); });
  $$("#alist li").forEach(li => li.onclick = () => { if (li.dataset.go) return $(li.dataset.go).scrollIntoView({ behavior: "smooth" }); LS.ana = li.dataset.k; $$("#alist li").forEach(x => x.classList.toggle("on", x === li)); anaCard(); });
  $("#lrun").onclick = runMine; bindLabButtons();
  labIntro(); anaCard();
}
function labIntro() {
  const t = { compare: "같은 자료·같은 최소 지지도에서 Apriori와 PCY를 실행해 빈발 쌍과 후보 집계 규모를 나란히 비교합니다.",
    apriori: "Apriori는 1차 집계에서 빈발 항목을 찾고, 빈발 항목끼리의 모든 쌍을 후보로 두고 2차 집계에서 셉니다.",
    pcy: "PCY는 1차 집계에서 항목과 함께 쌍을 해시 버킷에 세고, 빈발 버킷의 비트맵으로 2차 집계의 후보를 줄입니다. 빈발 쌍 결과는 Apriori와 같아야 합니다." }[LS.tab];
  $("#labintro").innerHTML = `<div class="muted">${t}</div>`;
}
async function runMine() {
  const out = $("#lresult"); out.innerHTML = "계산 중…"; $("#lrun").disabled = true;
  const r = await api("/api/mine", { years: $("#ly").value, place: $("#lp").value, support: $("#ls").value, features: $("#lf").value, buckets: $("#lb").value });
  $("#lrun").disabled = false; LS.last = r; renderMine(r);
}
function bindLabButtons() {
  const csv = $("#lcsv"), rs = $("#lreset"); if (!csv || !rs) return;
  csv.onclick = () => {
    const r = LS.last; if (!r || !r.pairs) { alert("먼저 분석을 실행하세요."); return; }
    const q = v => `"${String(v).replace(/"/g, '""')}"`;
    const lines = [["조건1", "조건2", "건수", "비율"].join(",")].concat(r.pairs.map(x => [q(x.items[0]), q(x.items[1]), x.count, (x.count / r.n_baskets).toFixed(5)].join(",")));
    const a = document.createElement("a"); a.href = URL.createObjectURL(new Blob(["\ufeff" + lines.join("\n")], { type: "text/csv;charset=utf-8" })); a.download = "frequent_pairs.csv"; a.click();
  };
  rs.onclick = () => { LS.last = null; $("#ly").value = "all"; $("#lp").selectedIndex = 0; $("#ls").selectedIndex = 0; $("#lf").selectedIndex = 0; $("#lb").value = "1024"; $("#lresult").className = "muted"; $("#lresult").textContent = "조건을 선택하고 분석을 실행하세요."; };
}
function renderMine(r) {
  const out = $("#lresult"), a = r.apriori, p = r.pcy;
  const card = (t, o, extra) => `<div class="card"><h4>${t}</h4>${[["2차 집계 후보 쌍(C2)", fmt(o.c2)], ["빈발 쌍(L2)", fmt(o.l2)], ["후보 카운터 메모리(개략)", fmt(o.counter_bytes) + " B"], ["계산 시간", o.seconds + " 초"], ...extra].map(([k, v]) => `<div class="stat"><span class="muted">${k}</span><b>${v}</b></div>`).join("")}</div>`;
  const show = LS.tab === "compare" ? card("Apriori", a, []) + card("PCY", p, [["빈발 버킷", `${fmt(p.frequent_buckets)} / ${fmt(r.n_buckets)}`], ["비트맵 크기", fmt(p.bitmap_bytes) + " B"]]) : LS.tab === "apriori" ? card("Apriori", a, []) : card("PCY", p, [["빈발 버킷", `${fmt(p.frequent_buckets)} / ${fmt(r.n_buckets)}`], ["비트맵 크기", fmt(p.bitmap_bytes) + " B"]]);
  const kpi = (t, v, n) => `<div class="card"><div class="muted small">${t}</div><div style="font-size:25px;font-weight:800">${v}</div>${n ? `<div class="small muted">${n}</div>` : ""}</div>`;
  out.innerHTML = `<div class="cmp" style="grid-template-columns:repeat(4,1fr);margin-bottom:8px">${kpi("분석 대상 화재", fmt(r.n_baskets) + "건", "1건 = 장바구니 1개")}${kpi("빈발 항목", fmt(r.l1) + "개", "최소 " + fmt(r.min_count) + "건 이상")}${kpi("빈발 쌍(L2)", fmt(p.l2) + "개", "Apriori와 " + (r.identical_l2 ? "일치" : "불일치"))}${kpi("PCY 후보 감소", pct(r.c2_reduction), fmt(a.c2) + " → " + fmt(p.c2))}</div>
  <div class="small muted">장바구니 ${fmt(r.n_baskets)}개 · 항목 종류 ${r.vocab} · 최소 지지도 ${pct(r.min_support)} (${fmt(r.min_count)}건 이상) · 빈발 항목 ${r.l1}개</div>
  <div class="cmp" style="${LS.tab === "compare" ? "" : "grid-template-columns:1fr"}">${show}</div>
  <div>${tag(r.identical_l2 ? "두 알고리즘의 빈발 쌍 일치" : "빈발 쌍 불일치", r.identical_l2 ? "t-ok" : "t-bad")} ${tag("PCY 후보 " + pct(r.c2_reduction) + " 감소", "t-blue")} ${tag(r.c2_reduction >= 2 / 3 ? "교재 기준(2/3 이상 감소) 충족" : "교재 기준(2/3 이상 감소) 미달 — 이 자료에서는 PCY 이득이 제한적", r.c2_reduction >= 2 / 3 ? "t-ok" : "t-gray")}</div>
  <div class="small muted" style="margin:6px 0">시간은 numpy로 벡터화한 구현의 측정값이라 데이터가 작으면 해시 계산 때문에 PCY가 더 느릴 수 있습니다. 메모리는 (항목, 항목, 건수) 12바이트 기준의 개략값입니다.</div>
  ${hbars([{ l: "Apriori C2", v: a.c2, t: fmt(a.c2), c: "#8a96a3" }, { l: "PCY C2", v: p.c2, t: fmt(p.c2), c: "#ee7a35" }], { w: 90 })}
  <h4 style="margin:12px 0 4px">자주 함께 기록된 쌍 (상위 25)</h4><div class="tw"><table><tr><th>조건 1</th><th>조건 2</th><th class="n">건수</th><th class="n">비율</th></tr>${r.pairs.map(x => `<tr><td>${esc(x.items[0])}</td><td>${esc(x.items[1])}</td><td class="n">${fmt(x.count)}</td><td class="n">${pct(x.count / r.n_baskets)}</td></tr>`).join("")}</table></div>`;
}
function anaControls(kind) {
  const showOut = kind === "patterns" || kind === "regional";
  return `<div class="ctrls">
   <label class="f">사건 연도<select id="ay"><option value="all">2021~2025 전체</option>${META.years.map(y => `<option>${y}</option>`).join("")}</select></label>
   <label class="f">장소<select id="ap">${placeOptions()}</select></label>
   ${showOut ? `<label class="f">결과<select id="ao">${Object.entries(SHORT).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>` : ""}
   ${kind === "patterns" ? `<label class="f">최소 지지도<select id="as"><option value="0.01">1%</option><option value="0.005">0.5%</option><option value="0.03">3%</option></select></label>` : ""}
   <button class="primary" id="arun">실행</button><a class="btn" id="acsv" href="#" download>CSV 내려받기</a></div>`;
}
function anaParams() {
  const p = { kind: LS.ana, years: $("#ay").value, place: $("#ap").value };
  if ($("#ao")) p.outcome = $("#ao").value; if ($("#as")) p.support = $("#as").value;
  return p;
}
function anaCard() {
  const titles = { patterns: "복합 패턴 탐색", regional: "지역 차이", linkage: "인명·재산피해 연관성", rare: "희귀 고피해 사례" };
  const desc = { patterns: "선택한 기간 전체에서 PCY로 빈발 쌍을 찾고, 결과가 난 화재에서 그 조합이 나머지보다 얼마나 자주 나타났는지(연관 배수)를 계산합니다. 검증 전 후보입니다.",
    regional: "시도별 결과 발생률과 95% 신뢰구간입니다. 대형 재산피해 기준금액은 선택 범위 전체의 95백분위로 고정합니다.",
    linkage: "인명피해와 대형 재산피해가 함께 나타나는 정도와, 발화요인·열원별 피해율을 봅니다.",
    rare: "재산피해 상위 1% 화재와, 장소·구조 조합의 지지도가 낮아 빈발 패턴 탐색에서 버려지는 사례의 비율을 봅니다." };
  $("#anaCard").innerHTML = `<h3 style="margin:0">${titles[LS.ana]}</h3><div class="muted">${desc[LS.ana]}</div>${anaControls(LS.ana)}<div id="aresult"></div>`;
  $("#arun").onclick = runAna;
  const upd = () => { const p = anaParams(); $("#acsv").href = "/api/export?" + new URLSearchParams(p); }; upd();
  $$("#anaCard select").forEach(s => s.onchange = upd);
}
async function runAna() {
  const out = $("#aresult"); out.innerHTML = "계산 중…";
  const r = await api("/api/analysis", anaParams());
  if (r.error) { out.innerHTML = `<div class="note">${esc(r.error)}</div>`; return; }
  const sc = `<div class="small muted">적용 범위: ${esc($("#ay").selectedOptions[0].text)} · ${esc($("#ap").value === "전체" ? "전체 장소" : $("#ap").value)}${r.outcome_label ? " · " + esc(r.outcome_label) : ""}${r.prop_threshold ? " · 대형 재산피해 기준 " + fmt(Math.round(r.prop_threshold)) + "천원 이상" : ""}</div>`;
  if (r.kind === "patterns") {
    out.innerHTML = sc + `<div class="small muted">후보 규칙 ${fmt(r.n_rules)}개 (기준: 전체 ${r.criteria.min_total}건 이상, 결과 ${r.criteria.min_outcome}건 이상, 연관 배수 ${r.criteria.min_ratio}배 이상 — 연구팀이 정한 값)</div>
    <div class="tw"><table><tr><th>조건 1</th><th>조건 2</th><th class="n">전체</th><th class="n">결과</th><th class="n">연관 배수</th><th class="n">상대위험도</th></tr>${r.rules.map(x => `<tr><td>${esc(x.items[0])}</td><td>${esc(x.items[1])}</td><td class="n">${fmt(x.train_total)}</td><td class="n">${fmt(x.train_outcome)}</td><td class="n">${x.ratio}</td><td class="n">${num(x.train_rr)}</td></tr>`).join("")}</table></div>`;
  } else if (r.kind === "regional") {
    out.innerHTML = sc + `<div class="small">전국 평균 ${pct(r.national_rate)}</div>` + hbars(r.rows.map(x => ({ l: x.sido, v: x.rate, lo: x.lo, hi: x.hi, t: `${pct(x.rate)} (${fmt(x.k)}/${fmt(x.n)})`, c: x.lo > r.national_rate ? "#c0392b" : x.hi < r.national_rate ? "#1f8a5b" : "#2c6fa8" })), { w: 110, vw: 150 }) + `<div class="small muted">빨강: 전국 평균보다 높음(신뢰구간 기준), 초록: 낮음, 파랑: 차이 불분명</div>`;
  } else if (r.kind === "linkage") {
    const t = r.table2x2, rr = r.rr_heavy_given_casualty;
    out.innerHTML = sc + `<table style="max-width:420px"><tr><th></th><th class="n">대형 재산피해</th><th class="n">그 외</th></tr><tr><td>인명피해</td><td class="n">${fmt(t.both)}</td><td class="n">${fmt(t.casualty_only)}</td></tr><tr><td>인명피해 없음</td><td class="n">${fmt(t.heavy_only)}</td><td class="n">${fmt(t.neither)}</td></tr></table>
    <div class="small" style="margin:6px 0">상관계수(φ) ${num(r.phi, 3)} · 인명피해가 있을 때 대형 재산피해 비율 ${pct(rr.rate_with)} vs 없을 때 ${pct(rr.rate_without)} (상대위험도 ${num(rr.rr)})</div>
    <h4 style="margin:8px 0 2px">발화요인별 피해율</h4>${hbars(r.by_cause.map(x => ({ l: x.name, v: x.heavy_rate, t: `재산 ${pct(x.heavy_rate)} · 인명 ${pct(x.casualty_rate)}`, c: "#ee7a35" })), { w: 100, vw: 190 })}
    <h4 style="margin:8px 0 2px">발화열원별 피해율(상위)</h4>${hbars(r.by_heat.slice(0, 10).map(x => ({ l: x.name, v: x.heavy_rate, t: `재산 ${pct(x.heavy_rate)} · 인명 ${pct(x.casualty_rate)}`, c: "#1f8a5b" })), { w: 130, vw: 190 })}`;
  } else if (r.kind === "rare") {
    out.innerHTML = sc + `<div class="note">재산피해 상위 1%(${fmt(Math.round(r.p99_krw_thousand))}천원 이상)는 ${fmt(r.n_top)}건입니다. 그중 <b>${pct(r.discarded_share, 0)}</b>는 장소·구조 조합의 지지도가 ${pct(r.min_support)} 미만이라 빈발 패턴 탐색에서 버려집니다(The Discard).</div>
    <div class="tw" style="margin-top:8px"><table><tr><th>연도</th><th>지역</th><th>장소·구조</th><th>발화요인</th><th class="n">재산피해(천원)</th><th class="n">사상</th></tr>${r.cases.map(c => `<tr><td>${c.year}</td><td>${esc(c.sido)} ${esc(c.sgg)}</td><td>${esc(c.place)} · ${esc(c.struct)}</td><td>${esc(c.cause)}</td><td class="n">${fmt(c.prop)}</td><td class="n">${c.deaths}/${c.injured}</td></tr>`).join("")}</table></div>`;
  }
}

/* ---------- 연구 기록 ---------- */
async function pageRecord(root = app) {
  const conv = await api("/api/conversation");
  if (!root.isConnected) return;
  root.innerHTML = `<div class="page rec"><div class="hero"><div class="eyebrow2">RESEARCH RECORD</div><h1>화재 피해 패턴은<br>다른 해에도 반복될까?</h1><div>PCY 기반 복합 화재 피해 패턴의 재현성 검증과 건물별 점검 지도 구현</div>
    <div style="margin-top:16px;display:flex;gap:8px;flex-wrap:wrap" class="noprint"><button class="orange" id="gov">검증 실험 열기</button><button class="btn" onclick="window.print()">인쇄 · PDF 저장</button><a class="btn" href="/api/record.md">연구 기록 내려받기</a></div></div>
  <div class="rec-grid"><div>
   <div class="card" id="s1"><h2>연구 주제와 질문</h2><p>화재 기록에서 큰 피해와 함께 나타난 조건을 PCY로 찾고, 탐색에 쓰지 않은 이후 연도에서도 그 차이가 반복되는지 확인한다. 검증 결과는 건물 리포트에서 예방 점검의 근거로 활용한다.</p>
     <ol><li><b>발견</b> — 과거 화재에서 조건 두 개가 함께 나타난 쌍을 찾는다. Apriori는 같은 빈발 쌍을 얻는 데 필요한 후보 집계 규모를 비교하는 기준이다.</li><li><b>검증</b> — 규칙과 피해 기준을 고정한다. 이후 연도의 화재에서 규칙에 해당한 집단과 비교 집단의 실제 피해율을 계산한다.</li><li><b>적용</b> — 지도는 과거 피해 패턴과 건물·공간 정보를 각각 보여준다. 공식 진단 항목은 점검 근거로 대조한다.</li></ol></div>
   <div class="card" id="s6"><h2>방법 실험 · Apriori와 PCY</h2><p class="muted">같은 자료에서 두 알고리즘을 실행해 후보 집계 규모와 빈발 쌍을 비교하고, 주제별 분석을 CSV로 내려받습니다.</p><div id="labRoot"></div></div>
   <div class="card" id="s2"><h2>연도 분리 검증</h2><p class="muted">${META.years[0]}년부터 선택한 연도 직전까지의 자료에서만 규칙과 대형 재산피해 기준금액을 정하고, 선택한 연도의 화재에서 같은 규칙의 실제 피해율을 다시 계산합니다. 장소 범위를 지정하면 같은 용도의 화재끼리 비교합니다.</p>
    <div class="ctrls"><label class="f">검증 연도<select id="vy"><option>2025</option><option>2024</option><option>2023</option></select></label>
     <label class="f">장소 범위<select id="vp">${placeOptions()}</select></label>
     <label class="f">검증할 결과<select id="vo"><option value="">전체 4종</option>${Object.entries(SHORT).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
     <label class="f">사용할 조건<select id="vf"><option value="full">조사 항목 포함</option><option value="basic">장소·계절·시간대</option></select></label>
     <label class="f">최소 지지도<select id="vs"><option value="0.01">1%</option><option value="0.005">0.5%</option><option value="0.03">3%</option></select></label>
     <button class="primary" id="vrun">검증 실행</button><a class="btn" id="vcsv" href="#">규칙 전체 CSV</a></div><div id="vres" class="muted">검증할 조건을 선택하세요.</div></div>
   <div class="card" id="s3"><h2>보고서 비교 기준</h2>
     <h4>① 자체 지표와 실제 피해 기록</h4><p>지도는 PCY 피해 연관 신호에 최대 60점, 물리·공간 조건에 최대 40점을 배정한다. 보고서에서는 배점과 관측 피해율의 단위를 명시하고, 규칙은 이후 연도 자료로 검증한다. 이 점수는 확률이 아니라 점검 우선순위다.</p>
     <h4>② 공식 진단 기준과 PCY 점검 근거</h4><p>PCY가 제시한 점검 항목을 공식 진단의 위험요인·소방시설·피난·비상대응 항목과 대조한다. 동일 시설의 현장 진단 등급을 확보한 경우에만 등급 비교를 진행한다. 공식 진단의 A(우수)와 이 지도의 높은 단계(위험)는 방향이 반대이므로 한 표에 섞지 않는다. 이 사이트의 항목 분류는 연구팀 분류이며 공식 항목 원문이 아니다.</p></div>
   <div class="card" id="s5"><h2>점수 검증과 한계</h2>
     <p class="muted">건물 리포트의 근거 점수가 실제로 피해를 가르는지, 검증 연도 화재로 확인합니다. 규칙은 훈련 기간 상대위험도만으로 골라 검증 결과가 점수에 새어 들어가지 않게 했습니다.</p>
     <div class="ctrls"><label class="f">검증 연도<select id="sy"><option>2025</option><option>2024</option><option>2023</option></select></label><label class="f">장소 범위<select id="sp">${placeOptions()}</select></label><button class="primary" id="srun">점수 검증 실행</button></div>
     <div id="sres" class="muted">실행하면 점수 구간별 실제 피해율이 나옵니다.</div>
     <h4 style="margin-top:14px">이 연구가 하지 않은 것(버린 것)과 한계</h4>
     <ul class="small"><li><b>건물 단위 이력 없음</b> — 화재 기록에 건물 식별자가 없어, 건물을 눌렀을 때 나오는 값은 비슷한 조건의 과거 사건 통계입니다. 그 건물의 화재 확률이 아닙니다.</li>
      <li><b>물리·공간 점수는 검증하지 못함</b> — 노후도·밀집도·화기 취급·소방시설은 화재 기록에 없어 근거 없이 배점한 값입니다.</li>
      <li><b>읍·면·동 단위 화재 통계 없음</b> — 화재 자료는 시도·시군구까지만 있어, 읍면동은 경계선과 이름만 보여 주고 색칠하지 않습니다.</li>
      <li><b>공식 지역 화재 등급·건축물대장 미연결</b> — 공식 등급 자료는 연결하지 않았고, 같은 소방 기록으로 계산한 연구팀 추정 등급으로 대신합니다. 건축물대장도 연결하지 않았습니다. 추정 등급은 주민등록 인구로 나누기 때문에 직장인·관광객이 많은 도심 지역은 실제보다 높게 나올 수 있습니다.</li>
      <li><b>결과 정의</b> — 대형 재산피해는 훈련 기간 95백분위, 대규모 소실은 100㎡ 이상(확대 위험의 대리 지표)이라는 연구팀의 선택입니다.</li>
      <li><b>인과 아님</b> — 규칙은 함께 나타난 조건과 피해의 연관이며 원인이 아닙니다. 규칙 수가 많아 우연히 유의한 것이 섞이므로 본페로니 보정 결과를 함께 봅니다.</li></ul></div>
   <div class="card" id="s4"><h2>지금까지의 연구 대화</h2><div class="muted small">프로젝트를 결정해 온 질문(원문)과 핵심 답변 요약입니다.</div>
     <div class="noprint" style="margin:8px 0;display:flex;gap:8px"><input id="qs" placeholder="질문 검색" style="flex:1"><button class="btn" id="qall">모두 펼치기</button></div><div id="qalist">${conv.items.map((it, i) => `<details class="qa" data-t="${esc(it.q + " " + it.a)}"><summary>${esc(it.q)}</summary><div class="ans">${esc(it.a)}</div></details>`).join("")}</div>
     <div class="small muted" style="margin-top:6px">${esc(conv.source)}</div></div></div>
   <div class="toc card noprint"><b>목차</b><a href="#s1" data-hash>연구 주제와 질문</a><a href="#s6" data-hash>방법 실험 (Apriori·PCY)</a><a href="#s2" data-hash>연도 분리 검증</a><a href="#s3" data-hash>보고서 비교 기준</a><a href="#s5" data-hash>점수 검증과 한계</a><a href="#s4" data-hash>지금까지의 연구 대화</a>
     <hr style="border:0;border-top:1px solid var(--line)"><b>실험 자료</b><div class="small muted">소방청 화재현황 건 단위 자료 중 건축·구조물 ${META.years[0]}~${META.years[META.years.length - 1]}년 ${fmt(META.n_building_2021_2025)}건. 실험의 분모는 선택 조건과 자료 완비 여부에 따라 달라진다.</div></div></div></div>`;
  pageLab($("#labRoot"));
  if (location.hash) setTimeout(() => { const t = $(location.hash); t && t.scrollIntoView(); }, 200);
  $$("a[data-hash]").forEach(a => a.onclick = e => { e.preventDefault(); $(a.getAttribute("href")).scrollIntoView({ behavior: "smooth" }); });
  $("#gov").onclick = () => $("#s2").scrollIntoView({ behavior: "smooth" });
  const vp = () => ({ test_year: $("#vy").value, place: $("#vp").value, outcomes: $("#vo").value, features: $("#vf").value, support: $("#vs").value });
  const upd = () => { $("#vcsv").href = "/api/export?" + new URLSearchParams({ kind: "validate", ...Object.fromEntries(Object.entries(vp()).filter(([, v]) => v)) }); };
  upd(); $$("#s2 select").forEach(s => s.onchange = upd);
  $("#vrun").onclick = async () => { $("#vres").innerHTML = "검증 중…"; const r = await api("/api/validate", Object.fromEntries(Object.entries(vp()).filter(([, v]) => v))); renderValidation(r); };
  $("#srun").onclick = async () => {
    $("#sres").innerHTML = "계산 중…"; const r = await api("/api/scorecheck", { test_year: $("#sy").value, place: $("#sp").value });
    if (r.error) { $("#sres").innerHTML = `<div class="note">${esc(r.error)}</div>`; return; }
    const K = ["casualty", "heavy_prop", "large_burn"], sp = r.spearman, mo = r.monotone;
    $("#sres").innerHTML = `<div class="small muted">훈련 ${fmt(r.n_train)}건 → 검증 ${r.test_year}년 ${fmt(r.n_test)}건 · 사용 규칙 ${fmt(r.n_rules)}개</div>
     <div class="tw"><table><tr><th>점수 구간</th><th class="n">건수</th>${K.map(k => `<th class="n">${SHORT[k]}</th>`).join("")}</tr>${r.rows.map(x => `<tr><td>${esc(x.bin)}</td><td class="n">${fmt(x.n)}</td>${K.map(k => `<td class="n">${x[k].rate == null ? "-" : pct(x[k].rate)}<div class="small muted">${x.n ? pct(x[k].lo) + "~" + pct(x[k].hi) : ""}</div></td>`).join("")}</tr>`).join("")}</table></div>
     <div class="small" style="margin-top:6px">${K.map(k => `<b>${SHORT[k]}</b>: 점수와의 Spearman ρ=${sp[k].rho.toFixed(3)} · 구간별 ${mo[k] ? "단계적으로 증가" : "단계적 증가 아님"}`).join("<br>")}</div>
     <div class="note" style="margin-top:6px">${esc(r.note)} 표본 30건 미만 구간은 단조성 판정에서 제외했습니다.</div>`;
  };
  $("#qall").onclick = () => { const op = $("#qall").dataset.o !== "1"; $$("details.qa").forEach(d => d.open = op); $("#qall").dataset.o = op ? "1" : ""; $("#qall").textContent = op ? "모두 접기" : "모두 펼치기"; };
  $("#qs").oninput = e => { const q = e.target.value.trim(); $$("details.qa").forEach(d => d.style.display = !q || d.dataset.t.includes(q) ? "" : "none"); };
}
const withinCell = w => w ? `${pct(w.rate_with)} vs ${pct(w.rate_without)}<div class="small muted">${esc(w.place)} 안 ${fmt(w.n_with)}건 · RR ${num(w.rr)} ${tag(w.status)}</div>` : `<span class="muted small">장소 조건 없음</span>`;
function renderValidation(r) {
  const out = $("#vres");
  if (r.error) { out.innerHTML = `<div class="note">${esc(r.error)}</div>`; return; }
  const sm = r.summary || {}, by = sm.by_outcome || {};
  const order = ["재현", "방향 유지(비유의)", "소멸", "반대로 나타남", "표본부족"];
  if (!r.rules || !r.rules.length) { out.innerHTML = `<div class="note">후보 규칙이 없습니다(선별 기준을 충족한 조합이 없음). 지지도를 낮추거나 장소 범위를 넓혀 보세요.</div>`; return; }
  out.innerHTML = `<div class="small muted">규칙 탐색 ${r.train_years[0]}~${r.train_years[1]}년 ${fmt(r.n_train)}건 → 검증 ${r.test_year}년 ${fmt(r.n_test)}건 · ${esc(r.place === "전체" ? "전체 장소(용도 구성이 다른 집단이 섞여 있어 같은 용도로 비교하려면 장소를 지정하세요)" : r.place)} · 대형 재산피해 기준 ${fmt(Math.round(r.prop_threshold_krw_thousand))}천원(훈련 기간 95백분위로 고정)</div>
  <div class="cmp" style="grid-template-columns:repeat(3,1fr)"><div class="card"><div class="muted small">후보 규칙</div><div style="font-size:26px;font-weight:800">${fmt(sm.n_rules)}</div></div>
   <div class="card"><div class="muted small">평균 상대위험도 훈련 → 검증</div><div style="font-size:25px;font-weight:800">${num(sm.mean_train_rr)} → ${num(sm.mean_test_rr)}</div><div class="small muted">${fmt(sm.n_evaluable)}개 규칙 기준</div></div>
   <div class="card"><div class="muted small">유의수준</div><div style="font-size:17px;font-weight:700">${sm.alpha} / 본페로니 ${sm.alpha_bonferroni.toExponential(1)}</div></div></div>
  <div class="note" style="margin-top:8px"><b>본페로니 점검</b>: 규칙 ${fmt(sm.n_rules)}개를 모두 우연(차이 없음)이라고 가정해도 유의수준 ${sm.alpha}에서 약 <b>${sm.expected_false_at_alpha}개</b>는 '유의'로 나옵니다. 실제 '재현' 판정은 ${fmt(sm.n_sig)}개, 본페로니 보정 후 ${fmt(sm.n_sig_bonferroni)}개입니다. 보정 후에도 남는 규칙만 우연이 아니라고 볼 근거가 있습니다.</div>
  <h4>결과별 판정 분포</h4>${Object.entries(by).map(([k, c]) => { const tot = Object.values(c).reduce((a, b) => a + b, 0); return `<div style="margin:6px 0"><div class="small"><b>${SHORT[k]}</b> (${tot}개)</div><div class="sbar">${order.filter(o => c[o]).map(o => `<i title="${o} ${c[o]}" style="width:${c[o] / tot * 100}%;background:${STATUS_COLOR[o]}"></i>`).join("")}</div><div class="legend">${order.filter(o => c[o]).map(o => `<span><b style="background:${STATUS_COLOR[o]}"></b>${o} ${c[o]}</span>`).join("")}</div></div>`; }).join("")}
  <h4>훈련 vs 검증 상대위험도</h4><div style="display:flex;gap:16px;flex-wrap:wrap;align-items:center">${scatter(r.scatter || [])}<div class="small muted" style="flex:1;min-width:200px">점선(y=x) 위에 가까울수록 같은 크기로 반복된 규칙입니다. 빨간 선은 상대위험도 1(차이 없음)입니다. 상대위험도 = 조합이 있는 화재의 피해율 ÷ 없는 화재의 피해율.</div></div>
  <h4 style="margin-top:10px">규칙별 결과 (상위 ${r.n_rules_shown}개)</h4><div class="tw"><table><tr><th>조건</th><th>결과</th><th class="n">훈련 RR</th><th class="n" title="교재 정의: P(결과|조합) − P(결과)">interest</th><th class="n">검증 해당</th><th class="n">검증 피해율 (해당 vs 비해당)</th><th class="n">검증 RR (95%)</th><th class="n">같은 용도 안 (해당 vs 비해당)</th><th>판정</th></tr>
  ${r.rules.map(x => { const t = x.test; return `<tr><td>${esc(x.items.join(" + "))}</td><td>${SHORT[x.outcome]}</td><td class="n">${num(x.train_rr)}</td><td class="n">${x.interest == null ? "-" : (x.interest >= 0 ? "+" : "") + (x.interest * 100).toFixed(1) + "%p"}</td><td class="n">${fmt(t.n_with)}</td><td class="n">${pct(t.rate_with)} vs ${pct(t.rate_without)}</td><td class="n">${num(t.rr)} (${num(t.lo)}~${num(t.hi)})</td><td class="n">${withinCell(x.within)}</td><td>${tag(t.status)}${t.status !== t.status_bonferroni ? `<div class="small muted">본페로니: ${esc(t.status_bonferroni)}</div>` : ""}</td></tr>`; }).join("")}</table></div>
  <div class="note" style="margin-top:8px">판정: <b>재현</b>=검증 연도에서도 상대위험도가 1보다 크고 95% 신뢰구간 하한이 1을 넘음 · <b>방향 유지</b>=1보다 크지만 유의하지 않음 · <b>소멸/반대</b>=차이가 없거나 뒤집힘 · <b>표본부족</b>=해당 30건 미만 또는 결과 3건 미만. 규칙 수가 많아 우연히 유의해 보일 수 있으므로 본페로니 보정 판정도 함께 보세요. 이 검증은 사건 기록 간 비교이며 개별 건물의 화재 확률을 뜻하지 않습니다.</div>`;
}

/* ---------- 데이터 출처 ---------- */
function pageSources(root = app) {
  const CAT = [
    ["주소 연결", "전국 법정동 코드", "행정표준코드관리시스템", "건물 도형의 시군구·읍면동·리 코드를 주소 지명으로 표시합니다. 건물 도형의 주소 기준 시점에 따라 이전 지명이 표시될 수 있습니다.", "https://www.code.go.kr", "미연결"],
    ["지도 연결", "전국 건물 도형", "행정안전부 주소기반산업지원서비스 · Esri Korea", "2026년 7월 기준 도형 10,687,344개. 지도를 확대하면 현재 화면과 교차하는 도형과 건물 속성을 온라인 조회합니다.", "https://business.juso.go.kr", "미연결"],
    ["분석 반영", "소방청 연간화재통계", "공공데이터포털 · CSV", "2021–2024년 사건 152,851건에서 장소 중분류·발화요인·최초착화물을 집계합니다.", "https://www.data.go.kr", "미연결"],
    ["지도 통계", "2025년도 화재통계연감", "소방청 · 2026년 발간", "2025년 확정 통계의 시도별 화재·사망·부상 건수를 지도에 표시합니다.", "https://www.nfds.go.kr", "미연결"],
    ["분석 반영", "소방청 화재·건축·구조물", "공공데이터포털 · CSV / ODcloud API", "발화요인·착화물과 조사된 연소확대범위. 건축·구조물로 범위를 맞춰 연도별 위·집단의 관측 결과를 비교합니다. CSV는 무료이며 API에는 서비스키가 필요합니다.", "https://www.data.go.kr", "미연결(연소확대범위 열 없음)"],
    ["분석 반영", "소방청 화재 정보", "공공데이터포털 · CSV / ODcloud API", "날짜·장소·화재유형을 담은 사건 목록입니다. 조사서번호로 건축·구조물 세부자료의 기간과 사건을 대조합니다.", "https://www.data.go.kr", "사용(저장소의 화재현황 CSV)"],
    ["최근 현황", "2026년 화재 상황판", "국가화재정보시스템 NFDS", "월중 발생 건수와 인명피해를 제공합니다. 화면의 저장 시점과 기관의 최신 집계는 다를 수 있습니다.", "https://www.nfds.go.kr", "미연결"],
    ["지역 기상 연결", "지역 현재 기상", "Open-Meteo · 비상업용 무료 API", "지역 리포트에서 요청한 시도의 대표 지점 기온과 습도를 조회합니다. 기상 모델 값과 시각을 함께 표시합니다.", "https://open-meteo.com", "미연결"],
    ["추가 연계 · 서비스키", "소방청 화재정보서비스", "공공데이터포털 · OpenAPI", "조회일, 관서, 장소, 발화요인 등으로 집계한 화재 통계를 확인할 수 있습니다.", "https://www.data.go.kr", "미연결"],
    ["추가 연계 · 서비스키", "건축HUB 건축물대장정보", "국토교통부 · 공공데이터포털", "표제부와 층별개요의 건축물 용도·구조·면적을 확인할 수 있습니다.", "https://www.hub.go.kr", "미연결"],
    ["추가 연계 · 서비스키", "기상청 단기예보 조회서비스", "공공데이터포털 · 기상청", "전국 예보 격자의 기온·습도·풍속 등을 제공합니다. 격자 좌표와 발표 시각으로 조회합니다.", "https://www.data.go.kr", "미연결"],
    ["연구 설계", "Apriori·PCY 화재 패턴 연구", "GitHub · 프로젝트 저장소", "사건을 거래로 변환하는 방법, 후보 쌍의 수, 결과 검증과 질의 에이전트의 연구 설계를 담은 저장소입니다.", "https://github.com/minkipper/apriori-solar-fire-mining", "참고"],
    ["배경 지도", "OpenStreetMap", "OpenStreetMap contributors · ODbL", "배경 도로와 지명에 사용합니다. 온라인 건물 도형은 별도의 행정안전부 원천 자료를 씁니다.", "https://www.openstreetmap.org", "사용(브라우저)"],
    ["경계 참고", "시도·시군구 경계 개략도", "통계청 · southkorea-maps", "2018년 행정구역 경계(시도 17곳, 시군구 250곳)를 단순화했습니다. 지도의 시도·시군구 색칠에 사용합니다.", "https://github.com/southkorea/southkorea-maps", "사용(브라우저에서 조회)"],
    ["지도 통계", "주민등록 인구 (시군구)", "행정안전부 · 주민등록 인구통계", "2025년 12월 말 시군구별 인구입니다. '인구 10만 명당 연평균 건수' 색칠 기준을 계산하는 데 씁니다. 파일: data/sgg_population_2025-12.csv", "https://jumin.mois.go.kr", "사용(저장 파일)"],
  ];
  root.innerHTML = `<div class="page rec"><div class="eyebrow2">DATA CATALOG</div><h1>데이터 출처</h1><div class="muted">사건 원자료, 연간 확정 통계, 최근 공개자료를 제공 기간과 활용 범위별로 확인하세요.</div>
  <div class="card" style="margin:14px 0"><h2>2026년 11월 전국 잠정 집계 <span class="tag t-gray">원본 사이트 기록</span></h2>
   <div style="display:flex;gap:40px;flex-wrap:wrap"><div><div class="muted">화재 발생</div><b style="font-size:26px">2,165건</b></div><div><div class="muted">사망</div><b style="font-size:26px">14명</b></div><div><div class="muted">부상</div><b style="font-size:26px">167명</b></div></div>
   <div class="small muted" style="margin-top:6px">ChatGPT 사이트가 11월 25일 13:25 KST에 확인한 NFDS 월중 누계를 화면 기록에서 옮긴 값입니다. 이 코드판이 직접 가져온 값이 아니며, 패턴 연구실의 사건별 분석은 2025년 12월까지입니다.</div></div>
  <div class="catgrid">${CAT.map(c => `<div class="card"><span class="tag t-blue">${esc(c[0])}</span><h3 style="margin:8px 0 2px;font-size:19.5px">${esc(c[1])}</h3><div class="muted small">${esc(c[2])}</div><p style="margin:8px 0">${esc(c[3])}</p><div style="display:flex;justify-content:space-between;align-items:center"><a href="${esc(c[4])}" target="_blank" rel="noopener">출처 열기</a><span class="tag ${c[5].startsWith("사용") || c[5].startsWith("일부") ? "t-ok" : c[5].startsWith("선택") || c[5] === "참고" ? "t-warn" : "t-gray"}">이 코드판: ${esc(c[5])}</span></div></div>`).join("")}</div>
  <h1 style="font-size:25px;margin-top:22px">이 코드판이 쓰는 자료와 한계</h1>
  <div class="card"><h2>사용 자료</h2><p>소방청 화재현황(건 단위 원자료, 공공데이터포털 소방청 화재 통계에서 확보). 2020~2025년 ${fmt(META.n_all)}건 중 <b>건축·구조물 화재</b> ${fmt(META.n_building)}건(2020년 포함)이며, 분석과 검증은 2021~2025년 ${fmt(META.n_building_2021_2025)}건을 씁니다.</p>
   <div class="note">ChatGPT에서 만든 원본 사이트는 소방청 자료 두 가지를 사건 식별자로 결합해 2021~2025년 건축·구조물 화재 123,299건을 썼다고 기록했습니다. 이 코드판은 저장소에 있는 단일 CSV만 쓰므로 건수가 약간 다릅니다(2025년 전체 화재 38,409건 대 38,344건 등). 같은 자료를 결합한 원본 파일을 data 폴더에 넣으면 같은 숫자를 얻도록 로더만 바꾸면 됩니다.</div></div>
  <div class="card"><h2>변수와 결과 정의</h2><table><tr><th>이 사이트의 이름</th><th>원자료 열</th><th>처리</th></tr>
   <tr><td>장소</td><td>FCLT_PLC_MCLSF_NM</td><td>장소 중분류</td></tr><tr><td>구조</td><td>BLDG_STRCTR_NM</td><td>'기타 조'는 제외</td></tr><tr><td>시간대·계절</td><td>RCPT_DT</td><td>신고 시각 기준 6시간 구간, 3개월 계절</td></tr>
   <tr><td>발화요인·열원·최초착화물·연소확대물</td><td>IGTN_DMNT_LCLSF_NM, IGTN_HTSRC_NM, FRST_IGOBJ_LCLSF_NM, CMBS_EXPOBJ_LCLSF_NM</td><td>'미상', '해당없음', '기타'는 항목에서 제외(The Discard)</td></tr>
   <tr><td>층·바람·습도</td><td>IGTN_FLR_NM, HR_UNIT_WSPD_INFO, HR_UNIT_HUM</td><td>지하/1/2~5/6층 이상, 9m/s 이상 강풍, 습도 35% 미만 건조</td></tr></table>
   <h4>결과(피해) 4종</h4><ul>${Object.entries(META.outcomes).map(([k, v]) => `<li><b>${SHORT[k]}</b> — ${esc(v)}</li>`).join("")}</ul>
   <p class="small muted">소방청 CSV에는 '같은 건물 안에서 확대 / 인근 건물까지 확대' 같은 범위 변수가 없어, 확대 위험은 소실면적 100㎡ 이상이라는 대리 지표로 정의했습니다. 이 기준은 연구팀이 정한 값이며 바꾸면 결과가 달라집니다.</p></div>
  <div class="card"><h2>규칙 선별 기준과 검증 방법</h2><p>PCY로 최소 지지도 이상인 두 조건 쌍을 찾고, 결과별로 <b>전체 ${META.criteria.min_total}건 이상 · 결과 ${META.criteria.min_outcome}건 이상 · 연관 배수 ${META.criteria.min_ratio}배 이상</b>인 쌍만 후보로 남깁니다(모두 연구팀이 정한 값). 연관 배수 = P(조합 | 결과 있음) ÷ P(조합 | 결과 없음)이며 확률 증가분이 아닙니다. 검증은 규칙을 뽑는 데 쓰지 않은 연도에서 조합이 있을 때와 없을 때의 실제 피해율을 비교한 상대위험도(95% 신뢰구간, 본페로니 보정 병기)로 합니다.</p></div>
  <div class="card"><h2>한계</h2><ul><li>사건 기록의 조건 동시 출현이며 개별 건물의 화재 이력·확률이 아닙니다.</li><li>'장소 전체'로 비교하면 용도 구성 차이가 섞입니다. 같은 용도끼리 비교하려면 장소를 지정하세요.</li><li>미상 항목을 제외했기 때문에, 피해가 커서 원인을 확인하지 못한 화재가 조건 규칙에서 빠집니다.</li><li>시도 경계 지도는 외부 GeoJSON(jsDelivr), 배경 타일은 OpenStreetMap을 브라우저에서 직접 불러옵니다. 읍·면·동 경계와 개별 건물 도형은 자료에 위치 정보가 시군구까지만 있어 기본 제공하지 않고, V-World 키(.env)를 넣으면 건물 도형을 불러오도록 연결해 두었습니다(실제 키로 시험하지 못했습니다).</li><li>점검 우선순위 지표는 연구팀 지표이며 공식 화재안전 진단 등급이 아닙니다.</li></ul></div></div>`;
}

/* ---------- 분석 에이전트 ---------- */
const agent = $("#agent"), alog = $("#agentLog");
$("#agentBtn").onclick = () => { agent.hidden = !agent.hidden; if (!alog.children.length) agentSay("a", "질문하면 실제 분석을 실행합니다. 아래 예시를 눌러 보세요."); };
$("#agentClose").onclick = () => agent.hidden = true;
const EX = ["2025년 경기도 공장 화재에서 재산피해가 컸던 패턴 알려줘", "시도별 인명피해 비율 비교해줘", "공동주택 화재의 확대 위험 높은 조합은?", "2025년 검증에서 재현된 규칙은 몇 개야?", "재산피해 희귀 고피해 사례 알려줘"];
$("#agentEx").innerHTML = EX.map(x => `<button class="chip">${esc(x)}</button>`).join("");
$$("#agentEx .chip").forEach(c => c.onclick = () => { $("#agentQ").value = c.textContent; $("#agentForm").requestSubmit(); });
function agentSay(who, text, applied) {
  const d = document.createElement("div"); d.className = "msg " + who; d.textContent = text;
  if (applied) { const ap = document.createElement("div"); ap.className = "ap"; ap.textContent = "적용 범위 — 연도: " + applied.years + " · 장소: " + applied.place + " · 지역: " + applied.sido + (applied.outcome ? " · 결과: " + applied.outcome : ""); d.appendChild(ap); }
  alog.appendChild(d); alog.scrollTop = alog.scrollHeight;
}
$("#agentForm").onsubmit = async e => {
  e.preventDefault(); const q = $("#agentQ").value.trim(); if (!q) return;
  agentSay("u", q); $("#agentQ").value = "";
  const r = await (await fetch("/api/agent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q }) })).json();
  agentSay("a", r.answer || r.error || "오류가 발생했습니다.", r.applied);
  if (r.solar) agentSay("a", "Solar 해설 (" + r.solar_model + "): " + r.solar);
  if (!r.ok && r.examples) agentSay("a", "이렇게 물어보세요:\n- " + r.examples.join("\n- "));
};

boot();
