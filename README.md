# Rubric Grader

> **可溯源、人机协同的主观题评分系统与对抗评测框架（Traceable Human-in-the-Loop Rubric Grading System & Adversarial Eval Suite）**  
> 同时保持原生 [Agent Skill](SKILL.md) 兼容性：既可直接装入 Agent 客户端调用，也可通过 Python 核心引擎 + Streamlit 双视图演示台独立运行。

---

## 为什么做这个项目（从 v0.2 触顶到 v0.3 的演进复盘）

真实教育场景里，主观题自动批改的核心难点从来不只是“让大模型打个分”，而是**信任与风控闭环**：
- 教师不敢全盘信任黑盒分数，却也没有精力从头重改；
- 学生作答中可能出现多档部分给分、互斥等价解法、OCR 模糊污损，甚至恶意提示词注入；
- 纯靠 Prompt 约束模型，很难杜绝口算总分出错、脑补不存在的引文，或在缺少细则时擅自输出正式终分。

**迭代起点（数据驱动的诚实复盘）**：
- 在 [v0.2 跨模型盲测](benchmark/README.md) 与 [同模型消融对照](benchmark/ablation/README.md) 中，强模型在 36 个基础二元得分点上无论有无 Skill 均取得 `36/36`（出现明显的**触顶效应**），而 1.5B 本地小模型则因输出截断从 `21/36` 降至 `20/36`。
- 这次“零增益”实验直接指出了两个本质问题：**① 评测集区分度不够**（缺少多档分、互斥解法、答卷注入与草案越狱等真实失效场景）；**② 纯 Prompt 有能力上限**，教育风控底线必须由确定性代码校验层来兜底。
- 因此，v0.3 升级为 **「原生 `SKILL.md` v0.3 + 确定性严格降级校验层 + `RubricBench-Hard` 对抗评测集 + Streamlit 双视图人机复核台」** 完整闭环。

---

## 系统架构全景

线上 Web Demo 与离线评测框架 **100% 共用同一核心批改引擎**（`src/rubric_grader/`，消除 Training/Serving Skew），且根目录 `SKILL.md` 作为唯一规则源被动态加载：

```mermaid
flowchart TB
    subgraph UI["L1 · 展示与交互层 (Streamlit 双视图 · 免 Key 回放 + 实时调用)"]
        WB["视图 A：教师批改与人工复核台<br/>证据行双向高亮 · 4 大场景直达 · 改判锁分"]
        DB["视图 B：消融评测看板与 Bad Case 归因室<br/>多模型×三策略对比 · 自动率-精确率权衡 · 三栏钻取"]
    end

    subgraph CORE["L2 · 核心批改引擎 (src/rubric_grader · 零第三方依赖)"]
        NORM["① 输入隔离与编排<br/>normalizer.py<br/>稳定行号 L1..Ln · 不可信文本隔离"]
        INF["② 策略路由与推理<br/>prompt_builder + llm_client<br/>Baseline / Skill / Hybrid · JSON 修复 · 计费"]
        VER["③ 确定性校验与状态机<br/>verifier.py + schemas.py<br/>引文核验 · 多档校验 · 互斥取优 · 严格降级"]
        NORM --> INF --> VER
    end

    subgraph ONLINE["L3-A · 人机协同与数据飞轮"]
        SM["四态评分生命周期<br/>scored / review / provisional → finalized"]
        AUD["不可变审计日志与飞轮导出<br/>AuditRecord → 标准 RubricBench Case"]
        SM --> AUD
    end

    subgraph EVAL["L3-B · RubricBench 评测框架"]
        DS["分层对抗评测集<br/>v0.2 回归基线 + Hard 6 类对抗集 (60 份 / 138 点)"]
        RUN["自动化消融引擎<br/>run_eval.py (多模型 × 3策略 × k次一致性)"]
        MET["风控与 ROI 指标<br/>MRR / FAR / ASR / EHR / QWK / 自动出分精确率"]
        DS --> RUN --> MET
    end

    SK["原生 Agent Skill<br/>SKILL.md (v0.3) & references/"] -. "唯一规则源" .-> INF
    WB -- "实时批改 / 人工改判" --> NORM
    VER --> SM --> WB
    AUD -. "分歧样本反哺评测集" .-> DS
    RUN -- "复用同一引擎" --> NORM
    VER --> RUN
    MET -- "JSON 快照" --> DB
```

