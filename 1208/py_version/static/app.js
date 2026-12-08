(() => {
  "use strict";

  const DEFAULT_CENTER = [37.5665, 126.9780]; // 전국 중립 기본 위치 (서울 시청·광화문 일대)
  const MAX_CACHE_SIZE = 40;

  const GRADE_COLORS = {
    "위험(A)": "#ef4444",
    "경고(B)": "#f97316",
    "주의(C)": "#eab308",
    "보통(D)": "#38bdf8",
    "안전(E)": "#22c55e",
  };

  const BASEMAPS = {
    vworld_base: {
      url: "/api/vworld/wmts/Base/{z}/{y}/{x}",
      attribution: "&copy; 국토교통부 브이월드(V-World)",
    },
  };

  const state = {
    pcyData: null,
    currentBuildings: null,
    currentMeta: null,
    weatherMode: "live",
    temperature: null,
    timeItem: "시간대:주간(06-18)",
    seasonItem: "계절:봄",
    humidity: 50,
    wind: 2.5,
    liveWeather: null,
    lastWeatherLat: null,
    lastWeatherLon: null,
    showStations: true,
    selectedId: null,
    selectedFeature: null,
    aiRequestToken: 0,
    layerById: new Map(),
    pcyCache: new Map(),
    viewportCache: new Map(),
    aiChecklistCache: new Map(),
  };

  const el = {
    searchInput: document.getElementById("search-input"),
    btnSearch: document.getElementById("btn-search"),
    searchResults: document.getElementById("search-results"),
    statusText: document.getElementById("status-text"),
    weatherRow: document.getElementById("weather-row"),
    weatherText: document.getElementById("weather-text"),
    btnResetLive: document.getElementById("btn-reset-live"),
    btnToggleEnv: document.getElementById("btn-toggle-env"),
    envPanel: document.getElementById("env-panel"),
    envHumBadge: document.getElementById("env-hum-badge"),
    sliderHumidity: document.getElementById("slider-humidity"),
    sliderWind: document.getElementById("slider-wind"),
    valHumidity: document.getElementById("val-humidity"),
    valWind: document.getElementById("val-wind"),
    btnOpenPcyModal: document.getElementById("btn-open-pcy-modal"),
    btnToggleStations: document.getElementById("btn-toggle-stations"),
    zoomHint: document.getElementById("zoom-hint"),
    infoCard: document.getElementById("info-card"),
    btnCloseInfo: document.getElementById("btn-close-info"),
    icSub: document.getElementById("ic-sub"),
    icGrade: document.getElementById("ic-grade"),
    icName: document.getElementById("ic-name"),
    icAddr: document.getElementById("ic-addr"),
    icScoreBox: document.getElementById("ic-score-box"),
    icScore: document.getElementById("ic-score"),
    icSplit: document.getElementById("ic-split"),
    icPoiSection: document.getElementById("ic-poi-section"),
    icPoiBox: document.getElementById("ic-poi-box"),
    icPcyRules: document.getElementById("ic-pcy-rules"),
    btnGenAiChecklist: document.getElementById("btn-gen-ai-checklist"),
    icAiResult: document.getElementById("ic-ai-result"),
    icList: document.getElementById("ic-list"),
    pcyModal: document.getElementById("pcy-modal"),
    pcyModalBody: document.getElementById("pcy-modal-body"),
    btnClosePcyModal: document.getElementById("btn-close-pcy-modal"),
  };

  const canvasRenderer = L.canvas({ padding: 0.5 });
  const map = L.map("map", {
    center: DEFAULT_CENTER,
    zoom: 16,
    minZoom: 7,
    maxZoom: 19,
    preferCanvas: true,
    renderer: canvasRenderer,
  });

  const tileLayer = L.tileLayer(BASEMAPS.vworld_base.url, {
    attribution: BASEMAPS.vworld_base.attribution,
    maxZoom: 19,
  }).addTo(map);

  const buildingGroup = L.layerGroup().addTo(map);
  const stationGroup = L.layerGroup().addTo(map);
  const routeGroup = L.layerGroup().addTo(map);

  let buildingLayer = null;
  let abortCtrl = null;
  let moveTimer = null;

  function clamp(val, min, max) {
    return Math.max(min, Math.min(max, val));
  }

  function gradeFromScore(score) {
    if (score >= 75) return "위험(A)";
    if (score >= 60) return "경고(B)";
    if (score >= 45) return "주의(C)";
    if (score >= 30) return "보통(D)";
    return "안전(E)";
  }

  function getHumidityBasketItem() {
    if (state.humidity < 30) return "습도:건조(<30)";
    if (state.humidity < 60) return "습도:보통(30-60)";
    return "습도:습함(60+)";
  }

  function synthesizeFallbackBasket(props) {
    const usage = props.usage || "제1·2종 근린생활시설";
    const usageMap = {
      "전통시장/상점가": ["장소대:판매,업무시설", "장소중:판매시설"],
      "제1·2종 근린생활시설": ["장소대:생활서비스", "장소중:음식점"],
      "단독주택": ["장소대:주거", "장소중:단독주택"],
      "공동주택": ["장소대:주거", "장소중:공동주택"],
      "창고/공장시설": ["장소대:산업시설", "장소중:공장시설"],
      "교육연구시설": ["장소대:교육시설", "장소중:교육시설"],
      "업무/공공시설": ["장소대:판매,업무시설", "장소중:일반업무"],
    };
    const wallMap = {
      "철근콘크리트조": "구조(기둥벽):철근콘크리트조",
      "벽돌조": "구조(기둥벽):벽돌조",
      "일반철골조": "구조(기둥벽):철골조",
      "경량철골조(샌드위치패널)": "구조(기둥벽):샌드위치패널조",
      "일반목구조": "구조(기둥벽):목조",
    };
    const floors = Number(props.floors || 2);
    const scale = floors <= 2 ? "건물규모:저층(1~2)" : floors <= 5 ? "건물규모:중층(3~5)" : "건물규모:고층(6+)";
    const dispatch = Number(props.dist_fire_station_m || 700) >= 2800 ? "출동도착:7분이상" : "출동도착:7분미만";
    return [
      ...(usageMap[usage] || ["장소대:생활서비스", "장소중:음식점"]),
      wallMap[props.structure] || "구조(기둥벽):철근콘크리트조",
      `구조(지붕):${props.roof_type || "슬라브가"}`,
      scale,
      dispatch,
    ];
  }

  function matchBuildingPcy(props) {
    const rules = state.pcyData?.rules;
    if (!rules || rules.length === 0) return [];

    const staticItems = Array.isArray(props.static_basket) && props.static_basket.length > 0
      ? props.static_basket
      : synthesizeFallbackBasket(props);
    const humItem = getHumidityBasketItem();
    const cacheKey = `${staticItems.join("|")}#${state.timeItem}#${state.seasonItem}#${humItem}`;

    if (state.pcyCache.has(cacheKey)) {
      return state.pcyCache.get(cacheKey);
    }

    const basketSet = new Set([...staticItems, state.timeItem, state.seasonItem, humItem]);
    const matched = [];
    for (let i = 0; i < rules.length; i++) {
      const rule = rules[i];
      let ok = true;
      for (let j = 0; j < rule.items.length; j++) {
        if (!basketSet.has(rule.items[j])) {
          ok = false;
          break;
        }
      }
      if (ok) matched.push(rule);
    }
    matched.sort((a, b) => b.max_ratio - a.max_ratio || b.total_fires - a.total_fires);
    state.pcyCache.set(cacheKey, matched);
    return matched;
  }

  function computeWeatherDelta(props) {
    const h = state.humidity;
    const w = state.wind;
    let delta = 0;

    if (h < 45) delta += (45 - h) * 0.14;
    else if (h > 65) delta -= (h - 65) * 0.12;
    if (w > 4) delta += (w - 4) * 0.75;

    if (delta > 0) {
      let mult = 1.0;
      if ((props.neighbor_count_30m || 0) >= 4) mult += 0.15;
      if (props.structure === "일반목구조" || props.structure === "경량철골조(샌드위치패널)") {
        mult += 0.15;
      }
      delta *= mult;
    }
    return Math.round(delta);
  }

  function computeDiscardBase(props) {
    if (Number(props.score_discard_max) === 40) {
      return clamp(Math.round(Number(props.risk_score || 0)), 0, 40);
    }
    const age = Number(props.age || 0);
    const sAge = age >= 40 ? 14 : age >= 30 ? 11 : age >= 20 ? 8 : age >= 10 ? 5 : 2;
    const nb = Number(props.neighbor_count_30m || 0);
    const sSpread = nb >= 8 ? 10 : nb >= 5 ? 8 : nb >= 3 ? 5 : nb >= 1 ? 3 : 1;
    const sPoi = clamp(Math.round(Number(props.score_poi || props.fire_poi_score || 0)), 0, 10);
    const distHyd = Number(props.dist_hydrant_m ?? 100);
    let sHyd = Math.min(6, Math.round(distHyd / 65.0));
    if (props.has_sprinkler) sHyd = Math.max(0, sHyd - 3);
    return clamp(sAge + sSpread + sPoi + sHyd, 0, 40);
  }

  function evaluateBuilding(props) {
    // 순수 물리·공간 보완 점수(The Discard, 최대 40점): 노후도(14) + 밀집도(10) + 화기POI(10) + 소화전·스프링클러(6)
    const spatialBase = computeDiscardBase(props);
    // PCY(k=2) 통계 점수(최대 60점): 최고 위험 배수(log2) + 다중 발동 규칙(2~4순위) 복합 시너지
    const matchedRules = matchBuildingPcy(props);
    const maxLift = matchedRules.length > 0 ? matchedRules[0].max_ratio : 1.0;
    let pcyBonus = 0;
    if (maxLift > 1.0) {
      const topPts = Math.log2(maxLift) * 17.0;
      const usedItems = new Set(matchedRules[0].items);
      let extraLifts = 0;
      let indepCount = 0;
      for (let i = 1; i < matchedRules.length && indepCount < 3; i++) {
        const r = matchedRules[i];
        if (r.max_ratio <= 1.0) continue;
        if (r.items.some((it) => usedItems.has(it))) continue;
        extraLifts += Math.log2(r.max_ratio);
        r.items.forEach((it) => usedItems.add(it));
        indepCount += 1;
      }
      const multiPts = Math.min(12.0, extraLifts * 2.5);
      pcyBonus = clamp(Math.round(topPts + multiPts), 0, 60);
    }
    const weatherDelta = computeWeatherDelta(props);
    const dynamicScore = clamp(spatialBase + pcyBonus + weatherDelta, 0, 100);
    const dynamicGrade = gradeFromScore(dynamicScore);
    return { dynamicScore, dynamicGrade, spatialBase, pcyBonus, weatherDelta, maxLift, matchedRules };
  }

  function styleBuilding(feature, highlight = false) {
    const props = feature.properties;
    const evalRes = evaluateBuilding(props);
    const fillColor = GRADE_COLORS[evalRes.dynamicGrade] || "#64748b";

    const selected = state.selectedId === props.id;
    if (highlight || selected) {
      return {
        color: selected ? "#1d4ed8" : "#0f172a",
        weight: selected ? 2.6 : 1.8,
        opacity: 1,
        fillColor,
        fillOpacity: 0.85,
      };
    }

    let fillOpacity = 0.42;
    if (evalRes.dynamicGrade === "위험(A)" || evalRes.dynamicGrade === "경고(B)") fillOpacity = 0.82;
    else if (evalRes.dynamicGrade === "주의(C)") fillOpacity = 0.64;

    const zoomedIn = map.getZoom() >= 16;
    return {
      color: "#1e293b",
      weight: zoomedIn ? 0.9 : 0.4,
      opacity: zoomedIn ? 0.62 : 0.4,
      fillColor,
      fillOpacity,
    };
  }

  function formatDist(m) {
    const v = Number(m || 0);
    return v >= 1000 ? `${(v / 1000).toFixed(2)}km` : `${Math.round(v)}m`;
  }

  function updateSummaryStatus(fromCache = false) {
    const features = state.currentBuildings?.features || [];
    const total = features.length;
    if (total === 0) {
      el.statusText.textContent = "표시된 건물 없음";
      return;
    }
    let sum = 0;
    let high = 0;
    features.forEach((f) => {
      const r = evaluateBuilding(f.properties);
      sum += r.dynamicScore;
      if (r.dynamicGrade === "위험(A)" || r.dynamicGrade === "경고(B)") high += 1;
    });
    const avg = (sum / total).toFixed(1);
    const secLabel = fromCache ? "캐시" : `${state.currentMeta?.elapsed_sec ?? "-"}초`;
    const poiCnt = state.currentMeta?.fire_poi_total || 0;
    const poiPart = poiCnt > 0 ? ` · 화기업소 ${poiCnt.toLocaleString()}곳` : "";
    el.statusText.textContent = `현재 화면 ${total.toLocaleString()}동 (${secLabel}) · 평균 ${avg}점 · 위험·경고 ${high.toLocaleString()}동${poiPart}`;
  }

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function getAiCacheKey(p) {
    return `${p.id}#${state.timeItem}#${state.seasonItem}#${state.humidity}#${state.wind}`;
  }

  function renderAiChecklist(data) {
    if (!el.icAiResult) return;
    const summary = escapeHtml(data.summary || "");
    const items = Array.isArray(data.items) ? data.items : [];
    const itemsHtml = items
      .map((it) => {
        const prio = escapeHtml(it.priority || "중요");
        const prioClass = prio === "긴급" ? "urgent" : prio === "권장" ? "normal" : "important";
        return `
          <label class="ai-check-item">
            <input type="checkbox" />
            <div class="ai-check-content">
              <div class="ai-check-top">
                <span class="ai-prio-badge ${prioClass}">${prio}</span>
                <strong>${escapeHtml(it.title || "")}</strong>
              </div>
              <p>${escapeHtml(it.detail || "")}</p>
            </div>
          </label>
        `;
      })
      .join("");
    const modelTag = data.model ? `<div class="ai-model-meta">생성 모델: Upstage ${escapeHtml(data.model)}</div>` : "";
    el.icAiResult.innerHTML = `
      ${summary ? `<div class="ai-summary">${summary}</div>` : ""}
      <div class="ai-check-list">${itemsHtml}</div>
      ${modelTag}
    `;
  }

  function syncAiChecklistPanel(p) {
    if (!el.icAiResult || !el.btnGenAiChecklist) return;
    const key = getAiCacheKey(p);
    el.btnGenAiChecklist.disabled = false;
    if (state.aiChecklistCache.has(key)) {
      el.btnGenAiChecklist.textContent = "다시 생성";
      renderAiChecklist(state.aiChecklistCache.get(key));
    } else {
      el.btnGenAiChecklist.textContent = "체크리스트 생성";
      el.icAiResult.innerHTML =
        '<p class="muted-note">버튼을 누르면 위 분석 결과를 바탕으로 Solar AI가 맞춤 예방 브리핑과 체크리스트를 생성합니다.</p>';
    }
  }

  async function requestAiChecklist() {
    if (!state.selectedFeature || !el.icAiResult || !el.btnGenAiChecklist) return;
    const p = state.selectedFeature.properties;
    const ev = evaluateBuilding(p);
    const cacheKey = getAiCacheKey(p);
    const token = ++state.aiRequestToken;

    el.btnGenAiChecklist.disabled = true;
    el.btnGenAiChecklist.textContent = "생성 중...";
    el.icAiResult.innerHTML =
      '<div class="ai-loading">Solar AI가 건물 속성과 PCY 복합 위험 패턴을 분석해 맞춤 체크리스트를 작성 중입니다...</div>';

    const payload = {
      building: {
        id: p.id,
        name: p.name,
        subdistrict: p.subdistrict,
        address: p.address,
        usage: p.usage,
        structure: p.structure,
        roof_type: p.roof_type,
        built_year: p.built_year,
        age: p.age,
        floors: p.floors,
        total_area_m2: Math.round(p.total_area_m2 || 0),
        has_sprinkler: Boolean(p.has_sprinkler),
        sprinkler_status: p.sprinkler_status || (p.has_sprinkler ? "의무 대상 추정" : "미설치 추정"),
        neighbor_count_30m: p.neighbor_count_30m || 0,
        nearest_fire_station: p.nearest_fire_station,
        dist_fire_station_m: p.dist_fire_station_m ? Math.round(p.dist_fire_station_m) : null,
        dist_hydrant_m: p.dist_hydrant_m ? Math.round(p.dist_hydrant_m) : null,
        fire_poi_count: p.fire_poi_count || 0,
        fire_poi_types: p.fire_poi_types || [],
        fire_poi_names: p.fire_poi_names || [],
        risk_factors: p.risk_factors || [],
      },
      evaluation: {
        dynamicScore: ev.dynamicScore,
        dynamicGrade: ev.dynamicGrade,
        spatialBase: ev.spatialBase,
        pcyBonus: ev.pcyBonus,
        weatherDelta: ev.weatherDelta,
        maxLift: ev.maxLift,
      },
      environment: {
        time: state.timeItem,
        season: state.seasonItem,
        humidity: state.humidity,
        wind: state.wind,
      },
      matched_rules: ev.matchedRules.slice(0, 3).map((r) => ({
        items: r.items,
        primary_target: r.primary_target,
        max_ratio: r.max_ratio,
        top_cause: r.top_cause,
        top_spread: r.top_spread,
      })),
    };

    try {
      const resp = await fetch("/api/ai/checklist", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (token !== state.aiRequestToken) return;
      if (!resp.ok || data.error) {
        throw new Error(data.error || `HTTP ${resp.status}`);
      }
      state.aiChecklistCache.set(cacheKey, data);
      renderAiChecklist(data);
      el.btnGenAiChecklist.textContent = "다시 생성";
    } catch (err) {
      if (token !== state.aiRequestToken) return;
      el.icAiResult.innerHTML = `<div class="ai-error">체크리스트 생성 실패: ${escapeHtml(err.message)}</div>`;
      el.btnGenAiChecklist.textContent = "다시 시도";
    } finally {
      if (token === state.aiRequestToken) {
        el.btnGenAiChecklist.disabled = false;
      }
    }
  }

  function showInfoCard(feature) {
    const p = feature.properties;
    const prevId = state.selectedId;
    state.selectedId = p.id;
    state.selectedFeature = feature;

    if (prevId !== null && state.layerById.has(prevId)) {
      const prev = state.layerById.get(prevId);
      prev.setStyle(styleBuilding(prev.feature, false));
    }
    if (state.layerById.has(p.id)) {
      const curr = state.layerById.get(p.id);
      curr.setStyle(styleBuilding(curr.feature, true));
    }

    const {
      dynamicScore,
      dynamicGrade,
      spatialBase,
      pcyBonus,
      weatherDelta,
      matchedRules,
    } = evaluateBuilding(p);
    const gradeColor = GRADE_COLORS[dynamicGrade] || "#64748b";

    el.icSub.textContent = p.subdistrict || "-";
    el.icGrade.textContent = dynamicGrade;
    el.icGrade.style.background = gradeColor;
    el.icName.textContent = p.name || "건물";
    el.icAddr.textContent = p.address || "-";
    el.icScore.textContent = `${dynamicScore}`;
    el.icScore.style.color = gradeColor;
    el.icScoreBox.style.borderColor = gradeColor;

    const wText = weatherDelta === 0 ? "" : ` · 기상 ${weatherDelta > 0 ? "+" : ""}${weatherDelta}점`;
    const poiScore = Number(p.score_poi || p.fire_poi_score || 0);
    const poiPart = poiScore > 0 ? ` (화기업소 +${poiScore}점)` : "";
    el.icSplit.textContent = `PCY(k=2) ${pcyBonus}/60 + 물리·공간 ${spatialBase}/40${poiPart}${wText}`;

    const poiCnt = Number(p.fire_poi_count || 0);
    if (poiCnt > 0) {
      const typesHtml = (p.fire_poi_types || [])
        .map((t) => `<span class="poi-tag">${t}</span>`)
        .join("");
      const namesStr = (p.fire_poi_names || []).join(", ");
      el.icPoiBox.innerHTML = `
        <div class="poi-head">
          <span>발견된 화기 취급 업소 ${poiCnt}곳</span>
          <span>발화 가중 +${poiScore}점</span>
        </div>
        <div class="poi-type-tags">${typesHtml}</div>
        ${namesStr ? `<div class="poi-names">입점 예시: ${namesStr}</div>` : ""}
      `;
      el.icPoiSection.classList.remove("hidden");
    } else {
      el.icPoiSection.classList.add("hidden");
    }

    el.icPcyRules.innerHTML = "";
    if (matchedRules.length === 0) {
      el.icPcyRules.innerHTML = '<p class="muted-note">현재 조건에서 고위험 PCY(k=2) 복합 패턴 미발동</p>';
    } else {
      matchedRules.slice(0, 3).forEach((rule) => {
        const card = document.createElement("div");
        card.className = "pcy-rule-card";
        const tagsHtml = rule.items.map((item) => `<span class="pcy-tag">${item}</span>`).join("");
        card.innerHTML = `
          <div class="pcy-rule-top">
            <span class="pcy-audit-badge">${rule.audit_label}</span>
            <span class="pcy-lift-badge">${rule.primary_target} ${rule.max_ratio.toFixed(1)}배</span>
          </div>
          <div class="pcy-tags">${tagsHtml}</div>
          <div class="pcy-stats-line">
            소방청 ${rule.total_fires.toLocaleString()}건 중 대형재산 ${rule.count_prop}건(<strong>${rule.ratio_prop}배</strong>) · 인명피해 ${rule.count_cas}건(<strong>${rule.ratio_cas}배</strong>)<br/>
            발화: <strong>${rule.top_cause}</strong> · 확산: <strong>${rule.top_spread}</strong>
          </div>
        `;
        el.icPcyRules.appendChild(card);
      });
    }

    syncAiChecklistPanel(p);

    const rows = [
      ["주용도", p.usage || "-"],
      ["주구조", p.structure || "-"],
      ["지붕구조", p.roof_type || "-"],
      ["준공연도", p.built_year ? `${p.built_year}년 (${p.age}년)` : "-"],
      ["지상층수", p.floors ? `${p.floors}층` : "-"],
      ["바닥 / 연면적", `${Math.round(p.footprint_area_m2 || 0).toLocaleString()}㎡ / ${Math.round(p.total_area_m2 || 0).toLocaleString()}㎡`],
      ["스프링클러 (법정 추정)", p.sprinkler_status || (p.has_sprinkler ? "의무 대상 추정" : "미설치 추정")],
      ["화기 취급 업소", p.fire_poi_count > 0 ? `${p.fire_poi_count}곳 (${(p.fire_poi_types || []).join(", ")})` : "확인된 업소 없음"],
      ["최근접 소방서", p.nearest_fire_station ? `${p.nearest_fire_station} (${formatDist(p.dist_fire_station_m)})` : "-"],
      ["데이터 출처", p.data_source || "브이월드 GIS"],
    ];

    el.icList.innerHTML = "";
    rows.forEach(([k, v]) => {
      const dt = document.createElement("dt");
      dt.textContent = k;
      const dd = document.createElement("dd");
      dd.textContent = v;
      el.icList.append(dt, dd);
    });

    routeGroup.clearLayers();
    if (p.centroid_lat && p.centroid_lon && p.nearest_station_lat && p.nearest_station_lon) {
      L.polyline(
        [
          [p.centroid_lat, p.centroid_lon],
          [p.nearest_station_lat, p.nearest_station_lon],
        ],
        { color: "#dc2626", weight: 2, dashArray: "5, 5", opacity: 0.85 }
      ).addTo(routeGroup);
    }

    el.infoCard.classList.remove("hidden");
  }

  function closeInfoCard() {
    if (state.selectedId !== null && state.layerById.has(state.selectedId)) {
      const prev = state.layerById.get(state.selectedId);
      prev.setStyle(styleBuilding(prev.feature, false));
    }
    state.selectedId = null;
    state.selectedFeature = null;
    state.aiRequestToken += 1;
    routeGroup.clearLayers();
    el.infoCard.classList.add("hidden");
  }

  function renderBuildings(geojson) {
    state.currentBuildings = geojson;
    buildingGroup.clearLayers();
    state.layerById.clear();
    buildingLayer = null;

    if (!geojson || !Array.isArray(geojson.features)) return;

    buildingLayer = L.geoJSON(geojson, {
      renderer: canvasRenderer,
      style: (f) => styleBuilding(f, false),
      onEachFeature: (feature, layer) => {
        const p = feature.properties;
        state.layerById.set(p.id, layer);

        const ev = evaluateBuilding(p);
        const pcyStr = ev.maxLift > 1.0 ? ` · PCY ${ev.maxLift.toFixed(1)}배` : "";
        const poiTip = p.fire_poi_count > 0 ? `<br/>🔥 화기업소 ${p.fire_poi_count}곳 (${(p.fire_poi_types || []).slice(0, 2).join(", ")})` : "";
        const tip = `<strong>${p.name || "건물"}</strong><br/>위험도 ${ev.dynamicScore}점 (${ev.dynamicGrade})${pcyStr}<br/>${p.usage || "-"} · ${p.floors || "-"}층 · ${p.built_year || "-"}년${poiTip}`;
        layer.bindTooltip(tip, { sticky: true, direction: "top", className: "bldg-tooltip", offset: [0, -6] });

        layer.on({
          mouseover: () => layer.setStyle(styleBuilding(feature, true)),
          mouseout: () => layer.setStyle(styleBuilding(feature, false)),
          click: () => showInfoCard(feature),
        });
      },
    }).addTo(buildingGroup);
  }

  function restyleAll() {
    if (!buildingLayer) return;
    buildingLayer.eachLayer((layer) => {
      const feature = layer.feature;
      const p = feature.properties;
      layer.setStyle(styleBuilding(feature, false));
      const ev = evaluateBuilding(p);
      const pcyStr = ev.maxLift > 1.0 ? ` · PCY ${ev.maxLift.toFixed(1)}배` : "";
      const poiTip = p.fire_poi_count > 0 ? `<br/>🔥 화기업소 ${p.fire_poi_count}곳 (${(p.fire_poi_types || []).slice(0, 2).join(", ")})` : "";
      layer.setTooltipContent(
        `<strong>${p.name || "건물"}</strong><br/>위험도 ${ev.dynamicScore}점 (${ev.dynamicGrade})${pcyStr}<br/>${p.usage || "-"} · ${p.floors || "-"}층 · ${p.built_year || "-"}년${poiTip}`
      );
    });
    updateSummaryStatus(true);
    if (state.selectedId !== null && state.layerById.has(state.selectedId)) {
      showInfoCard(state.layerById.get(state.selectedId).feature);
    }
  }

  function renderStations(stations) {
    stationGroup.clearLayers();
    (stations || []).forEach((st) => {
      const marker = L.marker([st.lat, st.lon], {
        icon: L.divIcon({
          className: "station-pin",
          html: `🚒 ${st.name}`,
          iconSize: null,
        }),
      });
      marker.bindPopup(`<strong>${st.name}</strong><br/>${st.address || ""}`);
      marker.addTo(stationGroup);
    });
    if (state.showStations && !map.hasLayer(stationGroup)) stationGroup.addTo(map);
    if (!state.showStations && map.hasLayer(stationGroup)) map.removeLayer(stationGroup);
  }

  function setCache(key, data) {
    if (state.viewportCache.has(key)) state.viewportCache.delete(key);
    state.viewportCache.set(key, data);
    if (state.viewportCache.size > MAX_CACHE_SIZE) {
      const oldest = state.viewportCache.keys().next().value;
      state.viewportCache.delete(oldest);
    }
  }

  function applyViewportData(data, fromCache = false) {
    closeInfoCard();
    state.currentMeta = data.meta || {};
    renderBuildings(data.buildings);
    renderStations(data.stations);
    updateSummaryStatus(fromCache);
  }

  async function fetchViewportBuildings() {
    const zoom = map.getZoom();
    if (zoom < 16) {
      if (abortCtrl) abortCtrl.abort();
      closeInfoCard();
      state.currentBuildings = null;
      buildingGroup.clearLayers();
      stationGroup.clearLayers();
      state.layerById.clear();
      buildingLayer = null;
      el.zoomHint.classList.remove("hidden");
      el.statusText.textContent = "줌 16 이상 확대 시 현재 화면 건물 조회";
      return;
    }

    el.zoomHint.classList.add("hidden");
    const b = map.getBounds();
    const bbox = [
      b.getWest().toFixed(4),
      b.getSouth().toFixed(4),
      b.getEast().toFixed(4),
      b.getNorth().toFixed(4),
    ].join(",");

    if (state.viewportCache.has(bbox)) {
      applyViewportData(state.viewportCache.get(bbox), true);
      return;
    }

    if (abortCtrl) abortCtrl.abort();
    abortCtrl = new AbortController();
    el.statusText.textContent = "현재 화면 건물 · PCY 위험도 불러오는 중...";

    try {
      const resp = await fetch(`/api/vworld/buildings?bbox=${encodeURIComponent(bbox)}`, {
        signal: abortCtrl.signal,
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || "조회 실패");

      setCache(bbox, data);
      applyViewportData(data, false);
    } catch (err) {
      if (err.name === "AbortError") return;
      el.statusText.textContent = `오류: ${err.message}`;
    }
  }

  async function runSearch() {
    const q = el.searchInput.value.trim();
    if (!q) return;
    el.searchResults.innerHTML = '<div class="sr-item muted">검색 중...</div>';
    el.searchResults.classList.remove("hidden");

    try {
      const resp = await fetch(`/api/vworld/search?q=${encodeURIComponent(q)}`);
      const data = await resp.json();
      const items = data.items || [];
      if (items.length === 0) {
        el.searchResults.innerHTML = '<div class="sr-item muted">검색 결과가 없습니다.</div>';
        return;
      }
      el.searchResults.innerHTML = "";
      items.forEach((it) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "sr-item";
        btn.innerHTML = `<strong>${it.title}</strong><span>${it.address || it.category || ""}</span>`;
        btn.addEventListener("click", () => {
          el.searchResults.classList.add("hidden");
          map.flyTo([it.lat, it.lon], 17, { duration: 0.7 });
        });
        el.searchResults.appendChild(btn);
      });
    } catch (err) {
      el.searchResults.innerHTML = `<div class="sr-item muted">검색 오류: ${err.message}</div>`;
    }
  }

  function renderPcyReportModal() {
    if (!state.pcyData) {
      el.pcyModalBody.innerHTML = "<p class='muted-note'>PCY 규칙 데이터를 불러오지 못했습니다.</p>";
      return;
    }
    const meta = state.pcyData.metadata;
    const bench = meta.benchmark || {};
    const pc = bench.pcy || {};
    const topRules = (state.pcyData.rules || []).slice(0, 12);

    const rowsHtml = topRules
      .map(
        (r, i) => `
        <tr>
          <td>${i + 1}</td>
          <td>${r.items.join(" + ")}</td>
          <td><strong>${r.max_ratio.toFixed(1)}배</strong> (${r.primary_target})</td>
          <td>${r.top_cause}</td>
          <td>${r.top_spread}</td>
        </tr>
      `
      )
      .join("");

    el.pcyModalBody.innerHTML = `
      <div class="bench-grid">
        <div class="bench-kpi"><span>원본 소방청 데이터</span><strong>${meta.n_total_fires.toLocaleString()}건</strong></div>
        <div class="bench-kpi"><span>건축물 화재 분석</span><strong>${meta.n_building_fires.toLocaleString()}건</strong></div>
        <div class="bench-kpi"><span>PCY C2 후보 절감률</span><strong>${((bench.c2_reduction || 0) * 100).toFixed(1)}%</strong></div>
        <div class="bench-kpi"><span>추출 규칙 (k=2 쌍)</span><strong>${meta.rule_count}개</strong></div>
      </div>

      <div class="discard-box">
        <strong>PCY 단독 (k=2) 60점 + 순수 물리·공간(The Discard) 40점 + 실시간 기상 결합 원리:</strong><br/>
        <code>PCY</code> 알고리즘은 Pass 1에서 모든 2-항목 쌍을 <strong>${(pc.n_buckets || 32771).toLocaleString()}개 해시 버킷</strong>으로 압축해 비트맵을 만들고,
        Pass 2에서 빈발 버킷을 통과한 <code>k=2</code> 위험 쌍(<strong>L2</strong>)으로 건물 구조·용도·출동거리·환경 시너지(<strong>최대 60점</strong>)를 산출합니다.
        여기에 소방청 원본 데이터에 없는 순수 GIS 지표(노후도·30m 밀집도·화기 POI·소화전, <strong>최대 40점</strong>)와 Open-Meteo 실시간 기상 보정을 중복 없이 결합했습니다.
      </div>

      <h3>1. PCY 단독 (k=2) 실행 요약</h3>
      <table class="bench-table">
        <thead>
          <tr><th>알고리즘 / 차수</th><th>L1 빈발 아이템</th><th>전체 가능 쌍</th><th>비트맵 통과 C2 후보</th><th>확정 L2 빈발 쌍</th><th>소요 시간</th></tr>
        </thead>
        <tbody>
          <tr>
            <td><strong>PCY 단독 (k=${meta.max_k || 2})</strong></td>
            <td>${pc.l1_frequent_items || "-"}개</td>
            <td>${(pc.naive_c2_pairs || bench.naive_c2_pairs || 0).toLocaleString()}쌍</td>
            <td><strong>${(pc.c2_candidates || 0).toLocaleString()}쌍</strong> (${((bench.c2_reduction || 0) * 100).toFixed(1)}% 절감)</td>
            <td>${(pc.l2_frequent_pairs || 0).toLocaleString()}쌍</td>
            <td>${pc.seconds || "-"}초</td>
          </tr>
        </tbody>
      </table>

      <h3>2. 주요 발굴 k=2 복합 화재 위험 쌍 (상위 12개)</h3>
      <table class="bench-table">
        <thead>
          <tr><th>#</th><th>k=2 조건 쌍</th><th>위험 배수(Lift)</th><th>주요 발화요인</th><th>주요 연소확대물</th></tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    `;
  }

  function getTimeShortLabel(item) {
    if (item.includes("심야")) return "심야";
    if (item.includes("야간")) return "야간";
    return "주간";
  }

  function getSeasonShortLabel(item) {
    return item.replace("계절:", "") || "봄";
  }

  function updateWeatherBanner() {
    const tLabel = getTimeShortLabel(state.timeItem);
    const sLabel = getSeasonShortLabel(state.seasonItem);
    const windStr = Number(state.wind).toFixed(1);
    if (state.weatherMode === "live" && state.temperature !== null) {
      el.weatherText.textContent = `현재 온도 ${Number(state.temperature).toFixed(1)}℃ · 습도 ${state.humidity}% · 풍속 ${windStr} m/s (${tLabel} · ${sLabel})`;
      el.weatherRow.classList.remove("sim-mode");
      el.btnResetLive.classList.add("hidden");
    } else if (state.weatherMode === "sim") {
      el.weatherText.textContent = `시뮬레이션 · 습도 ${state.humidity}% · 풍속 ${windStr} m/s (${tLabel} · ${sLabel})`;
      el.weatherRow.classList.add("sim-mode");
      el.btnResetLive.classList.remove("hidden");
    } else {
      el.weatherText.textContent = `습도 ${state.humidity}% · 풍속 ${windStr} m/s (${tLabel} · ${sLabel})`;
      el.weatherRow.classList.remove("sim-mode");
      el.btnResetLive.classList.add("hidden");
    }
  }

  function applyLiveWeatherData(w) {
    state.liveWeather = w;
    state.weatherMode = "live";
    state.temperature = w.temperature_c;
    state.humidity = w.humidity;
    state.wind = w.wind_ms;
    state.timeItem = w.time_item;
    state.seasonItem = w.season_item;
    el.sliderHumidity.value = state.humidity;
    el.sliderWind.value = state.wind;
    document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
    updateEnvUiSync();
  }

  async function fetchLiveWeatherForCenter(force = false) {
    const c = map.getCenter();
    if (!force && state.weatherMode !== "live") return;
    if (
      !force &&
      state.lastWeatherLat !== null &&
      Math.abs(c.lat - state.lastWeatherLat) < 0.03 &&
      Math.abs(c.lng - state.lastWeatherLon) < 0.03
    ) {
      return;
    }
    try {
      const resp = await fetch(`/api/weather?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
      if (!resp.ok) throw new Error("weather fetch failed");
      const w = await resp.json();
      state.lastWeatherLat = c.lat;
      state.lastWeatherLon = c.lng;
      if (force || state.weatherMode === "live") {
        applyLiveWeatherData(w);
        if (state.currentBuildings) restyleAll();
      }
    } catch {
      if (state.temperature === null) {
        updateWeatherBanner();
      }
    }
  }

  function updateEnvUiSync() {
    el.valHumidity.textContent = `${state.humidity}%`;
    el.valWind.textContent = `${Number(state.wind).toFixed(1)} m/s`;
    el.envHumBadge.textContent = getHumidityBasketItem();
    document.querySelectorAll("#time-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.time === state.timeItem);
    });
    document.querySelectorAll("#season-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.season === state.seasonItem);
    });
    updateWeatherBanner();
  }

  function bindEvents() {
    el.btnSearch.addEventListener("click", runSearch);
    el.searchInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runSearch();
      }
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#search-box")) {
        el.searchResults.classList.add("hidden");
      }
    });

    el.btnToggleEnv.addEventListener("click", () => {
      const hidden = el.envPanel.classList.toggle("hidden");
      el.btnToggleEnv.classList.toggle("active", !hidden);
    });

    el.btnResetLive.addEventListener("click", () => {
      state.weatherMode = "live";
      if (state.liveWeather) {
        applyLiveWeatherData(state.liveWeather);
        restyleAll();
      }
      fetchLiveWeatherForCenter(true);
    });

    document.querySelectorAll("#time-seg .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
        state.weatherMode = "sim";
        state.timeItem = btn.dataset.time;
        updateEnvUiSync();
        restyleAll();
      });
    });

    document.querySelectorAll("#season-seg .seg-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
        state.weatherMode = "sim";
        state.seasonItem = btn.dataset.season;
        updateEnvUiSync();
        restyleAll();
      });
    });

    el.sliderHumidity.addEventListener("input", () => {
      document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
      state.weatherMode = "sim";
      state.humidity = Number(el.sliderHumidity.value);
      updateEnvUiSync();
      restyleAll();
    });

    el.sliderWind.addEventListener("input", () => {
      document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
      state.weatherMode = "sim";
      state.wind = Number(el.sliderWind.value);
      updateEnvUiSync();
      restyleAll();
    });

    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.weatherMode = "sim";
        state.timeItem = btn.dataset.time;
        state.seasonItem = btn.dataset.season;
        state.humidity = Number(btn.dataset.humidity);
        state.wind = Number(btn.dataset.wind);
        el.sliderHumidity.value = state.humidity;
        el.sliderWind.value = state.wind;
        updateEnvUiSync();
        restyleAll();
      });
    });

    el.btnToggleStations.addEventListener("click", () => {
      state.showStations = !state.showStations;
      el.btnToggleStations.classList.toggle("active", state.showStations);
      if (state.showStations) stationGroup.addTo(map);
      else map.removeLayer(stationGroup);
    });

    el.btnCloseInfo.addEventListener("click", closeInfoCard);
    if (el.btnGenAiChecklist) {
      el.btnGenAiChecklist.addEventListener("click", requestAiChecklist);
    }

    el.btnOpenPcyModal.addEventListener("click", () => {
      renderPcyReportModal();
      el.pcyModal.classList.remove("hidden");
    });
    el.btnClosePcyModal.addEventListener("click", () => el.pcyModal.classList.add("hidden"));
    el.pcyModal.addEventListener("click", (e) => {
      if (e.target === el.pcyModal) el.pcyModal.classList.add("hidden");
    });

    map.on("moveend", () => {
      clearTimeout(moveTimer);
      moveTimer = setTimeout(() => {
        fetchViewportBuildings();
        fetchLiveWeatherForCenter(false);
      }, 200);
    });
    map.on("zoomend", restyleAll);
  }

  async function init() {
    bindEvents();
    updateEnvUiSync();
    await Promise.all([
      (async () => {
        try {
          const pResp = await fetch("data/jochiwon_pcy_rules.json");
          state.pcyData = pResp.ok ? await pResp.json() : null;
        } catch {
          state.pcyData = null;
        }
      })(),
      fetchLiveWeatherForCenter(true),
    ]);
    await fetchViewportBuildings();
  }

  init();
})();
