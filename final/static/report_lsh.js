(() => {
  let rules = [];
  let target = "prop";
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const num = (n) => Number(n || 0).toLocaleString();
  const pair = (r) => r.items.map((it) => esc(it.replace(/^구조\(지붕\):/, "지붕 ").split(":").pop())).join(" + ");
  // 향상도 = 이 조건일 때 피해 비율 ÷ 전체 건축물 화재의 피해 비율
  const lift = (r) => Number(r[`lift_${target}`] ?? 0);
  const pval = (r) => Number(r[`p_${target}`] ?? 1);
  const pText = (p) => (p < 1e-16 ? "< 1e-16" : p < 0.001 ? p.toExponential(1) : p.toFixed(4));
  let alpha = 0;

  function renderRules() {
    const q = $("rule-search").value.trim();
    const list = rules
      .filter((r) => lift(r) >= 1.15 && pval(r) < alpha && (!q || pair(r).includes(q)))
      .sort((a, b) => lift(b) - lift(a));
    $("rules-tbody").innerHTML = list.length
      ? list
          .map(
            (r) =>
              `<tr><td>${pair(r)}</td><td><b>${lift(r).toFixed(1)}배</b></td><td>${num(r.total_fires)}건 중 ${num(r[`count_${target}`])}건</td><td>${pText(pval(r))}</td></tr>`
          )
          .join("")
      : '<tr><td colspan="4">맞는 조건이 없습니다.</td></tr>';
  }

  $("rule-tabs").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    target = btn.dataset.target;
    $("rule-tabs").querySelectorAll("button").forEach((b) => b.classList.toggle("active", b === btn));
    renderRules();
  });
  $("rule-search").addEventListener("input", renderRules);

  fetch("data/jochiwon_pcy_bonferroni_rules.json")
    .then((resp) => {
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      return resp.json();
    })
    .then((data) => {
      const meta = data.metadata;
      rules = data.rules;
      alpha = meta.bonferroni.bonferroni_alpha;
      $("n-building").textContent = `${num(meta.n_building_fires)}건`;
      $("n-pairs").textContent = num(meta.benchmark.pcy.naive_c2_pairs);
      $("n-cand").textContent = num(meta.benchmark.pcy.c2_candidates);
      $("n-tests").textContent = num(meta.bonferroni.m_candidates);
      $("n-rules").textContent = num(meta.rule_count);
      renderRules();
      $("rejected-tbody").innerHTML = meta.bonferroni.rejected_from_unfiltered_rules
        .map(
          (r) =>
            `<tr><td>${pair(r)}</td><td>${num(r.total_fires)}건 중 ${num(r.count_prop)}건</td><td>${num(r.count_cas)}건</td><td>${esc(r.p_display)}</td></tr>`
        )
        .join("");
    })
    .catch((err) => {
      $("rules-tbody").innerHTML = $("rejected-tbody").innerHTML =
        `<tr><td colspan="4">조건을 불러오지 못했습니다: ${esc(err.message)}</td></tr>`;
    });
})();
