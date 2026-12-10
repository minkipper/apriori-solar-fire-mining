// 전국 재난 탭: 화재(app.js) 옆에 폭염·한파·대설·미세먼지·호우·강풍·건조·산불 탭을 붙인다.
// 탭 목록은 서버(/api/hazards)가 정한다. 재난을 추가해도 이 파일은 고치지 않는다 (docs/hazards.md).
// 서버: /api/hazard/overview?hazard=키 (시도별 단계), /api/alerts?hazard=키 (알림 초안), /api/alerts/decide (승인·보류)
(() => {
  "use strict";

  // 단계 색·글자 처리는 static/ui_common.js (구 기준 화면과 같이 쓴다)
  const { esc, color, badge, ATTRIBUTION, staleHtml, fetchedText } = window.HZUI;
  // 한반도 남쪽(제주 포함) 범위. 목록 패널에 가리지 않는 곳에 맞춘다 (fitKorea)
  const KOREA_BOUNDS = [
    [33.1, 125.0],
    [38.6, 130.0],
  ];
  const NARROW = window.matchMedia("(max-width: 780px)");

  const map = window.__riskMap;
  if (!map) return;

  const layer = L.layerGroup();
  const pill = document.querySelector(".hazard-pill");
  const panel = document.getElementById("hz-panel");
  const title = document.getElementById("hz-title");
  const body = document.getElementById("hz-body");
  const modeBox = document.getElementById("hz-modes");
  const modeBtns = modeBox.querySelectorAll("[data-hzmode]");

  let hazards = {}; // 키 → {key, name, icon, has_past, past_label}
  let current = null; // 지금 보고 있는 재난 키 (화재면 null)
  let mode = "forecast";
  let fireView = null;
  let fireMinZoom = null;
  let loadSeq = 0; // 탭·버튼을 빨리 바꿔 누르면 늦게 온 이전 응답이 화면을 덮지 않게

  // "나이:80+" → "나이 80+", "장소:논밭" → "논밭", "원인:입산자 실화" → "입산자 실화"
  const shortItem = (it) => esc(/^(장소|시도|실내외|원인):/.test(it) ? it.replace(/^[^:]+:/, "") : it.replace(":", " "));
  const dayLabel = (d, i) => (mode === "past" ? d : i === 0 ? "오늘" : "내일");
  const query = () => `hazard=${encodeURIComponent(current)}${mode === "past" ? "&date=hottest" : ""}`;

  function regionHtml(r, data) {
    const days = r.days
      .map((d, i) => `<span class="hz-day">${dayLabel(d.date, i)} <strong>${esc(d.display)}</strong> ${badge(d.level, d.rank)}</span>`)
      .join("");
    const w = r.worst;
    const facts = (r.facts || []).map((f) => `<li>${esc(f)}</li>`).join("");
    const pats = (r.patterns || [])
      .map((p) => `<li>${p.items.map(shortItem).join(" + ")} <span class="muted">· 우연보다 ${p.lift}배 자주 (${p.count.toLocaleString()}${esc(data.pattern_unit || "건")})</span></li>`)
      .join("");
    const detail = w.rank >= 1 && (facts || pats) ? `<div class="hz-sub">${esc(data.patterns_title || "참고")}</div><ul class="hz-patterns">${facts}${pats}</ul>` : "";
    return `<div class="hz-region" data-sido="${esc(r.sido)}">
      <div class="hz-region-head"><strong>${esc(r.sido)}</strong>${badge(w.level, w.rank)}</div>
      <div class="hz-days">${days}</div>
      ${r.evidence ? `<div class="hz-evidence">${esc(r.evidence)}</div>` : ""}
      ${detail}
    </div>`;
  }

  function render(data) {
    layer.clearLayers();
    data.regions.forEach((r) => {
      const w = r.worst;
      const m = L.circleMarker([r.lat, r.lon], {
        radius: 9 + 4 * Math.max(0, w.rank),
        color: "#fff",
        weight: 2,
        fillColor: color(w.rank),
        fillOpacity: 0.9,
      });
      m.bindTooltip(`${r.sido} · ${w.level} (${w.display})`, { direction: "top" });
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
    data.regions.forEach((r) => {
      if (r.worst.rank >= 1) counts[r.worst.rank] = (counts[r.worst.rank] || 0) + 1;
    });
    const levelName = (rank) => (data.levels.find((l) => l.rank === rank) || {}).level;
    const when = data.mode === "past" ? `${esc(data.days[0])} (과거 기록)` : `오늘·내일 예보 <span class="muted">${esc(fetchedText(data.forecast))}</span>`;
    const summary =
      [3, 2, 1]
        .filter((k) => counts[k])
        .map((k) => `${esc(levelName(k))} ${counts[k]}곳`)
        .join(" · ") || "주의가 필요한 시도 없음";
    const legend = [...data.levels]
      .sort((a, b) => b.rank - a.rank)
      .map((l) => `<span class="hz-legend-item">${badge(l.level, l.rank)} ${esc(l.rule || "")}</span>`)
      .join("");
    const noTemp =
      data.hazard === "heat" && !data.has_temperature_rules
        ? `<p class="hz-warn">체감온도별 환자 수가 아직 없어요. PC에서 <code>python scripts/fetch_heat_weather.py</code> → <code>python scripts/mine_heat_rules.py</code>를 실행하면 근거 배수가 채워져요.</p>`
        : "";
    const src = data.source || {};
    const srcText = [
      src.cases ? `환자 데이터: ${esc(src.cases)} ${Array.isArray(src.years) ? src.years.join("-") + "년" : ""} ${src.n_cases ? src.n_cases.toLocaleString() + "명" : ""}` : "",
      src.basis ? `기준: ${esc(src.basis)}` : "",
      src.weather ? `예보: ${esc(src.weather)}` : "",
    ]
      .filter(Boolean)
      .join(". ");

    body.innerHTML = `
      ${staleHtml(data.forecast)}<p class="hz-summary"><strong>${when}</strong> 기준: ${summary}</p>
      <div class="hz-legend">${legend}</div>
      ${noTemp}
      <div id="hz-alerts" class="hz-alerts"></div>
      ${data.regions.map((r) => regionHtml(r, data)).join("")}
      <p class="hz-note">${esc(data.note)} ${srcText}. ${ATTRIBUTION}</p>`;
  }

  // 알림 초안: '주의' 이상 시도마다 초안 → 담당자가 승인/보류 (scripts/alert_service.py)
  const STATUS_LABEL = { draft: "초안", approved: "승인됨", dismissed: "보류" };

  function alertHtml(a) {
    return `<details class="alert-item status-${a.status}" data-id="${esc(a.id)}">
      <summary>${badge(a.level, a.rank)} <strong>${esc(a.sido)}</strong> ${esc(a.date)} · ${esc(a.display)} <span class="alert-status">${STATUS_LABEL[a.status] || a.status}</span></summary>
      <textarea rows="7" ${a.status === "draft" ? "" : "readonly"}>${esc(a.text)}</textarea>
      <div class="alert-actions">
        ${
          a.status === "draft"
            ? `<button type="button" class="btn-primary" data-decide="approved">승인</button><button type="button" class="link-btn" data-decide="dismissed">보류</button>`
            : `<span class="muted">${STATUS_LABEL[a.status]} · ${esc(a.decided_at || "")}</span><button type="button" class="link-btn" data-decide="draft">초안으로 되돌리기</button>`
        }
      </div>
    </details>`;
  }

  async function loadAlerts(seq) {
    const box = document.getElementById("hz-alerts");
    if (!box) return;
    try {
      const data = await fetch(`/api/alerts?${query()}`).then((r) => r.json());
      if (seq !== loadSeq) return;
      const list = data.alerts || [];
      const waiting = list.filter((a) => a.status === "draft").length;
      // 초안이 많으면 접어 두고 시도 목록이 먼저 보이게 한다
      box.innerHTML = list.length
        ? `<details ${list.length <= 3 ? "open" : ""}><summary>📣 알림 초안 ${list.length}건 (승인 대기 ${waiting}건) <span class="muted">· 승인해야 나가는 예방 안내예요. 실제 발송은 아직 없어요.</span></summary>${list.map(alertHtml).join("")}</details>`
        : `<div class="hz-sub">📣 알림 초안 없음 ('주의' 단계 이상인 시도가 없어요)</div>`;
    } catch {
      box.innerHTML = "";
    }
  }

  // 승인·보류. 서버에 ALERT_ADMIN_TOKEN이 있으면 토큰 칸을 보여 주고, 넣은 값은 이 탭에만 기억한다 (server.py decide_rejection)
  const TOKEN_KEY = "hzAdminToken";

  body.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-decide]");
    if (!btn) return;
    const item = btn.closest(".alert-item");
    const tokenInput = item.querySelector(".alert-token");
    if (tokenInput && tokenInput.value) sessionStorage.setItem(TOKEN_KEY, tokenInput.value.trim());
    let err;
    try {
      const resp = await fetch("/api/alerts/decide", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-Admin-Token": sessionStorage.getItem(TOKEN_KEY) || "" },
        body: JSON.stringify({ id: item.dataset.id, status: btn.dataset.decide, text: item.querySelector("textarea").value }),
      });
      if (resp.ok) return loadAlerts(loadSeq);
      err = await resp.json().catch(() => ({}));
    } catch {
      err = { error: "서버에 닿지 못했어요. (토큰은 영문·숫자만 쓸 수 있어요)" };
    }
    showDecideError(item, err);
  });

  function showDecideError(item, err) {
    const actions = item.querySelector(".alert-actions");
    actions.querySelector(".alert-msg")?.remove();
    if (err.need_token && !actions.querySelector(".alert-token")) {
      actions.insertAdjacentHTML("afterbegin", `<input type="password" class="alert-token" placeholder="관리자 토큰" autocomplete="off">`);
    }
    actions.insertAdjacentHTML("beforeend", `<span class="alert-msg">${esc(err.error || "저장하지 못했어요.")}</span>`);
  }

  async function load() {
    const seq = ++loadSeq;
    const h = hazards[current];
    body.innerHTML = `<p class="muted">시도별 ${esc(h.name)} 위험 단계를 불러오는 중...</p>`;
    try {
      const resp = await fetch(`/api/hazard/overview?${query()}`);
      const data = await resp.json();
      if (seq !== loadSeq) return;
      if (!resp.ok) throw new Error(data.error || "불러오기 실패");
      render(data);
      loadAlerts(seq);
    } catch (err) {
      if (seq !== loadSeq) return;
      layer.clearLayers();
      const hint = mode === "forecast" ? ` 인터넷 연결을 확인해 주세요.${h.has_past ? ` '${esc(h.past_label)}'로 과거 기록은 볼 수 있어요.` : ""}` : "";
      body.innerHTML = `<p class="hz-warn">${esc(h.name)} 정보를 불러오지 못했어요.${hint}<br/><span class="muted">${esc(err.message)}</span></p>`;
    }
  }

  // 좁은 화면에서는 목록을 버튼 줄 바로 위 시트로 띄우고, 지도는 남은 위쪽에 한반도를 맞춘다
  function placePanel() {
    panel.style.bottom = NARROW.matches ? `${Math.round(pill.getBoundingClientRect().height) + 24}px` : "";
  }

  function fitKorea() {
    // 시트 높이는 내용이 차기 전이라 아직 작으므로 최대 높이(48vh, style.css)로 계산한다
    const sheet = Math.round(window.innerHeight * 0.48) + pill.getBoundingClientRect().height + 34;
    const pad = NARROW.matches
      ? { paddingTopLeft: [10, 10], paddingBottomRight: [10, sheet] }
      : { paddingTopLeft: [10, 10], paddingBottomRight: [panel.getBoundingClientRect().width + 30, 10] };
    map.fitBounds(KOREA_BOUNDS, pad);
  }

  NARROW.addEventListener("change", () => {
    if (!current) return;
    placePanel();
    fitKorea();
  });

  function show(key) {
    const h = hazards[key];
    if (!current) {
      fireView = { center: map.getCenter(), zoom: map.getZoom() };
      document.body.classList.add("hazard-nation");
      panel.classList.remove("hidden");
      layer.addTo(map);
      fireMinZoom = map.getMinZoom();
      map.setMinZoom(5); // 화재 지도는 7부터지만 좁은 화면에서 전국을 보려면 더 작게
      placePanel();
      fitKorea();
    }
    current = key;
    mode = "forecast";
    title.textContent = `${h.icon} ${h.name} 위험 (시도별)`;
    modeBox.classList.toggle("hidden", !h.has_past);
    modeBtns.forEach((b) => {
      b.classList.toggle("active", b.dataset.hzmode === "forecast");
      if (b.dataset.hzmode === "past") {
        b.textContent = h.past_label || "과거 기록";
        b.title = `과거 기록에서 ${h.past_label || "고른 날"}`;
      }
    });
    load();
  }

  function backToFire() {
    current = null;
    loadSeq++;
    document.body.classList.remove("hazard-nation");
    panel.classList.add("hidden");
    panel.style.bottom = "";
    map.removeLayer(layer);
    if (fireView) map.setView(fireView.center, fireView.zoom);
    if (fireMinZoom !== null) map.setMinZoom(fireMinZoom);
  }

  function onTab(btn) {
    const key = btn.dataset.hazard;
    if ((key === "fire" && !current) || key === current) return;
    pill.querySelectorAll("[data-hazard]").forEach((b) => b.classList.toggle("active", b === btn));
    if (key === "fire") backToFire();
    else show(key);
  }

  // 구 기준 홈(local.js)으로 갈 때 전국 탭을 닫고 화재 지도로 되돌린다
  window.__hazardTabs = {
    reset() {
      const fireBtn = pill.querySelector('[data-hazard="fire"]');
      if (current && fireBtn) onTab(fireBtn);
    },
  };

  modeBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      mode = btn.dataset.hzmode;
      modeBtns.forEach((b) => b.classList.toggle("active", b === btn));
      load();
    });
  });

  // 탭 버튼 만들기: 화재 버튼 뒤에 서버가 알려준 재난을 차례로 붙인다
  pill.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-hazard]");
    if (btn) onTab(btn);
  });
  fetch("/api/hazards")
    .then((r) => r.json())
    .then((data) => {
      (data.hazards || []).forEach((h) => {
        hazards[h.key] = h;
        const b = document.createElement("button");
        b.type = "button";
        b.className = "pill-btn";
        b.dataset.hazard = h.key;
        b.textContent = `${h.icon} ${h.name}`;
        pill.appendChild(b);
      });
    })
    .catch(() => {
      /* 서버가 오래된 버전이면 화재 탭만 남는다 */
    });
})();
