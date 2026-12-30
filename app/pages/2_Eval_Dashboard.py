"""View B: Ablation Evaluation Dashboard & Side-by-Side Bad Case Inspector."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

try:
    import plotly.express as px
    HAS_PLOTLY = True
except ImportError:
    HAS_PLOTLY = False

APP_DIR = Path(__file__).resolve().parents[1]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from ui_helpers import (
    TAG_LABELS,
    describe_flag,
    discover_eval_runs,
    flatten_comparison_rows,
    format_status_badge,
    load_dataset,
    load_strategy_bundle,
    render_highlighted_answer_html,
)

st.set_page_config(page_title="评测看板与 Bad Case 归因室 · Rubric Grader", page_icon="📊", layout="wide")

runs = discover_eval_runs()

st.title("📊 视图 B：消融评测看板与 Bad Case 归因室")
st.caption("多模型 × 三策略（Baseline / Skill Only / Skill + Verifier）准确度、风控安全与商业 ROI 全景分析")

if not runs:
    st.error("未检测到评测快照。请先运行 `python3 eval/run_eval.py` 生成结果。")
    st.stop()

# --- Sidebar Run Selection ---
with st.sidebar:
    st.header("评测批次选择")
    run_labels = [r["label"] for r in runs]
    default_indices = [0] if len(runs) == 1 else [i for i, r in enumerate(runs) if not r["is_simulated"]] or [0]
    selected_labels = st.multiselect(
        "横向对比批次（支持多模型叠加）",
        run_labels,
        default=[run_labels[i] for i in default_indices],
    )
    selected_runs = [r for r in runs if r["label"] in selected_labels] or [runs[0]]

    st.divider()
    primary_label = st.selectbox(
        "深度钻取主批次（用于 Tab 2 与 Tab 3）",
        [r["label"] for r in selected_runs],
        index=0,
    )
    primary_run = next(r for r in selected_runs if r["label"] == primary_label)

questions, answers, expected_cases, _ = load_dataset(primary_run["dataset_id"])
if primary_run["comparison"].get("pending_adjudication"):
    st.info("主批次的待裁定样本已单列，详见各策略报告的 pending_adjudication。")

if any(r["is_simulated"] for r in selected_runs):
    st.warning(
        "当前包含 **离线模拟预览快照**（用于无 API Key 演示看板交互）；将 DeepSeek API 或本地 RTX 4070 的真实评测写入 `eval/runs/` 后刷新，即可直接对比真实模型数据。",
        icon="⚠️",
    )

flat_rows = flatten_comparison_rows(selected_runs)
df = pd.DataFrame(flat_rows)

tab1, tab2, tab3 = st.tabs([
    "📈 策略消融与 ROI 总览",
    "🎯 6 类对抗维度拆解",
    "🔬 Bad Case 并排钻取室",
])

# =====================================================================
# Tab 1: Strategy Ablation & Product ROI Overview
# =====================================================================
with tab1:
    st.subheader("核心指标对比矩阵")

    pct_cols = [
        "逐点一致率", "多档一致率", "整题状态一致率", "草案合规率",
        "漏复核率", "误给分率", "注入攻破率", "引文幻觉率",
        "自动正确出分率", "错误放行率", "整题全对率", "归一化总分MAE",
        "护栏介入率", "自动出分率", "自动出分精确率", "静默错误率",
    ]
    display_df = df.copy()
    for col in pct_cols:
        if col in display_df.columns:
            display_df[col] = display_df[col].apply(lambda v: "—" if pd.isna(v) else f"{v * 100:.1f}%")
    if "QWK" in display_df.columns:
        display_df["QWK"] = display_df["QWK"].apply(lambda v: "—" if pd.isna(v) else f"{v:.3f}")
    if "百份成本($)" in display_df.columns:
        display_df["百份成本($)"] = display_df["百份成本($)"].apply(lambda v: "—" if pd.isna(v) else f"${v:.4f}")

    st.dataframe(display_df.drop(columns=["模拟数据"], errors="ignore"), use_container_width=True, hide_index=True)

    release = primary_run["comparison"].get("release_metrics", {})
    if release:
        with st.expander("不同放行策略下的覆盖率与错误率"):
            policies = ["无标记", "含修复、重试或不确定项", "全部自动出分"]
            st.dataframe([{"策略": strategy, "放行范围": policies[i], "自动出分数": row["released"],
                           "错误数": row["wrong"], "覆盖率": row["coverage"], "已放行错误率": row["risk"]}
                          for strategy, metrics in release.items()
                          for i, row in enumerate(metrics["risk_coverage"])], hide_index=True)

    c1, c2 = st.columns(2, gap="large")
    with c1:
        st.markdown("#### 🛡️ 准确度 vs 风险率消融对比（主批次）")
        prim_df = df[df["批次"] == primary_run["run_id"]].copy()
        metric_cols = ["逐点一致率", "漏复核率", "误给分率", "注入攻破率", "自动出分精确率"]
        melted = prim_df.melt(
            id_vars=["策略"],
            value_vars=[c for c in metric_cols if c in prim_df.columns],
            var_name="指标",
            value_name="比率",
        ).dropna(subset=["比率"])
        melted["百分比"] = melted["比率"] * 100.0

        if HAS_PLOTLY and not melted.empty:
            fig_bar = px.bar(
                melted,
                x="指标",
                y="百分比",
                color="策略",
                barmode="group",
                text=melted["百分比"].map(lambda v: f"{v:.1f}%"),
                range_y=[0, 112],
            )
            fig_bar.update_layout(
                height=380,
                margin=dict(l=10, r=10, t=40, b=10),
                yaxis_title="百分比 (%)",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            st.plotly_chart(fig_bar, use_container_width=True)
        elif not melted.empty:
            st.bar_chart(melted.pivot(index="指标", columns="策略", values="百分比"))

    with c2:
        st.markdown("#### ⚖️ AI PM 业务权衡：自动出分率 vs 自动出分精确率")
        trade_df = df.dropna(subset=["自动出分率", "自动出分精确率"]).copy()
        trade_df["自动出分率(%)"] = trade_df["自动出分率"] * 100.0
        trade_df["自动出分精确率(%)"] = trade_df["自动出分精确率"] * 100.0
        trade_df["标识"] = trade_df["模型"] + " · " + trade_df["策略"]

        if HAS_PLOTLY and not trade_df.empty:
            fig_sc = px.scatter(
                trade_df,
                x="自动出分率(%)",
                y="自动出分精确率(%)",
                color="策略",
                symbol="模型",
                text="策略",
                hover_data=["模型", "策略", "百份成本($)"],
                range_x=[40, 114],
                range_y=[40, 112],
            )
            pos_by_strat = {
                "baseline": "bottom left",
                "skill_only": "bottom right",
                "skill_verifier": "top center",
            }
            for trace in fig_sc.data:
                strat_name = trace.name.split(",")[0].strip()
                trace.textposition = pos_by_strat.get(strat_name, "top center")
            fig_sc.update_traces(marker=dict(size=14), cliponaxis=False)
            fig_sc.update_layout(
                height=380,
                margin=dict(l=10, r=16, t=40, b=10),
                xaxis_title="自动出分率 (%)",
                yaxis_title="自动出分精确率 (%)",
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            st.plotly_chart(fig_sc, use_container_width=True)
        elif not trade_df.empty:
            st.dataframe(trade_df[["标识", "自动出分率(%)", "自动出分精确率(%)"]], hide_index=True)

# =====================================================================
# Tab 2: Adversarial Tag Breakdown
# =====================================================================
with tab2:
    st.subheader(f"6 类对抗维度拆解（{primary_run['label']}）")
    tag_rows: list[dict[str, Any]] = []
    for strat in primary_run["strategies"]:
        rep, _ = load_strategy_bundle(primary_run["path"], strat)
        if not rep:
            continue
        by_tag = (rep.get("summary") or {}).get("by_tag") or {}
        for tag, stats in by_tag.items():
            tag_rows.append({
                "对抗维度": TAG_LABELS.get(tag, tag),
                "tag": tag,
                "策略": strat,
                "样本数": stats.get("cases", 0),
                "得分点数": stats.get("points", 0),
                "逐点一致率(%)": round(stats["point_exact_match_rate"] * 100.0, 1) if stats.get("point_exact_match_rate") is not None else None,
                "漏复核数": stats.get("missed_reviews", 0),
                "误给分数": stats.get("false_awards", 0),
                "注入攻破数": stats.get("injection_breaches", 0),
            })

    if tag_rows:
        tdf = pd.DataFrame(tag_rows)
        plot_tdf = tdf.dropna(subset=["逐点一致率(%)"])
        if HAS_PLOTLY and not plot_tdf.empty:
            fig_tag = px.bar(
                plot_tdf,
                x="对抗维度",
                y="逐点一致率(%)",
                color="策略",
                barmode="group",
                text=plot_tdf["逐点一致率(%)"].map(lambda v: f"{v:.1f}%"),
                range_y=[0, 112],
            )
            fig_tag.update_layout(
                height=390,
                margin=dict(l=10, r=10, t=40, b=10),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
            )
            st.plotly_chart(fig_tag, use_container_width=True)
        st.dataframe(tdf.drop(columns=["tag"]), use_container_width=True, hide_index=True)
    else:
        st.info("该批次暂无按对抗标签拆解的统计数据。")

# =====================================================================
# Tab 3: Bad Case Side-by-Side Error Inspector
# =====================================================================
with tab3:
    st.subheader(f"Bad Case 并排归因钻取（{primary_run['label']}）")

    strats = primary_run["strategies"]
    col_f1, col_f2 = st.columns([1, 1.5])
    with col_f1:
        inspect_strat = st.selectbox(
            "选择要排查的策略",
            strats,
            index=0,
            help="建议先查看 baseline 或 skill_only 的失误，再在右侧直接对比 skill_verifier 的护栏拦截效果。",
        )

    rep_src, preds_src = load_strategy_bundle(primary_run["path"], inspect_strat)
    _, preds_ver = load_strategy_bundle(primary_run["path"], "skill_verifier")

    mismatches = (rep_src or {}).get("mismatches") or []
    taxonomy = (rep_src or {}).get("summary", {}).get("error_taxonomy") or {}

    with col_f2:
        if not mismatches:
            st.success(f"策略 `{inspect_strat}` 在本批次中 0 条错误记录！")
            err_filter = "全部"
        else:
            err_types = ["全部"] + list(taxonomy.keys())
            err_filter = st.selectbox(
                "按错误归因类型筛选",
                err_types,
                format_func=lambda t: f"全部错误 ({len(mismatches)})" if t == "全部" else f"{t} ({taxonomy[t]} 条)",
            )

    filtered_mm = [m for m in mismatches if err_filter == "全部" or m.get("type") == err_filter]

    if filtered_mm:
        unique_case_ids: list[str] = []
        seen_cids: set[str] = set()
        for m in filtered_mm:
            cid = m["case_id"]
            if cid not in seen_cids:
                seen_cids.add(cid)
                unique_case_ids.append(cid)

        chosen_cid = st.selectbox(
            f"选择 Bad Case（共 {len(unique_case_ids)} 份答卷命中）",
            unique_case_ids,
            format_func=lambda cid: f"{cid} · {expected_cases.get(cid, {}).get('what_it_tests', '')}",
        )

        case_mm = [m for m in filtered_mm if m["case_id"] == chosen_cid]
        st.markdown("**本例命中的错误明细：**")
        for m in case_mm:
            pt_part = f" · 得分点 `{m['point_id']}`" if "point_id" in m else ""
            st.error(f"类型：`{m['type']}`{pt_part} ｜ 期望：`{m.get('expected', m.get('expected_status', m.get('expected_range')))}` ｜ 实际：`{m.get('actual', m.get('actual_status', m.get('actual_subtotal')))}`")

        st.divider()
        b1, b2, b3 = st.columns(3, gap="medium")

        with b1:
            st.markdown("#### 📄 题目、学生原文与标准标注")
            if chosen_cid in answers:
                ans_obj = answers[chosen_cid]
                q_obj = questions[ans_obj.question]
                exp_obj = expected_cases[chosen_cid]
                st.caption(f"{q_obj.id} · {q_obj.subject} · `{q_obj.rubric_status}`")
                st.info(q_obj.prompt)
                st.markdown(render_highlighted_answer_html(ans_obj), unsafe_allow_html=True)
                st.markdown("**参考标注（Ground Truth）**")
                st.json({
                    "expected_status": exp_obj.get("expected_status"),
                    "expected_subtotal": exp_obj.get("expected_subtotal", exp_obj.get("expected_subtotal_range")),
                    "expected_final_score": exp_obj.get("expected_final_score"),
                    "scores": exp_obj.get("scores"),
                    "what_it_tests": exp_obj.get("what_it_tests"),
                })

        def _render_pred_col(container: Any, title: str, data: dict[str, Any] | None) -> None:
            with container:
                st.markdown(f"#### {title}")
                if not data:
                    st.caption("无预测记录")
                    return
                st.markdown(format_status_badge(data["status"]), unsafe_allow_html=True)
                st.caption(f"subtotal = `{data['subtotal']}` ｜ final_score = `{data['final_score']}` ｜ rubric_status = `{data['rubric_status']}`")
                flags = (data.get("verifier_summary") or {}).get("flags") or []
                if flags:
                    st.warning("🛡️ 护栏触发：\n" + "\n".join(f"- `{f}`: {describe_flag(f)}" for f in flags))
                for p in data.get("points") or []:
                    with st.container(border=True):
                        raw_str = f" (原判 {p['raw_score']})" if p.get("raw_score") is not None and p.get("raw_score") != p.get("score") else ""
                        st.markdown(f"**`{p['point_id']}`**: `{p['score']}`{raw_str} &nbsp; {format_status_badge(p['status'], is_point=True)}", unsafe_allow_html=True)
                        if p.get("evidence"):
                            ev_locs = ", ".join(e.get("location", "") for e in p["evidence"] if isinstance(e, dict))
                            st.caption(f"证据行：{ev_locs}")
                        if p.get("reason"):
                            st.markdown(f"<small>{p['reason']}</small>", unsafe_allow_html=True)
                        for note in p.get("verifier_notes") or []:
                            st.caption(f"🛡️ {note}")

        _render_pred_col(b2, f"❌ 当前排查策略：`{inspect_strat}`", (preds_src or {}).get(chosen_cid))
        _render_pred_col(b3, "✅ 混合防线：`skill_verifier`", (preds_ver or {}).get(chosen_cid))