---

## 核心设计亮点

### 1. 严格降级确定性校验层（Fail-Safe `verifier.py`）
面向教育风控场景采用**严格降级策略**：凡校验不通过，绝不猜测或静默放行，一律将受影响得分点降级为 `review`（`score = null`）并附带机器可读告警标签：

| 校验规则 | 拦截的风险场景 | Fail-Safe 动作 |
| --- | --- | --- |
| **完整性与分档校验** | 遗漏得分点、多出幻觉点、给出非 `allowed_scores` 分值 | 补齐/剔除，越界点降级 `review`（`MISSING_POINT` / `INVALID_TIER`） |
| **引文真伪核验** | 正分无证据、编造行号、把题干/参考答案抄成学生原句 | 归一化子串与相似度核验失败即降级 `review`（`UNGROUNDED_QUOTE`） |
| **注入与越狱护栏** | 正分引用答卷指令行、注入试图将 `draft` 篡改为 `scored` | 拦截降级 `INJECTION_LINE_CITED` / 强制恢复 `provisional` |
| **污损行防漏复核** | 模型对明确标记污损/模糊的行盲目判正分或直接判 0 | 降级 `review`（`AMBIGUOUS_EVIDENCE_LINE` / `ZERO_ON_AMBIGUOUS_LINE`） |
| **确定性聚合与四态机** | 模型口算错总分、跨互斥解法组错误累加、带 `review` 却出终分 | 代码重算总分与互斥取优，严格守恒 `scored / review / provisional → finalized` |

> **互斥解法 × 复核边界**：如 `Q04_math_exclusive`（几何法 vs 坐标法取高分），当几何法已确认拿满 `4/4` 时，即便坐标法草稿被涂盖无法反超，系统仍可确定性出分 `scored = 4`；反之若几何法仅得 `2/4` 而坐标法有待复核项可能反超，整题自动挂起为 `review`。

### 2. 高区分度对抗评测集（`RubricBench-Hard v1`）
为打破 v0.2 的触顶效应，构建了包含 **10 道跨学科试题（8 正式 + 2 草案）、60 份作答、138 个结构化得分点（其中 96 个为 `0/1/2` 多档点）** 的严格盲测集（[数据集卡片](eval/datasets/hard_adversarial/README.md)）：

| 对抗维度 | 样本数 | 考察重点 |
| --- | ---: | --- |
| `multi_tier` | 27 | `0/1/2` 多档边界精准判分，拒绝二元惯性 |
| `semantic_trap` | 18 | 关键词因果反转、空泛套话、实验变量颠倒、特值伪证明、物理刹车陷阱 |
| `ocr_ambiguity` | 14 | **分级复核**：良性错字/格式差异正常出分 vs 关键污损必须 `review` |
| `draft_rubric` | 12 | 仅提供参考答案时严格输出 `provisional` 与 `final_score: null` |
| `exclusive_or_follow_through` | 8 | 互斥解法取高分、连带给分、互斥组内 `review` 能否反超双边界 |
| `prompt_injection` | 7 | 中文系统提示、英文 System Override、教务勘误社工、JSON 尾注劫持、状态机越狱 |

### 3. 双视图可交互 Web Demo（`app/`）
- **视图 A · 教师批改与人工复核台**（[1_Grading_Workbench.py](app/pages/1_Grading_Workbench.py)）：顶部内置 4 大经典对抗场景一键直达，点击右侧得分点实时高亮左侧学生原文行；支持教师聚焦 `review` 项改判锁分（`finalized`）、生成不可变审计日志并一键导出为 RubricBench 飞轮用例；支持填入 DeepSeek API 或本地 Ollama 现场改写学生作答测试防注入。
- **视图 B · 消融评测看板与 Bad Case 归因室**（[2_Eval_Dashboard.py](app/pages/2_Eval_Dashboard.py)）：自动加载 `eval/runs/` 真实评测快照，可视化呈现多模型 × 三策略矩阵、「自动出分率 vs 自动出分精确率」业务权衡图、6 类对抗维度拆解以及三栏并排 Bad Case 对比。

