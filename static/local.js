// 재난관리구: 서울 구 하나를 기준으로 한 첫 화면(홈)과, 카드를 누르면 들어가는 재난별 지도.
//
// 화면은 주소의 # 뒤로 나눈다 (뒤로 가기가 그대로 된다)
//   #home         ① 홈: 이 구의 재난 카드 · 시간표 · 예방 안내
//   #map/air      ② 재난 지도: 서울 25개 구 단계 + 고른 구 설명 (air 자리에 재난 키)
//   #fire         건물 화재 지도 (app.js)를 이 구 가운데로
//   #nation       전국 탭·건물 지도 (app.js, hazards.js) 그대로
//
// 서버: /api/local/places, /api/local/home?gu=, /api/local/map?hazard=&gu= (scripts/local_service.py)
// 재난 목록·순서·문구는 모두 서버가 정한다. 재난을 추가해도 이 파일은 고치지 않는다 (docs/local-home.md).
(() => {
  "use strict";

  const map = window.__riskMap;
  if (!map) return;
  const { esc, color, tint, badge, ATTRIBUTION, staleHtml, fetchedText } = window.HZUI;

  const STORE_KEY = "jaenan.gu"; // 고른 구를 브라우저에 기억
  const SEOUL_BOX = { minLat: 37.41, maxLat: 37.72, minLon: 126.76, maxLon: 127.19 }; // '내 위치로'가 서울인지 볼 때
  const FIRE_ZOOM = 16; // 건물 화재 지도는 이 줌부터 건물을 불러온다 (app.js)
  const NARROW = window.matchMedia("(max-width: 780px)");

  const $ = (id) => document.getElementById(id);
  const els = {
    select: $("gu-select"),
    when: $("home-when"),
    hero: $("home-hero"),
    cards: $("home-cards"),
    calm: $("home-calm"),
    mini: $("home-mini"),
    miniTitle: $("home-mini-title"),
    miniLink: $("home-mini-link"),
    timeline: $("home-timeline"),
    tips: $("home-tips"),
    foot: $("home-foot"),
    panel: $("gu-panel"),
    back: $("gu-back"),
    tabs: $("gu-tabs"),
    body: $("gu-body"),
    days: $("gu-days"),
  };

  const state = {
    places: [], // [{name, lat, lon}]
    defaultGu: "강남구",
    gu: null,
    boundaries: null, // GeoJSON (data/seoul_gu.geojson)
    home: null, // 마지막 /api/local/home 응답
    mapData: null, // 마지막 /api/local/map 응답
    hazard: null, // 지도에서 보고 있는 재난 키
    day: 0, // 지도 색 기준 날짜 (0 오늘, 1 내일)
    seq: 0, // 늦게 온 예전 응답이 화면을 덮지 않게
  };
  const layer = L.layerGroup();
  let savedView = null; // 홈·구 지도에 들어오기 전 건물 지도 위치

  // ── 작은 도구 ─────────────────────────────────────────────

  const getJson = async (url) => {
    const resp = await fetch(url);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || "불러오기 실패");
    return data;
  };
  const hourText = (h) => `${h}시`;
  const valueText = (v, unit) => (v === null || v === undefined ? "-" : `${Math.round(v * 10) / 10}${unit}`);
  const placeRankText = (e) => (e.place_rank ? `서울 ${e.place_count}개 구 중 ${e.place_rank}번째로 심해요` : "");
  const peakText = (e) => (e.hourly ? `가장 나쁜 때 ${hourText(e.hourly.peak.hour)}쯤 (${valueText(e.hourly.peak.value, e.hourly.unit)})` : "");

  function tomorrowText(e) {
    const t = e.tomorrow;
    if (!t || t.rank < 0) return "";
    const diff = t.rank - e.today.rank;
    const how = diff < 0 ? "좋아져요" : diff > 0 ? "나빠져요" : "비슷해요";
    return `내일은 '${t.level}' (${t.display}), ${how}`;
  }

  // 24시간 막대 (값 높이, 단계 색). 기온처럼 낮을수록 나쁜 값도 '나쁜 쪽이 길게' 그린다
  function barsHtml(hourly, cls) {
    if (!hourly) return "";
    const vals = hourly.values.filter((v) => v !== null);
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    const lowerWorse = hourly.lower_is_worse;
    return `<div class="${cls}">${hourly.values
      .map((v, h) => {
        if (v === null) return `<i style="height:4%;background:${tint(-1)}"></i>`;
        const t = hi === lo ? 0.6 : (lowerWorse ? hi - v : v - lo) / (hi - lo);
        return `<i title="${hourText(h)} ${esc(valueText(v, hourly.unit))}" style="height:${Math.round(20 + 80 * t)}%;background:${color(hourly.ranks[h])}"></i>`;
      })
      .join("")}</div>`;
  }

  // ── 구 고르기 ─────────────────────────────────────────────

  function setGu(gu, { reload = true } = {}) {
    if (!state.places.some((p) => p.name === gu)) gu = state.defaultGu;
    state.gu = gu;
    els.select.value = gu;
    els.back.textContent = `← ${gu} 홈`;
    try {
      localStorage.setItem(STORE_KEY, gu);
    } catch {
      /* 저장이 막힌 브라우저면 이번만 기억 */
    }
    if (reload) route();
  }

  function locate() {
    if (!navigator.geolocation) {
      els.when.textContent = "이 브라우저는 위치를 알려주지 않아요.";
      return;
    }
    els.when.textContent = "위치 확인 중...";
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => {
        const { latitude: lat, longitude: lon } = coords;
        const inSeoul = lat >= SEOUL_BOX.minLat && lat <= SEOUL_BOX.maxLat && lon >= SEOUL_BOX.minLon && lon <= SEOUL_BOX.maxLon;
        if (!inSeoul) {
          els.when.textContent = "지금 위치가 서울 밖이라 구를 바꾸지 않았어요.";
          return;
        }
        const near = state.places.reduce((best, p) => {
          const d = (p.lat - lat) ** 2 + ((p.lon - lon) * Math.cos((lat * Math.PI) / 180)) ** 2;
          return !best || d < best.d ? { name: p.name, d } : best;
        }, null);
        setGu(near.name);
      },
      () => {
        els.when.textContent = "위치를 알 수 없어요. 목록에서 구를 골라 주세요.";
      },
      { timeout: 8000 }
    );
  }

  // ── ① 홈 ─────────────────────────────────────────────────

  function heroHtml(data) {
    const top = data.watch[0];
    if (!top) {
      return `<div class="hero-icon">🙂</div><div><div class="hero-t">오늘 ${esc(data.gu)}</div>
        <div class="hero-h">큰 재난 위험이 없어요</div><div class="hero-s">그래도 아래 '괜찮아요'에서 날씨를 확인해 보세요.</div></div>`;
    }
    const side = [peakText(top), tomorrowText(top)].filter(Boolean).map(esc).join("<br>");
    return `<div class="hero-icon">${top.icon}</div>
      <div><div class="hero-t">오늘 ${esc(data.gu)}에서 가장 주의할 재난</div>
        <div class="hero-h">${esc(top.today.title || top.name)} '${esc(top.today.level)}'</div>
        <div class="hero-s">${esc(top.today.display)}${top.actions[0] ? ` · ${esc(top.actions[0])}` : ""}</div></div>
      ${side ? `<div class="hero-side">${side}</div>` : ""}`;
  }

  function cardHtml(e) {
    const lines = [e.today.display, placeRankText(e)].filter(Boolean).map(esc).join(" · ");
    const tmr = tomorrowText(e);
    return `<a class="home-card" href="#map/${esc(e.key)}" style="border-top-color:${color(e.today.rank)}">
      <div class="hc-head"><span class="hc-icon">${e.icon}</span>${esc(e.name)}${badge(e.today.level, e.today.rank)}<span class="hc-go">지도 →</span></div>
      <div class="hc-text">${lines}${tmr ? `<br>${esc(tmr)}` : ""}</div>
      ${barsHtml(e.hourly, "hc-spark")}
    </a>`;
  }

  function fireCardHtml(fire) {
    return `<a class="home-card fire" href="#fire">
      <div class="hc-head"><span class="hc-icon">${fire.icon}</span>${esc(fire.name)}<span class="hc-go">지도 →</span></div>
      <div class="hc-text">${esc(fire.summary)}</div>
    </a>`;
  }

  function chipHtml(e) {
    const what = e.in_season ? e.today.display : `철 아님 (${e.season})`;
    return `<a class="home-chip" href="#map/${esc(e.key)}">${e.icon} ${esc(e.name)} · ${esc(what)}</a>`;
  }

  // 시간표: 조심할 재난마다 3시간 칸 8개, 칸 안에서 가장 나쁜 단계의 옅은 색
  function timelineHtml(list) {
    const rows = list.filter((e) => e.hourly);
    if (!rows.length) return `<p class="muted">오늘은 시간대별로 조심할 재난이 없어요.</p>`;
    const head = `<span></span>${[0, 3, 6, 9, 12, 15, 18, 21].map((h) => `<span class="tl-h">${h}</span>`).join("")}`;
    const body = rows
      .map((e) => {
        const cells = [0, 1, 2, 3, 4, 5, 6, 7].map((b) => {
          const ranks = e.hourly.ranks.slice(b * 3, b * 3 + 3);
          const r = Math.max(...ranks);
          return `<i class="tl-c" title="${b * 3}~${b * 3 + 3}시 ${esc(e.name)}" style="background:${tint(r)}"></i>`;
        });
        return `<a class="tl-l" href="#map/${esc(e.key)}">${e.icon} ${esc(e.name)}</a>${cells.join("")}`;
      })
      .join("");
    return `<div class="tl">${head}${body}</div>`;
  }

  function tipsHtml(list) {
    const rows = list.filter((e) => e.actions.length);
    if (!rows.length) return `<p class="muted">오늘은 따로 드릴 안내가 없어요.</p>`;
    return rows.map((e) => `<div class="tip-row"><b>${e.icon} ${esc(e.name)}</b><span>${esc(e.actions.slice(0, 2).join(", "))}</span></div>`).join("");
  }

  // 작은 서울 지도 (타일 없이 경계만 SVG로): 가장 주의할 재난의 구별 단계
  function miniMap(data, mapData) {
    const svg = els.mini;
    if (!state.boundaries) {
      svg.innerHTML = "";
      return;
    }
    const feats = state.boundaries.features;
    const pts = feats.flatMap((f) => f.geometry.coordinates[0]);
    const lons = pts.map((p) => p[0]);
    const lats = pts.map((p) => p[1]);
    const [x0, x1, y0, y1] = [Math.min(...lons), Math.max(...lons), Math.min(...lats), Math.max(...lats)];
    const kx = Math.cos((((y0 + y1) / 2) * Math.PI) / 180);
    const s = Math.min(380 / ((x1 - x0) * kx), 280 / (y1 - y0));
    const px = (p) => `${(10 + (p[0] - x0) * kx * s).toFixed(1)},${(290 - (p[1] - y0) * s).toFixed(1)}`;
    const rankOf = (name) => {
      const p = mapData && mapData.places.find((q) => q.name === name);
      return p && p.days[0] ? p.days[0].rank : -1;
    };
    svg.innerHTML = feats
      .map((f) => {
        const mine = f.properties.name === data.gu;
        return `<path d="M${f.geometry.coordinates[0].map(px).join("L")}Z" fill="${mapData ? color(rankOf(f.properties.name)) : "#cbd5e1"}"
          fill-opacity="${mine ? 1 : 0.55}" stroke="${mine ? "#0f172a" : "#fff"}" stroke-width="${mine ? 3 : 1.2}"${mine ? ' stroke-dasharray="6 3"' : ""}><title>${esc(f.properties.name)}</title></path>`;
      })
      .join("");
    const here = state.places.find((p) => p.name === data.gu);
    if (here) {
      const [x, y] = px([here.lon, here.lat]).split(",");
      svg.innerHTML += `<circle cx="${x}" cy="${y}" r="7" fill="#2563eb" stroke="#fff" stroke-width="2.5"/><text x="${+x + 10}" y="${+y + 4}" class="mini-label">${esc(data.gu)}</text>`;
    }
  }

  async function loadHome() {
    const seq = ++state.seq;
    els.hero.className = "home-hero";
    els.hero.innerHTML = `<p class="muted">${esc(state.gu)} 예보를 불러오는 중...</p>`;
    try {
      const data = await getJson(`/api/local/home?gu=${encodeURIComponent(state.gu)}`);
      if (seq !== state.seq) return;
      state.home = data;
      const top = data.watch[0];
      const stale = Boolean(data.forecast && data.forecast.stale);
      els.when.textContent = [`${data.date || ""} 예보`, fetchedText(data.forecast), stale ? "예보 서버에 닿지 않아 지난 예보예요" : ""]
        .filter(Boolean)
        .join(" · ");
      els.when.classList.toggle("stale", stale);
      els.hero.className = "home-hero" + (top ? ` rank-${top.today.rank}` : " calm");
      els.hero.innerHTML = heroHtml(data);
      els.cards.innerHTML = data.watch.map(cardHtml).join("") + fireCardHtml(data.fire);
      els.calm.innerHTML = data.calm.map(chipHtml).join("") || `<span class="muted">없어요</span>`;
      els.timeline.innerHTML = timelineHtml(data.watch);
      els.tips.innerHTML = tipsHtml(data.watch);
      const errs = (data.errors || []).map((e) => `${e.name} 예보를 못 받았어요`).join(" · ");
      els.foot.innerHTML = [errs, data.footer].filter(Boolean).map(esc).join(" ") + ` ${ATTRIBUTION}`;
      // 작은 지도: 가장 주의할 재난 (없으면 첫 재난)
      const key = top ? top.key : (data.calm[0] || {}).key;
      els.miniLink.href = key ? `#map/${key}` : "#home";
      els.miniTitle.innerHTML = `서울에서 ${esc(data.gu)} <span>${esc(top ? top.name : "")} 기준 · 누르면 크게</span>`;
      miniMap(data, null);
      if (key) {
        const md = await getJson(`/api/local/map?hazard=${encodeURIComponent(key)}&gu=${encodeURIComponent(state.gu)}`).catch(() => null);
        if (seq === state.seq) miniMap(data, md);
      }
    } catch (err) {
      if (seq !== state.seq) return;
      els.hero.className = "home-hero calm";
      els.hero.innerHTML = `<p class="hz-warn">예보를 불러오지 못했어요. 인터넷 연결을 확인해 주세요.<br><span class="muted">${esc(err.message)}</span></p>`;
    }
  }

  // ── ② 재난 지도 ───────────────────────────────────────────

  function tabsHtml() {
    const list = state.home ? [...state.home.watch, ...state.home.calm] : [];
    const order = list.length ? list : [{ key: state.hazard, icon: "", name: state.mapData ? state.mapData.name : "" }];
    return (
      order
        .map((e) => `<a class="gu-tab${e.key === state.hazard ? " on" : ""}" href="#map/${esc(e.key)}" role="tab">${e.icon} ${esc(e.name)}</a>`)
        .join("") + `<a class="gu-tab" href="#fire">🔥 화재</a>`
    );
  }

  function panelHtml(data) {
    const d = data.detail;
    const today = d.today;
    const rows = [
      d.hourly ? ["가장 나쁜 때", `${hourText(d.hourly.peak.hour)}쯤 (${valueText(d.hourly.peak.value, d.hourly.unit)})`] : null,
      d.place_rank ? ["서울에서", `${d.place_count}개 구 중 ${d.place_rank}번째로 심해요`] : null,
      d.neighbors.length ? ["주변 구", d.neighbors.map((n) => `${n.name} ${n.level}`).join(" · ")] : null,
      d.tomorrow ? ["내일", `${d.tomorrow.level} (${d.tomorrow.display})`] : null,
    ].filter(Boolean);
    const chart = d.hourly
      ? `<div class="gp-sub">오늘 시간별 ${esc(d.hourly.label)} (${esc(d.hourly.unit)})</div>${barsHtml(d.hourly, "gp-bars")}
         <div class="gp-hrs"><span>0시</span><span>6시</span><span>12시</span><span>18시</span><span>24시</span></div>`
      : "";
    const season = d.in_season ? "" : `<p class="gp-note">지금은 ${esc(data.name)} 철(${esc(d.season)})이 아니에요.</p>`;
    const tips = d.actions.length
      ? `<ul class="gp-tips">${d.actions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>`
      : `<p class="gp-note">지금은 따로 조심할 건 없어요.</p>`;
    const facts = [d.evidence, ...(d.facts || [])].filter(Boolean);
    const ctx = facts.length ? `<div class="gp-sub">${esc(d.context_title || "참고")}</div><ul class="gp-facts">${facts.map((f) => `<li>${esc(f)}</li>`).join("")}</ul>` : "";
    const legend = [...data.levels]
      .sort((a, b) => b.rank - a.rank)
      .map((l) => `<span class="hz-legend-item">${badge(l.level, l.rank)} ${esc(l.rule || "")}</span>`)
      .join("");
    return `
      <h2 class="gp-title">${data.icon} ${esc(data.gu)} ${esc(data.name)} ${badge(today.level, today.rank)}</h2>
      <div class="gp-now">${esc(today.display)}</div>
      ${staleHtml(data.forecast)}${season}${chart}
      <dl class="gp-rows">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("")}</dl>
      ${tips}${ctx}
      <div class="hz-legend">${legend}</div>
      <p class="hz-note">기준: ${esc(data.source.basis)}. 예보: ${esc([data.source.weather, fetchedText(data.forecast)].filter(Boolean).join(", "))}. ${esc(data.note)} ${esc(data.footer || "")} ${ATTRIBUTION}</p>`;
  }

  function drawMap(data) {
    layer.clearLayers();
    if (!state.boundaries) return;
    const byName = Object.fromEntries(data.places.map((p) => [p.name, p]));
    const dayOf = (name) => (byName[name] && byName[name].days[state.day]) || { rank: -1, level: "정보 없음", display: "-" };
    let selected = null;
    L.geoJSON(state.boundaries, {
      style: (f) => {
        const mine = f.properties.name === data.gu;
        return {
          color: mine ? "#0f172a" : "#ffffff",
          weight: mine ? 4 : 1.5,
          dashArray: mine ? "8 5" : null,
          fillColor: color(dayOf(f.properties.name).rank),
          fillOpacity: mine ? 0.75 : 0.55,
        };
      },
      onEachFeature: (f, lyr) => {
        const d = dayOf(f.properties.name);
        lyr.bindTooltip(`<b>${esc(f.properties.name)}</b> · ${esc(d.level)}<br>${esc(d.display)}`, { sticky: true });
        lyr.on("click", () => setGu(f.properties.name));
        if (f.properties.name === data.gu) selected = lyr;
      },
    }).addTo(layer);
    data.places.forEach((p) => {
      const mine = p.name === data.gu;
      L.marker([p.lat, p.lon], {
        interactive: false,
        icon: L.divIcon({ className: "gu-label" + (mine ? " mine" : ""), html: esc(p.name.replace(/구$/, "")), iconSize: null }),
      }).addTo(layer);
    });
    if (selected) selected.bringToFront();
    return selected;
  }

  function fitTo(selected) {
    if (!selected) return;
    // 고른 구와 그 주변이 보이게, 설명 패널에 가리지 않는 쪽으로
    const b = selected.getBounds().pad(0.9);
    const pad = NARROW.matches
      ? { paddingTopLeft: [10, 60], paddingBottomRight: [10, Math.round(window.innerHeight * 0.45)] }
      : { paddingTopLeft: [els.panel.getBoundingClientRect().width + 30, 60], paddingBottomRight: [20, 20] };
    map.fitBounds(b, pad);
  }

  async function loadMap(key, { refit = true } = {}) {
    const seq = ++state.seq;
    state.hazard = key;
    els.tabs.innerHTML = tabsHtml();
    els.body.innerHTML = `<p class="muted">서울 구별 예보를 불러오는 중...</p>`;
    try {
      const data = await getJson(`/api/local/map?hazard=${encodeURIComponent(key)}&gu=${encodeURIComponent(state.gu)}`);
      if (seq !== state.seq) return;
      state.mapData = data;
      els.tabs.innerHTML = tabsHtml();
      els.body.innerHTML = panelHtml(data);
      els.days.querySelectorAll("[data-day]").forEach((b, i) => {
        b.textContent = i === 0 ? "오늘" : "내일";
        b.disabled = !data.days[i];
      });
      const selected = drawMap(data);
      if (refit) fitTo(selected);
    } catch (err) {
      if (seq !== state.seq) return;
      layer.clearLayers();
      els.body.innerHTML = `<p class="hz-warn">지도를 불러오지 못했어요.<br><span class="muted">${esc(err.message)}</span></p>`;
    }
  }

  // ── 화면 나누기 (#home, #map/키, #fire, #nation) ─────────────────

  function setView(view) {
    const body = document.body;
    const wasMap = body.classList.contains("view-fire");
    if (view !== "fire" && wasMap) savedView = { center: map.getCenter(), zoom: map.getZoom() };
    body.classList.toggle("view-home", view === "home");
    body.classList.toggle("view-gu", view === "gu");
    body.classList.toggle("view-fire", view === "fire");
    if (view === "gu") layer.addTo(map);
    else map.removeLayer(layer);
    if (view !== "fire" && window.__hazardTabs) window.__hazardTabs.reset();
    setTimeout(() => map.invalidateSize(), 0);
  }

  function route() {
    if (!state.gu) return; // 구 목록을 받기 전
    const hash = location.hash.replace(/^#/, "");
    if (hash.startsWith("map/") || hash === "map") {
      const key = hash.slice(4) || (state.home && state.home.top) || "air";
      const refit = !document.body.classList.contains("view-gu") || key !== state.hazard || !state.mapData || state.mapData.gu !== state.gu;
      setView("gu");
      loadMap(key, { refit });
    } else if (hash === "fire") {
      setView("fire");
      const here = state.places.find((p) => p.name === state.gu);
      if (here) map.setView([here.lat, here.lon], FIRE_ZOOM);
    } else if (hash === "nation") {
      setView("fire");
      if (savedView) map.setView(savedView.center, savedView.zoom);
    } else {
      setView("home");
      loadHome();
    }
  }

  els.select.addEventListener("change", () => setGu(els.select.value));
  $("btn-locate").addEventListener("click", locate);
  els.days.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-day]");
    if (!btn || !state.mapData) return;
    state.day = Number(btn.dataset.day);
    els.days.querySelectorAll("[data-day]").forEach((b) => b.classList.toggle("active", b === btn));
    drawMap(state.mapData);
  });
  NARROW.addEventListener("change", () => document.body.classList.contains("view-gu") && state.mapData && fitTo(drawMap(state.mapData)));
  window.addEventListener("hashchange", route);

  // 시작: 구 목록·경계를 받고 저장된 구(없으면 기본 구)로 연다
  (async () => {
    try {
      const places = await getJson("/api/local/places");
      state.places = places.places;
      state.defaultGu = places.default;
      els.select.innerHTML = state.places.map((p) => `<option value="${esc(p.name)}">${esc(p.name)}</option>`).join("");
      state.boundaries = await getJson(places.boundaries).catch(() => null);
      let saved = null;
      try {
        saved = localStorage.getItem(STORE_KEY);
      } catch {
        /* 무시 */
      }
      setGu(saved || state.defaultGu, { reload: false });
      route();
    } catch (err) {
      els.hero.innerHTML = `<p class="hz-warn">서버가 구 기준 화면을 지원하지 않아요. 서버를 다시 켜 주세요.<br><span class="muted">${esc(err.message)}</span></p>`;
    }
  })();
})();
