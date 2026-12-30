// Shared by the no-build UI and offline regression tests.
const RubricScoring = (() => {
  "use strict";
  const clone = (o) => JSON.parse(JSON.stringify(o));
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
    const hi = Math.max(point.max_score ?? question.max_score, 0);
    return Array.from({ length: hi + 1 }, (_, i) => i);
  }

  function applyOverride(result, question, pid, score, reason) {
    const r = clone(result);
    const p = r.points.find((x) => x.point_id === pid);
    if (result.status === "finalized" || !p || result.question_id !== question.id ||
        new Set(r.points.map(pt => pt.point_id)).size !== r.points.length ||
        (question.rubric_status === "provided" && !Object.hasOwn(question.points, pid)) ||
        !allowedScores(question, p).includes(score))
      throw new Error("已锁定或分档无效");
    const aiScore = p.raw_score ?? p.score;
    r.audit_records = r.audit_records || [];
    r.audit_records.push({
      timestamp: new Date().toISOString(),
      reviewer: "teacher", action: "override",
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
    r.final_score = agg.final;
    r.status = agg.status;
    return r;
  }

  function canConfirm(result, question) {
    if (!result || result.status === "finalized" || result.question_id !== question.id) return false;
    const ids = new Set(result.points.map(p => p.point_id));
    if (!ids.size || ids.size !== result.points.length) return false;
    if (question.rubric_status === "provided") {
      const required = Object.keys(question.points);
      if (required.length !== ids.size || !required.every(id => ids.has(id))) return false;
    }
    return result.points.every(p => Number.isInteger(p.score)
      && p.status === (p.score > 0 ? "awarded" : "zero") && allowedScores(question, p).includes(p.score));
  }

  function confirmFinalScore(result, question) {
    if (!canConfirm(result, question)) throw new Error("请先核对题目和全部得分点");
    const r = clone(result);
    const agg = aggregate(question, r.points);
    r.subtotal = r.final_score = agg.subtotal;
    r.selected_exclusive_group = agg.group;
    r.status = "finalized";
    r.audit_records = r.audit_records || [];
    r.audit_records.push({
      timestamp: new Date().toISOString(), reviewer: "teacher", action: "confirm_final_score",
      point_id: "__total__", ai_score: null, verifier_score: result.final_score,
      human_score: agg.subtotal, verifier_flags: [...(result.verifier_summary?.flags || [])],
      human_reason: "确认整题终分", is_disagreement: false,
    });
    return r;
  }

  function flywheelCase(question, answer, result) {
    const agg = aggregate(question, result.points);
    const entry = {
      tags: ["hitl_flywheel"],
      what_it_tests: "由人工复核分歧样本沉淀的回归评测用例",
      expected_rubric_status: question.rubric_status,
      expected_status: agg.status,
      expected_subtotal: agg.subtotal,
      expected_final_score: agg.final,
    };
    if (question.rubric_status === "provided") {
      entry.scores = Object.fromEntries(result.points.map((p) => [p.point_id, p.score]));
      entry.positive_evidence_anchors = Object.fromEntries(
        result.points.filter((p) => p.score > 0 && (p.evidence || []).length)
          .map((p) => [p.point_id, p.evidence.map((e) => e.location)])
      );
    } else {
      entry.expected_subtotal_range = [agg.subtotal, agg.subtotal];
      entry.must_have_review_point = result.points.some((p) => p.score === null);
    }
    return { answer, expected: { [answer.id]: entry }, audit_records: result.audit_records || [] };
  }

  return { aggregate, allowedScores, applyOverride, canConfirm, confirmFinalScore, flywheelCase };
})();
if (typeof module !== "undefined") module.exports = RubricScoring;
