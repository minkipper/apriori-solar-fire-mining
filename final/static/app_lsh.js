(() => {
  "use strict";

  // 처음 여는 곳은 조치원읍 가운데(우리가 처음 지도를 만든 동네)
  const DEFAULT_CENTER = [36.6014, 127.2993];
  // 배경지도가 없어 건물이 안 보이는 배율은 빈 화면이 되므로, 건물이 항상 나오는 배율까지만 줄일 수 있게 한다
  const MIN_ZOOM = 17;
  // 건물을 나눠 받는 칸의 크기. scripts/building_tiles.py와 같아야 한다
  const TILE_LON = 0.01;
  const TILE_LAT = 0.008;
  const MAX_TILES = 36;

  // 두 기준이 같은 색을 쓴다. 진할수록 위험하고, 빨강과 초록을 구분하기 어려운 사람도 진하기로 읽을 수 있다.
  const RISK_COLORS = ["#e0705a", "#f0a064", "#f6ca85", "#fae5c0", "#f6f3ea"];
  const GRADE_COLORS = {
    "위험(A)": RISK_COLORS[0],
    "경고(B)": RISK_COLORS[1],
    "주의(C)": RISK_COLORS[2],
    "보통(D)": RISK_COLORS[3],
    "안전(E)": RISK_COLORS[4],
  };

  const CAS_LEVELS = [
    { min: 2.0, label: "인명 매우높음", color: RISK_COLORS[0] },
    { min: 1.5, label: "인명 높음", color: RISK_COLORS[1] },
    { min: 1.0, label: "인명 보통", color: RISK_COLORS[2] },
    { min: 0.6, label: "인명 낮음", color: RISK_COLORS[3] },
    { min: 0, label: "인명 매우낮음", color: RISK_COLORS[4] },
  ];
  const CAS_MAX_LIFT = 3.0; // 이 배수 이상이면 100점
  // PCY 점수 = log2(향상도) × 계수. 계수 23은 최고 규칙(철골조 + 심야, 향상도 5.03)이
  // 기존 비율 배수 기준(7.0배 × 19)과 같은 약 53점을 받도록 맞춘 값이다.
  const PCY_LOG_COEF = 23.0;
  // 향상도(Lift) = P(피해 | 조건 쌍) / P(피해). 예전 규칙 파일에는 없어서 비율 배수로 대신한다.
  const ruleLift = (r) => Number(r.max_lift ?? r.max_ratio);
  // 피해 종류별 향상도 (재산피해 모드 = lift_prop, 인명피해 모드 = lift_cas)
  const ruleLiftFor = (r, mode) =>
    mode === "casualty" ? Number(r.lift_cas ?? r.ratio_cas ?? 0) : Number(r.lift_prop ?? r.ratio_prop ?? 0);

  // 지금(한국 시각)의 시간대와 계절. 날씨를 받기 전이나 받지 못했을 때 쓴다
  function clockItems() {
    const kst = new Date(Date.now() + 9 * 3600 * 1000);
    const hour = kst.getUTCHours();
    return {
      timeItem: hour < 6 ? "시간대:심야(00-06)" : hour < 18 ? "시간대:주간(06-18)" : "시간대:야간(18-24)",
      seasonItem: ["계절:겨울", "계절:봄", "계절:여름", "계절:가을"][Math.floor(((kst.getUTCMonth() + 1) % 12) / 3)],
    };
  }

  const state = {
    pcyData: null,
    casualtyTree: null,
    riskMode: "casualty",
    weatherMode: "live",
    searchToken: 0,
    temperature: null,
    ...clockItems(),
    humidity: 50,
    wind: 2.5,
    liveWeather: null,
    lastWeatherLat: null,
    lastWeatherLon: null,
    showStations: true,
    selectedId: null,
    sim: null,
    selectedFeature: null,
    aiRequestToken: 0,
    lshRequestToken: 0,
    searchedPoint: null,
    layerById: new Map(),
    view: "risk", // 위험도(risk) 또는 화재 시뮬레이션(sim)
    pcyCache: new Map(),
    casualtyCache: new Map(),
    tiles: new Map(),
    lshCache: new Map(),
    aiChecklistCache: new Map(),
  };

  const el = {
    searchInput: document.getElementById("search-input"),
    btnSearch: document.getElementById("btn-search"),
    searchResults: document.getElementById("search-results"),
    weatherText: document.getElementById("weather-text"),
    btnResetLive: document.getElementById("btn-reset-live"),
    btnToggleEnv: document.getElementById("btn-toggle-env"),
    envPanel: document.getElementById("env-panel"),
    sliderHumidity: document.getElementById("slider-humidity"),
    valHumidity: document.getElementById("val-humidity"),
    btnOpenPcyModal: document.getElementById("btn-open-pcy-modal"),
    modeSeg: document.getElementById("mode-seg"),
    btnToggleStations: document.getElementById("btn-toggle-stations"),
    zoomHint: document.getElementById("zoom-hint"),
    infoCard: document.getElementById("info-card"),
    sheetHandle: document.getElementById("sheet-handle"),
    btnCloseInfo: document.getElementById("btn-close-info"),
    icSub: document.getElementById("ic-sub"),
    icGrade: document.getElementById("ic-grade"),
    icName: document.getElementById("ic-name"),
    icAddr: document.getElementById("ic-addr"),
    icWhy: document.getElementById("ic-why"),
    icTodo: document.getElementById("ic-todo"),
    icMore: document.getElementById("ic-more"),
    mapLegend: document.getElementById("map-legend"),
    icTile: document.getElementById("ic-tile"),
    icTarget: document.getElementById("ic-target"),
    icOther: document.getElementById("ic-other"),
    icScale: document.getElementById("ic-scale"),
    icScore: document.getElementById("ic-score"),
    icScoreDetail: document.getElementById("ic-score-detail"),
    icPcyRules: document.getElementById("ic-pcy-rules"),
    icLshBox: document.getElementById("ic-lsh-box"),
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
    zoom: MIN_ZOOM,
    minZoom: MIN_ZOOM,
    maxZoom: 19,
    preferCanvas: true,
    renderer: canvasRenderer,
    zoomControl: false,
  });
  L.control.zoom({ position: "bottomright" }).addTo(map);

  // PC는 왼쪽 패널, 모바일은 아래에서 올라오는 카드. 화면만 다르고 점수와 내용은 같다.
  const mobile = window.matchMedia("(max-width: 780px)");
  const calm = window.matchMedia("(prefers-reduced-motion: reduce)"); // 움직임 줄이기를 켠 사람

  // 배경지도는 깔지 않고 우리가 색칠한 건물만 보여 준다. 건물 자료의 출처는 남긴다.
  map.attributionControl.addAttribution("건물 자료 &copy; 국토교통부 브이월드(V-World)");

  const buildingGroup = L.layerGroup().addTo(map);
  const routeGroup = L.layerGroup().addTo(map);
  const stationGroup = L.layerGroup().addTo(map);
  const pinGroup = L.layerGroup().addTo(map);
  const pulseGroup = L.layerGroup().addTo(map);

  let moveTimer = null;
  let abortCtrl = null;

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  // 서버에 묻고 JSON을 받는다. 서버가 꺼졌거나 이상한 답이 와도 사람이 알아볼 수 있는 이유로 바꾼다
  async function callApi(url, options) {
    let resp;
    try {
      resp = await fetch(url, options);
    } catch (err) {
      if (err.name === "AbortError") throw err;
      throw new Error("서버에 연결할 수 없어요. 서버 창이 켜져 있는지 확인해 주세요.");
    }
    const data = await resp.json().catch((err) => {
      if (err.name === "AbortError") throw err;
      return null;
    });
    if (!resp.ok || !data || data.error) {
      throw Object.assign(new Error(data?.error || `서버가 답하지 못했어요. (HTTP ${resp.status})`), { noKey: data?.no_key });
    }
    return data;
  }

  const postJson = (url, body) =>
    callApi(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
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
    const items = [];
    const u = props.usage || "";
    if (u === "단독주택") items.push("장소대:주거", "장소중:단독주택");
    else if (u === "공동주택") items.push("장소대:주거", "장소중:공동주택");
    else if (u === "전통시장/상점가") items.push("장소대:판매,업무시설", "장소중:판매시설");
    else if (u === "제1·2종 근린생활시설") items.push("장소대:생활서비스", "장소중:음식점");
    else if (u === "창고/공장시설") items.push("장소대:산업시설", "장소중:공장시설");
    else if (u === "교육연구시설") items.push("장소대:교육시설", "장소중:교육시설");
    else items.push("장소대:판매,업무시설", "장소중:일반업무");

    const stMap = {
      철근콘크리트조: "구조(기둥벽):철근콘크리트조",
      벽돌조: "구조(기둥벽):벽돌조",
      일반철골조: "구조(기둥벽):철골조",
      "경량철골조(샌드위치패널)": "구조(기둥벽):샌드위치패널조",
      일반목구조: "구조(기둥벽):목조",
    };
    if (stMap[props.structure]) items.push(stMap[props.structure]);
    if (props.roof_type) items.push(`구조(지붕):${props.roof_type}`);
    const fl = Number(props.floors || 1);
    items.push(fl <= 2 ? "건물규모:저층(1~2)" : fl <= 5 ? "건물규모:중층(3~5)" : "건물규모:고층(6+)");
    items.push((props.dist_fire_station_m || 0) >= 2800 ? "출동도착:7분이상" : "출동도착:7분미만");
    return items;
  }

  function getStaticBasket(props) {
    return Array.isArray(props.static_basket) && props.static_basket.length > 0
      ? props.static_basket
      : synthesizeFallbackBasket(props);
  }

  function matchBuildingPcy(props) {
    const rules = state.pcyData?.rules;
    if (!rules || rules.length === 0) return [];

    const staticItems = getStaticBasket(props);
    const humItem = getHumidityBasketItem();
    const cacheKey = `${staticItems.join("|")}#${state.timeItem}#${state.seasonItem}#${humItem}`;
    if (state.pcyCache.has(cacheKey)) return state.pcyCache.get(cacheKey);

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
    matched.sort((a, b) => ruleLift(b) - ruleLift(a) || b.total_fires - a.total_fires);
    state.pcyCache.set(cacheKey, matched);
    return matched;
  }

  // 재산피해 규칙은 같은 용도 건물끼리 센 배수로 바꿔 쓴다. 전체 건물로 세면 공장 화재에 끌려 집의 배수가 부풀려진다.
  // 건수가 적은 칸은 용도 평균 100건을 섞는다. validate_scores.py same_use_points()와 같은 식.
  function useBase(props) {
    const use = getStaticBasket(props).find((it) => it.startsWith("장소중:"));
    const cell = state.pcyData?.metadata?.use_base?.[use];
    return cell ? { use, name: use.slice(4), n: cell[0], k: cell[1] } : null;
  }

  const useRuleCache = new WeakMap(); // 키는 matchBuildingPcy()가 바구니별로 캐시한 배열
  function propertyRules(props, matched) {
    if (!useRuleCache.has(matched)) useRuleCache.set(matched, buildPropertyRules(props, matched));
    return useRuleCache.get(matched);
  }

  function buildPropertyRules(props, matched) {
    const meta = state.pcyData?.metadata;
    const base = useBase(props);
    const all = meta ? meta.n_heavy_property / meta.n_building_fires : 0;
    return matched
      .filter((r) => Number(r.lift_prop) >= 1.15)
      .map((r) => {
        if (!base || !all) return { ...r, useLift: Number(r.lift_prop), rawLift: Number(r.lift_prop), useN: r.total_fires, useK: r.count_prop };
        const [n, k] = r.by_use?.[base.use] || [0, 0];
        return { ...r, useLift: (k + (100 * base.k) / base.n) / (n + 100) / all, rawLift: n ? k / n / all : 0, useN: n, useK: k };
      })
      .sort((a, b) => b.useLift - a.useLift || b.useN - a.useN);
  }

  // 카드는 지도 색과 같은 기준을 쓴다. 처음에는 사람이 다칠 위험이고, 위의 단추로 바꾼다.
  const cardMode = () => (state.casualtyTree ? state.riskMode : "property");

  function getDisplayRulesForMode(matchedRules, mode, props) {
    if (!matchedRules || matchedRules.length === 0) return [];
    if (mode === "casualty") {
      return matchedRules
        .filter((r) => r.primary_target === "인명피해" || ruleLiftFor(r, "casualty") >= 1.15)
        .sort(
          (a, b) =>
            ruleLiftFor(b, "casualty") - ruleLiftFor(a, "casualty") ||
            (b.count_cas || 0) - (a.count_cas || 0)
        );
    }
    return propertyRules(props, matchedRules).filter((r) => r.useLift >= 1.15 && r.useN >= 30);
  }

  // 사용자가 답한 건물 정보. 이 창의 메모리에만 두고 서버나 AI로 보내지 않는다.
  const answers = new Map();
  const WALLS = {
    콘크리트: { structure: "철근콘크리트조", wall: "철근콘크리트조", roof: "슬라브가", score: 1 },
    벽돌: { structure: "벽돌조", wall: "벽돌조", score: 3 },
    샌드위치패널: { structure: "경량철골조(샌드위치패널)", wall: "샌드위치패널조", roof: "샌드위치패널", score: 9 },
    나무: { structure: "일반목구조", wall: "목조", score: 10 },
  };
  const FLOORS = { "1-2층": [2, "저층(1~2)"], "3-5층": [4, "중층(3~5)"], "6층 이상": [6, "고층(6+)"] };
  const USES = {
    집: ["단독주택", "장소대:주거", "장소중:단독주택"],
    아파트: ["공동주택", "장소대:주거", "장소중:공동주택"],
    가게: ["제1·2종 근린생활시설", "장소대:생활서비스", "장소중:음식점"],
    "공장·창고": ["창고/공장시설", "장소대:산업시설", "장소중:공장시설"],
  };
  const QUESTIONS = [
    ["wall", "지붕과 벽", Object.keys(WALLS)],
    ["floor", "층수", Object.keys(FLOORS)],
    ["use", "쓰임", Object.keys(USES)],
  ];
  // 준비 상태: 우리 화재 기록에 없는 항목이라 위험 점수에 섞지 않고 따로 센다. 앞의 답이 준비된 상태다.
  const SAFETY = [
    { k: "alarm", q: "화재감지기가 있나요?", o: ["있음", "없음"], todo: "화재감지기 달기" },
    { k: "ext", q: "소화기가 있나요?", o: ["있음", "없음"], todo: "소화기 한 대 두기" },
    { k: "exit", q: "현관 말고 나갈 길이 있나요?", o: ["있음", "없음"], todo: "현관이 막혔을 때 어디로 나갈지 미리 정하기",
      apt: { q: "대피공간이나 경량칸막이가 어디 있는지 아나요?", o: ["알아요", "몰라요"], todo: "대피공간·경량칸막이 위치 찾아 두기" } },
    { k: "clear", q: "나가는 길에 쌓아 둔 물건이 없나요?", o: ["없어요", "있어요"], todo: "현관과 계단에 쌓아 둔 물건 치우기" },
  ];
  const isApt = (p) => answered(p).usage === "공동주택";
  const safetyFor = (p) => SAFETY.map((x) => (x.apt && isApt(p) ? { ...x, ...x.apt } : x));

  function renderSafety(p) {
    const a = answers.get(p.id) || {};
    const list = safetyFor(p);
    const known = list.filter((x) => a[x.k]);
    const ready = known.filter((x) => a[x.k] === "y").length;
    const box = document.getElementById("ic-safety");
    box.classList.toggle("hidden", !known.length);
    box.innerHTML =
      `<span class="dots">${list.map((x) => `<i class="${a[x.k] || ""}"></i>`).join("")}</span>안전 준비 ${list.length}개 중 <strong>${ready}개</strong>` +
      (known.length < list.length ? `<small> · ${list.length - known.length}개는 아직 답하지 않음</small>` : "");
  }

  function answered(props) {
    const a = answers.get(props.id);
    if (!a) return props;
    const p = { ...props };
    let basket = [...getStaticBasket(props)];
    const swap = (head, item) => {
      basket = [...basket.filter((it) => !it.startsWith(head)), item];
    };
    if (a.wall) {
      const w = WALLS[a.wall];
      p.structure = w.structure;
      p.has_real_struct = true;
      swap("구조(기둥벽)", `구조(기둥벽):${w.wall}`);
      if (w.roof) {
        p.roof_type = w.roof;
        p.has_real_roof = true;
        swap("구조(지붕)", `구조(지붕):${w.roof}`);
      }
      p.risk_score = clamp(Number(p.risk_score || 0) - Number(p.score_structure || 0) + w.score, 0, 40);
    }
    if (a.floor) {
      p.floors = FLOORS[a.floor][0];
      p.has_real_floors = true;
      swap("건물규모", `건물규모:${FLOORS[a.floor][1]}`);
    }
    if (a.use) {
      p.usage = USES[a.use][0];
      p.has_real_usage = true;
      swap("장소대", USES[a.use][1]);
      swap("장소중", USES[a.use][2]);
    }
    p.static_basket = basket;
    return p;
  }

  function renderAsk(feature) {
    const raw = feature.properties;
    const a = answers.get(raw.id) || {};
    const n = Object.keys(a).length;
    const checks = safetyFor(raw);
    const left = checks.filter((x) => !a[x.k]).length;
    document.getElementById("ask-title").textContent = !n
      ? "내 건물이라면 답하기"
      : left
        ? `답하는 중 · 준비 질문 ${left}개 남음`
        : "답 고치기";
    const now = answered(raw);
    const infoOpen = document.getElementById("ask-info")?.open || QUESTIONS.some(([k]) => a[k]);
    const body = document.getElementById("ask-body");
    const btn = (k, v, text) =>
      `<button type="button" data-k="${k}" data-v="${v}" aria-pressed="${a[k] === v}" class="${a[k] === v ? "on" : ""}">${text}</button>`;
    body.innerHTML =
      checks.map((x) => `<div class="ask-s"><span>${x.q}</span><div>${["y", "n"].map((v, i) => btn(x.k, v, x.o[i])).join("")}</div></div>`).join("") +
      `<details id="ask-info" class="ask-info"${infoOpen ? " open" : ""}><summary>건물 정보가 다르면 고치기</summary>` +
      `<p>지금 보고 있는 정보: ${escapeHtml([now.usage, now.structure, now.floors ? `${now.floors}층` : ""].filter(Boolean).join(", "))}</p>` +
      QUESTIONS.map(([k, label, opts]) => `<div class="ask-q"><span>${label}</span><div>${opts.map((o) => btn(k, o, o)).join("")}</div></div>`).join("") +
      `</details><small>모르면 비워 두세요. 답은 저장하지 않고, 새로고침하면 사라져요.</small>`;
    body.querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {
      const next = { ...(answers.get(raw.id) || {}) };
      if (next[b.dataset.k] === b.dataset.v) delete next[b.dataset.k];
      else next[b.dataset.k] = b.dataset.v;
      if (Object.keys(next).length) answers.set(raw.id, next);
      else answers.delete(raw.id);
      showInfoCard(feature);
    }));
  }

  function myTodos(p) {
    const a = answers.get(p.id) || {};
    return safetyFor(p).filter((x) => a[x.k] === "n").map((x) => `<strong>${x.todo}</strong>`);
  }

  function evaluateBuilding(props0, raw = false) {
    const props = raw ? props0 : answered(props0);
    const rawScore = Number(props.risk_score || 0);
    const spatialBase =
      Number(props.score_discard_max) === 40
        ? clamp(Math.round(rawScore), 0, 40)
        : clamp(Math.round(rawScore * 0.4), 0, 40);

    const matchedRules = matchBuildingPcy(props);
    const lifts = propertyRules(props, matchedRules).map((r) => r.useLift);
    const maxLift = lifts[0] || 1.0;
    const strong = lifts.filter((v) => v >= 1.15).length;
    let pcyBonus = 0;
    if (maxLift > 1.0) {
      const secondaryBoost = strong >= 3 ? 6 : strong === 2 ? 3 : 0;
      pcyBonus = clamp(Math.round(Math.log2(maxLift) * PCY_LOG_COEF + secondaryBoost), 0, 60);
    }

    // 날씨 보정은 넣으면 과거 화재를 덜 맞혀서 뺐다 (docs/validation.md)
    const dynamicScore = clamp(spatialBase + pcyBonus, 0, 100);
    const dynamicGrade = gradeFromScore(dynamicScore);
    return {
      dynamicScore,
      dynamicGrade,
      spatialBase,
      pcyBonus,
      maxLift,
      matchedRules,
    };
  }

  function floorAreaItem(props) {
    const a = Number(props.total_area_m2);
    if (!Number.isFinite(a) || a <= 0) return "";
    if (a < 100) return "연면적:100㎡미만";
    if (a < 330) return "연면적:100-330㎡";
    if (a < 1000) return "연면적:330-1000㎡";
    return "연면적:1000㎡이상";
  }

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

  function predictCasualty(props0, raw = false) {
    const props = raw ? props0 : answered(props0);
    const model = state.casualtyTree;
    if (!model || !model.tree) return null;
    const staticItems = getStaticBasket(props);
    const humItem = getHumidityBasketItem();
    const areaItem = floorAreaItem(props);
    const key = `${staticItems.join("|")}#${state.timeItem}#${state.seasonItem}#${humItem}#${areaItem}`;
    if (state.casualtyCache.has(key)) return state.casualtyCache.get(key);
    const items = [...staticItems, state.timeItem, state.seasonItem, humItem];
    if (areaItem) items.push(areaItem);
    const res = walkCasualtyTree(new Set(items));
    state.casualtyCache.set(key, res);
    return res;
  }

  // 인명피해 점수(0-100) = 결정 트리 잎의 평균 대비 배수 / 3.0배 × 100 (재산피해 점수와 별개)
  function casualtyScore(cas) {
    if (!cas) return null;
    return clamp(Math.round((Number(cas.lift || 0) / CAS_MAX_LIFT) * 100), 0, 100);
  }

  function casualtyLevel(cas) {
    const lift = Number(cas?.lift || 0);
    return CAS_LEVELS.find((lv) => lift >= lv.min) || CAS_LEVELS[CAS_LEVELS.length - 1];
  }

  function buildBuildingTooltip(p) {
    if (state.view === "sim") return `<strong>${escapeHtml(p.name || "건물")}</strong>`;
    const cas = state.riskMode === "casualty" ? predictCasualty(p) : null;
    const ev = evaluateBuilding(p);
    const head = cas
      ? `${plainGrade(casualtyLevel(cas).label)} ${casualtyScore(cas)}점`
      : `${plainGrade(ev.dynamicGrade)} ${ev.dynamicScore}점`;
    return `<strong>${escapeHtml(p.name || "건물")}</strong><br/>${head}`;
  }

  function styleBuilding(feature, isHover = false) {
    const p = feature.properties;
    const { dynamicGrade } = evaluateBuilding(p);
    const cas = state.riskMode === "casualty" ? predictCasualty(p) : null;
    const casLv = cas ? casualtyLevel(cas) : null;
    const fillColor = casLv ? casLv.color : GRADE_COLORS[dynamicGrade] || "#64748b";
    const isSelected = state.selectedId === p.id;
    // 시뮬레이션 중에는 불이 번지는 모습만 보이게 다른 건물은 회색으로 둔다
    if (state.view === "sim") return { color: "#a8ada3", weight: 0.6, opacity: 1, fillColor: isHover ? "#c9cdc4" : "#dcdfd8", fillOpacity: 1 };
    const zoom = map.getZoom();

    if (isSelected || isHover) {
      return {
        color: isSelected ? "#0f172a" : "#ffffff",
        weight: isSelected ? 3 : 2,
        opacity: 1,
        fillColor,
        fillOpacity: 0.92,
      };
    }

    return {
      color: "#7c6f64",
      weight: zoom >= 17 ? 0.8 : 0.4,
      opacity: zoom >= 16 ? 0.65 : 0.3,
      fillColor,
      fillOpacity: 0.88,
    };
  }

  function formatPDisplay(rule) {
    if (rule.p_display) return rule.p_display;
    if (typeof rule.p_value === "number") {
      if (rule.p_value === 0) return "< 1e-16";
      if (rule.p_value < 0.0001) return rule.p_value.toExponential(2);
      return rule.p_value.toFixed(4);
    }
    return "-";
  }

  // 지도 아래 안내: 불러오는 중, 오류, 확대 안내. 빈 문자열이면 숨긴다
  function setHint(msg) {
    el.zoomHint.textContent = msg;
    el.zoomHint.classList.toggle("hidden", !msg);
  }

  function getLshCacheKey(p) {
    return `${p.id}#${p.roof_type || ""}#${p.usage || ""}#${p.name || ""}#${p.address || ""}#${state.timeItem}#${state.seasonItem}#${getHumidityBasketItem()}#${cardMode(p)}`;
  }

  function getAiCacheKey(p) {
    return `${p.id}#${p.roof_type || ""}#${p.fire_poi_count || 0}#${state.timeItem}#${state.seasonItem}#${state.humidity}#${cardMode(p)}`;
  }

  function renderCaseCard(c, isRegionalCard = false) {
    const simPct = Math.round((c.jaccard || 0) * 100);
    const badgeLabel = isRegionalCard
      ? `동일 지역 · 유사도 ${simPct}%`
      : `유사도 ${simPct}%`;
    const casPart = c.has_casualty ? ` · <strong style="color:#b91c1c;">${escapeHtml(c.casualties)}</strong>` : "";
    return `
      <div class="lsh-case-card ${isRegionalCard ? "regional" : ""}">
        <div class="lsh-case-top">
          <span class="lsh-sim-badge ${isRegionalCard ? "regional" : ""}">${badgeLabel}</span>
          <span class="lsh-dmg-badge">${escapeHtml(c.property_display || "-")}</span>
        </div>
        <div class="lsh-case-title">${escapeHtml(c.date)} · ${escapeHtml(c.region)} (${escapeHtml(c.center || "-")})</div>
        <div class="lsh-case-meta">
          ${escapeHtml(c.place)} · ${escapeHtml(c.structure)}<br/>
          원인: <strong>${escapeHtml(c.cause)}</strong> · 확산: ${escapeHtml(c.spread || "미상")}${casPart}
        </div>
      </div>
    `;
  }

  function renderLshCasesResult(data) {
    if (!el.icLshBox) return;
    const reg = data.regional || {};
    const lshCases = data.lsh_similar_cases || [];

    const regTotal = Number(reg.total_fires_6yr || 0);
    const purposePart = reg.purpose_label ? ` · 동일 목적(<strong>${escapeHtml(reg.purpose_label)}</strong>)` : "";
    const regBanner =
      regTotal > 0
        ? `<div class="lsh-region-banner">
            📍 <strong>${escapeHtml(reg.region_label)}</strong>${purposePart} 6개년 화재 <strong>${regTotal.toLocaleString()}건</strong>
            (대형·인명피해 ${(reg.heavy_or_casualty_fires || 0).toLocaleString()}건) · 주요 원인: <strong>${escapeHtml(reg.top_cause)}</strong>
          </div>`
        : `<div class="lsh-region-banner">📍 <strong>${escapeHtml(reg.region_label || "해당 권역")}</strong> 내 동일 목적(${escapeHtml(reg.purpose_label || "동일 용도")}) 6개년 화재 이력이 없습니다.</div>`;

    const regCasesHtml =
      Array.isArray(reg.cases) && reg.cases.length > 0
        ? `<div class="lsh-sub-title">${state.riskMode === "casualty" ? "🚑 인명피해 발생 사례 우선 · " : ""}해당 지역 내 가장 유사한 실제 화재 이력</div>
           <div class="lsh-case-list">${reg.cases.slice(0, 1).map((c) => renderCaseCard(c, true)).join("")}</div>`
        : "";

    const natCasesHtml =
      lshCases.length > 0
        ? `<div class="lsh-sub-title">${state.riskMode === "casualty" ? "🚑 인명피해 발생 사례 우선 · " : ""}전국 유사 화재</div>
           <div class="lsh-case-list">${lshCases.slice(0, 2).map((c) => renderCaseCard(c, false)).join("")}</div>`
        : '<p class="muted-note">유사한 전국 과거 화재 사례를 찾지 못했습니다.</p>';

    el.icLshBox.innerHTML = `${regBanner}${regCasesHtml}${natCasesHtml}`;
  }

  async function fetchSimilarFireCases(p) {
    if (!el.icLshBox) return;
    const cacheKey = getLshCacheKey(p);
    if (state.lshCache.has(cacheKey)) {
      renderLshCasesResult(state.lshCache.get(cacheKey));
      return;
    }

    const token = ++state.lshRequestToken;
    el.icLshBox.innerHTML =
      '<div class="ai-loading">소방청 6개년 건축물 화재 데이터에서 해당 지역 이력과 유사 사례를 검색 중...</div>';

    try {
      const data = await postJson("/api/fires/similar", {
        static_basket: getStaticBasket(p),
        env_items: [state.timeItem, state.seasonItem, getHumidityBasketItem()],
        address: p.address || "",
        subdistrict: p.subdistrict || "",
        nearest_fire_station: p.nearest_fire_station || "",
        usage: p.usage || "",
        building_name: p.name || "",
        fire_poi_types: p.fire_poi_types || [],
        top_k: 3,
        prefer_casualty: cardMode(p) === "casualty",
      });
      if (token !== state.lshRequestToken) return;
      state.lshCache.set(cacheKey, data);
      renderLshCasesResult(data);
    } catch (err) {
      if (token !== state.lshRequestToken) return;
      el.icLshBox.innerHTML = `<div class="ai-error">유사 화재 사례 조회 실패: ${escapeHtml(err.message)}</div>`;
    }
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
    const modelTag = data.model ? `<div class="ai-model-meta">생성 모델: Upstage ${escapeHtml(data.model)} (유사 사례 근거 반영)</div>` : "";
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
        '<p class="muted-note">버튼을 누르면 PCY·본페로니 분석과 위 실제 유사 화재 사례를 함께 근거로 Solar AI가 맞춤 체크리스트를 생성합니다.</p>';
    }
  }

  async function requestAiChecklist() {
    if (!state.selectedFeature || !el.icAiResult || !el.btnGenAiChecklist) return;
    const p = state.selectedFeature.properties;
    const ev = evaluateBuilding(p, true);
    const cas = cardMode(p) === "casualty" ? predictCasualty(p, true) : null;
    const cacheKey = getAiCacheKey(p);
    const lshKey = getLshCacheKey(p);
    const token = ++state.aiRequestToken;

    el.btnGenAiChecklist.disabled = true;
    el.btnGenAiChecklist.textContent = "생성 중...";
    el.icAiResult.innerHTML =
      '<div class="ai-loading">Solar AI가 건물 속성, 본페로니 검증 규칙, 실제 지역·LSH 유사 화재 사례를 종합해 맞춤 체크리스트를 작성 중입니다...</div>';

    let lshData = state.lshCache.get(lshKey);
    if (!lshData) {
      await fetchSimilarFireCases(p);
      lshData = state.lshCache.get(lshKey);
    }
    const combinedCases = [
      ...((lshData?.regional?.cases || []).slice(0, 2)),
      ...((lshData?.lsh_similar_cases || []).slice(0, 2)),
    ];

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
        maxLift: ev.maxLift,
      },
      // 카드가 인명피해 점수를 보여 줄 때는 Solar도 같은 점수로 설명하게 한다
      casualty: cas ? { score: casualtyScore(cas), level: casualtyLevel(cas).label, n: cas.n, pos: cas.pos, lift: cas.lift } : null,
      environment: {
        time: state.timeItem,
        season: state.seasonItem,
        humidity: state.humidity,
        wind: state.wind,
      },
      matched_rules: getDisplayRulesForMode(ev.matchedRules, cardMode(p), p).slice(0, 3).map((r) => ({
        items: r.items,
        primary_target: cardMode(p) === "casualty" ? "인명피해" : "대형 재산피해",
        max_lift: r.rawLift ? Number(r.rawLift.toFixed(2)) : ruleLiftFor(r, "casualty"),
        top_cause: r.top_cause,
        top_spread: r.top_spread,
      })),
      similar_cases: combinedCases,
    };

    try {
      const data = await postJson("/api/ai/checklist", payload);
      if (token !== state.aiRequestToken) return;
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

  function countUp(node, to, from) {
    if (node.countTo === to) return;
    node.countTo = to;
    node.parentElement.setAttribute("aria-label", `100점 가운데 ${to}점`);
    const begun = performance.now();
    const tick = (now) => {
      if (node.countTo !== to) return; // 그 사이에 다른 점수로 바뀌었다
      const k = calm.matches ? 1 : clamp((now - begun) / 900, 0, 1);
      node.textContent = Math.round(from + (to - from) * (1 - (1 - k) ** 3));
      if (k < 1) requestAnimationFrame(tick);
    };
    tick(begun);
  }

  // 새로 고른 건물: 막대가 늘어나고, 지도에서 고른 자리에 고리가 두 번 퍼진다
  let showOffTimer = null;
  function showOff(feature, hot) {
    clearTimeout(showOffTimer);
    pulseGroup.clearLayers();
    el.infoCard.classList.remove("fresh", "hot");
    void el.infoCard.offsetWidth; // 같은 효과를 처음부터 다시 틀기 위해 한 번 그리게 한다
    el.infoCard.classList.add("fresh");
    el.infoCard.classList.toggle("hot", hot);
    L.marker(L.geoJSON(feature).getBounds().getCenter(), { interactive: false, icon: L.divIcon({ className: "pick-ring", iconSize: [0, 0] }) }).addTo(pulseGroup);
    showOffTimer = setTimeout(() => {
      el.infoCard.classList.remove("fresh", "hot");
      pulseGroup.clearLayers();
    }, 2200);
  }

  function showInfoCard(feature) {
    if (state.view === "sim") return; // 시뮬레이션 화면에서는 위험도 카드를 열지 않는다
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
      matchedRules,
    } = evaluateBuilding(p);
    const casForCard = predictCasualty(p);
    const casMode = cardMode(answered(p)) === "casualty" && !!casForCard;
    const casLvCard = casForCard ? casualtyLevel(casForCard) : null;
    const gradeColor = casMode ? casLvCard.color : GRADE_COLORS[dynamicGrade] || "#64748b";
    const cardGradeText = casMode ? casLvCard.label : dynamicGrade;
    const cardScore = casMode ? casualtyScore(casForCard) : dynamicScore;

    el.icSub.textContent = p.subdistrict || "-";
    el.icGrade.textContent = plainGrade(cardGradeText);
    el.icTile.style.background = gradeColor;
    // 다섯 칸 가운데 어디인지: 왼쪽이 낮음, 오른쪽이 높음
    const step = RISK_COLORS.indexOf(gradeColor);
    el.icScale.innerHTML = RISK_COLORS.map((c, i) => `<i class="${i === step ? "on" : ""}" style="background:${c}"></i>`).reverse().join("");
    el.icName.textContent = p.name || "건물";
    el.icAddr.textContent = p.address || "-";
    renderAnswer(answered(p), matchedRules, casForCard, casMode);
    renderNear(feature);
    renderAsk(feature);
    renderSafety(p);
    if (prevId !== p.id) {
      el.icMore.open = false;
      document.getElementById("ask").open = false;
    }
    // 새 건물을 열면 0에서, 답이나 조건을 바꾸면 보던 점수에서 새 점수로 움직인다
    countUp(el.icScore, cardScore, prevId === p.id ? Number(el.icScore.textContent) : 0);
    if (prevId !== p.id) showOff(feature, gradeColor === RISK_COLORS[0]);
    // 공장처럼 사람이 다칠 위험은 낮아도 크게 번지기 쉬운 건물이 "낮음"으로만 읽히지 않게 재산피해 등급을 함께 적는다
    const other = `재산피해로는 ${plainGrade(dynamicGrade)} ${dynamicScore}점`;
    const bigFire = /^(위험|경고)/.test(dynamicGrade);
    el.icTarget.textContent = casMode ? "불이 나면 사람이 다칠 위험" : "불이 나면 재산피해가 커질 위험";
    el.icOther.textContent = casMode ? other : "";
    el.icOther.classList.toggle("warn", bigFire);

    el.icScoreDetail.innerHTML = casMode
      ? `<div class="cas-path">${casForCard.path.map((step) => `<span class="cas-step">${escapeHtml(step.startsWith("≠ ") ? `${plainItem(step.slice(2))} 아님` : plainItem(step))}</span>`).join("")}</div><p class="muted-note" style="margin-top:8px">${CAS_LIMIT}</p>`
      : `<dl class="info-list">
          <dt>건물 자체</dt><dd>${spatialBase} / 40점</dd>
          <dt>과거 화재 조건</dt><dd>${pcyBonus} / 60점</dd>
        </dl>`;

    const displayRules = getDisplayRulesForMode(matchedRules, casMode ? "casualty" : "property", answered(p)).slice(0, 3);
    el.icPcyRules.innerHTML = displayRules.length
      ? displayRules
          .map(
            (r) =>
              `<li>${r.items.map((it) => escapeHtml(plainItem(it))).join(" + ")}<strong>${(r.rawLift || ruleLiftFor(r, "casualty")).toFixed(1)}배</strong></li>`
          )
          .join("")
      : '<li class="muted-note">걸린 조건이 없습니다.</li>';

    fetchSimilarFireCases(p);
    syncAiChecklistPanel(p);

    // 건축물대장·브이월드에 값이 없어 용도·층수·지역으로 정한 값은 '추정'으로 표시한다
    const est = (flag) => (flag === false ? " (추정)" : "");
    const roofEst = answered(p).roof_type && answered(p).has_real_roof === false ? " (추정)" : "";
    const p1 = answered(p);
    const rows = [
      ["주용도", (p1.usage || "-") + est(p1.has_real_usage)],
      ["주구조", (p1.structure || "-") + est(p1.has_real_struct)],
      ["지붕구조", (p1.roof_type || "-") + roofEst],
      ["준공연도", p.built_year ? `${p.built_year}년 (${p.age}년)` : "미기재"],
      ["지상층수", p1.floors ? `${p1.floors}층${est(p1.has_real_floors)}` : "-"],
      ["스프링클러", p.sprinkler_status || "-"],
      ["화기 취급 업소", p.fire_poi_count > 0 ? `${p.fire_poi_count}곳 (${(p.fire_poi_types || []).join(", ")})` : "확인된 업소 없음"],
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

    el.infoCard.classList.remove("hidden");
    // 모바일에서는 뒤로 가기로도 카드를 닫을 수 있게 한다
    if (mobile.matches && !history.state?.card) history.pushState({ card: true }, "");
    if (prevId !== p.id) {
      setSheet(false);
      // 접었을 때도 답하기 단추까지는 보이게 높이를 맞춘다
      const ask = document.getElementById("ask");
      el.infoCard.style.setProperty("--peek", `${ask.offsetTop + ask.firstElementChild.offsetHeight + 16}px`);
      el.infoCard.scrollTop = 0;
      keepVisible(feature);
    }
  }

  // ───── 모바일: 아래 카드를 접거나 펼친다 ─────
  function setSheet(full) {
    el.infoCard.classList.toggle("full", full);
    el.sheetHandle.setAttribute("aria-expanded", String(full));
    el.sheetHandle.setAttribute("aria-label", full ? "카드 접기" : "카드 펼치기");
  }

  // 고른 건물이 아래 카드나 위 검색창에 가려지면 보이는 곳으로 지도를 옮긴다
  function keepVisible(feature) {
    if (!mobile.matches) return;
    const layer = state.layerById.get(feature.properties.id);
    if (!layer) return;
    const top = document.querySelector(".floating-controls").getBoundingClientRect().bottom + 16;
    const bottom = el.infoCard.getBoundingClientRect().top - 16;
    const y = map.latLngToContainerPoint(layer.getBounds().getCenter()).y;
    if (y < top || y > bottom) map.panBy([0, y - (top + bottom) / 2]);
  }

  function bindSheet() {
    window.addEventListener("popstate", () => {
      if (history.state?.card) return;
      if (state.view === "sim") openView("risk");
      else if (state.selectedId !== null) closeInfoCard();
    });
    el.sheetHandle.addEventListener("click", () => setSheet(!el.infoCard.classList.contains("full")));
    document.getElementById("ask").addEventListener("toggle", (e) => {
      if (!e.target.open) return;
      setSheet(true);
      if (mobile.matches) el.infoCard.scrollTop = e.target.offsetTop - 34;
    });
    el.icMore.addEventListener("toggle", () => el.icMore.open && setSheet(true));
    let startY = null;
    el.infoCard.addEventListener("touchstart", (e) => {
      startY = e.target.closest(".sheet-handle, .info-head") ? e.touches[0].clientY : null;
    }, { passive: true });
    el.infoCard.addEventListener("touchend", (e) => {
      if (startY === null || !mobile.matches) return;
      const dy = e.changedTouches[0].clientY - startY;
      if (dy < -30) setSheet(true);
      else if (dy > 30 && el.infoCard.classList.contains("full")) setSheet(false);
      else if (dy > 30) closeInfoCard();
    }, { passive: true });
  }

  function closeInfoCard() {
    endSim();
    if (state.selectedId !== null && state.layerById.has(state.selectedId)) {
      const prev = state.layerById.get(state.selectedId);
      prev.setStyle(styleBuilding(prev.feature, false));
    }
    state.selectedId = null;
    state.selectedFeature = null;
    state.aiRequestToken += 1;
    state.lshRequestToken += 1;
    routeGroup.clearLayers();
    nearGroup.clearLayers();
    pulseGroup.clearLayers();
    el.icScore.countTo = null;
    el.infoCard.classList.add("hidden");
    if (state.view === "sim") askMine();
    else if (history.state?.card) history.back();
  }

  // 지도나 검색에서 건물을 골랐을 때. 시뮬레이션 화면에서는 첫 건물이 내 건물, 그다음부터는 불 난 곳이 된다
  function pickBuilding(feature) {
    if (state.view === "risk") showInfoCard(feature);
    else if (state.sim) startSim(feature);
    else setMine(feature);
  }

  // 지도 한 칸의 건물을 그린다. 이미 그린 칸이면 바꿔 그린다
  function drawTile(tile, data) {
    removeTile(tile.key);
    const layer = L.geoJSON({ type: "FeatureCollection", features: data.features }, {
      renderer: canvasRenderer,
      style: (f) => styleBuilding(f, false),
      onEachFeature: (feature, shape) => {
        const p = feature.properties;
        state.layerById.set(p.id, shape);
        shape.bindTooltip(() => buildBuildingTooltip(p), { sticky: true, direction: "top", className: "bldg-tooltip", offset: [0, -6] });
        shape.on({
          mouseover: () => shape.setStyle(styleBuilding(feature, true)),
          mouseout: () => shape.setStyle(styleBuilding(feature, false)),
          click: () => pickBuilding(feature),
        });
      },
    }).addTo(buildingGroup);
    state.tiles.set(tile.key, { ...tile, layer, digest: data.digest, stations: data.stations, pending: data.pending, final: !data.pending && !data.stale });
  }

  function removeTile(key) {
    const tile = state.tiles.get(key);
    if (!tile) return;
    tile.layer.eachLayer((shape) => state.layerById.delete(shape.feature.properties.id));
    buildingGroup.removeLayer(tile.layer);
    state.tiles.delete(key);
  }

  // ───── 범례: 지금 색상 모드에서 각 색이 무슨 뜻인지 ─────
  const GRADE_RANGES = {
    "위험(A)": "75점 이상",
    "경고(B)": "60-74점",
    "주의(C)": "45-59점",
    "보통(D)": "30-44점",
    "안전(E)": "30점 미만",
  };

  // 수치는 docs/validation.md의 인명피해 결정 트리와 재산피해 현재 점수
  const CAS_LIMIT = "재산피해보다 맞히기 어려운 기준입니다. 높다고 고른 상위 10% 중 실제로 사상자가 나온 화재는 11.4%(평균 5.8%)였습니다.";

  function renderLegend() {
    if (!el.mapLegend) return;
    const cas = state.riskMode === "casualty";
    const rows = cas
      ? CAS_LEVELS.map((lv, i) => {
          const upper = i === 0 ? "" : `-${CAS_LEVELS[i - 1].min.toFixed(1)}`;
          const range =
            i === 0
              ? `평균의 ${lv.min.toFixed(1)}배 이상`
              : lv.min === 0
                ? `평균의 ${CAS_LEVELS[i - 1].min.toFixed(1)}배 미만`
                : `평균의 ${lv.min.toFixed(1)}${upper}배`;
          return [lv.color, lv.label, range];
        })
      : Object.keys(GRADE_COLORS).map((g) => [GRADE_COLORS[g], g, GRADE_RANGES[g]]);
    const title = cas ? "사람이 다칠 위험" : "재산피해가 커질 위험";
    const note = cas
      ? "같은 조건의 과거 화재에서 사상자가 나온 비율 ÷ 전체 평균 5.5%. " + CAS_LIMIT
      : "불이 났을 때 대형 피해로 번질 가능성. 화재 발생 확률이 아닙니다";
    // 평소에는 다섯 칸짜리 색 막대만 보이고, 누르면 등급별 기준이 펼쳐진다
    const open = el.mapLegend.querySelector("details")?.open;
    el.mapLegend.innerHTML =
      `<details${open ? " open" : ""}><summary><b>${title}</b><span>낮음</span><span class="scale">${[...rows].reverse().map(([c]) => `<i style="background:${c}"></i>`).join("")}</span><span>높음</span></summary>` +
      rows
        .map(
          ([color, label, range]) =>
            `<div class="lg-row"><span class="lg-swatch" style="background:${color}"></span><strong>${escapeHtml(plainGrade(label))}</strong><span>${escapeHtml(range)}</span></div>`
        )
        .join("") +
      `<p class="lg-note">${note}</p></details>`;
  }

  // ───── 카드의 세 줄 (등급 · 왜 · 할 일) ─────
  function plainGrade(label) {
    return label.replace(/\(.\)/, "").replace("인명 ", "").replace("매우", "매우 ");
  }

  const PLAIN_ITEM = {
    "장소중:공장시설": "공장",
    "장소중:창고시설": "창고",
    "시간대:주간(06-18)": "낮(6-18시)",
    "시간대:야간(18-24)": "저녁(18-24시)",
    "시간대:심야(00-06)": "심야(0-6시)",
    "습도:건조(<30)": "건조한 날",
    "습도:보통(30-60)": "습도 보통",
    "습도:습함(60+)": "습한 날",
    "건물규모:저층(1~2)": "1-2층",
    "건물규모:중층(3~5)": "3-5층",
    "건물규모:고층(6+)": "6층 이상",
    "출동도착:7분이상": "소방차 도착 7분 이상",
    "출동도착:7분미만": "소방차 도착 7분 미만",
  };

  function plainItem(item) {
    if (PLAIN_ITEM[item]) return PLAIN_ITEM[item];
    const value = item.split(":").pop();
    return item.startsWith("구조(지붕)") ? `${value.replace(/가$/, "")} 지붕` : value;
  }

  // 규칙이 기댄 값이 건축물대장 실측이 아니라 추정이면 카드에서 바로 밝힌다
  function estimatedParts(rule, p) {
    const parts = [];
    rule.items.forEach((it) => {
      if (it.startsWith("구조(기둥벽)") && p.has_real_struct === false) parts.push("구조");
      if (it.startsWith("구조(지붕)") && p.has_real_roof === false) parts.push("지붕");
      if (it.startsWith("장소") && p.has_real_usage === false) parts.push("용도");
      if (it.startsWith("건물규모") && p.has_real_floors === false) parts.push("층수");
    });
    return parts;
  }

  // 규칙 파일의 checklist 문구를 현장에서 읽기 쉬운 말로 바꾼다. 모르는 문구는 그대로 둔다.
  const PLAIN_TODO = [
    ["심야 무인", "밤에 울릴 화재감지기와 자동신고 설비 확인"],
    ["가연성 외벽", "불에 잘 타는 외벽·지붕과 방화구획 확인"],
    ["노후 분전반", "낡은 분전반, 문어발 배선, 누전차단기 확인"],
    ["조리·화기", "조리, 흡연, 용접처럼 불 쓰는 곳 확인"],
    ["건조기 난방", "난방·전열기구 주변에 탈 물건이 없는지 확인"],
    ["초기 골든타임", "소화전과 비상소화장치가 작동하는지 확인"],
  ];

  function plainTodo(text) {
    const hit = PLAIN_TODO.find(([head]) => text.startsWith(head));
    if (hit) return hit[1];
    const spread = text.match(/^주요 연소확대물\((.+?) \(/);
    return spread ? `쌓아 둔 ${spread[1].replace(/,/g, "·")} 나눠 놓기` : text;
  }

  // 이유는 배수보다 "100건 중 몇 건"으로 먼저 말하고, 전체 건물 화재 평균과 막대로 견준다
  function whyHtml({ parts, n, k, avg, what, note = "" }) {
    const per100 = (v) => String(Number((v * 100).toFixed(v < 0.1 ? 1 : 0)));
    const rate = k / n;
    const top = Math.max(rate, avg);
    const bar = (label, v, on) =>
      `<span>${label}</span><div class="why-bar${on ? " on" : ""}"><i style="width:${Math.max(2, (v / top) * 100).toFixed(1)}%"></i></div><b>${per100(v)}건</b>`;
    return (
      (parts.length ? `<p class="tags">${parts.map((t) => `<span>${escapeHtml(t)}</span>`).join("")}</p>` : "") +
      `<p class="why-line">비슷한 조건의 화재 <strong>100건 중 ${per100(rate)}건</strong>에서 ${what}.</p>` +
      `<div class="why-bars">${bar("이 조건", rate, true)}${bar("전체 건물", avg, false)}</div>` +
      `<p class="why-src">실제 화재 ${Number(n).toLocaleString()}건 중 ${Number(k).toLocaleString()}건 · 평균의 ${(rate / avg).toFixed(1)}배${note ? ` · ${note}` : ""}</p>`
    );
  }

  function renderAnswer(p, matchedRules, cas, casMode) {
    const rule = getDisplayRulesForMode(matchedRules, casMode ? "casualty" : "property", p)[0];
    const meta = state.pcyData?.metadata;
    const allProp = meta ? meta.n_heavy_property / meta.n_building_fires : 0;
    if (casMode) {
      // 결정 트리가 이 건물을 나눈 조건 가운데 해당하는 것만 적는다. "주거"는 주택 종류가 나오면 겹치므로 뺀다.
      const hits = cas.path.filter((s) => !s.startsWith("≠ "));
      const parts = hits.filter((s) => !(s.startsWith("장소대:") && hits.some((h) => h.startsWith("장소중:")))).map(plainItem);
      el.icWhy.innerHTML = whyHtml({ parts, n: cas.n, k: cas.pos, avg: state.casualtyTree.base_rate, what: "사람이 다치거나 숨졌어요" });
    } else if (rule) {
      const est = estimatedParts(rule, p);
      const use = useBase(p)?.name;
      el.icWhy.innerHTML = whyHtml({
        parts: [use, ...rule.items.map(plainItem)].filter(Boolean),
        n: rule.useN,
        k: rule.useK,
        avg: allProp,
        what: "피해가 크게 번졌어요",
        note: est.length ? `${est.join(", ")}는 추정값` : "",
      });
    } else {
      const b = useBase(p);
      el.icWhy.innerHTML = b
        ? whyHtml({ parts: [b.name], n: b.n, k: b.k, avg: allProp, what: "피해가 크게 번졌어요", note: "지금 조건에서 더 높아지는 기록은 없음" })
        : "지금 조건에서는 크게 번진 과거 기록에 걸리지 않았어요.";
    }
    const todoRule = rule || getDisplayRulesForMode(matchedRules, casMode ? "property" : "casualty", p)[0];
    const todos = todoRule ? String(todoRule.checklist || "").split(" · ").filter(Boolean) : [];
    const a = answers.get(p.id) || {};
    const mine = myTodos(p);
    // 감지기에 답했으면 규칙에서 나온 감지기 항목은 겹치므로 뺀다
    const fromRule = todos.map(plainTodo).filter((t) => !(a.alarm && t.includes("화재감지기"))).map(escapeHtml);
    const list = [...mine, ...fromRule];
    el.icTodo.innerHTML = list.length
      ? `<ul>${list.map((t) => `<li>${t}</li>`).join("")}</ul>`
      : "위 질문에 답하면 할 일을 알려 드려요.";
  }

  // ---------- 주변 화재 시뮬레이션 ----------
  // 외벽 사이 거리가 법의 '연소 우려' 거리 안이면 이어진 것으로 보고, 불 난 건물에서 가장 빨리 닿는 시간을 차례로 구한다.
  // 시간은 하마다(浜田) 식의 바람 없는 경우다. 아무도 불을 끄지 않는다고 본 어림값이고, 번질 확률은 아니다.
  const SIM_RANGES = { 60: 170, 720: 33 }; // 볼 수 있는 시간(분)과, 그때 화면에서 1분이 지나가는 시간(ms)
  const SIM_AREA_M = 1600; // 12시간을 볼 때 불러오는 둘레. 식으로는 12시간에 한쪽으로 500m쯤 번진다
  const SIM_COLORS = ["#b3261e", "#e0705a", "#f0a064", "#f6ca85", "#fae5c0", "#f3ecd6"];
  const isLong = () => state.sim?.range > 60;
  const simColor = (at) => SIM_COLORS[at ? Math.min(5, 1 + Math.floor((at / state.sim.range) * 5)) : 0];
  const clockText = (minute) => {
    const h = Math.floor(minute / 60), m = Math.round(minute % 60);
    return [h ? `${h}시간` : "", m || !h ? `${m}분` : ""].filter(Boolean).join(" ");
  };
  // 한 시간이 넘는 어림값은 10분 단위로 말한다
  const aboutText = (minute) => `약 ${clockText(minute < 60 ? Math.round(minute) : Math.round(minute / 10) * 10)}`;
  const simGroup = L.layerGroup().addTo(map);

  // 두 건물 모두 2층 이상이면 2층 기준(10m), 아니면 1층 기준(6m)
  const reachOf = (a, b) => (Math.min(a.floors || 1, b.floors || 1) >= 2 ? 10 : 6);

  // 불에 잘 견디는 구조. 그 밖의 구조(목조, 샌드위치패널, 철골)와 모르는 구조는 목조 식으로 계산한다
  const resists = (p) => (/콘크리트|벽돌|블록|석조/.test(p.structure || "") ? 1 : 0);

  // 한 건물에 불이 난 뒤 옆 건물에 옮겨붙기까지의 분. a = 타는 건물의 한 변(m), d = 두 건물 사이(m)
  function hopMinutes(from, to, d) {
    const a = from.side, f = (resists(from.p) + resists(to.p)) / 2;
    return (1 - f) * (3 + 0.375 * a + (8 * d) / 5) + f * (5 + 0.625 * a + (16 * d) / 5);
  }

  function ringArea(ring) {
    let twice = 0;
    for (let i = 1; i < ring.length; i += 1) twice += ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1];
    return Math.abs(twice) / 2;
  }

  // 미터로 바꾸는 기준 위도는 지도가 움직여도 변하지 않게 내 건물로 정한다
  let nodeCache = new WeakMap();
  function simNodes(lat0) {
    return [...state.layerById.values()].map(({ feature }) => {
      if (!nodeCache.has(feature)) {
        const ring = ringMeters(feature, lat0);
        const xs = ring.map((q) => q[0]), ys = ring.map((q) => q[1]);
        nodeCache.set(feature, { feature, p: answered(feature.properties), ring, side: Math.sqrt(ringArea(ring)), box: [Math.min(...xs), Math.min(...ys), Math.max(...xs), Math.max(...ys)] });
      }
      return nodeCache.get(feature);
    });
  }

  function spreadFrom(originId, nodes, limit) {
    // 가까운 건물만 견주도록 50m 칸에 나눠 담는다
    const cells = new Map();
    const cellsOf = ([x0, y0, x1, y1], extra) => {
      const keys = [];
      for (let x = Math.floor((x0 - extra) / 50); x <= Math.floor((x1 + extra) / 50); x += 1) {
        for (let y = Math.floor((y0 - extra) / 50); y <= Math.floor((y1 + extra) / 50); y += 1) keys.push(`${x},${y}`);
      }
      return keys;
    };
    nodes.forEach((n) => cellsOf(n.box, 0).forEach((k) => (cells.get(k) || cells.set(k, []).get(k)).push(n)));

    const origin = nodes.find((n) => n.feature.properties.id === originId);
    const seen = new Map(); // 닿는 순서대로 들어간다
    const waiting = new Map([[origin, { at: 0 }]]);
    while (waiting.size) {
      const [from, now] = [...waiting].reduce((a, b) => (b[1].at < a[1].at ? b : a));
      waiting.delete(from);
      seen.set(from, now);
      for (const to of new Set(cellsOf(from.box, 10).flatMap((k) => cells.get(k) || []))) {
        if (seen.has(to)) continue;
        const a = from.box, b = to.box, reach = reachOf(from.p, to.p);
        if (a[0] - b[2] > reach || b[0] - a[2] > reach || a[1] - b[3] > reach || b[1] - a[3] > reach) continue;
        const gap = ringGap(from.ring, to.ring);
        if (gap.d > reach) continue;
        const at = now.at + hopMinutes(from, to, gap.d);
        if (at <= limit && at < (waiting.get(to)?.at ?? Infinity)) waiting.set(to, { at, from, gap, reach });
      }
    }
    return seen;
  }

  // 처음에는 가장 가까운 옆 건물에서 불이 난 것으로 시작한다
  function nearestTo(feature, nodes) {
    const me = nodes.find((n) => n.feature.properties.id === feature.properties.id);
    let best = null;
    nodes.forEach((n) => {
      if (n === me || Math.abs(n.box[0] - me.box[0]) > 150 || Math.abs(n.box[1] - me.box[1]) > 150) return;
      const { d } = ringGap(me.ring, n.ring);
      if (!best || d < best.d) best = { d, feature: n.feature };
    });
    return best?.feature;
  }

  // 12시간을 볼 때는 화면 밖 건물까지 필요하므로 불 난 곳 둘레의 칸을 모두 받는다
  const simArea = ({ properties: p }) => L.latLng(p.centroid_lat, p.centroid_lon).toBounds(SIM_AREA_M);
  async function loadAround(origin) {
    const missing = tilesIn(simArea(origin)).filter((t) => !state.tiles.has(t.key));
    if (!missing.length) return true;
    const card = document.getElementById("sim-card");
    card.classList.add("loading");
    const got = await Promise.allSettled(missing.map(async (tile) => drawTile(tile, await fetchTile(tile, ""))));
    card.classList.remove("loading");
    return got.every((g) => g.status === "fulfilled");
  }

  // 위험도 화면과 시뮬레이션 화면을 바꾼다. 보던 건물은 그대로 이어서 보여 준다
  function openView(view) {
    if (state.view === view) return;
    const mine = state.selectedFeature;
    endSim();
    state.view = view;
    const sim = view === "sim";
    document.body.classList.toggle("simulating", sim);
    document.querySelectorAll("#view-tabs button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === view)));
    document.getElementById("sim-card").classList.toggle("hidden", !sim);
    el.infoCard.classList.add("hidden");
    [nearGroup, routeGroup, pulseGroup, pinGroup].forEach((group) => group.clearLayers());
    state.layerById.forEach((shape) => shape.setStyle(styleBuilding(shape.feature, false)));
    if (sim) {
      if (mobile.matches && !history.state?.card) history.pushState({ card: true }, ""); // 뒤로 가기로 위험도 화면에 돌아온다
      if (mine) setMine(mine);
      else askMine();
    } else if (mine) showInfoCard(mine);
    else if (history.state?.card) history.back();
  }

  function askMine(message = "") {
    endSim();
    state.selectedId = null;
    state.selectedFeature = null;
    document.getElementById("sim-card").classList.add("picking");
    document.getElementById("sim-pick-msg").textContent = message;
  }

  // 내 건물을 정하면 가장 가까운 옆 건물에서 불이 난 것으로 바로 시작한다
  function setMine(feature) {
    endSim();
    state.selectedId = feature.properties.id;
    state.selectedFeature = feature;
    document.getElementById("sim-card").classList.remove("picking");
    startSim();
    if (!state.sim) askMine("그 건물은 둘레 150m 안에 다른 건물이 없어요. 다른 건물을 골라 주세요.");
  }

  async function startSim(origin, range = state.sim?.range || 60, t = 0) {
    const mine = state.sim?.mine || state.selectedFeature;
    if (!mine || !state.layerById.has(mine.properties.id)) return;
    const first = !state.sim;
    if (first) nodeCache = new WeakMap(); // 그 사이에 답을 바꿨을 수 있다
    const lat0 = mine.properties.centroid_lat;
    const from = origin || nearestTo(mine, simNodes(lat0));
    if (!from || from.properties.id === mine.properties.id) return;
    const wasLong = isLong();
    const sim = { mine, origin: from, range, t: calm.matches ? range : t, playing: !calm.matches, follow: true };
    state.sim = sim;
    document.querySelectorAll("#sim-range button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.min) === range)));
    if (isLong()) {
      map.setMinZoom(15);
      sim.partial = !(await loadAround(from));
      if (state.sim !== sim) return; // 기다리는 사이에 다른 곳을 눌렀다
    }
    const seen = spreadFrom(from.properties.id, simNodes(lat0), range);
    const me = [...seen.keys()].find((n) => n.feature.properties.id === mine.properties.id);
    renderSimResult(seen, me);
    if (first || (wasLong && !isLong())) frameSim(false);
    else if (mobile.matches && !isLong()) frameSim(true);
    if (!isLong()) map.setMinZoom(MIN_ZOOM);
    playSim(seen, me);
  }

  // 카드에 가리지 않고 지도가 보이는 자리의 위와 아래(px). 카드는 결과까지 펼친 높이로 잰다
  function simFrame() {
    if (!mobile.matches) return [0, map.getSize().y];
    const card = document.getElementById("sim-card");
    const done = card.classList.contains("done");
    card.classList.add("done");
    const frame = [document.getElementById("search-box").getBoundingClientRect().bottom, card.getBoundingClientRect().top];
    card.classList.toggle("done", done);
    return frame;
  }

  // 옆 건물과의 틈이 보일 만큼 확대한다. 모바일에서는 보이는 자리 가운데에 내 건물과 불 난 곳을 함께 둔다
  function frameSim(keepZoom) {
    const { mine, origin } = state.sim;
    if (!keepZoom) map.setView(L.geoJSON(mine).getBounds().getCenter(), map.getMaxZoom(), { animate: false });
    if (!mobile.matches) return;
    const [top, bottom] = simFrame();
    const both = L.geoJSON([mine, origin]).getBounds();
    const [a, b] = [both.getNorthWest(), both.getSouthEast()].map((p) => map.latLngToContainerPoint(p));
    if (!keepZoom || (b.x - a.x < map.getSize().x && b.y - a.y < bottom - top)) {
      map.panBy([(a.x + b.x - map.getSize().x) / 2, (a.y + b.y - top - bottom) / 2], { animate: keepZoom && !calm.matches });
    }
  }

  function endSim() {
    if (!state.sim) return;
    cancelAnimationFrame(fireFrame);
    fireCanvas.width = 0;
    simGroup.clearLayers();
    if (isLong()) map.setView(L.geoJSON(state.sim.mine).getBounds().getCenter(), 18, { animate: false });
    state.sim = null;
    document.getElementById("sim-card").classList.remove("loading", "done");
    map.setMinZoom(MIN_ZOOM);
  }

  function simPath(seen, me) {
    const path = [];
    for (let n = me; n && seen.get(n).from; n = seen.get(n).from) path.unshift({ node: n, ...seen.get(n) });
    return path;
  }

  // 불이 번지는 모습은 지도 위에 캔버스 하나를 덮어 매 순간 새로 그린다.
  // 모든 모습은 '불이 난 뒤 몇 분'(state.sim.t) 하나로 정해져서, 막대를 앞뒤로 옮겨도 그 시각의 모습이 나온다.
  map.createPane("fire").style.cssText = "z-index:450;pointer-events:none";
  const fireCanvas = L.DomUtil.create("canvas", "leaflet-zoom-animated", map.getPane("fire"));
  // 지도를 넓히는 동안에는 그려 둔 그림을 지도와 같은 비율로 줄인다
  let zooming = false;
  map.on("zoomanim", (e) => {
    if (!state.sim) return;
    zooming = true;
    const corner = map.containerPointToLatLng([0, 0]);
    L.DomUtil.setTransform(fireCanvas, map._latLngToNewLayerPoint(corner, e.zoom, e.center), map.getZoomScale(e.zoom));
  });
  map.on("zoomend", () => {
    zooming = false;
    document.body.classList.toggle("sim-far", map.getZoom() < 18); // 넓게 볼 때는 이름표가 건물을 가리지 않게 줄인다
  });
  let fireFrame = 0;

  const mixColor = (a, b, t) => {
    const part = (c, i) => parseInt(c.slice(1 + i * 2, 3 + i * 2), 16);
    return `rgb(${[0, 1, 2].map((i) => Math.round(part(a, i) + (part(b, i) - part(a, i)) * t)).join(",")})`;
  };

  function drawFlame(ctx, x, y, h, now, seed) {
    [[1, "rgba(214,54,20,.92)"], [0.68, "rgba(255,136,28,.96)"], [0.36, "rgba(255,226,130,.96)"]].forEach(([k, color]) => {
      const H = h * k * (0.86 + 0.14 * Math.sin(now / 85 + seed * 7 + k * 5));
      const W = h * 0.44 * k;
      const tip = x + Math.sin(now / 160 + seed * 3 + k) * h * 0.1;
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.bezierCurveTo(x - W * 1.4, y - H * 0.08, x - W * 0.6, y - H * 0.55, tip, y - H);
      ctx.bezierCurveTo(x + W * 0.6, y - H * 0.55, x + W * 1.4, y - H * 0.08, x, y);
      ctx.fillStyle = color;
      ctx.fill();
    });
  }

  // 불빛은 한 번만 그려 두고 크기와 진하기만 바꿔 찍는다
  const glowDot = document.createElement("canvas");
  glowDot.width = glowDot.height = 128;
  {
    const ctx = glowDot.getContext("2d");
    const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
    g.addColorStop(0, "rgb(255,120,30)");
    g.addColorStop(1, "rgba(255,120,30,0)");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 128, 128);
  }

  function glow(ctx, x, y, r, alpha) {
    ctx.globalAlpha = alpha;
    ctx.drawImage(glowDot, x - r, y - r, r * 2, r * 2);
    ctx.globalAlpha = 1;
  }

  function playSim(seen, me) {
    cancelAnimationFrame(fireFrame);
    simGroup.clearLayers();
    const { mine, origin, range } = state.sim;
    const pace = SIM_RANGES[60] / SIM_RANGES[range]; // 빨리 지나갈수록 불꽃이 남는 분을 늘려, 눈에 보이는 길이를 같게 한다
    // 두 이름표는 서로 먼 쪽에 적어, 건물이 붙어 있어도 겹치지 않게 한다
    const fireAbove = origin.properties.centroid_lat >= mine.properties.centroid_lat;
    const tag = (feature, text, cls, above) => {
      const b = L.geoJSON(feature).getBounds();
      L.marker([above ? b.getNorth() : b.getSouth(), b.getCenter().lng], { interactive: false, icon: L.divIcon({ className: `sim-tag ${cls} ${above ? "" : "below"}`, html: text, iconSize: null }) }).addTo(simGroup);
    };
    tag(origin, "불 난 곳", "fire", fireAbove);
    tag(mine, "내 건물", "mine", !fireAbove);

    const kx = 111320 * Math.cos((mine.properties.centroid_lat * Math.PI) / 180);
    const onPath = new Set(me ? [...simPath(seen, me).map((v) => v.node), [...seen.keys()][0]] : []);
    const items = [...seen].map(([n, v], seed) => ({
      n, seed, at: v.at, from: v.from,
      ring: n.ring, center: [(n.box[0] + n.box[2]) / 2, (n.box[1] + n.box[3]) / 2],
      gap: v.gap && [v.gap.p, v.gap.q],
      path: onPath.has(n),
      risky: onPath.has(n) && /^(위험|경고)/.test(evaluateBuilding(n.p).dynamicGrade),
    }));
    const byNode = new Map(items.map((it) => [it.n, it]));
    const mineItem = me && byNode.get(me);
    const mineRing = ringMeters(mine, mine.properties.centroid_lat);

    // 확대 배율이 바뀔 때만 화면 좌표를 다시 계산한다
    let zoomKey = "";
    let minePx = [];
    const px = ([x, y]) => { const q = map.latLngToLayerPoint([y / 110968, x / kx]); return [q.x, q.y]; };
    const project = () => {
      const key = `${map.getZoom()}|${map.getPixelOrigin()}`;
      if (key === zoomKey) return;
      zoomKey = key;
      items.forEach((it) => {
        it.pts = it.ring.map(px);
        it.c = px(it.center);
        it.g = it.gap && it.gap.map(px);
        const ys = it.pts.map((q) => q[1]), xs = it.pts.map((q) => q[0]);
        it.r = Math.hypot(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
      });
      minePx = mineRing.map(px);
    };

    const trace = (ctx, pts) => {
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.closePath();
    };
    const pointOn = (line, t) => {
      const lens = line.slice(1).map((q, i) => Math.hypot(q[0] - line[i][0], q[1] - line[i][1]));
      let left = clamp(t, 0, 1) * lens.reduce((a, b) => a + b, 0);
      for (let i = 0; i < lens.length; i += 1) {
        if (left <= lens[i] || i === lens.length - 1) {
          const k = lens[i] ? Math.min(1, left / lens[i]) : 1;
          return [line[i][0] + (line[i + 1][0] - line[i][0]) * k, line[i][1] + (line[i + 1][1] - line[i][1]) * k];
        }
        left -= lens[i];
      }
      return line[0];
    };
    const route = (it) => [byNode.get(it.from).c, it.g[0], it.g[1], it.c];

    const card = document.getElementById("sim-card");
    const clock = document.getElementById("sim-clock");
    const countText = document.getElementById("sim-count");
    const slider = document.getElementById("sim-time");
    const past = document.getElementById("sim-past");
    const playBtn = document.getElementById("btn-sim-play");
    card.classList.remove("done");
    const sim = state.sim;
    const doneAt = mineItem ? mineItem.at + 2 * pace : range;
    let before = performance.now();

    // 12시간을 볼 때: 불이 화면 밖으로 나가려 하면, 앞으로 번질 자리까지 들어오게 지도를 넓힌다
    const extents = [];
    items.reduce((e, { n: { box: b } }) => {
      const next = [Math.min(e[0], b[0]), Math.min(e[1], b[1]), Math.max(e[2], b[2]), Math.max(e[3], b[3])];
      extents.push(next);
      return next;
    }, (mineItem?.n.box) || items[0].n.box);
    const countBy = (minute) => {
      let lo = 0, hi = items.length;
      while (lo < hi) { const mid = (lo + hi) >> 1; if (items[mid].at <= minute) lo = mid + 1; else hi = mid; }
      return lo;
    };
    const boundsOf = ([x0, y0, x1, y1]) => L.latLngBounds([y0 / 110968, x0 / kx], [y1 / 110968, x1 / kx]);
    let followed = 0;
    const followFire = (t) => {
      const count = countBy(t + range * 0.02);
      if (!isLong() || !sim.follow || zooming || count === followed || map.getZoom() <= map.getMinZoom()) return;
      followed = count;
      const [top, bottom] = simFrame(), width = map.getSize().x;
      const view = boundsOf(extents[count - 1]);
      const a = map.latLngToContainerPoint(view.getNorthWest()), b = map.latLngToContainerPoint(view.getSouthEast());
      if (a.x >= 0 && a.y >= top && b.x <= width && b.y <= bottom) return;
      map.fitBounds(boundsOf(extents[countBy(t + range * 0.25) - 1]), {
        paddingTopLeft: [12, top + 12], paddingBottomRight: [12, map.getSize().y - bottom + 12],
        maxZoom: map.getZoom(), animate: !calm.matches,
      });
    };

    const frame = (time) => {
      if (state.sim !== sim) return;
      const now = calm.matches ? 0 : time;
      if (sim.playing) sim.t = Math.min(range, sim.t + Math.min(100, Math.max(0, time - before)) / SIM_RANGES[range]);
      before = time;
      const t = sim.t;
      if (t >= range) sim.playing = false;
      if (playBtn.dataset.playing !== String(sim.playing)) {
        playBtn.dataset.playing = String(sim.playing);
        playBtn.setAttribute("aria-label", sim.playing ? "멈추기" : "재생하기");
      }
      const text = clockText(isLong() && t >= 60 ? Math.floor(t / 10) * 10 : Math.floor(t));
      if (clock.dataset.text !== text) {
        clock.dataset.text = text;
        clock.innerHTML = text.replace(/\d+/g, "<strong>$&</strong>");
        slider.setAttribute("aria-valuetext", `불이 난 뒤 ${text}`);
      }
      const burning = countBy(t); // 앞에서부터 이만큼이 불이 닿은 건물이다
      const count = (burning - 1).toLocaleString();
      if (countText.textContent !== count) countText.textContent = count;
      if (sim.playing) {
        slider.step = "any"; // 재생하는 동안에는 손잡이가 부드럽게 간다
        slider.value = t;
      }
      past.setAttribute("width", t);
      if (t >= doneAt) card.classList.add("done");
      followFire(t);
      fireFrame = requestAnimationFrame(frame);
      if (zooming) return;
      project();
      const size = map.getSize(), dpr = window.devicePixelRatio || 1;
      if (fireCanvas.width !== size.x * dpr || fireCanvas.height !== size.y * dpr) {
        fireCanvas.width = size.x * dpr;
        fireCanvas.height = size.y * dpr;
        fireCanvas.style.width = `${size.x}px`;
        fireCanvas.style.height = `${size.y}px`;
      }
      const corner = map.containerPointToLayerPoint([0, 0]);
      L.DomUtil.setPosition(fireCanvas, corner);
      const ctx = fireCanvas.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, -corner.x * dpr, -corner.y * dpr);
      ctx.clearRect(corner.x, corner.y, size.x, size.y);

      const first = items[0];
      glow(ctx, first.c[0], first.c[1], first.r * 1.5, 0.3 + 0.08 * Math.sin(now / 130));

      // 불이 닿은 지 한참 된 건물은 색깔별로 모아 한 번에 칠한다
      const lit = items.slice(0, burning);
      const old = countBy(t - 9 * pace);
      const byColor = new Map();
      lit.slice(0, old).forEach((it) => {
        const color = simColor(it.at);
        if (!byColor.has(color)) byColor.set(color, new Path2D());
        const path = byColor.get(color);
        it.pts.forEach(([x, y], i) => (i ? path.lineTo(x, y) : path.moveTo(x, y)));
        path.closePath();
      });
      ctx.lineWidth = map.getZoom() < 18 ? 0.5 : 1;
      ctx.strokeStyle = "#7c3a2e";
      byColor.forEach((path, color) => {
        ctx.fillStyle = color;
        ctx.fill(path);
        ctx.stroke(path);
      });

      // 막 닿은 건물: 불이 들어온 쪽에서부터 색이 퍼진다
      lit.slice(old).forEach((it) => {
        const age = (t - it.at) / pace;
        const grow = clamp(age / 2.5, 0, 1);
        ctx.fillStyle = mixColor("#ffd06b", simColor(it.at), clamp(age / 5, 0, 1));
        trace(ctx, it.pts);
        if (grow < 1) {
          ctx.save();
          ctx.clip();
          ctx.beginPath();
          const [x, y] = it.g ? it.g[1] : it.c;
          ctx.arc(x, y, it.r * grow, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
          trace(ctx, it.pts);
        } else ctx.fill();
        ctx.stroke();
        glow(ctx, it.c[0], it.c[1], it.r * 0.9, 0.45 * (1 - age / 9));
      });

      // 옆 건물로 건너가는 불길
      const small = clamp(first.r / 50, 0.35, 1); // 지도를 넓혀 볼 때는 불길과 표시도 작게 그린다
      items.slice(burning, countBy(t + 4 * pace)).forEach((it) => {
        if (!it.from) return;
        const flight = Math.min(4 * pace, (it.at - byNode.get(it.from).at) / 2);
        const run = 1 - (it.at - t) / flight;
        if (run <= 0 || run >= 1) return;
        const line = route(it);
        for (let k = 0; k < 7; k += 1) {
          const [x, y] = pointOn(line, run - k * 0.05);
          ctx.beginPath();
          ctx.arc(x, y, (it.path ? 6 : 4) * small * (1 - k / 8), 0, Math.PI * 2);
          ctx.fillStyle = `rgba(255,${110 + k * 18},30,${0.95 - k * 0.12})`;
          ctx.fill();
        }
      });

      // 내 건물까지 이어진 길
      if (mineItem && t > mineItem.at) {
        const show = clamp((t - mineItem.at) / 3 / pace, 0, 1);
        ctx.globalAlpha = show;
        ctx.lineCap = "round";
        lit.filter((it) => it.path && it.g).forEach((it) => {
          ctx.beginPath();
          route(it).forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
          ctx.strokeStyle = "#fff";
          ctx.lineWidth = 3 + 3 * small;
          ctx.setLineDash([]);
          ctx.stroke();
          ctx.strokeStyle = "#b3261e";
          ctx.lineWidth = 1.5 + 1.5 * small;
          ctx.setLineDash([7, 7]);
          ctx.lineDashOffset = -now / 45;
          ctx.stroke();
        });
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;
      }

      // 불 난 곳과 길 위의 건물에는 불꽃을 남기고, 나머지는 막 닿았을 때만 보인다
      lit.forEach((it, i) => {
        if (it.n === me || (i < old && it.from && !it.path)) return;
        const age = (t - it.at) / pace;
        const size0 = clamp(it.r * (it.from ? 0.42 : 0.75), it.from ? 5 : 16, 48);
        const fade = !it.from || it.path ? 1 : 1 - age / 6;
        if (fade <= 0) return;
        const h = size0 * Math.min(1, it.from ? age / 1.5 : 1) * (0.5 + 0.5 * fade);
        ctx.globalAlpha = Math.min(1, fade * 1.5);
        drawFlame(ctx, it.c[0], it.c[1] + size0 * 0.42, h, now, it.seed);
        ctx.globalAlpha = 1;
      });

      // 불 난 곳에서 날리는 불티
      for (let i = 0; i < 14; i += 1) {
        const life = (now / 1700 + i / 14 + ((i * 7) % 5) / 9) % 1;
        const x = first.c[0] + Math.sin(i * 2.4 + life * 5) * first.r * 0.3 * (0.4 + life);
        const y = first.c[1] - life * first.r * 1.1;
        ctx.beginPath();
        ctx.arc(x, y, 1.9 * (1 - life) + 0.4, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(235,95,25,${0.9 * (1 - life)})`;
        ctx.fill();
      }

      // 내 건물 테두리. 불이 닿으면 퍼지는 고리로 알린다
      trace(ctx, minePx);
      ctx.lineJoin = "round";
      ctx.lineWidth = 2 + 2 * small;
      ctx.strokeStyle = "#24344d";
      ctx.stroke();
      const hit = mineItem ? t - mineItem.at : -1;
      if (hit >= 0 && hit < 20 * pace) {
        const k = (now % 1200) / 1200;
        ctx.beginPath();
        ctx.arc(mineItem.c[0], mineItem.c[1], Math.max(24, mineItem.r) * (0.5 + k * 0.9), 0, Math.PI * 2);
        ctx.lineWidth = 4 * (1 - k) + 1;
        ctx.strokeStyle = `rgba(179,38,30,${1 - k})`;
        ctx.stroke();
      }

      // 크게 번지기 쉬운 건물 표시
      items.forEach((it) => {
        if (!it.risky || t < it.at || it.r < 25) return;
        const x = Math.max(...it.pts.map((q) => q[0])) - 2, y = Math.min(...it.pts.map((q) => q[1])) + 2;
        ctx.beginPath();
        ctx.arc(x, y, 8, 0, Math.PI * 2);
        ctx.fillStyle = "#fff";
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = "#b3261e";
        ctx.stroke();
        ctx.fillStyle = "#b3261e";
        ctx.font = "800 12px sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText("!", x, y + 0.5);
      });

      // 닿은 시각을 건물마다 적는다. 멀리서 볼 때는 글자가 건물보다 커서 뺀다
      ctx.font = "800 11px sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineWidth = 3;
      if (map.getZoom() >= map.getMaxZoom()) lit.forEach((it) => {
        const show = clamp(((t - it.at) / pace - 4) / 2, 0, 1);
        const label = it.at < 60 ? `${Math.round(it.at)}분` : `${(it.at / 60).toFixed(1)}시간`;
        if (!it.from || !show || it.r < (it.at < 60 ? 32 : 46)) return;
        const y = it.c[1] + (it.path && it.n !== me ? it.r * 0.21 + 5 : 0);
        ctx.globalAlpha = show;
        ctx.strokeStyle = "rgba(255,255,255,.85)";
        ctx.strokeText(label, it.c[0], y);
        ctx.fillStyle = "#3b1510";
        ctx.fillText(label, it.c[0], y);
        ctx.globalAlpha = 1;
      });
    };
    fireFrame = requestAnimationFrame(frame);
  }

  function renderSimResult(seen, me) {
    const { origin, range } = state.sim;
    const times = [...seen.values()].map((v) => v.at).slice(1); // 닿는 순서대로
    const within = (minute) => times.filter((at) => at <= minute).length;
    const path = me ? simPath(seen, me) : [];
    const mineAt = me && seen.get(me).at;
    let head, body;
    if (path.length) {
      head = `${aboutText(mineAt)} 뒤 내 건물에 닿을 수 있어요`;
      body = path.length === 1
        ? `두 건물 사이가 <strong>${path[0].gap.d.toFixed(1)}m</strong>예요. 기준 거리 ${path[0].reach}m보다 가까워요.`
        : path.length > 6
          ? `건물 <strong>${path.length - 1}동</strong>을 거쳐요. 사이 간격이 모두 기준 거리보다 가까워요.`
          : `건물 ${path.length - 1}동을 거쳐요. 사이 간격은 ${path.map((v) => `<strong>${v.gap.d.toFixed(1)}m</strong>`).join(", ")}이고, 모두 기준 거리보다 가까워요.`;
    } else {
      head = `${range / 60}시간 안에는 내 건물까지 이어지지 않아요`;
      body = "중간에 건물 사이가 넓은 곳이 있거나, 거쳐야 할 건물이 많아요.";
    }
    const risky = (p) => /^(위험|경고)/.test(evaluateBuilding(p).dynamicGrade);
    const kind = (p) => escapeHtml([p.structure, p.usage].filter(Boolean).join(" "));
    const between = path.slice(0, -1).map((v) => v.node.p).filter(risky);
    // 소방청 2020~25 건물 화재 가운데 조치원119안전센터 출동 147건의 신고부터 도착까지 중앙값
    const engine = /조치원/.test(origin.properties.address || "") ? 4.2 : 0;
    const items = [];
    if (times.length) items.push(`가장 먼저 닿는 옆 건물은 <strong>${aboutText(times[0])}</strong> 뒤예요.`);
    else items.push("기준 거리 안에 다른 건물이 없어서 불이 이어지지 않아요.");
    const lastAt = times.at(-1);
    if (lastAt < range * 0.85) items.push(`<strong>${aboutText(lastAt)}</strong> 뒤부터는 더 이어지지 않아요. 둘레의 건물이 기준 거리보다 멀리 떨어져 있어요.`);
    if (isLong()) {
      // 소방청 2020~25 건물 화재 148,335건의 신고부터 완전 진화까지 (design/꺼지기까지_걸린시간_확인.py)
      items.push("실제 건물 화재 148,335건은 절반이 <strong>17분</strong>, 97%가 <strong>3시간</strong> 안에 완전히 꺼졌어요. 12시간은 아무도 끄지 않는다면 어디까지 번지는지 보는 거예요.");
      if (state.sim.partial) items.push("둘레 건물을 다 불러오지 못해서 실제보다 좁게 나올 수 있어요.");
    }
    if (engine) items.push(`조치원119안전센터는 실제 건물 화재 147건 가운데 절반에서 신고 뒤 <strong>${engine}분</strong> 안에 도착했어요. 신고가 빠를수록 옆 건물로 번지기 전에 끌 수 있어요.`);
    if (risky(origin.properties)) items.push(`불 난 건물이 크게 번지기 쉬운 건물이에요. (${kind(origin.properties)})`);
    if (between.length) items.push(`거치는 건물 가운데 ${between.length}동이 크게 번지기 쉬워요. (${kind(between[0])})`);
    items.push("대피가 먼저예요. 밖으로 나온 뒤 119에 신고하세요.");

    document.getElementById("sim-mine").textContent = state.sim.mine.properties.name || "이름 없는 건물";
    document.getElementById("sim-from").textContent = origin.properties.name || "이름 없는 건물";
    document.getElementById("sim-clock").dataset.text = "";
    document.getElementById("sim-count").textContent = "";
    document.getElementById("sim-time").max = range;
    document.getElementById("sim-time").value = state.sim.t;
    const thirds = [0, 1, 2, 3].map((i) => (range / 3) * i);
    const scale = document.getElementById("sim-scale");
    scale.innerHTML = range > 60 ? [0, 2, 4, 6, 8, 10, 12].map((h) => `<span>${h}${h === 12 ? "시간" : ""}</span>`).join("") : thirds.map((m) => `<span>${m}분</span>`).join("");
    document.getElementById("sim-card").classList.toggle("long", range > 60);

    // 시간에 따라 늘어나는 건물 수. 가로는 분, 세로는 끝까지 닿는 건물 수
    let shape = "M0 100";
    times.forEach((at, i) => { shape += `H${at.toFixed(1)}V${(100 - (100 * (i + 1)) / times.length).toFixed(1)}`; });
    shape += `H${range}V100Z`;
    const mark = (at, cls, text) => `<span class="sim-mark ${cls}${at > range * 0.55 ? " left" : ""}" style="left:${((at / range) * 100).toFixed(1)}%"><b>${text}</b></span>`;
    document.getElementById("sim-chart").innerHTML =
      `<svg viewBox="0 0 ${range} 100" preserveAspectRatio="none" role="img" aria-label="불이 이어질 수 있는 건물 수. ${thirds.slice(1).map((m) => `${clockText(m)} 뒤 ${within(m)}동`).join(", ")}">` +
      `<clipPath id="sim-clip"><rect id="sim-past" width="0" height="100"/></clipPath><path class="soon" d="${shape}"/><path class="past" clip-path="url(#sim-clip)" d="${shape}"/></svg>` +
      (isLong() ? mark(180, "engine", "실제 화재는 97%가 꺼진 때") : engine ? mark(engine, "engine", "소방차 도착") : "") +
      (path.length ? mark(mineAt, "mine", `내 건물 ${aboutText(mineAt).slice(2)}`) : "");

    document.getElementById("sim-final").innerHTML =
      `<p class="sim-head ${path.length ? "warn" : ""}">${head}</p><p class="sim-body">${body}</p>` +
      `<p class="sim-key" aria-hidden="true">불 난 곳 ${SIM_COLORS.map((c) => `<i style="background:${c}"></i>`).join("")} 늦게 닿는 곳</p>` +
      `<ul class="sim-list">${items.map((t) => `<li>${t}</li>`).join("")}</ul>`;
  }

  // 외벽 사이 거리로 옆 건물을 찾는다. 번질 확률이 아니라 가까운 정도와 옆 건물의 등급만 보여 준다.
  const NEAR_M = 5;
  const nearGroup = L.layerGroup().addTo(map);

  function ringMeters(feature, lat0) {
    const g = feature.geometry;
    const ring = g.type === "MultiPolygon" ? g.coordinates[0][0] : g.coordinates[0];
    const kx = 111320 * Math.cos((lat0 * Math.PI) / 180);
    return ring.map(([lon, lat]) => [lon * kx, lat * 110968]);
  }

  function ringGap(a, b) {
    let best = { d: Infinity };
    const scan = (from, to) => {
      for (const p of from) {
        for (let i = 1; i < to.length; i += 1) {
          const [x1, y1] = to[i - 1], [x2, y2] = to[i];
          const dx = x2 - x1, dy = y2 - y1;
          const t = clamp(((p[0] - x1) * dx + (p[1] - y1) * dy) / (dx * dx + dy * dy || 1), 0, 1);
          const q = [x1 + t * dx, y1 + t * dy];
          const d = Math.hypot(p[0] - q[0], p[1] - q[1]);
          if (d < best.d) best = { d, p, q };
        }
      }
    };
    scan(a, b);
    scan(b, a);
    return best;
  }

  function findNear(feature) {
    const lat0 = map.getCenter().lat;
    const kx = 111320 * Math.cos((lat0 * Math.PI) / 180);
    const me = ringMeters(feature, lat0);
    const out = [];
    state.layerById.forEach((layer) => {
      const f = layer.feature;
      if (f.properties.id === feature.properties.id) return;
      const ring = ringMeters(f, lat0);
      if (Math.hypot(ring[0][0] - me[0][0], ring[0][1] - me[0][1]) > 150) return;
      const gap = ringGap(me, ring);
      if (gap.d <= NEAR_M) {
        out.push({ layer, d: gap.d, line: [gap.p, gap.q].map(([x, y]) => [y / 110968, x / kx]), ev: evaluateBuilding(f.properties) });
      }
    });
    return out.sort((a, b) => b.ev.dynamicScore - a.ev.dynamicScore);
  }

  function renderNear(feature) {
    nearGroup.clearLayers();
    const near = findNear(feature);
    near.forEach((n) => {
      L.polygon(n.layer.getLatLngs(), { color: "#0f172a", weight: 2, dashArray: "4 3", fill: false, interactive: false }).addTo(nearGroup);
      const mid = [(n.line[0][0] + n.line[1][0]) / 2, (n.line[0][1] + n.line[1][1]) / 2];
      L.marker(mid, { interactive: false, icon: L.divIcon({ className: "near-tag", html: `${n.d.toFixed(1)}m`, iconSize: null }) }).addTo(nearGroup);
    });
    const risky = near.filter((n) => /^(위험|경고)/.test(n.ev.dynamicGrade));
    const box = document.getElementById("ic-near");
    if (!near.length) {
      box.innerHTML = `${NEAR_M}m 안에 다른 건물이 없어요.`;
    } else if (!risky.length) {
      box.innerHTML = `${NEAR_M}m 안에 건물 ${near.length}동. 불이 크게 번지기 쉬운 건물은 없어요.`;
    } else {
      const q = risky[0].layer.feature.properties;
      box.innerHTML = `<strong>${risky[0].d.toFixed(1)}m 옆에 불이 크게 번지기 쉬운 건물</strong>이 있어요.` +
        `<small>${escapeHtml(q.structure)} ${escapeHtml(q.usage)} · ${NEAR_M}m 안에 건물 ${near.length}동</small>`;
    }
  }

  function restyleAll() {
    state.layerById.forEach((shape) => shape.setStyle(styleBuilding(shape.feature, false)));
    if (state.selectedId !== null && state.layerById.has(state.selectedId)) {
      showInfoCard(state.layerById.get(state.selectedId).feature);
    }
  }

  function renderStations() {
    const stations = new Map();
    state.tiles.forEach((tile) => tile.stations.forEach((st) => stations.set(`${st.name}${st.lat}`, st)));
    stationGroup.clearLayers();
    stations.forEach((st) => {
      const marker = L.marker([st.lat, st.lon], {
        icon: L.divIcon({
          className: "station-pin",
          html: `🚒 ${escapeHtml(st.name)}`,
          iconSize: null,
        }),
      });
      marker.bindPopup(`<strong>${escapeHtml(st.name)}</strong><br/>${escapeHtml(st.address || "")}`);
      marker.addTo(stationGroup);
    });
    if (state.showStations && !map.hasLayer(stationGroup)) stationGroup.addTo(map);
    if (!state.showStations && map.hasLayer(stationGroup)) map.removeLayer(stationGroup);
  }

  // 주소를 검색해서 온 자리에 있는 건물을 찾아 카드를 연다. 화면의 칸이 다 왔는데도 없으면 점으로 표시한다
  function openSearched(allLoaded) {
    const pt = state.searchedPoint;
    if (!pt) return;
    pinGroup.clearLayers();
    const inside = (ring) =>
      ring.reduce((hit, [x, y], i) => {
        const [x0, y0] = ring[(i + ring.length - 1) % ring.length];
        return y > pt.lat !== y0 > pt.lat && pt.lon < ((x0 - x) * (pt.lat - y)) / (y0 - y) + x ? !hit : hit;
      }, false);
    const found = [...state.layerById.values()].find(({ feature: { geometry: g } }) =>
      (g.type === "MultiPolygon" ? g.coordinates : [g.coordinates]).some((poly) => inside(poly[0]))
    );
    if (found) {
      state.searchedPoint = null;
      pickBuilding(found.feature);
    } else if (allLoaded) {
      state.searchedPoint = null;
      closeInfoCard();
      // 배경지도가 없으므로 찾은 자리를 점으로 찍어 준다
      L.circleMarker([pt.lat, pt.lon], { radius: 7, color: "#fff", weight: 2, fillColor: "#24344d", fillOpacity: 1 })
        .bindTooltip(escapeHtml(pt.title), { permanent: true, direction: "top", className: "bldg-tooltip", offset: [0, -8] })
        .addTo(pinGroup);
      setHint("검색한 곳이에요. 가까운 건물을 눌러 보세요.");
    }
  }

  // 그 넓이에 걸친 칸을 가운데에서 가까운 순서로
  function tilesIn(b) {
    const c = b.getCenter();
    const tiles = [];
    for (let x = Math.floor(b.getWest() / TILE_LON); x <= Math.floor(b.getEast() / TILE_LON); x++) {
      for (let y = Math.floor(b.getSouth() / TILE_LAT); y <= Math.floor(b.getNorth() / TILE_LAT); y++) {
        const far = Math.hypot((x + 0.5) * TILE_LON - c.lng, (y + 0.5) * TILE_LAT - c.lat);
        tiles.push({ key: `${x},${y}`, x, y, far });
      }
    }
    return tiles.sort((a, b2) => a.far - b2.far);
  }

  // 지금 화면에 걸친 칸. 12시간 시뮬레이션에서는 지도를 넓게 보므로 화면 대신 불 난 곳 둘레만 받는다
  const visibleTiles = () => tilesIn(isLong() ? simArea(state.sim.origin) : map.getBounds());

  const fetchTile = (tile, query, signal) => callApi(`/api/buildings/tile?x=${tile.x}&y=${tile.y}${query}`, { signal });

  // 화면에 걸친 칸 가운데 아직 없는 칸만 받는다. 저장된 칸은 바로 뜨고, 없던 칸은 건물부터 뜬다.
  // 다 그린 뒤에 덜 온 정보나 하루 지난 칸을 다시 확인해서, 달라진 칸만 바꿔 그린다.
  async function loadVisibleTiles() {
    if (abortCtrl) abortCtrl.abort();
    abortCtrl = new AbortController();
    const { signal } = abortCtrl;
    const tiles = visibleTiles();
    const missing = tiles.filter((t) => !state.tiles.has(t.key));
    let failed = null;

    // 멀리 지나온 칸은 지워서 지도가 무거워지지 않게 한다(보던 카드의 건물이 있는 칸은 남긴다)
    const keep = new Set(tiles.map((t) => t.key));
    for (const [key, tile] of state.tiles) {
      if (state.tiles.size + missing.length <= MAX_TILES) break;
      const holdsCard = tile.layer.getLayers().some((shape) => shape.feature.properties.id === state.selectedId);
      if (!keep.has(key) && !holdsCard) removeTile(key);
    }

    if (missing.length) setHint("건물을 불러오는 중이에요…");
    await Promise.all(missing.map(async (tile) => {
      try {
        const data = await fetchTile(tile, "", signal);
        if (signal.aborted) return;
        drawTile(tile, data);
        openSearched(false);
      } catch (err) {
        if (err.name !== "AbortError") failed = err;
      }
    }));
    if (signal.aborted) return;
    renderStations();
    setHint(
      failed?.noKey ? failed.message
        : failed ? `건물을 다 불러오지 못했어요. 지도를 조금 움직이면 다시 시도해요. (${failed.message})`
        : tiles.some((t) => state.tiles.get(t.key)?.layer.getLayers().length) ? ""
          : "이 화면에는 건물 자료가 없어요. 지도를 옮기거나 주소를 검색해 주세요."
    );
    openSearched(!failed);

    const unsure = tiles.filter((t) => state.tiles.has(t.key) && !state.tiles.get(t.key).final);
    if (!unsure.length) return;
    const tell = missing.length > 0 && !failed && unsure.some((t) => state.tiles.get(t.key).pending);
    if (tell) setHint("지붕과 주변 가게 정보를 더하는 중이에요. 색이 조금 바뀔 수 있어요.");
    await Promise.all(unsure.map(async (tile) => {
      try {
        const old = state.tiles.get(tile.key);
        const data = await fetchTile(tile, `&full=1&have=${old.digest}`, signal);
        if (signal.aborted) return;
        if (data.same) old.final = true;
        else drawTile(tile, data);
        // 카드로 보던 건물이면 새 정보로 다시 채운다
        const shape = data.same ? null : state.layerById.get(state.selectedId);
        if (shape) showInfoCard(shape.feature);
      } catch {
        // 확인에 실패해도 이미 그린 건물은 그대로 둔다. 지도를 움직이면 다시 확인한다
      }
    }));
    if (tell && !signal.aborted) setHint("");
  }

  async function runSearch() {
    const q = el.searchInput.value.trim();
    if (!q) return;
    const token = ++state.searchToken;  // 연달아 검색하면 마지막에 찾은 것만 보여 준다
    el.searchResults.innerHTML = '<div class="sr-item muted">검색 중...</div>';
    el.searchResults.classList.remove("hidden");

    try {
      const data = await callApi(`/api/vworld/search?q=${encodeURIComponent(q)}`);
      if (token !== state.searchToken) return;
      const rawItems = data.items || [];
      const seenLabels = new Set();
      const items = rawItems.filter((it) => {
        const t = String(it.title || "").replace(/\s+/g, " ").trim();
        const a = String(it.address || it.category || "").replace(/\s+/g, " ").trim();
        const key = `${t}||${a}`;
        if (seenLabels.has(key)) return false;
        seenLabels.add(key);
        return true;
      });
      if (items.length === 0) {
        el.searchResults.innerHTML = '<div class="sr-item muted">검색 결과가 없습니다.</div>';
        return;
      }
      el.searchResults.innerHTML = "";
      items.forEach((it) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "sr-item";
        btn.innerHTML = `<strong>${escapeHtml(it.title)}</strong><span>${escapeHtml(it.address || it.category || "")}</span>`;
        btn.addEventListener("click", () => {
          el.searchResults.classList.add("hidden");
          el.searchInput.blur();
          closeInfoCard();
          state.searchedPoint = { lat: Number(it.lat), lon: Number(it.lon), title: String(it.title || "검색한 곳").replace(/<[^>]*>/g, "") };
          map.setView([it.lat, it.lon], 18, { animate: false });
        });
        el.searchResults.appendChild(btn);
      });
    } catch (err) {
      if (token !== state.searchToken) return;
      el.searchResults.innerHTML = `<div class="sr-item muted">${escapeHtml(err.message)}</div>`;
    }
  }

  function renderPcyReportModal() {
    if (!state.pcyData) {
      el.pcyModalBody.innerHTML = "<p class='muted-note'>PCY + 본페로니 규칙 데이터를 불러오지 못했습니다.</p>";
      return;
    }
    const meta = state.pcyData.metadata;
    const bench = meta.benchmark || {};
    const pc = bench.pcy || {};
    const bonf = meta.bonferroni || {};
    const topRules = (state.pcyData.rules || []).slice(0, 8);

    const rowsHtml = topRules
      .map(
        (r, i) => `
        <tr>
          <td>${i + 1}</td>
          <td>${r.items.join(" + ")}</td>
          <td><strong>${ruleLift(r).toFixed(2)}</strong> (${r.primary_target})</td>
          <td><code>p ${formatPDisplay(r)}</code></td>
          <td>${r.top_cause}</td>
        </tr>
      `
      )
      .join("");

    el.pcyModalBody.innerHTML = `
      <div class="bench-grid">
        <div class="bench-kpi"><span>6개년 건축물 화재 인덱싱</span><strong>148,338건</strong></div>
        <div class="bench-kpi"><span>본페로니 검증 규칙 (p &lt; 0.000117)</span><strong>${meta.rule_count}개</strong></div>
        <div class="bench-kpi"><span>MinHash 서명 · LSH 구성</span><strong>40 해시 (b=10, r=4)</strong></div>
        <div class="bench-kpi"><span>평균 LSH 후보 탐색 절감률</span><strong>약 95-99% 절감</strong></div>
      </div>

      <div class="discard-box">
        <strong>MMDS 3단계 결합 파이프라인 ( PCY → 본페로니 → MinHash &amp; LSH):</strong><br/>
        1) <code>PCY (k=2)</code> 해시 버킷(${(pc.n_buckets || 32771).toLocaleString()}개)과 비트맵으로 빈발 후보 쌍 압축<br/>
        2) <code>본페로니 보정</code>(단측 Fisher 정확검정, <code>p &lt; 0.05 / ${bonf.m_candidates || 426}</code>)으로 가짜·소표본 규칙 14개 제거 → 검증된 <strong>${meta.rule_count}개</strong> 규칙만 채택<br/>
        3) 채택된 본페로니 규칙을 특징 토큰으로 확장한 뒤 <strong>40-해시 MinHash 서명 + 10-밴드 LSH</strong>로 148,338건 과거 화재 중 가장 유사한 실제 사례와 해당 시군구·관할센터 이력을 실시간 조회하고 <strong>Upstage Solar AI</strong> 브리핑의 근거로 결합합니다.
      </div>

      <h3>주요 본페로니 검증 통과 k=2 복합 화재 위험 쌍 (상위 8개)</h3>
      <table class="bench-table">
        <thead>
          <tr><th>#</th><th>k=2 조건 쌍</th><th>향상도(Lift)</th><th>유의확률(p-value)</th><th>주요 발화요인</th></tr>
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
    el.btnToggleEnv.classList.toggle("sim", state.weatherMode !== "live");
    if (state.weatherMode === "live") {
      el.weatherText.innerHTML = `<i class="lead">지금 </i>${sLabel} ${tLabel}${state.temperature === null ? "" : `<i> · 습도 ${state.humidity}%</i>`}`;
      el.btnResetLive.classList.add("hidden");
    } else {
      el.weatherText.innerHTML = `${sLabel} ${tLabel}<i class="lead">라면</i><i> · 습도 ${state.humidity}%</i>`;
      el.btnResetLive.classList.remove("hidden");
    }
  }

  function applyLiveWeatherData(w) {
    state.liveWeather = w;
    if (typeof w.temperature_c === "number") state.temperature = w.temperature_c;
    if (typeof w.humidity === "number") state.humidity = clamp(Math.round(w.humidity), 0, 100);
    if (typeof w.wind_ms === "number") state.wind = clamp(w.wind_ms, 0, 25);
    if (w.time_item) state.timeItem = w.time_item;
    if (w.season_item) state.seasonItem = w.season_item;

    el.sliderHumidity.value = state.humidity;
    document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
    updateEnvUiSync();
  }

  async function fetchLiveWeatherForCenter(force = false) {
    const c = map.getCenter();
    if (
      !force &&
      state.lastWeatherLat !== null &&
      Math.abs(c.lat - state.lastWeatherLat) < 0.02 &&
      Math.abs(c.lng - state.lastWeatherLon) < 0.02
    ) {
      return;
    }
    try {
      const w = await callApi(`/api/weather?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
      state.lastWeatherLat = c.lat;
      state.lastWeatherLon = c.lng;
      if (force || state.weatherMode === "live") {
        applyLiveWeatherData(w);
        restyleAll();
      }
    } catch {
      if (state.temperature === null) updateWeatherBanner();
    }
  }

  function updateEnvUiSync() {
    el.valHumidity.textContent = `${state.humidity}%`;
    document.querySelectorAll("#time-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.time === state.timeItem);
    });
    document.querySelectorAll("#season-seg .seg-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.season === state.seasonItem);
    });
    updateWeatherBanner();
  }

  function setMode(mode) {
    state.riskMode = mode;
    el.modeSeg.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.mode === mode));
    renderLegend();
    restyleAll();
  }

  function bindEvents() {
    bindSheet();
    el.btnSearch.addEventListener("click", runSearch);
    el.searchInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runSearch();
      }
    });
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#search-box")) el.searchResults.classList.add("hidden");
    });

    el.btnToggleEnv.addEventListener("click", () => {
      const hidden = el.envPanel.classList.toggle("hidden");
      el.btnToggleEnv.classList.toggle("active", !hidden);
      el.btnToggleEnv.setAttribute("aria-expanded", String(!hidden));
    });

    el.btnResetLive.addEventListener("click", () => {
      state.weatherMode = "live";
      if (state.liveWeather) {
        applyLiveWeatherData(state.liveWeather);
      } else {
        Object.assign(state, clockItems());
        updateEnvUiSync();
      }
      restyleAll();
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
      const before = getHumidityBasketItem();
      state.humidity = Number(el.sliderHumidity.value);
      updateEnvUiSync();
      if (getHumidityBasketItem() !== before) restyleAll();  // 점수는 건조, 보통, 습함이 바뀔 때만 달라진다
    });

    document.querySelectorAll(".preset-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".preset-btn").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.weatherMode = "sim";
        state.timeItem = btn.dataset.time;
        state.seasonItem = btn.dataset.season;
        state.humidity = Number(btn.dataset.humidity);
        el.sliderHumidity.value = state.humidity;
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
      if (el.pcyModal) el.pcyModal.classList.add("hidden");
      window.open("report_lsh.html", "_blank");
    });
    el.modeSeg.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (state.riskMode !== btn.dataset.mode) setMode(btn.dataset.mode);
      });
    });
    document.querySelectorAll("#view-tabs button").forEach((b) => b.addEventListener("click", () => openView(b.dataset.view)));
    document.getElementById("btn-sim-mine").addEventListener("click", () => askMine());
    document.getElementById("btn-sim-play").addEventListener("click", () => {
      const { sim } = state;
      if (!sim) return;
      if (!sim.playing && sim.t >= sim.range) {
        sim.t = 0;
        if (isLong() && sim.follow) frameSim(false);
      }
      sim.playing = !sim.playing;
    });
    document.querySelectorAll("#sim-range button").forEach((b) => b.addEventListener("click", () => {
      const range = Number(b.dataset.min), { sim } = state;
      if (sim && range !== sim.range) startSim(sim.origin, range, Math.min(range, sim.t));
    }));
    // 사용자가 지도를 직접 움직이면 따라가며 넓히는 것을 멈춘다
    const letGo = () => { if (state.sim) state.sim.follow = false; };
    map.on("dragstart", letGo);
    ["wheel", "dblclick"].forEach((type) => map.getContainer().addEventListener(type, letGo, { passive: true }));
    map.getContainer().addEventListener("touchstart", (e) => { if (e.touches.length > 1) letGo(); }, { passive: true });
    document.querySelector(".leaflet-control-zoom").addEventListener("click", letGo);
    // 손으로 옮길 때는 12시간이면 1시간씩, 1시간이면 1분씩 움직인다
    ["pointerdown", "keydown"].forEach((type) => document.getElementById("sim-time").addEventListener(type, (e) => {
      if (!state.sim || (type === "keydown" && e.key === "Tab")) return;
      state.sim.playing = false;
      e.target.step = isLong() ? 60 : 1;
    }));
    document.getElementById("sim-time").addEventListener("input", (e) => {
      if (!state.sim) return;  // 막대를 놓는 순간 시뮬레이션이 닫혔을 때
      state.sim.playing = false;
      state.sim.t = Number(e.target.value);
    });
    el.btnClosePcyModal.addEventListener("click", () => el.pcyModal.classList.add("hidden"));
    el.pcyModal.addEventListener("click", (e) => {
      if (e.target === el.pcyModal) el.pcyModal.classList.add("hidden");
    });

    map.on("moveend", () => {
      clearTimeout(moveTimer);
      moveTimer = setTimeout(() => {
        loadVisibleTiles();
        fetchLiveWeatherForCenter(false);
      }, 200);
    });
    map.on("zoomend", restyleAll);
  }

  async function init() {
    bindEvents();
    renderLegend();
    updateEnvUiSync();
    await Promise.all([
      (async () => {
        try {
          const pResp = await fetch("data/jochiwon_pcy_bonferroni_rules.json");
          state.pcyData = pResp.ok ? await pResp.json() : null;
        } catch {
          state.pcyData = null;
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
    ]);
    // 날씨 응답이 늦어도 건물을 먼저 보여 준다. 날씨가 오면 색을 다시 칠한다
    fetchLiveWeatherForCenter(true);
    if (!state.casualtyTree) setMode("property");
    await loadVisibleTiles();
  }

  init();
})();
