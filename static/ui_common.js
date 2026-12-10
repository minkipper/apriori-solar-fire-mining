// 재난 화면들(hazards.js 전국 탭, local.js 구 기준 홈·지도)이 함께 쓰는 작은 도구.
// 단계 색은 이름이 아니라 순위(rank)로 정한다: 재난마다 이름(주의, 나쁨 ...)이 달라도 색은 같다.
window.HZUI = (() => {
  "use strict";
  const RANK_COLORS = { "-1": "#94a3b8", 0: "#22c55e", 1: "#eab308", 2: "#f97316", 3: "#dc2626" };
  // 시간표·작은 막대처럼 면이 넓은 곳에 쓰는 옅은 색
  const RANK_TINTS = { "-1": "#f1f5f9", 0: "#dcfce7", 1: "#fde68a", 2: "#fdba74", 3: "#fca5a5" };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const color = (rank) => RANK_COLORS[rank] || RANK_COLORS[-1];
  const tint = (rank) => RANK_TINTS[rank] || RANK_TINTS[-1];
  // 단계 색 위 글자색: 밝은 색(회색·초록·노랑·주황)에는 진한 글자, 빨강에는 흰 글자. 명암비 4.5:1 이상 (WCAG AA)
  //   진한 글자 #0f172a: 회색 6.96, 초록 7.83, 노랑 9.31, 주황 6.37 / 흰 글자: 빨강 4.83. 홈 상단 띠(local.css .home-hero)도 같은 규칙
  const RANK_TEXT = { 3: "#ffffff" };
  const textColor = (rank) => RANK_TEXT[rank] || "#0f172a";
  const badge = (level, rank) => `<span class="hz-badge" style="background:${color(rank)};color:${textColor(rank)}">${esc(level)}</span>`;
  // Open-Meteo 데이터(CC BY 4.0)를 보이는 곳마다 붙이는 출처 링크 (https://open-meteo.com/en/licence)
  const ATTRIBUTION = `<a href="https://open-meteo.com/" target="_blank" rel="noopener">Weather data by Open-Meteo.com</a> (CC BY 4.0, 대기질은 Copernicus CAMS)`;
  // 서버 응답의 forecast {fetched_at, stale} (scripts/forecast_hazards.py forecast_info).
  // stale이면 예보 서버에 닿지 않아 지난 예보를 쓰는 중이라고 눈에 띄게 알린다
  const staleHtml = (fc) =>
    fc && fc.stale ? `<p class="hz-warn">예보 서버에 닿지 않아 ${esc(fc.fetched_at)}에 받은 지난 예보를 보여줘요.</p>` : "";
  const fetchedText = (fc) => (fc && fc.fetched_at ? `${fc.fetched_at.slice(11)}에 받은 예보` : "");
  return { RANK_COLORS, esc, color, tint, textColor, badge, ATTRIBUTION, staleHtml, fetchedText };
})();
