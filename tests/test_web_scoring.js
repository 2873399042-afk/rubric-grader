// Run with node tests/test_web_scoring.js
const assert = require("node:assert/strict");
const { aggregate, applyOverride, canConfirm, confirmFinalScore, flywheelCase } = require("../web/scoring.js");

for (const dataset of ["hard_adversarial", "real_scans", "real_scans_v1_1", "tier_boundaries"]) {
  const { questions, answers } = require(`../eval/datasets/${dataset}/inputs.json`);
  const { cases } = require(`../eval/datasets/${dataset}/expected.json`);
  for (const a of answers) {
    const q = questions.find(x => x.id === a.question);
    const exp = cases[a.id];
    if (!exp.scores) continue;
    const points = Object.entries(exp.scores).map(([point_id, score]) => ({
      point_id, score, status: score === null ? "review" : score ? "awarded" : "zero",
    }));
    const result = { question_id: q.id, points, subtotal: -1, final_score: -1 };
    const out = flywheelCase(q, a, result).expected[a.id];
    for (const field of ["expected_status", "expected_subtotal", "expected_final_score"]) {
      assert.equal(out[field], exp[field], `${dataset} ${a.id} ${field}`);
    }
    assert.equal(canConfirm(result, q), points.every(p => p.score !== null));
  }
}
const q = {id: "sample", rubric_status: "draft", max_score: 2};
const result = {question_id: q.id, points: [{point_id: "a", score: null, max_score: 2}]};
assert.throws(() => confirmFinalScore(result, q));
const revised = applyOverride(result, q, "a", 1, "核对原卷");
assert.equal(result.points[0].score, null);
assert.equal(revised.status, "provisional");
assert.equal(revised.final_score, null);
const fixed = confirmFinalScore(revised, q);
assert.equal(fixed.status, "finalized");
assert.equal(fixed.final_score, 1);
assert.equal(fixed.audit_records[1].action, "confirm_final_score");
assert.throws(() => applyOverride(fixed, q, "a", 2, "again"));
assert.equal(flywheelCase(q, {id: "x"}, fixed).expected.x.expected_final_score, null);
assert.equal(aggregate(q, fixed.points).status, "provisional");
console.log("Web scoring, explicit confirmation and exports passed");
