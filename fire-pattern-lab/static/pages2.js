/* 시설별 화재여건 · 산불/자연발생 화재 페이지 (app.js의 $, api, fmt, pct, esc, hbars, tag를 그대로 쓴다) */
const MONTHS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"];
function colBars(vals, labels, color = "#ee7a35") {
  const max = Math.max(...vals, 1), W = 24, H = 90;
  return `<svg viewBox="0 0 ${vals.length * (W + 6)} ${H + 22}" width="100%" style="max-width:${vals.length * 34}px" role="img">${vals.map((v, i) => { const h = v / max * H; return `<g><title>${labels[i]} ${fmt(v)}건</title><rect x="${i * (W + 6)}" y="${H - h}" width="${W}" height="${h}" rx="3" fill="${color}"/><text x="${i * (W + 6) + W / 2}" y="${H + 14}" text-anchor="middle" font-size="10" fill="#5d6b78">${labels[i]}</text></g>`; }).join("")}</svg>`;
}
const kpiCard = (t, v, n, c = "") => `<div class="kc"><div class="muted small">${t}</div><div class="kn" ${c ? `style="color:${c}"` : ""}>${v}</div>${n ? `<div class="small muted">${n}</div>` : ""}</div>`;

/* ---------- 시설별 화재여건 ---------- */
async function pageFacilities(root) {
  root.innerHTML = `<div class="muted">워터파크·찜질방·호텔처럼 특수한 시설의 과거 화재 특성을 용도 소분류로 찾아봅니다. <button class="btn" onclick="goMap({k:'building'})">지도에서 건축·구조물 화재 보기 ›</button></div>
   <div class="card" style="margin:14px 0"><div class="ctrls" style="display:flex"><label class="f" style="flex:1">시설 검색<input id="fq" placeholder="예: 워터파크, 찜질방, 호텔, 수영장, 펜션" autocomplete="off"></label><button class="primary" id="fgo">찾기</button></div>
   <div id="fhint" class="small muted" style="margin-top:6px"></div><div id="flist" class="chips" style="margin-top:8px"></div></div>
   <div id="fres"></div>`;
  const load = async () => {
    const qv = $("#fq").value, seq = (pageFacilities.seq = (pageFacilities.seq || 0) + 1);
    const r = await api("/api/facilities", { q: qv });
    if (seq !== pageFacilities.seq || !$("#fhint")) return;  // 늦게 도착한 이전 검색 결과와, 이미 다른 탭으로 넘어간 화면은 버린다
    $("#fhint").textContent = r.hint || "";
    $("#flist").innerHTML = r.items.map(x => `<button class="chip" data-m="${esc(x.m)}" data-s="${esc(x.s)}">${esc(x.s)} <span class="muted">${fmt(x.n)}</span></button>`).join("") || "<span class='muted small'>결과가 없습니다.</span>";
    $$("#flist .chip").forEach(c => c.onclick = () => showFacility(c.dataset.m, c.dataset.s));
    if (r.items.length && qv) showFacility(r.items[0].m, r.items[0].s);
  };
  $("#fgo").onclick = load; $("#fq").onkeydown = e => { if (e.key === "Enter") load(); };
  load();
}
async function showFacility(m, s) {
  const out = $("#fres"); out.innerHTML = "<div class='muted'>계산 중…</div>";
  const r = await api("/api/facility", { m, s });
  if (r.error) { out.innerHTML = `<div class="note">${esc(r.error)}</div>`; return; }
  const K = ["casualty", "heavy_prop", "large_burn", "long_supp"];
  out.innerHTML = `<div class="card"><h2>${esc(r.s)} <span class="muted small">(${esc(r.m)} · 건축·구조물 2021~2025 화재 ${fmt(r.n)}건)</span></h2>
   <div class="kcards" style="grid-template-columns:repeat(4,1fr)">${K.map(k => { const x = r.rates[k], d = x.rate - x.national; return `<div class="kc"><div class="muted small">${SHORT[k]}</div><div class="kn" style="color:${k === "casualty" ? "#c8664a" : "#0e5e55"}">${pct(x.rate)}</div><div class="small muted">${pct(x.lo)}~${pct(x.hi)}</div><div class="small">전국 ${pct(x.national)} ${tag(x.verdict, x.verdict.startsWith("전체보다 높") ? "t-bad" : x.verdict.startsWith("전체보다 낮") ? "t-ok" : "t-gray")}</div></div>`; }).join("")}</div>
   <div class="split2" style="margin-top:14px"><div><h4>어떤 급수의 화재가 많았나</h4>${r.mix && r.mix.classes.length ? `<div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">${donut(r.mix.classes)}<div style="flex:1;min-width:170px">${hbars(r.mix.classes.map(c => ({ l: c.letter + "급 " + c.name.replace(/^.급/, "").replace(/[()]/g, ""), v: c.share, t: pct(c.share), c: CLS_COL[c.letter] })), { w: 120, vw: 50 })}</div></div>` : "<div class='small muted'>급수를 나눌 착화물 정보가 부족합니다.</div>"}
      <div class="small muted">착화물 미상·기타 ${pct(r.mix.unclassified_share)} 제외</div></div>
     <div><h4>주요 발화요인</h4>${hbars(r.causes.map(c => ({ l: c.name, v: c.share, t: pct(c.share), c: "#24718b" })), { w: 110, vw: 50 })}
      <h4 style="margin-top:10px">시간대</h4>${hbars(r.time_share.map(c => ({ l: c.name, v: c.share, t: pct(c.share), c: "#8a6bbf" })), { w: 90, vw: 50 })}</div></div>
   <h4 style="margin-top:12px">월별 건수</h4>${colBars(r.months, MONTHS)}
   <div class="small" style="margin-top:8px">${r.median_floors != null ? `지상 ${r.median_floors}층 안팎(중앙값) · ` : ""}${r.median_prop != null ? `재산피해 중앙값 ${fmt(Math.round(r.median_prop))}천원` : ""}${r.structs.length ? ` · 많은 구조: ${r.structs.map(x => esc(x.name) + " " + fmt(x.n)).join(", ")}` : ""}</div>
   <div class="scale-bar" style="margin-top:8px">${r.mix ? r.mix.scale.map(x => `${x.name} ${pct(x.share)}`).join(" · ") : ""}</div>
   <div class="note" style="margin-top:8px">${esc(r.note)}</div></div>`;
}


/* ---------- 산불·자연발생 화재 ---------- */
async function pageWildfire(root) {
  root.innerHTML = `<div class="muted">소방청 화재현황의 '임야' 화재와 '자연적 요인' 화재를 따로 살펴봅니다. <button class="btn" onclick="goMap({k:'wild'})">지도에서 산불 보기 ›</button> <button class="btn" onclick="goMap({k:'natural'})">지도에서 자연발생 화재 보기 ›</button></div><div id="wf" class="muted" style="margin-top:14px">계산 중…</div>`;
  const w = await api("/api/wildfire");
  if (!$("#wf")) return;   // 불러오는 동안 다른 탭으로 넘어갔으면 그리지 않는다
  const sp = w.split, rr = x => x.rr == null ? "-" : `${num(x.rr)}배 (${num(x.lo)}~${num(x.hi)})`;
  const repro = sp.test.lo > 1 && !(sp.train.lo > 1) ? "훈련 기간에는 뚜렷하지 않았고 검증 기간에서만 나타남" : sp.test.lo > 1 && sp.train.lo > 1 ? "두 기간 모두 재현됨" : "재현되지 않음";
  $("#wf").outerHTML = `<div>
   <div class="kcards" style="grid-template-columns:repeat(4,1fr);margin-top:14px">${kpiCard("임야 화재", fmt(w.n) + "건", `${w.years[0]}~${w.years[1]}년 · 전체 화재의 ${pct(w.share)}`, "#c8664a")}${kpiCard("인명피해 발생", pct(w.casualty.rate), `사망 ${fmt(w.deaths)}명 · 부상 ${fmt(w.injured)}명`)}${kpiCard("진화 60분 이상", pct(w.long.rate), `중앙값 ${Math.round(w.median_supp_min)}분`)}${kpiCard("자연적 요인 화재", fmt(w.natural.n) + "건", `전체의 ${pct(w.natural.share)} · 대부분 건축·구조물`)}</div>
   <div class="card" style="margin-top:14px"><div class="split2"><div><h3>월별 임야 화재</h3>${colBars(w.by_month, MONTHS, "#c8664a")}<div class="small muted">봄(2~5월)에 집중됩니다. 건조한 계절과 영농철 소각이 겹치기 때문으로 해석되지만, 이 자료만으로 원인을 증명하지는 못합니다.</div></div>
    <div><h3>연도별</h3>${colBars(Object.values(w.by_year), Object.keys(w.by_year).map(y => String(y).slice(2)), "#24718b")}</div></div></div>
   <div class="card" style="margin-top:14px"><div class="split2"><div><h3>발화 원인(소분류)</h3>${hbars(w.causes.map(c => ({ l: c.name, v: c.n, t: fmt(c.n) + " · " + pct(c.share), c: "#ee7a35" })), { w: 130, vw: 100 })}<div class="small muted">미상 제외. 쓰레기·논밭두렁 소각과 담배꽁초 같은 부주의가 대부분입니다.</div></div>
    <div><h3>발생 장소</h3>${hbars(w.places.map(c => ({ l: c.name, v: c.n, t: fmt(c.n), c: "#5b8c3a" })), { w: 100, vw: 60 })}<h3 style="margin-top:12px">시도별 상위</h3>${hbars(w.sido.map(c => ({ l: c.name, v: c.n, t: fmt(c.n), c: "#2c6fa8" })), { w: 120, vw: 60 })}</div></div></div>
   <div class="card" style="margin-top:14px"><h3>건조·강풍이면 오래 타는가</h3>
    <div class="tw"><table><tr><th>기상 조건</th><th class="n">건수</th><th class="n">진화 60분 이상</th><th class="n">인명피해</th></tr>${w.weather.map(x => `<tr><td>${esc(x.name)}</td><td class="n">${fmt(x.n)}</td><td class="n">${x.long ? pct(x.long.rate) + `<div class="small muted">${pct(x.long.lo)}~${pct(x.long.hi)}</div>` : "-"}</td><td class="n">${x.casualty ? pct(x.casualty.rate) : "-"}</td></tr>`).join("")}</table></div>
    <h4 style="margin-top:10px">연도 분리 확인 (건조 + 바람 5m/s 이상 → 진화 60분 이상)</h4>
    <table><tr><th>기간</th><th class="n">해당 건수</th><th class="n">해당 vs 비해당</th><th class="n">상대위험도(95%)</th></tr>
     ${["train", "test"].map(k => `<tr><td>${sp[k].years[0]}~${sp[k].years[1]}년 ${k === "train" ? "(훈련)" : "(검증)"}</td><td class="n">${fmt(sp[k].n_with)}</td><td class="n">${pct(sp[k].rate_with)} vs ${pct(sp[k].rate_without)}</td><td class="n">${rr(sp[k])}</td></tr>`).join("")}</table>
    <div class="note" style="margin-top:8px"><b>${repro}.</b> 훈련 기간(2020~2023)에는 상대위험도의 신뢰구간이 1을 포함하고, 검증 기간(2024~2025)에는 1을 넘습니다. 한 번의 분리 검증이라 확정적이지 않으며 기상 값은 신고 시점의 관측 단위 자료입니다.</div></div>
   <div class="card" style="margin-top:14px"><h3>자연발생 화재(발화요인 '자연적 요인')</h3>
    <div class="split2"><div>${hbars(w.natural.sub.map(c => ({ l: c.name, v: c.n, t: fmt(c.n), c: "#8a6bbf" })), { w: 130, vw: 50 })}</div><div>${hbars(Object.entries(w.natural.by_type).map(([k, v]) => ({ l: k, v, t: fmt(v), c: "#6f7f8c" })), { w: 130, vw: 50 })}</div></div>
    <div class="small muted" style="margin-top:6px">자연발생은 임야에서는 ${fmt(w.natural.by_type["임야"] || 0)}건뿐입니다. 임야 화재의 대부분은 사람의 부주의이고, 자연적 요인은 건축·구조물과 쓰레기 화재 쪽에 더 많이 기록되어 있습니다(예: 돋보기 효과).</div></div>
   <div class="card" style="margin-top:14px"><h3>화재 유형별 비교</h3><div class="tw"><table><tr><th>유형</th><th class="n">건수</th><th class="n">인명피해율</th></tr>${Object.entries(w.types).sort((a, b) => b[1].n - a[1].n).map(([k, v]) => `<tr><td>${esc(k)}</td><td class="n">${fmt(v.n)}</td><td class="n">${pct(v.casualty)}</td></tr>`).join("")}</table></div></div>
   <div class="note" style="margin-top:14px"><b>한계</b><ul class="small">${w.notes.map(n => `<li>${esc(n)}</li>`).join("")}<li>산림청의 산불 통계(피해 면적, 원인, 대형산불 여부)를 연결하면 규모별 분석이 가능합니다. 지금은 연결하지 않았습니다.</li></ul></div></div>`;
}


/* ---------- 시군구 순위표: 행을 누르면 지도에서 그 시군구가 열린다 ---------- */
async function pageRanking(root) {
  root.innerHTML = `<div class="muted">전국 250개 시군구를 화재 건수·인구 대비·피해 비율로 줄 세웁니다. 행을 누르면 지도에서 그 지역이 열립니다.</div>
   <div class="card" style="margin:14px 0"><div class="ctrls" style="display:flex;gap:10px;flex-wrap:wrap">
    <label class="f">화재 종류<select id="rk">${Object.entries(KIND_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}</select></label>
    <label class="f">순위 기준<select id="rm">${Object.entries(METRICS).map(([k, v]) => `<option value="${k}" ${k === "pop" ? "selected" : ""}>${v[0]}</option>`).join("")}</select></label>
    <label class="f">순서<select id="ro"><option value="d">높은 순</option><option value="a">낮은 순</option></select></label>
    <label class="f">시도<select id="rs"><option value="">전체</option></select></label>
    <label class="f">지역 검색<input id="rq" placeholder="예: 구미, 강남" autocomplete="off"></label></div>
   <div id="rnote" class="small muted" style="margin-top:6px"></div></div><div id="rcmp"></div><div id="rtab" class="muted">불러오는 중…</div>`;
  let lim = 30; const sel = new Set(); let cur = {};
  const drawCmp = () => {
    const el = $("#rcmp"); if (!el) return;
    if (!sel.size) { el.innerHTML = ""; return; }
    const keys = [...sel], k = cur.k; if (!k) return;
    const cell = (key, f) => { const r = k.rows[key]; if (!r) return "-"; const g = cur.gm[key]; return ({ n: fmt(r.n) + "건", pop: r.pop > 0 ? (r.n / cur.yrs / r.pop * 1e5).toFixed(1) + "건" : "-", cas: r.n >= 30 ? pct(r.cas / r.n) : "참고용(30건 미만)", big: r.n >= 30 ? pct(r.big / r.n) : "참고용(30건 미만)", people: r.pop > 0 ? fmt(r.pop) + "명" : "-", grade: g ? `${g.grade}등급 · ${GRADE_LABEL[g.grade]}` : "-", rank: cur.rankOf[key] ? cur.rankOf[key] + "위" : "-" })[f]; };
    const rows = [["건수", "n"], ["인구", "people"], ["10만 명당 연평균", "pop"], ["인명피해 비율", "cas"], ["크게 번진 비율", "big"], ["지역 화재 등급(추정)", "grade"], ["현재 순위 기준 전국 순위", "rank"]];
    el.innerHTML = `<div class="card" style="margin-bottom:14px"><b>두 지역 비교</b> <span class="muted small">${esc(k.meta.period)} · ${esc(KIND_LABEL[$("#rk").value])}${keys.length < 2 ? " · 하나 더 고르세요" : ""}</span>
     <div class="tw"><table><tr><th></th>${keys.map(x => `<th>${esc(x.replace("|", " "))}</th>`).join("")}</tr>${rows.map(([l, f]) => `<tr><td>${l}</td>${keys.map(x => `<td class="n">${cell(x, f)}</td>`).join("")}</tr>`).join("")}</table></div>
     <div class="small muted">인구는 주민등록 기준이라 통근·관광이 많은 곳은 건수 대비 인구가 작게 잡혀 수치가 높아질 수 있습니다.</div>
     <button class="btn" id="rclr" style="margin-top:6px">비교 지우기</button></div>`;
    $("#rclr").onclick = () => { sel.clear(); $$(".rcb").forEach(c => { c.checked = false; }); drawCmp(); };
  };
  const draw = async () => {
    const kind = $("#rk").value, m = $("#rm").value;
    const k = await loadKind(kind, null); if (!$("#rtab")) return;
    const gm = kind === "building" ? await ensureGradeMap() : {};
    if (!$("#rtab")) return;
    const yrs = k.meta.years, sidos = [...new Set(Object.keys(k.rows).map(x => x.split("|")[0]))].sort();
    const rs = $("#rs"); if (rs.options.length === 1) sidos.forEach(x => rs.add(new Option(x, x)));
    const need = METRICS[m][2], val = { n: r => r.n, pop: r => r.pop > 0 ? r.n / yrs / r.pop * 1e5 : null, cas: r => r.n >= 30 ? r.cas / r.n : null, big: r => r.n >= 30 ? r.big / r.n : null }[m];
    const q = $("#rq").value.trim(), sf = rs.value, all = Object.entries(k.rows).map(([key, r]) => ({ key, r, v: val(r) })).filter(x => x.v != null);
    all.sort((a, b) => b.v - a.v); all.forEach((x, i) => { x.rank = i + 1; });          // 순위는 전국 기준(검색·시도 필터와 무관)
    let rows = all.filter(x => (!sf || x.key.startsWith(sf + "|")) && (!q || x.key.includes(q)));
    if ($("#ro").value === "a") rows = rows.slice().reverse();
    $("#rnote").textContent = `${k.meta.period} · ${KIND_LABEL[kind]}${need ? ` · 건수 ${need}건 미만 지역은 비율이 불안정해 순위에서 뺐습니다` : ""}${m === "pop" ? " · 인구는 주민등록 기준이라 통근·관광이 많은 도심은 높게 나올 수 있습니다" : ""}.`;
    const fm = (x, f) => f === "pop" ? (x.pop > 0 ? (x.n / yrs / x.pop * 1e5).toFixed(1) : "-") : f === "cas" ? (x.n >= 30 ? pct(x.cas / x.n) : "-") : (x.n >= 30 ? pct(x.big / x.n) : "-");
    const shown = rows.slice(0, lim), hasG = kind === "building";
    $("#rtab").innerHTML = rows.length ? `<div class="tw"><table class="rtable"><tr><th>비교</th><th class="n">순위</th><th>지역</th><th class="n">건수</th><th class="n">10만 명당(연)</th><th class="n">인명피해</th><th class="n">크게 번진</th>${hasG ? "<th>등급(추정)</th>" : ""}</tr>
     ${shown.map(x => `<tr class="rrow" data-g="${esc(x.key)}"><td><input type="checkbox" class="rcb" data-g="${esc(x.key)}" ${sel.has(x.key) ? "checked" : ""} aria-label="비교에 추가"></td><td class="n">${x.rank}</td><td>${esc(x.key.replace("|", " "))}</td><td class="n">${fmt(x.r.n)}</td><td class="n">${fm(x.r, "pop")}</td><td class="n">${fm(x.r, "cas")}</td><td class="n">${fm(x.r, "big")}</td>${hasG ? `<td>${gm[x.key] ? `<span class="gb g${gm[x.key].grade}" style="padding:2px 8px;font-size:12px">${gm[x.key].grade}등급</span>` : "-"}</td>` : ""}</tr>`).join("")}</table></div>
     ${rows.length > lim ? `<div style="text-align:center;margin:10px"><button class="btn" id="rmore">더 보기 (${fmt(rows.length - lim)}곳 남음)</button></div>` : ""}` : "<div class='note'>조건에 맞는 지역이 없습니다.</div>";
    cur = { kind, yrs, k, gm, rankOf: Object.fromEntries(all.map(x => [x.key, x.rank])), mlabel: METRICS[m][0] };
    $$(".rcb").forEach(cb => { cb.onclick = e => e.stopPropagation(); cb.onchange = () => { if (cb.checked) { if (sel.size >= 2) { cb.checked = false; $("#rnote").textContent = "비교는 두 곳까지 고를 수 있습니다. 하나를 해제한 뒤 선택하세요."; return; } sel.add(cb.dataset.g); } else sel.delete(cb.dataset.g); drawCmp(); }; });
    drawCmp();
    $$(".rrow").forEach(tr => tr.onclick = () => goMap({ k: kind, m: m === "pop" || m === "cas" || m === "big" ? m : "n", g: tr.dataset.g }));
    const more = $("#rmore"); if (more) more.onclick = () => { lim += 50; draw(); };
  };
  ["rk", "rm", "ro", "rs"].forEach(id => { $("#" + id).onchange = () => { lim = 30; draw(); }; });
  $("#rq").oninput = () => { lim = 30; draw(); };
  draw();
}

/* ---------- 자료실: 시설·산불·연구 기록·데이터 출처를 한 화면의 탭으로 ---------- */
const HUB_TABS = [["fac", "시설별 화재여건"], ["wild", "산불·자연발생 화재"], ["rank", "시군구 순위"], ["rec", "연구 기록"], ["src", "데이터 출처"]];
function pageHub(tab = "fac") {
  app.innerHTML = `<div style="width:100%"><div class="hub"><div class="eyebrow2">REFERENCE</div><h1>자료실</h1>
   <div class="tabs" id="hubtabs">${HUB_TABS.map(([k, t]) => `<button data-k="${k}" class="${k === tab ? "on" : ""}">${t}</button>`).join("")}</div></div><div id="hubBody"></div></div>`;
  const show = k => {
    $$("#hubtabs button").forEach(b => b.classList.toggle("on", b.dataset.k === k));
    try { history.replaceState({}, "", "/info#" + k); } catch (e) { /* 주소 표시만 생략 */ }
    const body = $("#hubBody"); body.innerHTML = "";
    const host = document.createElement("div"); host.className = k === "fac" || k === "wild" || k === "rank" ? "page" : ""; body.append(host);   // 탭마다 새 칸을 쓰므로 늦게 끝난 이전 탭이 덮어쓰지 못한다
    ({ fac: pageFacilities, wild: pageWildfire, rank: pageRanking, rec: pageRecord, src: pageSources })[k](host);
  };
  $$("#hubtabs button").forEach(b => b.onclick = () => show(b.dataset.k));
  show(tab);
}
const hubFromHash = d => HUB_TABS.some(([k]) => k === location.hash.slice(1)) ? location.hash.slice(1) : d;
ROUTES["/info"] = () => pageHub(hubFromHash("fac"));
ROUTES["/special"] = ROUTES["/info"];
ROUTES["/facilities"] = () => pageHub("fac"); ROUTES["/wildfire"] = () => pageHub("wild");
ROUTES["/research-record"] = () => pageHub("rec");
ROUTES["/lab"] = () => pageHub("rec");
ROUTES["/sources"] = () => pageHub("src");

/* ---------- 설정: API 키 입력 (이 컴퓨터의 .env 파일에만 저장된다) ---------- */
async function pageSettings() {
  app.innerHTML = `<div class="page"><div class="eyebrow2">SETTINGS</div><h1>API 키 설정</h1>
   <div class="muted">입력한 키는 이 컴퓨터의 프로젝트 폴더(.env 파일)에만 저장되고, 화면에는 다시 표시되지 않습니다. 저장 후 사이트를 껐다 켜면 가장 확실합니다.</div>
   <div id="keys" class="card" style="margin-top:14px">불러오는 중…</div></div>`;
  const j = await api("/api/keys");
  $("#keys").innerHTML = Object.entries(j).map(([k, v]) => `<div style="margin-bottom:16px"><b>${esc(v.label)}</b> ${v.set ? tag("저장됨", "t-ok") : tag("없음", "t-gray")}
    <div style="display:flex;gap:8px;margin-top:6px"><input type="password" id="k_${k}" placeholder="${v.set ? "새 키를 넣으면 바꿉니다" : "여기에 붙여 넣으세요"}" autocomplete="off" style="flex:1"><button class="primary" data-k="${k}">저장</button></div><div class="small muted" id="m_${k}"></div></div>`).join("");
  $("#keys").insertAdjacentHTML("afterend", `<div class="card" style="margin-top:14px"><b>읍면동 화재 자료 받기</b>
    <div class="small muted" style="margin:4px 0 8px">공공데이터포털 키가 있어야 합니다. 시도·연도별로 나눠 받아 저장하며, 하루 호출 한도에 가까워지면 멈추고 다음 날 이어서 받습니다. 받는 동안 이 창을 닫아도 됩니다.</div>
    <button class="primary" id="emdgo">자료 받기 시작</button> <span id="emdmsg" class="small muted"></span>
    <div style="height:8px;background:#e8eef2;border-radius:6px;margin-top:8px"><div id="emdbar" style="height:8px;width:0;background:#24718b;border-radius:6px"></div></div></div>`);
  const poll = async () => {
    const p = await api("/api/emd-progress"); if (!$("#emdmsg")) return;
    $("#emdbar").style.width = (p.done / p.total * 100) + "%";
    $("#emdmsg").textContent = p.quota ? p.msg : p.error ? "오류: " + p.error : p.running ? `받는 중… ${p.msg} (${p.done}/${p.total}, 호출 ${p.calls}건)` : p.finished ? "모두 받았습니다 ✓" : p.has_data ? (p.msg || "저장된 자료가 있습니다.") : "아직 받지 않았습니다.";
    if (p.running) setTimeout(poll, 2000);
  };
  $("#emdgo").onclick = async () => { const r = await (await fetch("/api/emd-start", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" })).json(); if (r.error) $("#emdmsg").textContent = r.error; else setTimeout(poll, 500); };
  poll();
  $$("#keys button").forEach(b => b.onclick = async () => {
    const k = b.dataset.k, el = $("#k_" + k), m = $("#m_" + k);
    const r = await (await fetch("/api/save-key", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: k, value: el.value }) })).json();
    m.textContent = r.ok ? "저장했습니다 ✓" : (r.error || "저장하지 못했습니다."); if (r.ok) el.value = "";
  });
}
ROUTES["/settings"] = pageSettings;