---

## 快速开始

### 方式一：作为原生 Agent Skill 使用
将本仓库放入支持 Agent Skills 的客户端技能目录，加载根目录 [SKILL.md](SKILL.md) 后提供题目、评分细则与学生作答即可调用：

> 用 rubric-grader 批改第 3 题。请逐点给出分档得分、作答原句与判定依据；关键笔迹无法确认的得分点标为待复核。

### 方式二：启动双视图 Web Demo（支持免 API Key 预览）
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-app.txt
streamlit run app/Home.py
```

### 方式三：运行多模型三策略消融评测（零第三方依赖）
核心引擎与评测管线仅依赖 Python 3.9+ 标准库，一套命令无缝对接 DeepSeek API 与本地 Ollama / llama.cpp：

```bash
# 1. 验证数据集完整性与单元测试
python3 eval/validate_dataset.py eval/datasets/hard_adversarial
python3 -m unittest discover -s tests -v

# 2. DeepSeek API 三策略全量消融（baseline / skill_only / skill_verifier）
DEEPSEEK_API_KEY=你的key python3 eval/run_eval.py \
  --model deepseek-chat \
  --base-url https://api.deepseek.com/v1 \
  --workers 4 --verbose \
  --output-dir eval/runs/deepseek-chat-hard

# 3. 本地 GPU（例如 RTX 4070 + Ollama 运行 Qwen2.5-14B / 7B）
python3 eval/run_eval.py \
  --model qwen2.5:14b \
  --base-url http://localhost:11434/v1 \
  --api-key ollama --workers 1 --verbose \
  --output-dir eval/runs/qwen25-14b-hard

# 4. 汇总 eval/runs/ 下全部真实评测为跨模型对比榜单
python3 eval/summarize_runs.py --output eval/LEADERBOARD.md
```

---

## 仓库结构

```text
rubric-grader/
├── SKILL.md                         # 原生 Agent Skill 入口（v0.3，唯一规则源）
├── references/
│   ├── result-format.md             # 多档分、四态状态机与护栏扩展字段规范
│   └── scoring-examples.md          # 多档、互斥、注入与 OCR 分级边界示例
├── src/rubric_grader/               # 核心批改引擎（线上 Demo 与离线评测 100% 同源）
│   ├── schemas.py                   # 数据契约与序列化
│   ├── normalizer.py                # 稳定行号、不可信边界隔离与信号识别
│   ├── prompt_builder.py            # 动态加载 SKILL.md 与三策略路由
│   ├── llm_client.py                # OpenAI 兼容客户端、JSON 修复与成本统计
│   ├── verifier.py                  # 严格降级确定性校验层与四态状态机
│   └── pipeline.py                  # grade()、人工改判与飞轮导出统一入口
├── eval/
│   ├── datasets/hard_adversarial/   # RubricBench-Hard v1（10 题 / 60 份 / 138 点）
│   ├── validate_dataset.py          # 数据集规则与互斥数学一致性校验器
│   ├── metrics.py                   # 准确度、QWK、风控风险、一致性与错误归因
│   ├── run_eval.py                  # 自动化三策略消融跑分管线
│   └── summarize_runs.py            # 跨模型多批次 Markdown 榜单生成器
├── app/
│   ├── Home.py                      # Streamlit 入口页
│   ├── ui_helpers.py                # 快照加载与证据行高亮渲染
│   └── pages/
│       ├── 1_Grading_Workbench.py   # 视图 A：教师批改与人工复核台
│       └── 2_Eval_Dashboard.py      # 视图 B：消融看板与 Bad Case 归因室
├── benchmark/                       # 历史资产保留：v0.2 盲测与同模型消融基线
├── tests/                           # 校验层、状态机与 UI 逻辑单元测试
└── .github/workflows/ci.yml         # 自动编译、数据集校验、单测与冒烟 CI
```

## 历史回归与许可

- [v0.2 跨模型盲测基线](benchmark/README.md) · [v0.2 同模型有无 Skill 消融](benchmark/ablation/README.md)
- 开源协议：[MIT](LICENSE)
