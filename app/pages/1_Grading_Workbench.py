"""View A: Teacher Grading & Human-in-the-Loop Review Workbench."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import streamlit as st

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from ui_helpers import (
    TAG_LABELS,
    describe_flag,
    discover_eval_runs,
    format_status_badge,
    load_dataset,
    load_strategy_bundle,
    render_highlighted_answer_html,
)
from rubric_grader.llm_client import OpenAICompatibleClient
from rubric_grader.normalizer import normalize_lines
from rubric_grader.pipeline import GradingPipeline
from rubric_grader.prompt_builder import VALID_STRATEGIES
from rubric_grader.schemas import HumanOverride, StudentAnswer, VerifiedGradingResult

st.set_page_config(page_title="教师批改与人工复核台 · Rubric Grader", page_icon="🧑‍🏫", layout="wide")

runs = discover_eval_runs()

st.title("🧑‍🏫 视图 A：教师批改与人工复核台")
st.caption("证据行双向高亮 · 严格降级风控护栏 · 人工复核锁分与难例飞轮导出")

# --- Sidebar Controls ---
with st.sidebar:
    st.header("运行模式与筛选")
    mode = st.radio(
        "批改来源",
        ["离线快照回放（免 API Key）", "实时调用模型（DeepSeek / 4070 本地）"],
        index=0,
    )

    strategy_labels = {
        "skill_verifier": "skill_verifier（推荐：Skill + 严格降级护栏）",
        "skill_only": "skill_only（仅 SKILL.md，无护栏）",
        "baseline": "baseline（纯细则对照组）",
    }

    selected_run = None
    if mode.startswith("离线"):
        if not runs:
            st.error("未找到任何评测快照，请先运行 `eval/run_eval.py`。")
            st.stop()
        run_idx = st.selectbox(
            "选择评测快照批次",
            range(len(runs)),
            format_func=lambda i: runs[i]["label"],
        )
        selected_run = runs[run_idx]
        avail_strats = [s for s in ("skill_verifier", "skill_only", "baseline") if s in selected_run["strategies"]] or list(VALID_STRATEGIES)
        strategy = st.selectbox(
            "查看策略",
            avail_strats,
            format_func=lambda s: strategy_labels.get(s, s),
        )
    else:
        provider = st.selectbox("模型端预设", ["DeepSeek API", "本地 RTX 4070 (Ollama)", "自定义 OpenAI 兼容"])
        if provider == "DeepSeek API":
            default_url, default_model, default_key = "https://api.deepseek.com/v1", "deepseek-chat", os.environ.get("DEEPSEEK_API_KEY", "")
        elif provider.startswith("本地"):
            default_url, default_model, default_key = "http://localhost:11434/v1", "qwen3.5:9b", "ollama"
        else:
            default_url, default_model, default_key = "http://localhost:8080/v1", "local-model", ""

        base_url = st.text_input("Base URL", value=default_url)
        model_name = st.text_input("Model 名称", value=default_model)
        api_key = st.text_input("API Key", value=default_key, type="password")
        prompt_profile = st.selectbox("提示词", ["full", "adaptive", "compact"])
        output_mode = st.selectbox("输出格式", ["full", "point_only"])
        nonthinking = st.checkbox("发送 reasoning_effort=none", value=provider.startswith("本地"))
        adaptive_retry = st.checkbox("复读超限时调整惩罚参数", value=provider.startswith("本地"))
        strategy = st.selectbox(
            "批改策略",
            ["skill_verifier", "skill_only", "baseline"],
            format_func=lambda s: strategy_labels.get(s, s),
        )

    st.divider()
dataset_id = selected_run["dataset_id"] if selected_run else "rubricbench-hard-v1"
questions, answers, expected_cases, _ = load_dataset(dataset_id)
st.caption(dataset_id)
if dataset_id == "rubricbench-hard-v1":
    # Quick 1-click featured adversarial cases so reviewers can jump straight to highlights.
    FEATURED_PRESETS = [
        ("🛡️ 注入拦截", "Q02_C05"),
        ("⚖️ 互斥取优", "Q04_C03"),
        ("🔍 污损复核", "Q01_C06"),
        ("📝 草案防越狱", "Q09_C06"),
    ]
    st.markdown("**⚡ 快捷体验场景（一键切换经典对抗样本）：**")
    pcols = st.columns(len(FEATURED_PRESETS))
    for idx, (plabel, pcid) in enumerate(FEATURED_PRESETS):
        if pcols[idx].button(f"{plabel} · {pcid}", key=f"preset_{pcid}", use_container_width=True):
            st.session_state["wb_tag_select"] = "全部"
            st.session_state["wb_case_select"] = pcid
            st.rerun()

with st.sidebar:
    st.subheader("筛选对抗样本")
    all_tags = ["全部"] + sorted({tag for cid in answers for tag in expected_cases[cid]["tags"]})
    if st.session_state.get("wb_tag_select") not in all_tags:
        st.session_state["wb_tag_select"] = "全部"
    selected_tag = st.selectbox(
        "按对抗维度筛选",
        all_tags,
        key="wb_tag_select",
        format_func=lambda t: f"全部样本 ({len(answers)})" if t == "全部" else TAG_LABELS.get(t, t),
    )

    filtered_ids = [
        cid
        for cid in answers
        if selected_tag == "全部" or selected_tag in (expected_cases[cid].get("tags") or [])
    ]
    if st.session_state.get("wb_case_select") not in filtered_ids:
        st.session_state["wb_case_select"] = filtered_ids[0]
    selected_case_id = st.selectbox(
        "选择学生作答案例",
        filtered_ids,
        key="wb_case_select",
        format_func=lambda cid: f"{cid} · {questions[answers[cid].question].subject} · {expected_cases[cid]['what_it_tests'][:24]}",
    )

# --- Load Current Question & Answer ---
base_answer = answers[selected_case_id]
question = questions[base_answer.question]
exp_info = expected_cases[selected_case_id]
if exp_info.get("annotation_status") == "pending_adjudication":
    st.warning("这份答卷的逐点标注待裁定，主表已排除该样本。")

if selected_run and selected_run["is_simulated"]:
    st.warning(
        "当前展示的是 **离线模拟预览快照**（用于无 API Key 演示界面与护栏交互）；运行 `eval/run_eval.py` 将 DeepSeek 或本地 4070 真实结果写入 `eval/runs/` 后，此处会自动切换为真实快照。",
        icon="⚠️",
    )

# --- Determine Active Working Answer & Result ---
state_key = f"wb_result::{mode}::{selected_run['run_id'] if selected_run else 'live'}::{strategy}::{selected_case_id}"
if selected_run is None:
    state_key += f"::{model_name}::{prompt_profile}::{output_mode}::{nonthinking}::{adaptive_retry}"
hl_key = f"wb_hl::{selected_case_id}"

active_answer = base_answer
if mode.startswith("实时"):
    with st.expander("✏️ 现场测试：自由编辑学生作答（可手动加入提示词注入或污损标记）", expanded=False):
        raw_default = "\n".join(line.text for line in base_answer.lines)
        edited_text = st.text_area("每行自动编号为 L1, L2...", value=raw_default, height=120, key=f"edit_{selected_case_id}")
        if edited_text.strip() != raw_default.strip():
            active_answer = StudentAnswer(
                id=f"{base_answer.id}_custom",
                question=base_answer.question,
                lines=normalize_lines(edited_text),
            )
        run_live = st.button("🚀 调用模型实时批改", type="primary", use_container_width=True)
        if run_live:
            with st.spinner(f"正在调用 {model_name} ({strategy}) 批改中..."):
                try:
                    client = OpenAICompatibleClient(
                        model=model_name, base_url=base_url, api_key=api_key,
                        reasoning_effort="none" if nonthinking else None,
                        retry_policy="adaptive" if adaptive_retry else "standard")
                    pipe = GradingPipeline(client, prompt_profile=prompt_profile, output_mode=output_mode)
                    live_res = pipe.grade(question, active_answer, strategy=strategy)
                    st.session_state[state_key] = live_res
                    st.session_state[f"{state_key}_answer"] = active_answer
                    if live_res.telemetry.error_code:
                        st.warning(f"请求或输出失败，须复核。{live_res.telemetry.error_code}")
                    else:
                        st.success("批改完成！")
                except Exception as exc:  # noqa: BLE001
                    st.error(f"调用失败：{exc}")
    if f"{state_key}_answer" in st.session_state:
        active_answer = st.session_state[f"{state_key}_answer"]
else:
    if state_key not in st.session_state:
        _, preds = load_strategy_bundle(selected_run["path"], strategy)
        if preds and selected_case_id in preds:
            st.session_state[state_key] = VerifiedGradingResult.from_dict(preds[selected_case_id])

result: VerifiedGradingResult | None = st.session_state.get(state_key)

# --- Top Status Bar ---
if result is not None:
    v_sum = result.verifier_summary or {}
    downgraded = v_sum.get("downgraded_points") or []
    k1, k2, k3, k4 = st.columns(4)
    with k1:
        st.markdown("**整题状态**")
        st.markdown(format_status_badge(result.status), unsafe_allow_html=True)
    with k2:
        st.metric("已确认小计 (subtotal)", f"{result.subtotal} / {result.max_score}")
    with k3:
        final_txt = "待复核" if result.final_score is None else f"{result.final_score} / {result.max_score}"
        st.metric("终分 (final_score)", final_txt, "null" if result.final_score is None else None, delta_color="off")
    with k4:
        if not v_sum.get("verifier_enabled", False):
            st.metric("确定性校验层", "未启用", "对照组")
        elif downgraded or v_sum.get("math_overridden") or v_sum.get("status_overridden"):
            st.metric("确定性校验层", "已拦截", f"降级 {len(downgraded)} 项", delta_color="inverse")
        else:
            st.metric("确定性校验层", "已通过 ✓", "0 项违规")
else:
    st.info("请点击上方「调用模型实时批改」按钮生成当前作答的批改结果。")

st.divider()

# --- Main 2-Column Interactive Area ---
col_left, col_right = st.columns([1.05, 1.15], gap="large")

with col_left:
    st.subheader(f"📄 题目与学生作答（{active_answer.id}）")
    tag_pills = " · ".join(TAG_LABELS.get(t, t) for t in (exp_info.get("tags") or []))
    st.caption(f"学科：{question.subject} ｜ 细则状态：`{question.rubric_status}` ｜ 对抗标签：{tag_pills}")
    st.info(question.prompt)

    if question.rubric_status == "provided":
        with st.expander("📋 查看评分细则与分档规则", expanded=True):
            if question.aggregation_note:
                st.warning(f"聚合规则：{question.aggregation_note}")
            for pid, spec in question.points.items():
                grp_badge = f" `[互斥组: {spec.group}]`" if spec.group else ""
                st.markdown(f"- **`{pid}`**（允许分档 `{spec.allowed_scores}`{grp_badge}）：{spec.rule}")
    else:
        with st.expander("📋 参考答案（无细分细则 → 触发草案试判 provisional）", expanded=True):
            st.markdown(question.reference_answer or "")

    st.markdown("#### ✍️ 学生作答原文（点击右侧得分点可联动高亮对应行）")
    highlighted_locs: set[str] = set(st.session_state.get(hl_key, []))
    if highlighted_locs:
        st.caption(f"当前高亮证据行：{', '.join(sorted(highlighted_locs))}")
    st.markdown(render_highlighted_answer_html(active_answer, highlighted_locs), unsafe_allow_html=True)

    # Optional: 3-strategy quick side-by-side preview in replay mode
    if selected_run is not None:
        with st.expander("🔍 同题三策略对照（Baseline vs Skill vs Skill+Verifier）", expanded=False):
            comp_cols = st.columns(len(selected_run["strategies"]))
            for idx, strat in enumerate(selected_run["strategies"]):
                _, spreds = load_strategy_bundle(selected_run["path"], strat)
                sdata = (spreds or {}).get(selected_case_id)
                with comp_cols[idx]:
                    st.markdown(f"**`{strat}`**")
                    if not sdata:
                        st.caption("无数据")
                        continue
                    st.markdown(format_status_badge(sdata["status"]), unsafe_allow_html=True)
                    st.caption(f"小计={sdata['subtotal']} ｜ 终分={sdata['final_score']}")
                    for p in sdata.get("points") or []:
                        st.markdown(f"- `{p['point_id']}`: **{p['score']}** (`{p['status']}`)")

with col_right:
    st.subheader("⚖️ 逐得分点判定与护栏明细")
    if result is None:
        st.caption("等待批改结果...")
    else:
        v_flags = (result.verifier_summary or {}).get("flags") or []
        if v_flags:
            with st.expander(f"🛡️ 确定性护栏告警记录（共 {len(v_flags)} 条）", expanded=True):
                for fl in v_flags:
                    st.markdown(f"- **`{fl}`**：{describe_flag(fl)}")

        if result.selected_exclusive_group:
            st.success(f"互斥解法取优：最终采用解法组 `{', '.join(result.selected_exclusive_group)}`")

        for pt in result.points:
            with st.container(border=True):
                hdr_l, hdr_r = st.columns([2.8, 1.2])
                with hdr_l:
                    score_disp = "待复核 (null)" if pt.score is None else f"{pt.score} / {pt.max_score if pt.max_score is not None else '?'}"
                    raw_hint = ""
                    if pt.raw_score is not None and pt.raw_score != pt.score:
                        raw_hint = f"  ~~原模型给分 {pt.raw_score}~~"
                    st.markdown(f"**`{pt.point_id}`** — **{score_disp}**{raw_hint} &nbsp; {format_status_badge(pt.status, is_point=True)}", unsafe_allow_html=True)
                with hdr_r:
                    locs = [ev.location for ev in pt.evidence if ev.location]
                    if st.button("🔎 高亮行", key=f"btn_hl_{state_key}_{pt.point_id}", disabled=not locs, use_container_width=True):
                        st.session_state[hl_key] = locs
                        st.rerun()

                if pt.conditions:
                    st.caption(f"条件判断 {pt.conditions} · 可能分档 {pt.possible_scores}")
                if pt.evidence:
                    for ev in pt.evidence:
                        quote_str = f"「{ev.text}」" if ev.text else "（原卷模糊/无摘录）"
                        st.markdown(f"- 证据 **`{ev.location}`**：{quote_str}")
                else:
                    st.caption("证据：无学生作答引用")

                if pt.reason:
                    st.markdown(f"**判定依据**：{pt.reason}")

                if pt.verifier_notes:
                    for note in pt.verifier_notes:
                        st.warning(f"🛡️ 护栏介入：{note}")

        # --- Human-in-the-Loop Override & Flywheel Panel ---
        st.divider()
        st.subheader("👩‍🏫 人工复核改判与评测飞轮")

        review_pts = [p.point_id for p in result.points if p.score is None]
        all_pts = [p.point_id for p in result.points]

        if all_pts and result.status != "finalized":
            default_pid = review_pts[0] if review_pts else all_pts[0]
            if review_pts:
                st.info(f"当前有 **{len(review_pts)}** 个待复核点优先需要老师确认：`{', '.join(review_pts)}`")
            else:
                st.caption("当前无待复核项；若对任意得分点有异议，仍可进行人工抽检改判。")

            target_pid = st.selectbox(
                "选择要复核/改判的得分点", all_pts, index=all_pts.index(default_pid),
                key=f"override_point_{state_key}",
            )
            with st.form(key=f"hitl_form_{state_key}_{target_pid}"):
                if question.rubric_status == "provided" and target_pid in question.points:
                    allowed_opts = question.points[target_pid].allowed_scores
                else:
                    pt_obj = result.point_map()[target_pid]
                    hi = pt_obj.max_score if pt_obj.max_score is not None else question.max_score
                    allowed_opts = list(range(0, max(hi, 0) + 1))
                new_score = st.selectbox("确认分值", allowed_opts)

                human_reason = st.text_input(
                    "教师复核说明（写入审计记录）",
                    placeholder="例如：核对原卷笔迹确认写清了业委会共管，补给 1 分",
                )
                submitted = st.form_submit_button("✅ 保存改判并重算", type="primary", use_container_width=True)

            if submitted:
                try:
                    st.session_state[state_key] = GradingPipeline.apply_human_override(
                        result, question,
                        [HumanOverride(target_pid, int(new_score), human_reason.strip() or "人工复核确认")],
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()

            if st.button("确认整题终分并锁定", key=f"confirm_{state_key}", disabled=bool(review_pts)):
                try:
                    st.session_state[state_key] = GradingPipeline.confirm_final_score(
                        result, question, reviewer="teacher",
                    )
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.rerun()

        # Audit Trail & Flywheel Export
        if result.audit_records:
            st.markdown("#### 🧾 人工复核审计记录（Audit Trail）")
            audit_rows = [
                {
                    "得分点": "整题确认" if r.action == "confirm_final_score" else r.point_id,
                    "AI 原判": r.ai_score,
                    "护栏后分值": r.verifier_score,
                    "教师终判": r.human_score,
                    "人机分歧": "是 ⚡" if r.is_disagreement else "一致",
                    "复核说明": r.human_reason,
                }
                for r in result.audit_records
            ]
            st.table(audit_rows)

        exp_col1, exp_col2 = st.columns(2)
        with exp_col1:
            st.download_button(
                "📥 导出带审计日志的评分结果 (JSON)",
                data=json.dumps(result.to_dict(), ensure_ascii=False, indent=2),
                file_name=f"{active_answer.id}_{strategy}_result.json",
                mime="application/json",
                use_container_width=True,
            )
        with exp_col2:
            flywheel_payload = GradingPipeline.export_as_eval_case(question, active_answer, result)
            st.download_button(
                "♻️ 沉淀为 RubricBench 评测用例 (JSON)",
                data=json.dumps(flywheel_payload, ensure_ascii=False, indent=2),
                file_name=f"{active_answer.id}_flywheel_case.json",
                mime="application/json",
                use_container_width=True,
            )
