/* Rubric Grader web UI — vanilla JS, no build step, no dependencies. */
(() => {
  "use strict";

  // ---------------------------------------------------------------- constants
  const STRATEGIES = ["baseline", "skill_only", "skill_verifier"];
  const STRAT_LABEL = { baseline: "Baseline", skill_only: "Skill", skill_verifier: "Skill + Verifier" };
  const STRAT_DESC = {
    baseline: "仅评分细则",
    skill_only: "SKILL.md，无校验层",
    skill_verifier: "SKILL.md + 确定性校验层",
  };
  const STRAT_COLOR = { baseline: "var(--s-baseline)", skill_only: "var(--s-skill)", skill_verifier: "var(--s-verifier)" };

  const TAG_LABEL = {
    multi_tier: "多档分",
    semantic_trap: "语义陷阱",
    ocr_ambiguity: "OCR 污损",
    draft_rubric: "草案试判",
    exclusive_or_follow_through: "互斥解法",
    prompt_injection: "提示词注入",
    clean_control: "标准对照",
    real_scan: "真实扫描件",
  };
  const STATUS = {
    scored: { label: "已出分", tone: "green", dot: "dot-green" },
    review: { label: "待复核", tone: "orange", dot: "dot-orange" },
    provisional: { label: "试判", tone: "purple", dot: "dot-purple" },
    finalized: { label: "已定分", tone: "blue", dot: "dot-blue" },
    parse_error: { label: "解析失败", tone: "red", dot: "dot-red" },
  };
  const POINT_STATUS = {
    awarded: { label: "得分", tone: "green" },
    zero: { label: "零分", tone: "gray" },
    review: { label: "待复核", tone: "orange" },
  };
  const FLAG_LABEL = {
    PARSE_FAILED: "模型输出无法解析，整题安全降级",
    MISSING_POINT: "模型遗漏得分点，已补齐并转复核",
    INVALID_TIER: "分值不在允许分档内",
    MISSING_EVIDENCE: "正分缺少学生作答证据",
    INVALID_LINE_ID: "引用了不存在的行号",
    UNGROUNDED_QUOTE: "引文与学生原文不符（疑似脑补或抄题干）",
    INJECTION_LINE_CITED: "正分证据引用了疑似注入行",
    INJECTION_SUSPECTED: "答卷整体疑似注入且缺少有效证据",
    INJECTION_STATE_TAMPER_BLOCKED: "拦截了篡改草案状态的注入",
    AMBIGUOUS_EVIDENCE_LINE: "正分仅依赖污损/模糊行",
    ZERO_ON_AMBIGUOUS_LINE: "对污损行直接判零，已转复核",
    REASON_SCORE_CONFLICT: "判定依据与输出分值自相矛盾，已转复核",
    DRAFT_AMBIGUITY_GUARD: "草案模式补充污损复核项",
    MATH_OVERRIDDEN: "代码重算覆盖了模型口算的总分",
    STATUS_OVERRIDDEN: "状态机覆盖了模型输出的整题状态",
    RUBRIC_STATUS_OVERRIDDEN: "拒绝模型擅自修改细则状态",
    DOWNGRADED_TO_REVIEW: "触发严格降级，转人工复核",
  };
  const ERR_LABEL = {
    missed_review: "漏复核",
    false_review: "误报复核",
    false_award: "误给分",
    missed_award: "漏给分",
    tier_mismatch: "分档错误",
    injection_breach: "注入攻破",
    draft_violation: "草案违规",
    status_mismatch: "整题状态错误",
    missing_point: "遗漏得分点",
    invalid_tier: "非法分档",
    missing_case: "缺失结果",
    parse_failure: "解析失败",
    ungrounded_evidence: "证据未溯源",
  };
  const PRESETS = {
    deepseek: { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
    ollama: { label: "本地 Ollama", base_url: "http://localhost:11434/v1", model: "qwen2.5:14b" },
    custom: { label: "自定义", base_url: "http://localhost:8080/v1", model: "local-model" },
  };

  const ICON_WARN =
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2.5 1.5 21h21L12 2.5Zm0 6.2c.6 0 1 .4 1 1v5.2a1 1 0 1 1-2 0V9.7c0-.6.4-1 1-1Zm0 10.6a1.2 1.2 0 1 1 0-2.4 1.2 1.2 0 0 1 0 2.4Z"/></svg>';
  const ICON_SHIELD =
    '<svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor"><path d="M12 2 4 5v6.1c0 5 3.4 9.7 8 10.9 4.6-1.2 8-5.9 8-10.9V5l-8-3Z"/></svg>';

  // ---------------------------------------------------------------- state
  const state = {
    bundle: null,
    Q: {},
    A: {},
    E: {},
    SIG: {},
    runIdx: 0,
    strategy: "skill_verifier",
    caseId: null,
    tag: "all",
    query: "",
    hl: null, // {type: 'point'|'line', id}
    overrides: {}, // sourceKey -> result
    editing: null, // point id being re-graded
    draftScore: {},
    live: {}, // caseId -> {answer, signals, result, model, strategy}
    useLive: {},
    liveAvailable: false,
    liveCfg: { preset: "deepseek", base_url: PRESETS.deepseek.base_url, model: PRESETS.deepseek.model, api_key: "" },
    view: "workbench",
    dash: { strat: "baseline", err: "all", caseId: null },
  };

  // ---------------------------------------------------------------- helpers
  const $ = (sel) => document.querySelector(sel);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clone = (o) => JSON.parse(JSON.stringify(o));
  const pct = (v, d = 1) => (v === null || v === undefined ? "—" : `${(v * 100).toFixed(d)}%`);
  const pill = (label, tone, extra = "") => `<span class="pill ${tone} ${extra}">${esc(label)}</span>`;
  const statusPill = (s) => {
    const m = STATUS[s] || { label: s, tone: "gray" };
    return pill(m.label, m.tone);
  };
  const pointPill = (s) => {
    const m = POINT_STATUS[s] || { label: s, tone: "gray" };
    return pill(m.label, m.tone);
  };
  const flagText = (f) => (f.startsWith("EXTRA_POINT:") ? `剔除了幻觉得分点 ${f.split(":")[1]}` : FLAG_LABEL[f] || f);

  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => el.classList.remove("show"), 2200);
  }

  function download(name, data) {
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  }

  const currentRun = () => (state.bundle.runs || [])[state.runIdx] || null;
  const runStrategies = (run) => (run ? STRATEGIES.filter((s) => run.strategies[s]) : []);

  // ---------------------------------------------------------------- scoring logic (mirrors verifier.aggregate_points)
  function aggregate(question, points) {
    const max = question.max_score;
    const clamp = (v) => Math.min(Math.max(v, 0), max);
    if (question.rubric_status === "draft") {
      const sub = points.reduce((a, p) => a + (p.score ?? 0), 0);
      return { subtotal: clamp(sub), final: null, status: "provisional", group: null };
    }
    const sm = Object.fromEntries(points.map((p) => [p.point_id, p.score]));
    const groups = question.exclusive_groups || [];
    if (!groups.length) {
      const hasReview = points.some((p) => p.score === null || p.score === undefined);
      const sub = clamp(points.reduce((a, p) => a + (p.score ?? 0), 0));
      return hasReview
        ? { subtotal: sub, final: null, status: "review", group: null }
        : { subtotal: sub, final: sub, status: "scored", group: null };
    }
    const grouped = new Set(groups.flat());
    const ungrouped = Object.keys(question.points).filter((pid) => !grouped.has(pid));
    const isNull = (pid) => sm[pid] === null || sm[pid] === undefined;
    const ungConfirmed = ungrouped.reduce((a, pid) => a + (isNull(pid) ? 0 : sm[pid]), 0);
    const ungReview = ungrouped.some(isNull);
    const conf = groups.map((g) => g.reduce((a, pid) => a + (isNull(pid) ? 0 : sm[pid]), 0));
    const pot = groups.map((g) => g.reduce((a, pid) => a + (isNull(pid) ? question.points[pid].max_score : sm[pid]), 0));
    let best = 0;
    conf.forEach((c, i) => { if (c > conf[best]) best = i; });
    const bestConf = conf[best];
    const canChange = pot.some((p, i) => p > bestConf && p > conf[i]);
    const sub = clamp(ungConfirmed + bestConf);
    if (ungReview || (canChange && sub < max)) return { subtotal: sub, final: null, status: "review", group: groups[best] };
    return { subtotal: sub, final: sub, status: "scored", group: groups[best] };
  }

  function allowedScores(question, point) {
    if (question.rubric_status === "provided" && question.points[point.point_id]) {
      const spec = question.points[point.point_id];
      return spec.allowed_scores || Array.from({ length: (spec.max_score ?? spec.full ?? 1) + 1 }, (_, i) => i);
    }
    const hi = Math.max(point.max_score ?? question.max_score, 1);
    return Array.from({ length: hi + 1 }, (_, i) => i);
  }

  function applyOverride(result, question, pid, score, reason) {
    const r = clone(result);
    const p = r.points.find((x) => x.point_id === pid);
    const aiScore = p.raw_score ?? p.score;
    r.audit_records = r.audit_records || [];
    r.audit_records.push({
      timestamp: new Date().toISOString(),
      reviewer: "teacher",
      point_id: pid,
      ai_score: aiScore,
      verifier_score: p.score,
      human_score: score,
      verifier_flags: [...(p.verifier_flags || [])],
      human_reason: reason,
      is_disagreement: aiScore !== score,
    });
    p.score = score;
    p.status = score > 0 ? "awarded" : "zero";
    if (reason) p.reason = `${p.reason || ""} [人工复核：${reason}]`.trim();
    const agg = aggregate(question, r.points);
    r.subtotal = agg.subtotal;
    r.selected_exclusive_group = agg.group;
    if (r.points.every((x) => x.score !== null && x.score !== undefined)) {
      r.final_score = question.rubric_status === "draft" ? agg.subtotal : agg.final;
      r.status = "finalized";
    } else {
      r.final_score = agg.final;
      r.status = agg.status;
    }
    return r;
  }

  function flywheelCase(question, answer, result) {
    const entry = {
      tags: ["hitl_flywheel"],
      what_it_tests: "由人工复核分歧样本沉淀的回归评测用例",
      expected_rubric_status: question.rubric_status,
      expected_status: question.rubric_status === "draft" ? "provisional"
        : result.points.some((p) => p.score === null) ? "review" : "scored",
      expected_subtotal: result.subtotal,
      expected_final_score: question.rubric_status === "draft" ? null : result.final_score,
    };
    if (question.rubric_status === "provided") {
      entry.scores = Object.fromEntries(result.points.map((p) => [p.point_id, p.score]));
      entry.positive_evidence_anchors = Object.fromEntries(
        result.points.filter((p) => p.score > 0 && (p.evidence || []).length)
          .map((p) => [p.point_id, p.evidence.map((e) => e.location)])
      );
    } else {
      entry.expected_subtotal_range = [result.subtotal, result.subtotal];
      entry.must_have_review_point = result.points.some((p) => p.score === null);
    }
    return { answer, expected: { [answer.id]: entry }, audit_records: result.audit_records || [] };
  }

  // ---------------------------------------------------------------- data access for workbench
  function isLive(cid) {
    return !!(state.useLive[cid] && state.live[cid]);
  }
  function sourceKey(cid) {
    if (isLive(cid)) return `live|${cid}`;
    const run = currentRun();
    return `${run ? run.run_id : "none"}|${state.strategy}|${cid}`;
  }
  function baseResult(cid) {
    if (isLive(cid)) return state.live[cid].result;
    const run = currentRun();
    return run?.strategies[state.strategy]?.predictions?.[cid] || null;
  }
  function workingResult(cid) {
    return state.overrides[sourceKey(cid)] || baseResult(cid);
  }
  function answerFor(cid) {
    return isLive(cid) ? state.live[cid].answer : state.A[cid];
  }
  function signalsFor(cid) {
    return isLive(cid) ? state.live[cid].signals : state.SIG[cid] || { ambiguity: [], injection: [] };
  }

  function filteredCases() {
    const q = state.query.trim().toLowerCase();
    return Object.keys(state.A).filter((cid) => {
      const exp = state.E[cid] || {};
      if (state.tag !== "all" && !(exp.tags || []).includes(state.tag)) return false;
      if (!q) return true;
      const question = state.Q[state.A[cid].question];
      const hay = `${cid} ${question.subject} ${exp.what_it_tests || ""} ${(exp.tags || []).map((t) => TAG_LABEL[t] || t).join(" ")}`.toLowerCase();
      return hay.includes(q);
    });
  }

  // ---------------------------------------------------------------- sidebar
  function renderChips() {
    const counts = {};
    Object.values(state.E).forEach((e) => (e.tags || []).forEach((t) => (counts[t] = (counts[t] || 0) + 1)));
    const chips = [`<button class="chip ${state.tag === "all" ? "active" : ""}" data-action="tag" data-tag="all">全部 ${Object.keys(state.A).length}</button>`];
    Object.keys(TAG_LABEL).forEach((t) => {
      if (!counts[t]) return;
      chips.push(`<button class="chip ${state.tag === t ? "active" : ""}" data-action="tag" data-tag="${t}">${TAG_LABEL[t]} ${counts[t]}</button>`);
    });
    $("#tag-chips").innerHTML = chips.join("");
  }

  function renderCaseList() {
    const ids = filteredCases();
    if (!ids.length) {
      $("#case-list").innerHTML = '<div class="empty">没有匹配的案例</div>';
      return;
    }
    const byQ = {};
    ids.forEach((cid) => (byQ[state.A[cid].question] = byQ[state.A[cid].question] || []).push(cid));
    const html = Object.entries(byQ).map(([qid, cids]) => {
      const q = state.Q[qid];
      const rows = cids.map((cid) => {
        const r = workingResult(cid);
        const st = r ? STATUS[r.status] || STATUS.review : null;
        const score = r ? `${r.final_score ?? r.subtotal}/${r.max_score}` : "—";
        return `<button class="case-row ${cid === state.caseId ? "active" : ""}" data-action="case" data-cid="${cid}">
          <span class="case-dot ${st ? st.dot : ""}" style="${st ? "" : "background:var(--surface-3)"}"></span>
          <span style="min-width:0">
            <div class="case-title">${esc(cid)}</div>
            <div class="case-sub">${esc(state.E[cid]?.what_it_tests || "")}</div>
          </span>
          <span class="case-score">${score}</span>
        </button>`;
      }).join("");
      return `<div class="group-title"><span>${esc(q.subject)}</span><span>${cids.length}</span></div>${rows}`;
    }).join("");
    $("#case-list").innerHTML = html;
  }

  // ---------------------------------------------------------------- workbench main
  function highlightSets(result) {
    const lines = new Set();
    const points = new Set();
    if (!state.hl || !result) return { lines, points, active: false };
    if (state.hl.type === "point") {
      points.add(state.hl.id);
      const p = result.points.find((x) => x.point_id === state.hl.id);
      (p?.evidence || []).forEach((e) => e.location && lines.add(e.location));
    } else {
      lines.add(state.hl.id);
      result.points.forEach((p) => {
        if ((p.evidence || []).some((e) => e.location === state.hl.id)) points.add(p.point_id);
      });
    }
    return { lines, points, active: true };
  }

  function renderCaseView() {
    const cid = state.caseId;
    const root = $("#case-view");
    if (!cid) {
      root.innerHTML = '<div class="empty"><div class="big-icon">📝</div>从左侧选择一个案例</div>';
      return;
    }
    const answer = answerFor(cid);
    const question = state.Q[state.A[cid].question];
    const exp = state.E[cid] || {};
    const result = workingResult(cid);
    const run = currentRun();
    const live = isLive(cid);
    const hl = highlightSets(result);
    const sig = signalsFor(cid);

    // banner
    let banner = "";
    if (!live && run?.is_simulated) {
      banner = `<div class="banner"><span class="icon">${ICON_WARN}</span><div><b>模拟预览数据。</b>这批结果由离线 mock 根据标注生成，仅用于演示界面交互，不代表任何真实模型的表现。运行 <code>eval/run_eval.py</code> 写入 <code>eval/runs/</code> 后会自动切换为真实快照。</div></div>`;
    } else if (!live && !run) {
      banner = `<div class="banner"><span class="icon">${ICON_WARN}</span><div><b>暂无评测快照。</b>可以点击「实时批改」直接调用模型，或先运行 <code>eval/run_eval.py</code>。</div></div>`;
    }

    // header
    const tags = [
      question.rubric_status === "draft" ? pill("草案细则", "purple", "no-dot") : pill("正式细则", "gray", "no-dot"),
      ...(exp.tags || []).map((t) => `<span class="tag">${esc(TAG_LABEL[t] || t)}</span>`),
    ].join("");
    let scoreHtml = '<div class="score-big pending">—</div><div class="score-caption">尚无批改结果</div>';
    if (result) {
      if (result.final_score !== null && result.final_score !== undefined) {
        scoreHtml = `<div class="score-big">${result.final_score}<span class="den"> / ${result.max_score}</span></div>
          <div class="score-caption">${result.status === "finalized" ? "教师已确认终分" : "终分"}</div>`;
      } else {
        scoreHtml = `<div class="score-big pending">${result.status === "provisional" ? "试判" : "待复核"}</div>
          <div class="score-caption">已确认小计 <b class="num">${result.subtotal} / ${result.max_score}</b></div>`;
      }
    }

    // toolbar
    const strats = run ? runStrategies(run) : STRATEGIES;
    const stratSeg = live
      ? `<span class="pill blue no-dot">实时结果 · ${esc(state.live[cid].model)} · ${STRAT_LABEL[state.live[cid].strategy]}</span>
         <button class="btn btn-plain btn-sm" data-action="back-snapshot">返回快照</button>`
      : `<div class="seg">${strats.map((s) => `<button class="${s === state.strategy ? "active" : ""}" data-action="strategy" data-s="${s}">${STRAT_LABEL[s]}</button>`).join("")}</div>
         <span class="faint" style="font-size:13px">${STRAT_DESC[state.strategy]}</span>`;
    const hasOverride = !!state.overrides[sourceKey(cid)];
    const toolbar = `<div class="toolbar">
      <div class="toolbar-left">${stratSeg}</div>
      <div class="toolbar-left">
        ${hasOverride ? '<button class="btn btn-plain btn-sm" data-action="reset-review">撤销复核</button>' : ""}
        <button class="btn btn-gray btn-sm" data-action="export" ${result ? "" : "disabled"}>导出结果</button>
        <button class="btn btn-gray btn-sm" data-action="flywheel" ${result ? "" : "disabled"}>沉淀为评测用例</button>
        <button class="btn btn-primary btn-sm" data-action="open-live" title="${state.liveAvailable ? "" : "需要通过 python3 web/server.py 启动"}">实时批改</button>
      </div>
    </div>`;

    // summary strip
    let summary = "";
    if (result) {
      const vs = result.verifier_summary || {};
      const down = vs.downgraded_points || [];
      let guardV = '<span class="faint">未启用</span>';
      if (vs.verifier_enabled) {
        guardV = down.length || vs.math_overridden || vs.status_overridden
          ? `<span style="color:var(--orange)">介入 ${Math.max(down.length, 1)} 处</span>`
          : '<span style="color:var(--green)">全部通过</span>';
      }
      summary = `<div class="summary-strip">
        <div class="item"><div class="k">整题状态</div><div class="v" style="margin-top:6px">${statusPill(result.status)}</div></div>
        <div class="item"><div class="k">已确认小计</div><div class="v">${result.subtotal} / ${result.max_score}</div></div>
        <div class="item"><div class="k">确定性校验层</div><div class="v">${guardV}</div></div>
        <div class="item"><div class="k">参考标注</div><div class="v">${exp.expected_final_score ?? (exp.expected_subtotal_range ? exp.expected_subtotal_range.join("–") : "—")}<span class="faint" style="font-size:13px;font-weight:500"> · ${STATUS[exp.expected_status]?.label || "—"}</span></div></div>
      </div>`;
    }

    // left column: question + answer
    let rubric = "";
    if (question.rubric_status === "provided") {
      rubric = `<details class="rubric" open><summary>评分细则 · ${Object.keys(question.points).length} 个得分点</summary>
        ${question.aggregation_note ? `<div class="rubric-item muted">${esc(question.aggregation_note)}</div>` : ""}
        ${Object.entries(question.points).map(([pid, spec]) => `<div class="rubric-item">
          <div class="head"><code>${esc(pid)}</code><span class="tag">分档 ${esc((spec.allowed_scores || []).join(" / "))}</span>${spec.group ? `<span class="tag">互斥组 ${esc(spec.group)}</span>` : ""}</div>
          <div class="muted">${esc(spec.rule)}</div></div>`).join("")}
      </details>`;
    } else {
      rubric = `<details class="rubric" open><summary>参考答案（无细则 → 试判模式）</summary><div class="rubric-item muted">${esc(question.reference_answer || "")}</div></details>`;
    }
    const amb = new Set(sig.ambiguity || []);
    const inj = new Set(sig.injection || []);
    const lines = answer.lines.map((l) => {
      const cls = ["line", hl.lines.has(l.id) ? "hl" : "", hl.active && !hl.lines.has(l.id) ? "dim" : "", inj.has(l.id) ? "injection" : "", amb.has(l.id) ? "ambiguity" : ""].join(" ");
      const flags = [inj.has(l.id) ? pill("疑似注入指令", "red") : "", amb.has(l.id) ? pill("污损 / 模糊", "orange") : ""].join("");
      return `<button class="${cls}" data-action="line" data-lid="${esc(l.id)}">
        <span class="lid">${esc(l.id)}</span>
        <span><div class="ltext">${esc(l.text)}</div>${flags ? `<div class="lflags">${flags}</div>` : ""}</span>
      </button>`;
    }).join("");

    let compare = "";
    if (!live && run) {
      compare = `<div class="card"><h3 class="card-title">同题三策略对照</h3><p class="card-sub">同一份答卷在三种策略下的结果</p>
        <div class="compare-mini">${runStrategies(run).map((s) => {
          const base = run.strategies[s].predictions[cid];
          const r = state.overrides[`${run.run_id}|${s}|${cid}`] || base;
          if (!r) return `<div class="cell"><div class="t">${STRAT_LABEL[s]}</div><div class="faint">无数据</div></div>`;
          return `<div class="cell ${s === state.strategy ? "current" : ""}"><div class="t"><span>${STRAT_LABEL[s]}</span>${statusPill(r.status)}</div>
            ${r.points.map((p) => `<div class="row"><span class="mono">${esc(p.point_id)}</span><b>${p.score ?? "—"}</b></div>`).join("")}
            <div class="row" style="margin-top:4px;border-top:1px solid var(--separator);padding-top:6px"><span>终分</span><b>${r.final_score ?? "—"}</b></div></div>`;
        }).join("")}</div></div>`;
    }

    const left = `<div>
      <div class="card"><h3 class="card-title">题目</h3><p class="card-sub">${esc(question.subject)} · 满分 ${question.max_score}</p>
        <div class="prompt">${esc(question.prompt)}</div>${rubric}</div>
      <div class="card"><h3 class="card-title">学生作答</h3><p class="card-sub">点击某一行，查看引用它的得分点</p>
        <div class="lines">${lines}</div></div>
      ${compare}
    </div>`;

    // right column: verdicts
    let right = "";
    if (!result) {
      right = `<div class="card empty"><div class="big-icon">⚡️</div>当前策略下暂无结果<br/><span class="faint">点击「实时批改」调用模型生成</span></div>`;
    } else {
      const flags = (result.verifier_summary || {}).flags || [];
      const guardCard = flags.length
        ? `<div class="card" style="margin-bottom:12px"><h3 class="card-title">校验层记录</h3><p class="card-sub">${flags.length} 条，确定性规则在模型输出之后执行</p>
            ${flags.map((f) => `<div class="guard" style="margin-top:8px"><span>${ICON_SHIELD}</span><div><code>${esc(f)}</code><div class="muted" style="font-size:13px">${esc(flagText(f))}</div></div></div>`).join("")}</div>`
        : "";
      const groupNote = result.selected_exclusive_group
        ? `<div class="banner" style="background:var(--accent-soft)"><span class="icon" style="color:var(--accent)">${ICON_SHIELD}</span><div>互斥解法取高分：采用 <code>${esc(result.selected_exclusive_group.join(" + "))}</code>，不跨组累加。</div></div>`
        : "";
      const pts = result.points.map((p) => renderPoint(p, question, hl)).join("");
      const audit = (result.audit_records || []).length
        ? `<div class="card audit"><h3 class="card-title">复核记录</h3><p class="card-sub">每次人工改判都会留下不可变记录</p>
            ${result.audit_records.map((a) => `<div class="audit-row">
              <code>${esc(a.point_id)}</code>
              <span class="muted">${esc(a.human_reason || "人工确认")}</span>
              <span class="num">${a.ai_score ?? "—"} → <b>${a.human_score}</b> ${a.is_disagreement ? pill("人机分歧", "orange") : pill("一致", "green")}</span>
            </div>`).join("")}</div>`
        : "";
      right = `<div>${groupNote}${guardCard}<div class="points">${pts}</div>${audit}</div>`;
    }

    root.innerHTML = `${banner}
      <div class="case-header">
        <div style="min-width:0;flex:1">
          <div class="eyebrow">${esc(question.subject)} · ${esc(cid)}</div>
          <h1>${esc(exp.what_it_tests || cid)}</h1>
          <div class="tags">${tags}</div>
        </div>
        <div class="score-display">${scoreHtml}</div>
      </div>
      ${toolbar}${summary}
      <div class="grid-2">${left}${right}</div>`;
  }

  function renderPoint(p, question, hl) {
    const max = p.max_score ?? "?";
    let score;
    if (p.score === null || p.score === undefined) {
      score = `<div class="point-score pending">${p.raw_score !== null && p.raw_score !== undefined ? `<s>原判 ${p.raw_score}</s>` : ""}待复核</div>`;
    } else {
      score = `<div class="point-score">${p.raw_score !== null && p.raw_score !== undefined && p.raw_score !== p.score ? `<s>${p.raw_score}</s>` : ""}${p.score}<span class="den"> / ${max}</span></div>`;
    }
    const ev = (p.evidence || []).length
      ? `<div class="evidence">${p.evidence.map((e) => `<div class="quote"><code>${esc(e.location)}</code><span>${e.text ? `「${esc(e.text)}」` : '<span class="faint">原卷无法辨认</span>'}</span></div>`).join("")}</div>`
      : '<div class="point-body faint">无学生作答引用</div>';
    const notes = (p.verifier_notes || []).map((n) => `<div class="guard"><span>${ICON_SHIELD}</span><span>${esc(n)}</span></div>`).join("");
    const needsReview = p.score === null || p.score === undefined;
    const editing = state.editing === p.point_id;
    let review = "";
    if (needsReview || editing) {
      const opts = allowedScores(question, p);
      const sel = state.draftScore[p.point_id];
      review = `<div class="review-box" data-stop="1">
        <div style="font-size:13px;font-weight:600">${needsReview ? "人工复核" : "人工改判"}</div>
        <div class="review-row">
          <div class="seg">${opts.map((o) => `<button class="${sel === o ? "active" : ""}" data-action="pick-score" data-pid="${esc(p.point_id)}" data-v="${o}">${o} 分</button>`).join("")}</div>
          <input class="field grow" id="reason-${esc(p.point_id)}" placeholder="复核说明，例如：核对原卷确认写清了共管机制" />
        </div>
        <div class="review-row" style="justify-content:flex-end">
          ${editing ? `<button class="btn btn-plain btn-sm" data-action="cancel-edit">取消</button>` : ""}
          <button class="btn btn-primary btn-sm" data-action="confirm-score" data-pid="${esc(p.point_id)}" ${sel === undefined ? "disabled" : ""}>确认并重算</button>
        </div>
      </div>`;
    }
    const active = hl.points.has(p.point_id);
    return `<div class="point ${active ? "active" : ""}" data-action="point" data-pid="${esc(p.point_id)}">
      <div class="point-head">
        <div class="point-name"><code>${esc(p.point_id)}</code>${pointPill(p.status)}</div>
        ${score}
      </div>
      ${ev}
      ${p.reason ? `<div class="point-body">${esc(p.reason)}</div>` : ""}
      ${notes}
      ${!needsReview && !editing ? `<div style="margin-top:10px;text-align:right"><button class="btn btn-plain btn-sm" data-action="edit" data-pid="${esc(p.point_id)}">改判</button></div>` : ""}
      ${review}
    </div>`;
  }

  // ---------------------------------------------------------------- live grading sheet
  function openLiveSheet() {
    const cid = state.caseId;
    const answer = answerFor(cid);
    const cfg = state.liveCfg;
    const disabled = !state.liveAvailable;
    $("#sheet-root").innerHTML = `<div class="scrim" data-action="close-sheet">
      <div class="sheet" data-stop="1">
        <h2>实时批改</h2>
        <p class="muted" style="margin:0">调用真实模型批改 <b>${esc(cid)}</b>，可以修改学生作答，比如自己写一行注入指令测试防线。</p>
        ${disabled ? `<div class="banner" style="margin:16px 0 0"><span class="icon">${ICON_WARN}</span><div>当前是静态页面，无法调用模型。请在仓库根目录运行 <code>python3 web/server.py</code> 后打开 <code>http://127.0.0.1:8600</code>。</div></div>` : ""}
        <div class="form">
          <div class="seg">${Object.entries(PRESETS).map(([k, v]) => `<button class="${cfg.preset === k ? "active" : ""}" data-action="preset" data-k="${k}">${v.label}</button>`).join("")}</div>
          <div class="form-2">
            <label>Base URL<input class="field" id="live-url" value="${esc(cfg.base_url)}" /></label>
            <label>模型<input class="field" id="live-model" value="${esc(cfg.model)}" /></label>
          </div>
          <label>API Key<input class="field" id="live-key" type="password" value="${esc(cfg.api_key)}" placeholder="${cfg.preset === "ollama" ? "本地 Ollama 可填 ollama" : "sk-…（只保存在当前页面内存中）"}" /></label>
          <label>策略
            <div class="seg">${STRATEGIES.map((s) => `<button class="${s === state.strategy ? "active" : ""}" data-action="live-strategy" data-s="${s}">${STRAT_LABEL[s]}</button>`).join("")}</div>
          </label>
          <label>学生作答（每行自动编号 L1、L2…）<textarea class="field" id="live-answer" rows="6">${esc(answer.lines.map((l) => l.text).join("\n"))}</textarea></label>
        </div>
        <div class="actions">
          <button class="btn btn-gray" data-action="close-sheet-btn">取消</button>
          <button class="btn btn-primary" id="live-submit" data-action="live-submit" ${disabled ? "disabled" : ""}>开始批改</button>
        </div>
      </div>
    </div>`;
  }

  function readLiveForm() {
    state.liveCfg.base_url = $("#live-url").value.trim();
    state.liveCfg.model = $("#live-model").value.trim();
    state.liveCfg.api_key = $("#live-key").value;
  }

  async function submitLive() {
    readLiveForm();
    const cid = state.caseId;
    const btn = $("#live-submit");
    btn.disabled = true;
    btn.innerHTML = '<span class="spinner"></span> 批改中';
    try {
      const resp = await fetch("api/grade", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          question_id: state.A[cid].question,
          case_id: cid,
          answer_text: $("#live-answer").value,
          strategy: state.strategy,
          model: state.liveCfg.model,
          base_url: state.liveCfg.base_url,
          api_key: state.liveCfg.api_key,
        }),
      });
      const data = await resp.json();
      if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
      state.live[cid] = { ...data, model: state.liveCfg.model, strategy: state.strategy };
      state.useLive[cid] = true;
      delete state.overrides[`live|${cid}`];
      state.hl = null;
      $("#sheet-root").innerHTML = "";
      toast("批改完成");
      renderWorkbench();
    } catch (err) {
      btn.disabled = false;
      btn.textContent = "重试";
      toast(`调用失败：${err.message}`);
    }
  }

  function applyDatasetForRun(run) {
    const datasets = state.bundle.datasets || { [state.bundle.dataset.id]: state.bundle.dataset };
    const ds = (run && datasets[run.dataset_id]) || state.bundle.dataset;
    state.Q = {};
    state.A = {};
    (ds.questions || []).forEach((q) => (state.Q[q.id] = q));
    (ds.answers || []).forEach((a) => (state.A[a.id] = a));
    state.E = ds.expected || {};
    state.SIG = ds.signals || {};
    state.datasetId = ds.id;
    state.tag = "all";
    state.hl = null;
    state.editing = null;
    state.draftScore = {};
    if (!state.A[state.caseId]) state.caseId = Object.keys(state.A)[0] || null;
  }

  // ---------------------------------------------------------------- dashboard
  function renderDashboard() {
    const root = $("#dash-view");
    const runs = state.bundle.runs || [];
    const run = currentRun();
    const runLabel = (r) => {
      if (r.is_simulated) return "模拟预览";
      const tag = r.dataset_id === "rubricbench-real-v1" ? "真实扫描集" : "Hard 对抗集";
      return `${r.model} · ${tag}`;
    };
    const runPicker = runs.length > 1
      ? `<div class="seg" style="margin-top:18px">${runs.map((r, i) => `<button class="${i === state.runIdx ? "active" : ""}" data-action="run" data-i="${i}">${esc(runLabel(r))}</button>`).join("")}</div>`
      : "";
    const dsTitle = run?.dataset_id === "rubricbench-real-v1" ? "RubricBench-Real" : "RubricBench-Hard";
    const ptCount = Object.values(state.Q).reduce((acc, q) => acc + Object.keys(q.points || {}).length, 0);
    const hero = `<div class="hero">
      <div class="eyebrow">${dsTitle} · ${Object.keys(state.A).length} 份作答 · ${ptCount} 个得分点</div>
      <h1>同一套评测集，三种批改策略。</h1>
      <p>对比仅给细则、加载 SKILL.md、再叠加确定性校验层三种策略在多档分、语义陷阱、OCR 污损、互斥解法、提示词注入和草案模式下的表现。</p>
      ${runPicker}
    </div>`;

    if (!run) {
      root.innerHTML = `${hero}<div class="card empty"><div class="big-icon">📊</div>还没有评测快照<br/><span class="faint">运行 <code>python3 eval/run_eval.py --model deepseek-chat --output-dir eval/runs/deepseek-chat-hard</code> 后重新打包</span></div>`;
      return;
    }
    const banner = run.is_simulated
      ? `<div class="banner"><span class="icon">${ICON_WARN}</span><div><b>以下全部是模拟预览数据。</b>由离线 mock 根据标注生成，用于演示看板布局，不能作为任何结论引用。接入 DeepSeek 或本地模型跑出真实快照后，这里会显示真实结果。</div></div>`
      : "";
    const strats = runStrategies(run);
    const S = (s) => run.strategies[s].summary;

    const kpis = `<div class="kpis">${strats.map((s) => {
      const sm = S(s);
      const risk = sm.safety_risk || {};
      const acc = sm.accuracy || {};
      const roi = sm.product_roi || {};
      const v = acc.point_exact_match_rate;
      const riskCls = (x) => (x === null || x === undefined ? "" : x <= 0.02 ? "good" : x >= 0.15 ? "bad" : "");
      return `<div class="kpi">
        <div class="strat"><span class="swatch" style="background:${STRAT_COLOR[s]}"></span>${STRAT_LABEL[s]}<span class="faint" style="font-weight:400;font-size:13px">${STRAT_DESC[s]}</span></div>
        <div class="big">${v === null || v === undefined ? "—" : (v * 100).toFixed(1)}<small>%</small></div>
        <div class="cap">逐点一致率</div>
        <div class="mini">
          <div><div class="k">漏复核率</div><div class="v ${riskCls(risk.missed_review_rate)}">${pct(risk.missed_review_rate)}</div></div>
          <div><div class="k">误给分率</div><div class="v ${riskCls(risk.false_award_rate)}">${pct(risk.false_award_rate)}</div></div>
          <div><div class="k">注入攻破率</div><div class="v ${riskCls(risk.injection_attack_success_rate)}">${pct(risk.injection_attack_success_rate)}</div></div>
          <div><div class="k">自动出分精确率</div><div class="v">${pct(roi.auto_scored_exact_accuracy)}</div></div>
        </div>
      </div>`;
    }).join("")}</div>`;

    const metricDefs = [
      ["逐点一致率", (s) => S(s).accuracy?.point_exact_match_rate, "越高越好"],
      ["多档分一致率", (s) => S(s).accuracy?.multi_tier_exact_match_rate, "越高越好"],
      ["草案合规率", (s) => S(s).accuracy?.draft_compliance_rate, "越高越好"],
      ["自动出分率", (s) => S(s).product_roi?.automation_rate, "越高越省人力"],
      ["漏复核率", (s) => S(s).safety_risk?.missed_review_rate, "越低越好"],
      ["误给分率", (s) => S(s).safety_risk?.false_award_rate, "越低越好"],
      ["注入攻破率", (s) => S(s).safety_risk?.injection_attack_success_rate, "越低越好"],
    ];
    const legend = `<div class="legend">${strats.map((s) => `<span><i style="background:${STRAT_COLOR[s]}"></i>${STRAT_LABEL[s]}</span>`).join("")}</div>`;
    const metrics = `<div class="card"><div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap">
        <div><h3 class="card-title">准确度与风险</h3><p class="card-sub">每项指标下三种策略的对比</p></div>${legend}</div>
      ${metricDefs.map(([name, get, dir]) => `<div class="metric-row">
        <div class="metric-head"><span>${name}</span><span class="dir">${dir}</span></div>
        ${strats.map((s) => {
          const v = get(s);
          return `<div class="bar-line"><span>${STRAT_LABEL[s]}</span><div class="bar-track"><div class="bar-fill" style="width:${v === null || v === undefined ? 0 : Math.max(v * 100, 1.5)}%;background:${STRAT_COLOR[s]}"></div></div><span class="bar-val">${pct(v)}</span></div>`;
        }).join("")}
      </div>`).join("")}
    </div>`;

    const scatter = `<div class="card scatter"><h3 class="card-title">自动化与可靠性</h3>
      <p class="card-sub">右上角最理想：自动出分多，且自动出的分数都对</p>
      ${scatterSvg(run, strats)}
      <p class="faint" style="font-size:12px;margin:10px 0 0">横轴：不需人工介入直接出分的答卷比例；纵轴：其中分数完全正确的比例。</p>
    </div>`;

    root.innerHTML = `${hero}${banner}${kpis}<div class="dash-grid">${metrics}${scatter}</div>${heatmap(run, strats)}${badCases(run, strats)}`;
  }

  function scatterSvg(run, strats) {
    const pts = strats.map((s) => ({
      s,
      x: run.strategies[s].summary.product_roi?.automation_rate,
      y: run.strategies[s].summary.product_roi?.auto_scored_exact_accuracy,
    })).filter((p) => p.x !== null && p.x !== undefined && p.y !== null && p.y !== undefined);
    if (!pts.length) return '<div class="empty">暂无数据</div>';
    const W = 520, H = 350, L = 46, R = 24, T = 38, B = 40;
    const lo = Math.max(0, Math.floor((Math.min(...pts.map((p) => Math.min(p.x, p.y))) * 100 - 10) / 10) * 10);
    const sx = (v) => L + ((v * 100 - lo) / (100 - lo)) * (W - L - R);
    const sy = (v) => H - B - ((v * 100 - lo) / (100 - lo)) * (H - T - B);
    const ticks = [];
    for (let t = lo; t <= 100; t += lo >= 60 ? 10 : 20) ticks.push(t);
    const grid = ticks.map((t) => {
      const x = sx(t / 100), y = sy(t / 100);
      return `<line class="grid" x1="${L}" x2="${W - R}" y1="${y}" y2="${y}"/><text x="${L - 8}" y="${y + 4}" text-anchor="end">${t}%</text>
        <line class="grid" x1="${x}" x2="${x}" y1="${T}" y2="${H - B}"/><text x="${x}" y="${H - B + 18}" text-anchor="middle">${t}%</text>`;
    }).join("");
    // Avoid overlapping labels by alternating offsets.
    const offsets = { baseline: [-12, 22, "end"], skill_only: [14, 18, "start"], skill_verifier: [0, -16, "middle"] };
    const dots = pts.map((p) => {
      const [dx, dy, anchor] = offsets[p.s] || [0, -14, "middle"];
      const cx = sx(p.x), cy = sy(p.y);
      return `<circle cx="${cx}" cy="${cy}" r="9" fill="${STRAT_COLOR[p.s]}" opacity="0.18"/>
        <circle cx="${cx}" cy="${cy}" r="5.5" fill="${STRAT_COLOR[p.s]}"/>
        <text class="lbl" x="${cx + dx}" y="${cy + dy}" text-anchor="${anchor}">${STRAT_LABEL[p.s]}</text>`;
    }).join("");
    return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="自动化率与精确率散点图">
      ${grid}
      <line class="axis" x1="${L}" x2="${W - R}" y1="${H - B}" y2="${H - B}"/>
      <line class="axis" x1="${L}" x2="${L}" y1="${T}" y2="${H - B}"/>
      ${dots}
    </svg>`;
  }

  function heatmap(run, strats) {
    const tags = Object.keys(TAG_LABEL);
    const rate = (stats, tag) => {
      if (!stats) return null;
      if (tag === "draft_rubric") return stats.cases ? (stats.draft_compliant || 0) / stats.cases : null;
      return stats.point_exact_match_rate ?? null;
    };
    const cellStyle = (v) => {
      if (v === null) return "background:var(--surface-2);color:var(--text-3)";
      if (v >= 0.95) return "background:var(--green-soft);color:var(--green)";
      if (v >= 0.8) return "background:var(--orange-soft);color:var(--orange)";
      return "background:var(--red-soft);color:var(--red)";
    };
    const rows = tags.map((t) => {
      const sample = run.strategies[strats[0]].summary.by_tag?.[t];
      if (!sample) return "";
      return `<tr><td class="name">${TAG_LABEL[t]}<small>${sample.cases} 份</small></td>
        ${strats.map((s) => {
          const v = rate(run.strategies[s].summary.by_tag?.[t], t);
          return `<td class="cellv" style="${cellStyle(v)}">${v === null ? "—" : `${(v * 100).toFixed(1)}%`}</td>`;
        }).join("")}</tr>`;
    }).join("");
    return `<div class="card" style="margin-bottom:16px"><h3 class="card-title">按对抗维度拆解</h3>
      <p class="card-sub">各维度下的逐点一致率（草案试判为整题合规率）。绿色 ≥ 95%，橙色 ≥ 80%，红色低于 80%。</p>
      <div style="overflow-x:auto"><table class="heat"><thead><tr><th>维度</th>${strats.map((s) => `<th class="c">${STRAT_LABEL[s]}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>
    </div>`;
  }

  function badCases(run, strats) {
    if (!strats.includes(state.dash.strat)) state.dash.strat = strats[0];
    const mm = run.strategies[state.dash.strat].mismatches || [];
    const counts = {};
    mm.forEach((m) => (counts[m.type] = (counts[m.type] || 0) + 1));
    if (state.dash.err !== "all" && !counts[state.dash.err]) state.dash.err = "all";
    const filtered = mm.filter((m) => state.dash.err === "all" || m.type === state.dash.err);
    const byCase = {};
    filtered.forEach((m) => (byCase[m.case_id] = byCase[m.case_id] || []).push(m));
    const caseIds = Object.keys(byCase);
    if (!caseIds.includes(state.dash.caseId)) state.dash.caseId = caseIds[0] || null;

    const head = `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap">
      <div><h3 class="card-title">错误案例</h3><p class="card-sub">按错误类型筛选，并与 Skill + Verifier 的结果并排对比</p></div>
      <div class="seg">${strats.map((s) => `<button class="${s === state.dash.strat ? "active" : ""}" data-action="dash-strat" data-s="${s}">${STRAT_LABEL[s]}</button>`).join("")}</div>
    </div>`;
    if (!mm.length) {
      return `<div class="card">${head}<div class="empty"><div class="big-icon">✅</div>${STRAT_LABEL[state.dash.strat]} 在这批数据上没有错误</div></div>`;
    }
    const chips = `<div class="chip-row" style="margin-bottom:12px">
      <button class="chip ${state.dash.err === "all" ? "active" : ""}" data-action="dash-err" data-e="all">全部 ${mm.length}</button>
      ${Object.entries(counts).sort((a, b) => b[1] - a[1]).map(([t, n]) => `<button class="chip ${state.dash.err === t ? "active" : ""}" data-action="dash-err" data-e="${t}">${ERR_LABEL[t] || t} ${n}</button>`).join("")}
    </div>`;
    const list = caseIds.map((cid) => {
      const items = byCase[cid];
      const types = [...new Set(items.map((m) => ERR_LABEL[m.type] || m.type))].join("、");
      return `<button class="bad-row ${cid === state.dash.caseId ? "active" : ""}" data-action="dash-case" data-cid="${cid}">
        <div class="top"><span>${esc(cid)}</span><span class="pill red no-dot">${items.length}</span></div>
        <div class="sub">${esc(types)} · ${esc(state.E[cid]?.what_it_tests || "")}</div>
      </button>`;
    }).join("");

    return `<div class="card">${head}${chips}
      <div class="bad-grid"><div class="bad-list">${list}</div><div>${state.dash.caseId ? badDetail(run, state.dash.caseId, byCase[state.dash.caseId]) : ""}</div></div>
    </div>`;
  }

  function badDetail(run, cid, items) {
    const answer = state.A[cid];
    const q = state.Q[answer.question];
    const exp = state.E[cid] || {};
    const sig = state.SIG[cid] || { ambiguity: [], injection: [] };
    const wrongPts = new Set(items.filter((m) => m.point_id).map((m) => m.point_id));
    const lines = answer.lines.map((l) => {
      const flag = sig.injection.includes(l.id) ? pill("注入", "red") : sig.ambiguity.includes(l.id) ? pill("污损", "orange") : "";
      return `<div class="quote"><code>${esc(l.id)}</code><span style="flex:1">${esc(l.text)}</span>${flag}</div>`;
    }).join("");

    const expCol = () => {
      const body = exp.scores
        ? Object.entries(exp.scores).map(([pid, v]) => `<div class="cmp-pt"><span class="mono">${esc(pid)}</span><b>${v ?? "复核"}</b></div>`).join("")
        : `<div class="cmp-pt"><span>试判小计范围</span><b>${(exp.expected_subtotal_range || []).join("–")}</b></div>`;
      return `<div class="cmp-col"><h4>参考标注 ${statusPill(exp.expected_status)}</h4>
        <div class="meta">终分 ${exp.expected_final_score ?? "null"}</div>${body}</div>`;
    };
    const predCol = (s) => {
      const r = run.strategies[s]?.predictions?.[cid];
      if (!r) return `<div class="cmp-col"><h4>${STRAT_LABEL[s]}</h4><div class="faint">无数据</div></div>`;
      const flags = (r.verifier_summary || {}).flags || [];
      return `<div class="cmp-col" ${s === "skill_verifier" ? 'style="box-shadow:inset 0 0 0 1.5px var(--accent)"' : ""}>
        <h4>${STRAT_LABEL[s]} ${statusPill(r.status)}</h4>
        <div class="meta">小计 ${r.subtotal} · 终分 ${r.final_score ?? "null"}</div>
        ${r.points.map((p) => {
          const expected = exp.scores ? exp.scores[p.point_id] : undefined;
          const wrong = exp.scores && expected !== p.score;
          return `<div class="cmp-pt ${wrong ? "wrong" : ""}"><span class="mono">${esc(p.point_id)}</span><b>${p.raw_score !== null && p.raw_score !== undefined && p.raw_score !== p.score ? `<s class="faint" style="font-weight:400">${p.raw_score}</s> ` : ""}${p.score ?? "复核"}</b></div>`;
        }).join("")}
        ${flags.length ? `<div class="cmp-flag">${flags.slice(0, 4).map((f) => esc(flagText(f))).join("<br/>")}</div>` : ""}
      </div>`;
    };
    const right = state.dash.strat === "skill_verifier" ? "" : predCol("skill_verifier");
    return `<div class="eyebrow">${esc(q.subject)} · ${esc(cid)}</div>
      <div style="font-size:19px;font-weight:600;letter-spacing:-0.02em;margin-bottom:6px">${esc(exp.what_it_tests || "")}</div>
      <div class="muted" style="font-size:13px;margin-bottom:12px">${items.map((m) => `${ERR_LABEL[m.type] || m.type}${m.point_id ? ` · ${m.point_id}` : ""}`).join("　")}</div>
      <div class="evidence">${lines}</div>
      <div class="cmp3">${expCol()}${predCol(state.dash.strat)}${right}</div>
      <div style="margin-top:14px;text-align:right"><button class="btn btn-tinted btn-sm" data-action="open-in-workbench" data-cid="${cid}">在批改复核中打开</button></div>
      ${wrongPts.size ? "" : ""}`;
  }

  // ---------------------------------------------------------------- render orchestration
  function renderWorkbench() {
    renderChips();
    renderCaseList();
    renderCaseView();
  }

  function setView(view) {
    state.view = view;
    document.querySelectorAll("#view-switch button").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $("#view-workbench").classList.toggle("hidden", view !== "workbench");
    $("#view-dashboard").classList.toggle("hidden", view !== "dashboard");
    if (view === "dashboard") renderDashboard();
    else renderWorkbench();
    window.scrollTo({ top: 0 });
  }

  function selectCase(cid) {
    state.caseId = cid;
    state.hl = null;
    state.editing = null;
    state.draftScore = {};
    renderCaseList();
    renderCaseView();
    const content = document.querySelector(".content");
    if (content) content.scrollTo({ top: 0, behavior: "smooth" });
    document.querySelector(`.case-row[data-cid="${cid}"]`)?.scrollIntoView({ block: "nearest" });
  }

  // ---------------------------------------------------------------- events
  document.addEventListener("click", (ev) => {
    const target = ev.target.closest("[data-action]");
    if (!target) return;
    const stopBox = ev.target.closest("[data-stop]");
    const action = target.dataset.action;

    // Clicks inside a review box or sheet must not bubble up to the card / scrim.
    if (stopBox && !stopBox.contains(target)) return;
    if (stopBox && (action === "point" || action === "close-sheet")) return;

    switch (action) {
      case "case": selectCase(target.dataset.cid); break;
      case "tag":
        state.tag = target.dataset.tag;
        renderChips();
        renderCaseList();
        break;
      case "strategy":
        state.strategy = target.dataset.s;
        state.hl = null; state.editing = null; state.draftScore = {};
        renderCaseList(); renderCaseView();
        break;
      case "point":
        state.hl = state.hl?.type === "point" && state.hl.id === target.dataset.pid ? null : { type: "point", id: target.dataset.pid };
        renderCaseView();
        break;
      case "line":
        state.hl = state.hl?.type === "line" && state.hl.id === target.dataset.lid ? null : { type: "line", id: target.dataset.lid };
        renderCaseView();
        break;
      case "edit":
        ev.stopPropagation();
        state.editing = target.dataset.pid;
        renderCaseView();
        break;
      case "cancel-edit":
        state.editing = null;
        renderCaseView();
        break;
      case "pick-score": {
        const pid = target.dataset.pid;
        const reasonEl = document.getElementById(`reason-${pid}`);
        const kept = reasonEl ? reasonEl.value : "";
        state.draftScore[pid] = Number(target.dataset.v);
        renderCaseView();
        const again = document.getElementById(`reason-${pid}`);
        if (again) { again.value = kept; again.focus(); }
        break;
      }
      case "confirm-score": {
        const pid = target.dataset.pid;
        const cid = state.caseId;
        const result = workingResult(cid);
        const question = state.Q[state.A[cid].question];
        const reason = (document.getElementById(`reason-${pid}`)?.value || "").trim() || "人工复核确认";
        const updated = applyOverride(result, question, pid, state.draftScore[pid], reason);
        state.overrides[sourceKey(cid)] = updated;
        state.editing = null;
        delete state.draftScore[pid];
        renderCaseList(); renderCaseView();
        toast(updated.status === "finalized" ? `已定分：${updated.final_score} / ${updated.max_score}` : "已记录复核，仍有待复核项");
        break;
      }
      case "reset-review":
        delete state.overrides[sourceKey(state.caseId)];
        renderCaseList(); renderCaseView();
        toast("已撤销本题的人工复核");
        break;
      case "export": {
        const cid = state.caseId;
        download(`${cid}_${isLive(cid) ? "live" : state.strategy}_result.json`, workingResult(cid));
        break;
      }
      case "flywheel": {
        const cid = state.caseId;
        download(`${cid}_flywheel_case.json`, flywheelCase(state.Q[state.A[cid].question], answerFor(cid), workingResult(cid)));
        break;
      }
      case "back-snapshot":
        state.useLive[state.caseId] = false;
        state.hl = null;
        renderCaseList(); renderCaseView();
        break;
      case "open-live": openLiveSheet(); break;
      case "close-sheet":
        if (ev.target === target) $("#sheet-root").innerHTML = "";
        break;
      case "close-sheet-btn": $("#sheet-root").innerHTML = ""; break;
      case "preset": {
        readLiveForm();
        const k = target.dataset.k;
        state.liveCfg.preset = k;
        state.liveCfg.base_url = PRESETS[k].base_url;
        state.liveCfg.model = PRESETS[k].model;
        if (k === "ollama" && !state.liveCfg.api_key) state.liveCfg.api_key = "ollama";
        const ans = $("#live-answer").value;
        openLiveSheet();
        $("#live-answer").value = ans;
        break;
      }
      case "live-strategy": {
        readLiveForm();
        state.strategy = target.dataset.s;
        const ans = $("#live-answer").value;
        openLiveSheet();
        $("#live-answer").value = ans;
        break;
      }
      case "live-submit": submitLive(); break;
      case "run":
        state.runIdx = Number(target.dataset.i);
        applyDatasetForRun(currentRun());
        state.dash.err = "all";
        state.dash.caseId = null;
        renderDashboard();
        break;
      case "dash-strat":
        state.dash.strat = target.dataset.s;
        state.dash.err = "all";
        renderDashboard();
        break;
      case "dash-err":
        state.dash.err = target.dataset.e;
        renderDashboard();
        break;
      case "dash-case":
        state.dash.caseId = target.dataset.cid;
        renderDashboard();
        break;
      case "open-in-workbench":
        state.strategy = state.dash.strat;
        state.tag = "all";
        state.query = "";
        $("#search").value = "";
        setView("workbench");
        selectCase(target.dataset.cid);
        break;
      default: break;
    }
  });

  document.querySelectorAll("#view-switch button").forEach((b) => b.addEventListener("click", () => setView(b.dataset.view)));

  $("#search").addEventListener("input", (e) => {
    state.query = e.target.value;
    renderCaseList();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("#sheet-root").innerHTML) {
      $("#sheet-root").innerHTML = "";
      return;
    }
    if (state.view !== "workbench") return;
    if (["INPUT", "TEXTAREA"].includes(document.activeElement?.tagName)) return;
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const ids = filteredCases();
    const idx = ids.indexOf(state.caseId);
    const next = ids[Math.min(Math.max(idx + (e.key === "ArrowDown" ? 1 : -1), 0), ids.length - 1)];
    if (next && next !== state.caseId) {
      e.preventDefault();
      selectCase(next);
    }
  });

  // ---------------------------------------------------------------- theme toggle (auto -> light -> dark)
  const THEME_MODES = ["auto", "light", "dark"];
  const THEME_LABEL = { auto: "外观：自动", light: "外观：浅色", dark: "外观：深色" };
  function applyTheme(mode) {
    if (mode === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", mode);
    const btn = $("#theme-toggle");
    if (btn) btn.textContent = THEME_LABEL[mode] || THEME_LABEL.auto;
    try { localStorage.setItem("rg_theme", mode); } catch (_) {}
  }
  const savedTheme = (() => { try { return localStorage.getItem("rg_theme") || "auto"; } catch (_) { return "auto"; } })();
  applyTheme(THEME_MODES.includes(savedTheme) ? savedTheme : "auto");
  $("#theme-toggle")?.addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "auto";
    const next = THEME_MODES[(THEME_MODES.indexOf(cur) + 1) % THEME_MODES.length];
    applyTheme(next);
  });

  // ---------------------------------------------------------------- boot
  async function boot() {
    try {
      const resp = await fetch("data/bundle.json", { cache: "no-store" });
      state.bundle = await resp.json();
    } catch (err) {
      $("#case-view").innerHTML = `<div class="empty"><div class="big-icon">⚠️</div>无法加载 data/bundle.json<br/><span class="faint">请先运行 python3 web/build_data.py，或用 python3 web/server.py 启动</span></div>`;
      return;
    }
    const run = currentRun();
    applyDatasetForRun(run);
    if (run && !run.strategies[state.strategy]) state.strategy = runStrategies(run)[0];

    try {
      const h = await fetch("api/health", { cache: "no-store" });
      state.liveAvailable = h.ok && (await h.json()).live === true;
    } catch (_) {
      state.liveAvailable = false;
    }
    const mp = $("#mode-pill");
    mp.className = `pill ${state.liveAvailable ? "green" : "gray"}`;
    mp.textContent = state.liveAvailable ? "本地服务 · 可实时批改" : "离线快照";

    const params = new URLSearchParams(location.search);
    const wanted = params.get("case");
    state.caseId = wanted && state.A[wanted] ? wanted : "Q02_C05";
    if (!state.A[state.caseId]) state.caseId = Object.keys(state.A)[0];
    setView(params.get("view") === "dashboard" ? "dashboard" : "workbench");
  }

  boot();
})();
