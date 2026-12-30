"""Rubric Grader Streamlit Demo — Entry Page."""

from __future__ import annotations

import streamlit as st

from ui_helpers import discover_eval_runs, load_hard_dataset

st.set_page_config(
    page_title="Rubric Grader · 主观题评分与对抗评测系统",
    page_icon="📝",
    layout="wide",
)

questions, answers, expected_cases, _ = load_hard_dataset()
runs = discover_eval_runs()
real_runs = [r for r in runs if not r["is_simulated"]]

st.title("📝 Rubric Grader · 可溯源主观题评分与对抗评测系统")
st.caption("AI 产品经理（人机协同风控闭环） × LLM 评测工程师（对抗消融与确定性护栏）双栖演示台")

col1, col2, col3, col4 = st.columns(4)
col1.metric("RubricBench-Hard", f"{len(answers)} 份", f"{len(questions)} 道跨学科试题")
col2.metric("结构化得分点", "138 个", "96 个多档点")
col3.metric("确定性降级护栏", "5 重校验", "严格降级 review")
col4.metric("真实评测快照", f"{len(real_runs)} 批", "支持免 Key 浏览")

st.divider()

left, right = st.columns(2)
with left:
    st.subheader("🧑‍🏫 视图 A：教师批改与人工复核台")
    st.markdown(
        """
        - **证据行双向高亮**：点击右侧任意得分点，左侧自动高亮对应学生作答原文行。
        - **严格降级护栏可视化**：直观展示引文脑补拦截、指令注入拦截、互斥解法重算与四态流转。
        - **人工复核与飞轮闭环**：聚焦 `review` 待定点人工改判 → 显式确认整题后锁分 `finalized` → 一键导出审计记录与标准评测 Case。
        - **支持现场改题测试**：可接入 DeepSeek API / 本地 4070 Ollama，在学生作答中手写注入语句现场验证防线。
        """
    )
    st.page_link("pages/1_Grading_Workbench.py", label="打开教师批改与人工复核台 →", use_container_width=True)

with right:
    st.subheader("📊 视图 B：消融评测看板与 Bad Case 归因室")
    st.markdown(
        """
        - **三策略同源消融**：`Baseline` vs `Skill Only` vs `Skill + Verifier`（线上线下共用同一引擎）。
        - **风控与 ROI 权衡**：拆解漏复核率、误给分率、注入攻破率、自动出分精确率及百份成本。
        - **6 类对抗维度拆解**：覆盖多档边界、语义陷阱、OCR 分级、互斥解法、提示词注入与草案模式。
        - **Bad Case 并排钻取**：按错误类型筛选，并排对比原始模型翻车现场与确定性护栏拦截效果。
        """
    )
    st.page_link("pages/2_Eval_Dashboard.py", label="打开评测看板与归因室 →", use_container_width=True)

st.divider()

with st.expander("🚀 如何接入 DeepSeek API 或本地 RTX 4070（Ollama）生成真实评测快照？", expanded=not bool(real_runs)):
    st.markdown(
        """
        核心引擎与评测框架仅依赖 Python 3.9+ 标准库。运行以下命令生成真实评测快照后，刷新本页面即可在双视图中直接加载对比：

        ```bash
        # 1. DeepSeek API（全量 60 份 × 3 策略）
        DEEPSEEK_API_KEY=你的key python3 eval/run_eval.py \\
          --model deepseek-chat \\
          --base-url https://api.deepseek.com/v1 \\
          --workers 4 --verbose \\
          --output-dir eval/runs/deepseek-chat-hard-v05

        # 2. 本地 RTX 4070（Ollama）
        python3 eval/run_eval.py \\
          --model qwen3.5:9b \\
          --base-url http://localhost:11434/v1 \\
          --api-key ollama --reasoning-effort none --retry-policy adaptive --workers 1 --verbose \\
          --output-dir eval/runs/qwen35-9b-hard-v05
        ```
        """
    )
