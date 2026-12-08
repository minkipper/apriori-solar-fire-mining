// 재난 탭: 화재(app.js) ↔ 폭염. 폭염은 시도 17곳의 최고기온(예보 또는 과거 날짜)과
// 온열질환 패턴으로 위험 단계를 보여주는 '전국 상황판' 시험판이다. 서버: /api/heat/overview
(() => {
  "use strict";

  const LEVEL_COLORS = { 경고: "#dc2626", 주의: "#f97316", 관심: "#eab308", 낮음: "#22c55e", "정보 없음": "#94a3b8" };
  // 오른쪽 목록 패널에 가리지 않게 한반도를 왼쪽으로 조금 밀어 둔다
  const KOREA_VIEW = { center: [36.0, 129.4], zoom: 7 };

  const map = window.__riskMap;
  if (!map) return;

  const layer = L.layerGroup();
  const panel = document.getElementById("heat-panel");
  const body = document.getElementById("heat-body");
  const modeBtns = document.querySelectorAll("[data-heatmode]");
  let fireView = null;
  let heatMode = "forecast";
  let lastData = null;

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  // "나이:80+" → "나이 80+", "장소:논밭" → "논밭"
  const shortItem = (it) => esc(/^(장소|시도|실내외):/.test(it) ? it.replace(/^[^:]+:/, "") : it.replace(":", " "));
  const fmtT = (t) => (t === null || t === undefined ? "-" : `${t.toFixed(1)}°`);
  const dayLabel = (d, i, mode) => (mode === "past" ? d : i === 0 ? "오늘" : "내일");

  function badge(level) {
    return `<span class="heat-badge" style="background:${LEVEL_COLORS[level] || "#94a3b8"}">${esc(level)}</span>`;
  }

  function regionHtml(r, mode) {
    const days = r.days
      .map((d, i) => `<span class="heat-day">${dayLabel(d.date, i, mode)} <strong>${fmtT(d.tmax)}</strong> ${badge(d.level)}</span>`)
      .join("");
    const w = r.worst;
    const evidence = w.vs_average
      ? `<div class="heat-evidence">이 기온 구간에서 시도 하루 환자 수는 평균의 <strong>${w.vs_average}배</strong>였어요.</div>`
      : "";
    const pats = r.patterns.length
      ? `<ul class="heat-patterns">${r.patterns
          .map((p) => `<li>${p.items.map(shortItem).join(" + ")} <span class="muted">· 우연보다 ${p.lift}배 자주 (${p.count.toLocaleString()}명)</span></li>`)
          .join("")}</ul>`
      : "";
    return `<div class="heat-region" data-sido="${esc(r.sido)}">
      <div class="heat-region-head"><strong>${esc(r.sido)}</strong>${badge(w.level)}</div>
      <div class="heat-days">${days}</div>
      ${evidence}
      ${w.rank >= 1 ? `<div class="heat-sub">주의할 사람·장소</div>${pats}` : ""}
    </div>`;
  }

  function render(data) {
    lastData = data;
    layer.clearLayers();
    data.regions.forEach((r) => {
      const w = r.worst;
      const m = L.circleMarker([r.lat, r.lon], {
        radius: 9 + 4 * Math.max(0, w.rank),
        color: "#fff",
        weight: 2,
        fillColor: LEVEL_COLORS[w.level] || "#94a3b8",
        fillOpacity: 0.9,
      });
      m.bindTooltip(`${r.sido} · ${w.level} (${fmtT(w.tmax)})`, { direction: "top" });
      m.on("click", () => {
        const el = body.querySelector(`[data-sido="${CSS.escape(r.sido)}"]`);
        if (el) {
          el.scrollIntoView({ behavior: "smooth", block: "center" });
          el.classList.add("flash");
          setTimeout(() => el.classList.remove("flash"), 1200);
        }
      });
      m.addTo(layer);
    });

    const counts = {};
    data.regions.forEach((r) => (counts[r.worst.level] = (counts[r.worst.level] || 0) + 1));
    const when = data.mode === "past" ? `${esc(data.days[0])} (과거 기록)` : "오늘·내일 예보";
    const summary = ["경고", "주의", "관심"].filter((l) => counts[l]).map((l) => `${l} ${counts[l]}곳`).join(" · ") || "주의가 필요한 시도 없음";
    const legend = data.levels
      .map((l) => `<span class="heat-legend-item">${badge(l.level)} ${l.min_tmax ? `${l.min_tmax}° 이상` : "30° 미만"}${l.vs_average ? ` · 환자 ${l.vs_average}배` : ""}</span>`)
      .join("");
    const noTemp = data.has_temperature_rules
      ? ""
      : `<p class="heat-warn">기온별 환자 수가 아직 없어요. PC에서 <code>python scripts/fetch_heat_weather.py</code> → <code>python scripts/mine_heat_rules.py</code>를 실행하면 근거 배수가 채워져요.</p>`;

    body.innerHTML = `
      <p class="heat-summary"><strong>${when}</strong> 기준: ${summary}</p>
      <div class="heat-legend">${legend}</div>
      ${noTemp}
      ${data.regions.map((r) => regionHtml(r, data.mode)).join("")}
      <p class="heat-note">${esc(data.note)} 환자 데이터: ${esc(data.source.cases || "")} ${Array.isArray(data.source.years) ? data.source.years.join("-") : ""}년 ${data.source.n_cases ? data.source.n_cases.toLocaleString() + "명" : ""}. 기온: ${esc(data.source.weather)}.</p>`;
  }

  async function load() {
    body.innerHTML = `<p class="muted">시도별 기온과 위험 단계를 불러오는 중...</p>`;
    let url = "/api/heat/overview";
    if (heatMode === "past") url += "?date=hottest"; // 서버가 과거 기록에서 가장 더웠던 날을 고른다
    try {
      const resp = await fetch(url);
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "불러오기 실패");
      render(data);
    } catch (err) {
      const hint = heatMode === "forecast" ? " 인터넷 연결을 확인하거나, '가장 더웠던 날'로 과거 기록을 보세요." : "";
      body.innerHTML = `<p class="heat-warn">폭염 정보를 불러오지 못했어요.${hint}<br/><span class="muted">${esc(err.message)}</span></p>`;
    }
  }

  function enterHeat() {
    fireView = { center: map.getCenter(), zoom: map.getZoom() };
    document.body.classList.add("hazard-heat");
    panel.classList.remove("hidden");
    layer.addTo(map);
    map.setView(KOREA_VIEW.center, KOREA_VIEW.zoom);
    load();
  }

  function leaveHeat() {
    document.body.classList.remove("hazard-heat");
    panel.classList.add("hidden");
    map.removeLayer(layer);
    if (fireView) map.setView(fireView.center, fireView.zoom);
  }

  document.querySelectorAll("[data-hazard]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const heat = btn.dataset.hazard === "heat";
      if (heat === document.body.classList.contains("hazard-heat")) return;
      document.querySelectorAll("[data-hazard]").forEach((b) => b.classList.toggle("active", b === btn));
      if (heat) enterHeat();
      else leaveHeat();
    });
  });

  modeBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      heatMode = btn.dataset.heatmode;
      modeBtns.forEach((b) => b.classList.toggle("active", b === btn));
      load();
    });
  });
})();
