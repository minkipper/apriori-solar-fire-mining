(() => {
  "use strict";

  // 브이월드·검색에서 온 이름·주소는 HTML로 넣기 전에 꼭 esc로 감싼다 (static/ui_common.js, index.html에서 먼저 불러옴)
  const { esc } = window.HZUI;

  const DEFAULT_CENTER = [37.5665, 126.9780]; // 전국 중립 기본 위치 (서울 시청·광화문 일대)
  const MAX_CACHE_SIZE = 40;

  const GRADE_COLORS = {
    "위험(A)": "#ef4444",
    "경고(B)": "#f97316",
    "주의(C)": "#eab308",
    "보통(D)": "#38bdf8",
    "안전(E)": "#22c55e",
  };

  const STRUCTURE_COLORS = {
    "일반목구조": "#ef4444",
    "경량철골조(샌드위치패널)": "#f97316",
    "벽돌조": "#eab308",
    "일반철골조": "#38bdf8",
    "철근콘크리트조": "#22c55e",
  };

  const USAGE_COLORS = {
    "전통시장/상점가": "#ef4444",
    "창고/공장시설": "#f97316",
    "제1·2종 근린생활시설": "#eab308",
    "단독주택": "#60a5fa",
    "공동주택": "#22c55e",
    "교육연구시설": "#a855f7",
    "업무/공공시설": "#14b8a6",
  };

  const BASEMAPS = {
    vworld_base: {
      url: "/api/vworld/wmts/Base/{z}/{y}/{x}",
      attribution: "&copy; 국토교통부 브이월드(V-World)",
    },
    vworld_hybrid: {
      url: "/api/vworld/wmts/Satellite/{z}/{y}/{x}",
      overlayUrl: "/api/vworld/wmts/Hybrid/{z}/{y}/{x}",
      attribution: "&copy; 국토교통부 브이월드 위성",
    },
  };

  const state = {
    pcyData: null,
    currentBuildings: null,
    currentMeta: null,
    colorMode: "risk",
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
    layerById: new Map(),
    pcyCache: new Map(),
    casualtyTree: null,
    casualtyCache: new Map(),
    casualtyAnnualCache: new Map(),
    casualtyView: "annual", // "annual" = 계절×시간대 가중 평균, "now" = 지금 조건
    viewportCache: new Map(),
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
    icHarm: document.getElementById("ic-harm"),
    icCasGrid: document.getElementById("ic-cas-grid"),
    casualtyViewPill: document.getElementById("casualty-view-pill"),
    icPoiSection: document.getElementById("ic-poi-section"),
    icPoiBox: document.getElementById("ic-poi-box"),
    icPcyRules: document.getElementById("ic-pcy-rules"),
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

  let tileLayer = L.tileLayer(BASEMAPS.vworld_base.url, {
    attribution: BASEMAPS.vworld_base.attribution,
    maxZoom: 19,
  }).addTo(map);
  let tileOverlayLayer = null;
  // 전국 재난 탭(static/hazards.js)이 같은 지도를 쓰도록 공개
  window.__riskMap = map;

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
    const dispatch = Number(props.dist_fire_station_m || 700) >= 1100 ? "출동도착:7분이상" : "출동도착:7분미만";
    return [
      ...(usageMap[usage] || ["장소대:생활서비스", "장소중:음식점"]),
      wallMap[props.structure] || "구조(기둥벽):철근콘크리트조",
      `구조(지붕):${props.roof_type || "슬라브가"}`,
      scale,
      dispatch,
    ];
  }

  // 건물 장바구니 = 건물에서 알 수 있는 품목(용도·구조·층수·출동거리) + 지금 조건(시간대·계절·습도).
  // PCY 규칙 매칭과 인명피해 결정 트리가 같은 장바구니를 쓴다.
  function getBuildingBasket(props) {
    const staticItems = Array.isArray(props.static_basket) && props.static_basket.length > 0
      ? props.static_basket
      : synthesizeFallbackBasket(props);
    const humItem = getHumidityBasketItem();
    const areaItem = floorAreaItem(props);
    const key = `${staticItems.join("|")}#${state.timeItem}#${state.seasonItem}#${humItem}#${areaItem}`;
    return { key, staticItems, humItem, areaItem };
  }

  // 연면적 구간: 인명피해 결정 트리만 쓰는 품목 (PCY 규칙에는 없음).
  // 경계는 scripts/mine_pcy_rules.py의 FLOOR_AREA_BINS와 같아야 한다.
  function floorAreaItem(props) {
    const a = Number(props.total_area_m2);
    if (!Number.isFinite(a) || a <= 0) return "";
    if (a < 100) return "연면적:100㎡미만";
    if (a < 330) return "연면적:100-330㎡";
    if (a < 1000) return "연면적:330-1000㎡";
    return "연면적:1000㎡이상";
  }

  function matchBuildingPcy(props) {
    const rules = state.pcyData?.rules;
    if (!rules || rules.length === 0) return [];

    const { key: cacheKey, staticItems, humItem } = getBuildingBasket(props);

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
    matched.sort((a, b) => b.max_lift - a.max_lift || b.total_fires - a.total_fires);
    state.pcyCache.set(cacheKey, matched);
    return matched;
  }

  // 인명피해 결정 트리(data/casualty_tree.json): 장바구니를 들고 뿌리에서 잎까지 내려가
  // 그 잎에 모인 과거 화재의 인명피해 비율을 읽는다. lift = 잎 비율 / 전체 평균 비율.
  function walkCasualtyTree(basketSet) {
    let node = state.casualtyTree.tree;
    const path = [];
    while (node.item) {
      const has = basketSet.has(node.item);
      path.push(has ? node.item : `≠ ${node.item}`);
      node = has ? node.yes : node.no;
    }
    return { rate: node.rate, lift: node.lift, n: node.n, pos: node.pos, path };
  }

  // 지금 조건(현재 시간대·계절) 기준
  function predictCasualty(props) {
    const model = state.casualtyTree;
    if (!model || !model.tree) return null;
    const { key, staticItems, humItem, areaItem } = getBuildingBasket(props);
    if (state.casualtyCache.has(key)) return state.casualtyCache.get(key);
    const res = walkCasualtyTree(new Set([...staticItems, state.timeItem, state.seasonItem, humItem, areaItem]));
    state.casualtyCache.set(key, res);
    return res;
  }

  // 연중 기준: 계절 4 × 시간대 3 = 12칸에서 각각 트리를 내려가고,
  // 이 건물 용도(장소대)의 화재가 실제로 그 칸에 난 비율(slot_weights)로 가중 평균한다.
  function predictCasualtyAnnual(props) {
    const model = state.casualtyTree;
    const sw = model?.slot_weights;
    if (!model || !model.tree || !sw) return null;
    const { staticItems, humItem, areaItem } = getBuildingBasket(props);
    const key = `${staticItems.join("|")}#${humItem}#${areaItem}`;
    if (state.casualtyAnnualCache.has(key)) return state.casualtyAnnualCache.get(key);

    const place = staticItems.find((it) => it.startsWith("장소대:"));
    const wInfo = (place && sw.by_place?.[place]) || sw.overall;
    const grid = [];
    let avgRate = 0;
    let best = null;
    sw.seasons.forEach((season, i) => {
      const row = [];
      sw.times.forEach((time, j) => {
        const leaf = walkCasualtyTree(new Set([...staticItems, time, season, humItem, areaItem]));
        const cell = { season, time, lift: leaf.lift, rate: leaf.rate, n: leaf.n, weight: wInfo.weights[i][j] };
        avgRate += cell.weight * leaf.rate;
        if (!best || cell.lift > best.lift) best = cell;
        row.push(cell);
      });
      grid.push(row);
    });
    // 가장 위험한 칸이 여러 개면(예: 심야는 계절과 상관없이 같은 잎) 묶어서 이름 붙이기
    const ties = grid.flat().filter((c) => c.lift === best.lift);
    let bestLabel = `${shortSlot(best.season)} ${shortSlot(best.time)}`;
    if (ties.length === sw.seasons.length && ties.every((c) => c.time === best.time)) {
      bestLabel = `${shortSlot(best.time)} (계절 무관)`;
    } else if (ties.length === sw.times.length && ties.every((c) => c.season === best.season)) {
      bestLabel = `${shortSlot(best.season)} (시간대 무관)`;
    } else if (ties.length > 1) {
      bestLabel += ` 등 ${ties.length}칸`;
    }
    const res = {
      grid,
      bestLabel,
      avgLift: model.base_rate > 0 ? avgRate / model.base_rate : 0,
      avgRate,
      best,
      weightSource: place && sw.by_place?.[place] ? place : "전체 건축물 화재",
    };
    state.casualtyAnnualCache.set(key, res);
    return res;
  }

  // 색상·툴팁에 쓰는 인명피해 배수: 연중 평균 또는 지금
  function casualtyDisplayLift(evalRes) {
    if (state.casualtyView === "annual" && evalRes.casualtyAnnual) return evalRes.casualtyAnnual.avgLift;
    return evalRes.casualty?.lift;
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

  // 가장 강한 규칙의 향상도가 PCY 최고점(45점)에 대응하도록 log2 계수를 데이터에서 정한다.
  // 45점은 '배수' 시절 등급 분포를 가장 잘 유지하는 값이다 (조치원읍 8,490동 × 조건 3종에서 등급 변경이 가장 적음).
  const PCY_TOP_POINTS = 45.0;
  function getPcyTopCoef() {
    if (state.pcyTopCoef) return state.pcyTopCoef;
    const rules = state.pcyData?.rules || [];
    const top = rules.reduce((m, r) => Math.max(m, Number(r.max_lift || 0)), 0);
    state.pcyTopCoef = top > 1.0 ? PCY_TOP_POINTS / Math.log2(top) : 17.0;
    return state.pcyTopCoef;
  }

  function evaluateBuilding(props) {
    // 순수 물리·공간 보완 점수(The Discard, 최대 40점): 노후도(14) + 밀집도(10) + 화기POI(10) + 소화전·스프링클러(6)
    const spatialBase = computeDiscardBase(props);
    // PCY(k=2) 통계 점수(최대 60점): 최고 향상도(log2) + 다중 발동 규칙(2~4순위) 복합 시너지
    // 향상도 = P(대형 피해 | 두 조건) / P(대형 피해). 가장 강한 규칙이 PCY_TOP_POINTS점이 되도록 맞춘다.
    const matchedRules = matchBuildingPcy(props);
    const maxLift = matchedRules.length > 0 ? matchedRules[0].max_lift : 1.0;
    let pcyBonus = 0;
    if (maxLift > 1.0) {
      const topPts = Math.log2(maxLift) * getPcyTopCoef();
      let extraLifts = 0;
      for (let i = 1; i < Math.min(4, matchedRules.length); i++) {
        if (matchedRules[i].max_lift > 1.0) {
          extraLifts += Math.log2(matchedRules[i].max_lift);
        }
      }
      const multiPts = Math.min(12.0, extraLifts * 2.5);
      pcyBonus = clamp(Math.round(topPts + multiPts), 0, 60);
    }
    const weatherDelta = computeWeatherDelta(props);
    const dynamicScore = clamp(spatialBase + pcyBonus + weatherDelta, 0, 100);
    const dynamicGrade = gradeFromScore(dynamicScore);
    // 피해 종류별 위험 (종합 점수와 별도 표시): 재산피해는 PCY 규칙의 재산피해 향상도, 인명피해는 결정 트리
    const propRules = matchedRules.filter((r) => Number(r.lift_prop) > 1.0)
      .sort((a, b) => b.lift_prop - a.lift_prop || b.total_fires - a.total_fires);
    const propLift = propRules.length > 0 ? propRules[0].lift_prop : 1.0;
    const casualty = predictCasualty(props);
    const casualtyAnnual = predictCasualtyAnnual(props);
    return {
      dynamicScore, dynamicGrade, spatialBase, pcyBonus, weatherDelta, maxLift, matchedRules,
      propLift, propRule: propRules[0] || null, casualty, casualtyAnnual,
    };
  }

  function pcyLiftColor(lift) {
    if (lift >= 4.0) return "#ef4444";
    if (lift >= 3.0) return "#f97316";
    if (lift >= 2.0) return "#eab308";
    if (lift > 1.0) return "#38bdf8";
    return "#22c55e";
  }

  // 인명피해 위험: 결정 트리 잎의 비율이 전체 평균의 몇 배인지
  function casualtyColor(lift) {
    const v = Number(lift || 0);
    if (v >= 2.5) return "#ef4444";
    if (v >= 1.8) return "#f97316";
    if (v >= 1.2) return "#eab308";
    if (v >= 0.9) return "#38bdf8";
    return "#22c55e";
  }

  // 번짐 위험(개인화 PageRank) 백분위: 현재 화면 건물 중 상대 순위
  function spreadColor(pct) {
    const v = Number(pct || 0);
    if (v >= 95) return "#ef4444";
    if (v >= 80) return "#f97316";
    if (v >= 50) return "#eab308";
    if (v > 0) return "#38bdf8";
    return "#22c55e";
  }

  function spreadText(p) {
    if (p.spread_pct === undefined || p.spread_pct === null) return "-";
    if (!p.spread_pct) return "인접 건물 없음 (번짐 경로 없음)";
    const top = Math.max(1, Math.round(100 - Number(p.spread_pct)));
    return `화면 내 상위 ${top}% · 반경 30m 고위험 이웃 ${p.spread_risky_neighbors || 0}동`;
  }

  function ageColor(age) {
    if (age >= 40) return "#ef4444";
    if (age >= 30) return "#f97316";
    if (age >= 20) return "#eab308";
    if (age >= 10) return "#38bdf8";
    return "#22c55e";
  }

  function styleBuilding(feature, highlight = false) {
    const props = feature.properties;
    const evalRes = evaluateBuilding(props);
    let fillColor = GRADE_COLORS[evalRes.dynamicGrade] || "#64748b";

    if (state.colorMode === "pcy") fillColor = pcyLiftColor(evalRes.maxLift);
    else if (state.colorMode === "usage") fillColor = USAGE_COLORS[props.usage] || "#94a3b8";
    else if (state.colorMode === "structure") fillColor = STRUCTURE_COLORS[props.structure] || "#94a3b8";
    else if (state.colorMode === "age") fillColor = ageColor(Number(props.age || 0));
    else if (state.colorMode === "spread") fillColor = spreadColor(props.spread_pct);
    else if (state.colorMode === "casualty") fillColor = casualtyColor(casualtyDisplayLift(evalRes));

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

    let fillOpacity = 0.65;
    if (state.colorMode === "risk") {
      if (evalRes.dynamicGrade === "위험(A)" || evalRes.dynamicGrade === "경고(B)") fillOpacity = 0.82;
      else if (evalRes.dynamicGrade === "주의(C)") fillOpacity = 0.64;
      else fillOpacity = 0.42;
    } else if (state.colorMode === "pcy") {
      fillOpacity = evalRes.maxLift >= 3.0 ? 0.82 : evalRes.maxLift >= 2.0 ? 0.64 : 0.42;
    } else if (state.colorMode === "spread") {
      const sp = Number(props.spread_pct || 0);
      fillOpacity = sp >= 90 ? 0.85 : sp >= 70 ? 0.66 : 0.42;
    } else if (state.colorMode === "casualty") {
      const cl = Number(casualtyDisplayLift(evalRes) || 0);
      fillOpacity = cl >= 1.8 ? 0.85 : cl >= 1.2 ? 0.66 : 0.42;
    }

    const zoomedIn = map.getZoom() >= 16;
    return {
      color: "#1e293b",
      weight: zoomedIn ? 0.9 : 0.4,
      opacity: zoomedIn ? 0.62 : 0.4,
      fillColor,
      fillOpacity,
    };
  }

  function pct(x) {
    return `${(Number(x || 0) * 100).toFixed(1)}%`;
  }

  function baseRate(kind) {
    const meta = state.pcyData?.metadata || {};
    return kind === "property" ? meta.base_rate_property : meta.base_rate_casualty;
  }

  function formatDist(m) {
    const v = Number(m || 0);
    return v >= 1000 ? `${(v / 1000).toFixed(2)}km` : `${Math.round(v)}m`;
  }

  function updateSummaryStatus(fromCache = false) {
    const features = state.currentBuildings?.features || [];
    const total = features.length;
    if (total === 0) {
      el.statusText.textContent = state.demo
        ? "데모 모드: 저장된 데이터는 조치원읍뿐이에요. 조치원읍으로 이동해 주세요."
        : "표시된 건물 없음";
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
    el.statusText.textContent = `${state.demo ? "데모(저장된 조치원읍 데이터) · " : ""}현재 화면 ${total.toLocaleString()}동 (${secLabel}) · 평균 ${avg}점 · 위험·경고 ${high.toLocaleString()}동${poiPart}`;
  }

  const shortSlot = (item) => String(item || "").replace(/^계절:|^시간대:/, "");

  function renderHarmBoxes(propLift, propRule, casualty, annual) {
    const propBox = propRule
      ? `<div class="harm-value" style="color:${pcyLiftColor(propLift)}">평균의 ${propLift.toFixed(1)}배</div>
         <div class="harm-note">PCY 규칙 <strong>${esc(propRule.items.join(" + "))}</strong><br/>${propRule.total_fires.toLocaleString()}건 중 ${pct(propRule.confidence_prop)} (평균 ${pct(baseRate("property"))})</div>`
      : `<div class="harm-value" style="color:#16a34a">평균 수준</div>
         <div class="harm-note">재산피해 쪽으로 유의한 PCY 규칙이 없음 (평균 ${pct(baseRate("property"))})</div>`;
    let casBox;
    if (!casualty) {
      casBox = `<div class="harm-value" style="color:#64748b">-</div><div class="harm-note">인명피해 트리를 불러오지 못했습니다</div>`;
    } else if (annual) {
      const b = annual.best;
      casBox = `<div class="harm-value" style="color:${casualtyColor(annual.avgLift)}">연중 평균의 ${annual.avgLift.toFixed(1)}배</div>
         <div class="harm-note">가장 위험: <strong>${annual.bestLabel}</strong> ${Number(b.lift).toFixed(1)}배<br/>지금(${shortSlot(state.seasonItem)} ${shortSlot(state.timeItem)}): ${Number(casualty.lift).toFixed(1)}배 · 결정 트리 경로 ${casualty.path.join(" · ")} (${casualty.n.toLocaleString()}건 중 ${pct(casualty.rate)})</div>`;
    } else {
      const base = state.casualtyTree?.base_rate;
      casBox = `<div class="harm-value" style="color:${casualtyColor(casualty.lift)}">평균의 ${Number(casualty.lift).toFixed(1)}배</div>
         <div class="harm-note">결정 트리 <strong>${casualty.path.join(" · ")}</strong><br/>${casualty.n.toLocaleString()}건 중 ${pct(casualty.rate)} (평균 ${pct(base)})</div>`;
    }
    return `
      <div class="harm-box"><span class="harm-label">대형 재산피해 · PCY 규칙</span>${propBox}</div>
      <div class="harm-box"><span class="harm-label">인명피해 · 결정 트리</span>${casBox}</div>`;
  }

  function casualtyBg(lift) {
    const v = Number(lift || 0);
    if (v >= 2.5) return "#fee2e2";
    if (v >= 1.8) return "#ffedd5";
    if (v >= 1.2) return "#fef9c3";
    if (v >= 0.9) return "#e0f2fe";
    return "#dcfce7";
  }

  // 계절 × 시간대 표: 칸마다 '그 조건에서 불이 나면 인명피해 비율이 평균의 몇 배인지', 지금 칸은 테두리
  function renderCasualtyGrid(annual) {
    if (!annual) return "";
    const times = annual.grid[0].map((c) => shortSlot(c.time));
    const head = `<tr><th></th>${times.map((t) => `<th>${t}</th>`).join("")}</tr>`;
    const rows = annual.grid.map((row) => {
      const cells = row.map((c) => {
        const now = c.season === state.seasonItem && c.time === state.timeItem;
        return `<td class="${now ? "now" : ""}" style="background:${casualtyBg(c.lift)};color:${casualtyColor(c.lift)}" title="${shortSlot(c.season)} ${shortSlot(c.time)}: 잎 ${c.n.toLocaleString()}건 중 ${pct(c.rate)} · 이 용도 화재의 ${pct(c.weight)}가 이 칸">${Number(c.lift).toFixed(1)}</td>`;
      }).join("");
      return `<tr><th>${shortSlot(row[0].season)}</th>${cells}</tr>`;
    }).join("");
    return `
      <div class="cas-grid-title">인명피해 위험 · 계절 × 시간대 (평균의 배수, 테두리 = 지금)</div>
      <table>${head}${rows}</table>
      <div class="cas-grid-note">연중 평균 ${annual.avgLift.toFixed(2)}배 = 12칸을 ${annual.weightSource} 화재가 실제로 난 시간·계절 비율로 가중 평균 (평균 인명피해 비율 ${pct(state.casualtyTree?.base_rate)})</div>`;
  }

  function showInfoCard(feature) {
    const p = feature.properties;
    const prevId = state.selectedId;
    state.selectedId = p.id;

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
      propLift,
      propRule,
      casualty,
      casualtyAnnual,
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

    el.icHarm.innerHTML = renderHarmBoxes(propLift, propRule, casualty, casualtyAnnual);
    el.icCasGrid.innerHTML = renderCasualtyGrid(casualtyAnnual);
    el.icCasGrid.hidden = !casualtyAnnual;

    const poiCnt = Number(p.fire_poi_count || 0);
    if (poiCnt > 0) {
      const typesHtml = (p.fire_poi_types || [])
        .map((t) => `<span class="poi-tag">${esc(t)}</span>`)
        .join("");
      const namesStr = (p.fire_poi_names || []).join(", ");
      el.icPoiBox.innerHTML = `
        <div class="poi-head">
          <span>발견된 화기 취급 업소 ${poiCnt}곳</span>
          <span>발화 가중 +${poiScore}점</span>
        </div>
        <div class="poi-type-tags">${typesHtml}</div>
        ${namesStr ? `<div class="poi-names">입점 예시: ${esc(namesStr)}</div>` : ""}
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
        const tagsHtml = rule.items.map((item) => `<span class="pcy-tag">${esc(item)}</span>`).join("");
        card.innerHTML = `
          <div class="pcy-rule-top">
            <span class="pcy-audit-badge">${rule.audit_label}</span>
            <span class="pcy-lift-badge">${rule.primary_target} 향상도 ${rule.max_lift.toFixed(1)}</span>
          </div>
          <div class="pcy-tags">${tagsHtml}</div>
          <div class="pcy-stats-line">
            이 조건의 화재 ${rule.total_fires.toLocaleString()}건 중 대형재산 ${rule.count_prop}건(<strong>${pct(rule.confidence_prop)}</strong>, 평균 ${pct(baseRate("property"))}) · 인명피해 ${rule.count_cas}건(<strong>${pct(rule.confidence_cas)}</strong>, 평균 ${pct(baseRate("casualty"))})<br/>
            발화: <strong>${rule.top_cause}</strong> · 확산: <strong>${rule.top_spread}</strong>
          </div>
          <div class="pcy-checklist">✓ ${rule.checklist}</div>
        `;
        el.icPcyRules.appendChild(card);
      });
    }

    const rows = [
      ["주용도", p.usage || "-"],
      ["주구조", p.structure || "-"],
      ["지붕구조", p.roof_type || "-"],
      ["준공연도", p.built_year ? `${p.built_year}년 (${p.age}년)` : "-"],
      ["지상층수", p.floors ? `${p.floors}층` : "-"],
      ["바닥 / 연면적", `${Math.round(p.footprint_area_m2 || 0).toLocaleString()}㎡ / ${Math.round(p.total_area_m2 || 0).toLocaleString()}㎡`],
      ["번짐 위험 (PageRank)", spreadText(p)],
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
        const pcyStr = (ev.maxLift > 1.0 ? ` · 향상도 ${ev.maxLift.toFixed(1)}` : "") + (ev.casualtyAnnual ? ` · 인명 연중 ${ev.casualtyAnnual.avgLift.toFixed(1)}배(최대 ${Number(ev.casualtyAnnual.best.lift).toFixed(1)})` : (ev.casualty ? ` · 인명 ${Number(ev.casualty.lift).toFixed(1)}배` : ""));
        const poiTip = p.fire_poi_count > 0 ? `<br/>🔥 화기업소 ${esc(p.fire_poi_count)}곳 (${esc((p.fire_poi_types || []).slice(0, 2).join(", "))})` : "";
        const tip = `<strong>${esc(p.name || "건물")}</strong><br/>위험도 ${ev.dynamicScore}점 (${esc(ev.dynamicGrade)})${pcyStr}<br/>${esc(p.usage || "-")} · ${esc(p.floors || "-")}층 · ${esc(p.built_year || "-")}년${poiTip}`;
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
      const pcyStr = (ev.maxLift > 1.0 ? ` · 향상도 ${ev.maxLift.toFixed(1)}` : "") + (ev.casualtyAnnual ? ` · 인명 연중 ${ev.casualtyAnnual.avgLift.toFixed(1)}배(최대 ${Number(ev.casualtyAnnual.best.lift).toFixed(1)})` : (ev.casualty ? ` · 인명 ${Number(ev.casualty.lift).toFixed(1)}배` : ""));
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
          html: `🚒 ${esc(st.name)}`,
          iconSize: null,
        }),
      });
      marker.bindPopup(`<strong>${esc(st.name)}</strong><br/>${esc(st.address || "")}`);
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
    // 폭염 탭에서는 화재 건물·소방서를 지우고 불러오지 않는다 (화재 탭으로 돌아오면 다시 불러옴)
    if (zoom < 16 || document.body.classList.contains("hazard-nation")) {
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
        btn.innerHTML = `<strong>${esc(it.title)}</strong><span>${esc(it.address || it.category || "")}</span>`;
        btn.addEventListener("click", () => {
          el.searchResults.classList.add("hidden");
          map.flyTo([it.lat, it.lon], 17, { duration: 0.7 });
        });
        el.searchResults.appendChild(btn);
      });
    } catch (err) {
      el.searchResults.innerHTML = `<div class="sr-item muted">검색 오류: ${esc(err.message)}</div>`;
    }
  }

  function renderValidationSection() {
    const v = state.validation;
    if (!v || !v.targets) {
      return `<h3>4. 시간 분할 검증</h3><p class="muted-note">검증 결과가 없습니다. <code>python scripts/validate_rules.py</code>를 실행하세요.</p>`;
    }
    const auc = (x) => (Number.isFinite(x) ? x.toFixed(3) : "-");
    const rows = Object.values(v.targets)
      .map(
        (t) => `
        <tr>
          <td><strong>${t.name}</strong><br/><span class="muted-note">평균 ${pct(t.base_rate_test)}</span></td>
          <td>${auc(t.pcy.auc)}<br/><span class="muted-note">상위 10% 중 ${pct(t.pcy.top10_hit_rate)}</span></td>
          <td>${auc(t.pcy_target_only?.auc)}<br/><span class="muted-note">상위 10% 중 ${pct(t.pcy_target_only?.top10_hit_rate)}</span></td>
          <td>${auc(t.tree.auc)}<br/><span class="muted-note">상위 10% 중 ${pct(t.tree.top10_hit_rate)}</span></td>
        </tr>`
      )
      .join("");
    const prop = v.targets.property;
    const leaf = prop?.tree?.top_leaves?.[0];
    const leafHtml = leaf
      ? `<p class="muted-note">결정 트리가 찾은 가장 위험한 조합(대형 재산피해): <strong>${leaf.conditions.map((c) => c.replace("NOT ", "≠ ")).join(" · ")}</strong> — 학습 ${leaf.n_train.toLocaleString()}건 중 ${pct(leaf.rate_train)}, 시험 ${leaf.n_test.toLocaleString()}건 중 ${pct(leaf.rate_test)}</p>`
      : "";
    const ct = state.casualtyTree;
    const cLeaf = ct?.leaves?.[0];
    const casHtml = ct
      ? `<p class="muted-note"><strong>지도의 인명피해 위험은 결정 트리로 계산합니다.</strong> 위 표에서 인명피해는 트리(AUC ${auc(v.targets.casualty?.tree?.auc)})가 지도 PCY 점수(${auc(v.targets.casualty?.pcy?.auc)})보다 잘 맞혀서, 같은 설정(깊이 ${ct.max_depth}, 잎 최소 ${ct.min_leaf}건, 장바구니 + 연면적 구간)으로 ${ct.train_years?.[0]}-${ct.train_years?.[1]}년 건축물 화재 ${ct.n_train.toLocaleString()}건 전체를 다시 학습했습니다 (잎 ${ct.n_leaves}개).${cLeaf ? ` 인명피해가 가장 잦은 잎: <strong>${cLeaf.conditions.map((c) => c.replace("NOT ", "≠ ")).join(" · ")}</strong> — ${cLeaf.n.toLocaleString()}건 중 ${pct(cLeaf.rate)} (평균의 ${cLeaf.lift}배)` : ""}</p>`
      : "";
    return `
      <h3>4. 시간 분할 검증 (${v.train_years[0]}-${v.train_years[v.train_years.length - 1]} 학습 → ${v.test_years[0]}-${v.test_years[v.test_years.length - 1]} 시험)</h3>
      <table class="bench-table">
        <thead>
          <tr><th>결과 (시험 ${v.n_test.toLocaleString()}건)</th><th>지도 PCY 점수 AUC</th><th>PCY 결과별 점수 AUC</th><th>결정 트리 AUC</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>
      <p class="muted-note">AUC 0.5는 무작위, 1.0은 완벽입니다. 앞 4년 화재만으로 규칙(${v.rule_count_train}개)과 결정 트리(재산피해 깊이 ${prop?.tree?.max_depth ?? "-"}, 인명피해 깊이 ${v.targets.casualty?.tree?.max_depth ?? "-"} + 연면적)를 만들고 뒤 2년 화재에 적용했습니다. 물리·공간 40점과 기상 보정은 화재 기록에 값이 없어 검증에서 빠졌습니다.</p>
      ${leafHtml}
      ${casHtml}
    `;
  }

  function renderPcyReportModal() {
    if (!state.pcyData) {
      el.pcyModalBody.innerHTML = "<p class='muted-note'>PCY 규칙 데이터를 불러오지 못했습니다.</p>";
      return;
    }
    const meta = state.pcyData.metadata;
    const bench = meta.benchmark || {};
    const pc = bench.pcy || {};
    const sig = meta.significance || {};
    const rej = sig.rejected || {};
    const collisionNote = pc.colliding_l1_pairs === 0
      ? `L1 쌍 ${(pc.naive_c2_pairs || 0).toLocaleString()}개가 버킷 ${(pc.l1_pair_buckets_used || 0).toLocaleString()}개에 하나씩 들어가 <strong>해시 충돌이 0</strong>입니다. 이 규모에서는 비트맵이 정확한 쌍 카운트와 같아서, 위 절감 비율은 가지치기 효과가 아니라 '빈발이 아닌 쌍의 비율'입니다. 버킷 카운터는 모든 쌍을 직접 세는 삼각행렬의 ${pc.bucket_to_triangular_ratio ?? "-"}배라, 메모리 이득은 품목이 훨씬 많아질 때(전국·다재난 확장) 생깁니다.`
      : `L1 쌍 중 ${(pc.colliding_l1_pairs || 0).toLocaleString()}개가 다른 쌍과 버킷을 공유했습니다.`;
    const topRules = (state.pcyData.rules || []).slice(0, 12);

    const rowsHtml = topRules
      .map(
        (r, i) => `
        <tr>
          <td>${i + 1}</td>
          <td>${esc(r.items.join(" + "))}</td>
          <td><strong>${r.max_lift.toFixed(2)}</strong> (${r.primary_target}, ${r.total_fires.toLocaleString()}건 중 ${pct(r.primary_target === "인명피해" ? r.confidence_cas : r.confidence_prop)})</td>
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
        <div class="bench-kpi"><span>빈발이 아닌 쌍 비율</span><strong>${((bench.c2_reduction || 0) * 100).toFixed(1)}%</strong></div>
        <div class="bench-kpi"><span>본페로니 통과 규칙</span><strong>${meta.rule_count}개</strong></div>
      </div>

      <div class="discard-box">
        <strong>PCY 단독 (k=2) 60점 + 순수 물리·공간(The Discard) 40점 + 실시간 기상 결합 원리:</strong><br/>
        <code>PCY</code> 알고리즘은 Pass 1에서 모든 2-항목 쌍을 <strong>${(pc.n_buckets || 32771).toLocaleString()}개 해시 버킷</strong>에 세어 비트맵을 만들고,
        Pass 2에서 빈발 버킷을 통과한 <code>k=2</code> 위험 쌍(<strong>L2</strong>)으로 건물 구조·용도·출동거리·환경 시너지(<strong>최대 60점</strong>)를 산출합니다.
        규칙의 세기는 <strong>향상도</strong>(두 조건이 겹친 화재에서 대형 피해가 난 비율 ÷ 전체 평균 비율)로 나타내고,
        쌍 ${sig.n_tests ? sig.n_tests.toLocaleString() : "-"}개를 동시에 검정한 점을 고려해 <strong>본페로니 보정</strong>(쌍별 유의수준 ${sig.alpha_per_test ?? "-"})을 통과한 규칙만 씁니다.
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
            <td><strong>${(pc.c2_candidates || 0).toLocaleString()}쌍</strong> (비빈발 ${((bench.c2_reduction || 0) * 100).toFixed(1)}% 제외)</td>
            <td>${(pc.l2_frequent_pairs || 0).toLocaleString()}쌍</td>
            <td>${pc.seconds || "-"}초</td>
          </tr>
        </tbody>
      </table>

      <p class="muted-note">${collisionNote}</p>

      <h3>2. 규칙 검정 (향상도 + 본페로니)</h3>
      <table class="bench-table">
        <thead>
          <tr><th>PCY 후보 쌍</th><th>향상도 ${sig.min_lift ?? 1.15} 미만</th><th>본페로니 탈락</th><th>유의한 쌍</th><th>지도에 쓰는 규칙</th></tr>
        </thead>
        <tbody>
          <tr>
            <td>${sig.n_candidates ?? "-"}개</td>
            <td>${rej.lift ?? "-"}개</td>
            <td>${rej.bonferroni ?? "-"}개</td>
            <td>${sig.n_significant ?? "-"}개</td>
            <td><strong>${meta.rule_count}개</strong></td>
          </tr>
        </tbody>
      </table>
      <p class="muted-note">전체 평균: 대형 재산피해 ${pct(meta.base_rate_property)}, 인명피해 ${pct(meta.base_rate_casualty)}. 향상도 2는 평균의 2배라는 뜻입니다.</p>

      <h3>3. 주요 발굴 k=2 복합 화재 위험 쌍 (상위 12개)</h3>
      <table class="bench-table">
        <thead>
          <tr><th>#</th><th>k=2 조건 쌍</th><th>향상도 (결과, 피해 비율)</th><th>주요 발화요인</th><th>주요 연소확대물</th></tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
      ${renderValidationSection()}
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

    document.querySelectorAll("[data-basemap]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-basemap]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        const spec = BASEMAPS[btn.dataset.basemap] || BASEMAPS.vworld_base;
        map.removeLayer(tileLayer);
        if (tileOverlayLayer) {
          map.removeLayer(tileOverlayLayer);
          tileOverlayLayer = null;
        }
        tileLayer = L.tileLayer(spec.url, { attribution: spec.attribution, maxZoom: 19 }).addTo(map);
        tileLayer.bringToBack();
        if (spec.overlayUrl) {
          tileOverlayLayer = L.tileLayer(spec.overlayUrl, { maxZoom: 19, pane: "tilePane" }).addTo(map);
        }
      });
    });

    document.querySelectorAll("[data-color]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-color]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.colorMode = btn.dataset.color;
        el.casualtyViewPill.hidden = state.colorMode !== "casualty";
        restyleAll();
      });
    });

    document.querySelectorAll("[data-casview]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-casview]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.casualtyView = btn.dataset.casview;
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

  // python server.py --demo 로 실행했으면 조치원읍으로 이동하고 배경지도 출처를 바꾼다.
  async function applyDemoModeIfEnabled() {
    try {
      const resp = await fetch("/api/vworld/status");
      const st = resp.ok ? await resp.json() : null;
      if (!st || !st.demo) return;
      state.demo = true;
      document.body.classList.add("demo-mode");
      el.searchInput.placeholder = "데모: 조치원읍 리 이름·건물명·주소 검색 (예: 원리, 침산리, 행복10길)";
      const demoAttr = '데모 배경지도 &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> &copy; CARTO, 위성 &copy; Esri';
      map.attributionControl.removeAttribution(BASEMAPS.vworld_base.attribution);
      map.attributionControl.removeAttribution(BASEMAPS.vworld_hybrid.attribution);
      map.attributionControl.addAttribution(demoAttr);
      BASEMAPS.vworld_base.attribution = "";
      BASEMAPS.vworld_hybrid.attribution = "";
      if (st.center) map.setView([st.center.lat, st.center.lon], st.center.zoom || 17);
    } catch {
      // 상태 확인에 실패하면 평소처럼 브이월드 모드로 둔다.
    }
  }

  async function init() {
    bindEvents();
    updateEnvUiSync();
    await applyDemoModeIfEnabled();
    await Promise.all([
      (async () => {
        try {
          const pResp = await fetch("data/jochiwon_pcy_rules.json");
          state.pcyData = pResp.ok ? await pResp.json() : null;
        } catch {
          state.pcyData = null;
        }
      })(),
      (async () => {
        try {
          const vResp = await fetch("data/validation_report.json");
          state.validation = vResp.ok ? await vResp.json() : null;
        } catch {
          state.validation = null;
        }
      })(),
      (async () => {
        try {
          const cResp = await fetch("data/casualty_tree.json");
          state.casualtyTree = cResp.ok ? await cResp.json() : null;
        } catch {
          state.casualtyTree = null;
        }
      })(),
      fetchLiveWeatherForCenter(true),
    ]);
    await fetchViewportBuildings();
  }

  init();
})();
