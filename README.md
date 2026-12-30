# Rubric Grader

> **可溯源、人机协同的主观题评分系统与对抗评测框架（Traceable Human-in-the-Loop Rubric Grading System & Adversarial Eval Suite）**  
> 同时保持原生 [Agent Skill](SKILL.md) 兼容性：既可直接装入 Agent 客户端调用，也可通过 Python 核心引擎 + Streamlit 双视图演示台独立运行。

---

## v0.5.0 · 本地小模型与可恢复评测

默认沿用完整输出、配对评测、零次额外生成。新批次请用新目录。已有 v0.3、v0.4 结果和 [Windows 交接记录](eval/handoffs/2026-12-29-qwen35-9b.md)保留原口径。旧报告没有的新字段显示为「—」。

### Windows / Ollama

[下载 Windows 端 Codex 评测提示词](WINDOWS_V05_PROMPT.md)。包含固定版本检出、两份冒烟、四组正式评测、断点续跑和结果打包说明。

在仓库根目录打开 PowerShell。若要复现交接记录的 16K 上下文，请先退出正在运行的 Ollama，在单独的窗口启动服务。已配置好服务可跳过这一步。

```powershell
$env:OLLAMA_CONTEXT_LENGTH = "16384"
ollama serve
```

在另一个窗口运行。`--context-length`、`--model-version`、`--quantization` 只记录实验条件，模型 ID 和量化信息需按实际安装版本填写。`--reasoning-effort none` 显式发送字符串 `none`，省略参数时交给服务默认设置。程序不推断服务是否实际关闭思考。

```powershell
$run = @("--model", "qwen3.5:9b", "--base-url", "http://localhost:11434/v1", "--api-key", "ollama",
         "--reasoning-effort", "none", "--context-length", "16384", "--max-tokens", "1600",
         "--temperature", "0", "--seed", "42", "--workers", "1", "--retry-policy", "adaptive",
         "--max-retries", "2", "--max-regenerations", "1", "--checkpoint-every", "5",
         "--prompt-profile", "adaptive", "--output-mode", "point_only",
         "--output-dir", "eval/runs/qwen35-9b-hard-v05-adaptive-points")
python eval/run_eval.py @run --verbose
```

中断后使用相同的 `$run` 运行 `python eval/run_eval.py @run --resume`。如还需重跑终态失败的任务，改用 `python eval/run_eval.py @run --retry-failed`。正常复核和待裁定不属于失败。

- `manifest.json` 绑定模型参数、选中作答、输入与标注、规则版本和源码摘要。缺少清单或配置不匹配时拒绝续跑。调整并发、日志、密钥或同步频率不改变评分契约。
- `checkpoint.jsonl` 逐条追加，配对视图共用一条记录。每 N 条强制同步，正常退出时再同步。续跑只忽略末尾未写完的记录，保留之前失败历史。`failures.jsonl` 和 `comparison.json` 反映最后一次结果。仅在本批次显式续跑时更新派生报告。
- 每次生成最多额外请求 `--max-retries` 次。`adaptive` 仅在 HTTP 500 含 `repeat limit` 时把 frequency、presence 两个惩罚各提高 0.25，上限 2。网络超时、限流和服务错误按原参数重试。鉴权失败直接记录。
- JSON 轻修复后仍异常时，`--max-regenerations` 允许 0 到 3 次使用原题和加强格式要求的重新生成，不把坏回复拼回提示词。失败时正式题转复核，草案保留试判状态，无终分。每次尝试的参数、错误码、返回模型、用量和耗时可在 `telemetry.attempts` 查阅。服务未返回用量的请求无法精确计费。
- `checkpoint.jsonl` 与预测一样包含证据、判分和理由，应按答卷资料管理。原始回复默认不落盘，`--save-raw` 单独保存每个任务的最后回复。

### 对照实验与结构化细则

`--prompt-profile full` 载入通用规则和示例，`adaptive` 按可信学科与草案状态选择参考内容，`compact` 保留核心要求并压缩输入 JSON。`--output-mode full` 要求完整输出，`point_only` 由模型只报得分点，Python 统一计算状态、互斥组和总分。`criteria` 额外启用[条件分档协议](references/result-format.md)。不同模式下两种 Skill 策略均共享请求。

以下命令只运行模拟，验证流程和指标，不代表模型成绩。结构化示例仅适用于合成边界集。真实细则应先由教师审核条件、优先级和未命中时的零分约定，再将独立规则文件标记为 `approved: true`。加载器校验数据集 ID、题号、点 ID 和规则格式，不改原题或标注。

```bash
python3 eval/run_eval.py --model mock-noisy --output-mode point_only --prompt-profile adaptive --output-dir eval/runs/mock-hard-v05-points
python3 eval/run_eval.py --model mock-noisy --dataset eval/datasets/tier_boundaries --output-mode criteria --rubric-overlay eval/rubrics/tier_boundaries.json --prompt-profile compact --output-dir eval/runs/mock-tiers-v05-criteria
```

建议保留 v0.3 交接数据作历史参考，在独立版本目录运行 v0.4 的关闭思考和开启思考两组。v0.5 固定模型与生成参数，先跑完整对照，再分别替换提示词和逐点输出。条件模式与逐点模式必须在同一边界集上比较。每组独立目录，主表使用相同数据版本。服务默认行为不明确时不要把省略参数的结果标记为已开启思考。

### 新报告口径

`comparison.json` 按策略给出 `release_metrics`，各策略的 `report.json` 也提供该字段。主表排除草案和待裁定，漏预测计入需人工处理。旧版 `summary` 保持原字段。

- 自动正确出分率、错误放行率和需人工处理率共用全部正式作答作分母，三者合计 100%（允许舍入差）。标准要求复核却自动给出终分计为错误放行。自动出分精确率只以已放行为分母。
- 整题全对要求逐点、状态、小计和终分均一致。总分误差只比较双方都有数值终分的题。归一化 MAE 为每题绝对分差除以该题满分后取平均。偏差为预测减标注，绝对误差至少 2 分计为严重错误。人工量按题数计，未采集教师用时或实际改判率。
- `risk_coverage` 以已自动出分的题为候选，依次纳入无标记题、修复或重试及残留不确定项、含护栏或识读告警的其余题。覆盖率以全部正式作答为分母，风险以该档已放行为分母。只使用各策略可见的信号，不用标注选择放行范围。空分母返回 `null`。

## 评分与配对评测

历史 [v0.3 榜单](eval/LEADERBOARD.md)、[原始预测](eval/runs/)、Hard v1 和 Real v1 保持原样。新实验需指定空目录，执行器遇到已有内容会在推理前退出。旧版结果未记录实验模式，按独立请求解释。

### 离线验证

在仓库根目录运行以下命令。示例输出目录每次运行时需更换。mock 使用标准标注模拟错误，只验证流程，不能衡量新提示词的准确率。

```bash
python3 -m unittest discover -s tests
python3 eval/check_isolation.py
python3 eval/run_eval.py --model mock-noisy --ablation-mode paired --repeats 2 --output-dir eval/runs/mock-hard-v05
python3 eval/run_eval.py --dataset eval/datasets/real_scans_v1_1 --model mock-noisy --output-dir eval/runs/mock-real-v11
python3 eval/run_eval.py --dataset eval/datasets/tier_boundaries --model mock-noisy --output-dir eval/runs/mock-tiers-v05
node tests/test_web_scoring.js
```

### 读懂对照结果

- 默认 `--ablation-mode paired`。同一轮每份答卷只发一次 Skill 请求，从同一个解析对象生成 Skill Only 和 Skill + Verifier 两份结果。Baseline 单独请求。使用 `--ablation-mode independent` 可复现逐策略请求流程。只选一个 Skill 策略时不生成配对指标。
- `comparison.json` 的 `meta.usage_all_repeats` 按实际推理调用汇总所有轮次和待裁定样本，包括 HTTP 重试和显式重跑，额外生成与历史任务重跑分别统计。策略行显示单独运行该策略的估算成本，共用响应时不可相加。用量和单价未知时可能显示为零。空响应和无法解析的 JSON 分开记录在 `parse_failures`。
- 主指标和 `predictions.json` 取第一轮，后续轮次保存在各策略的 `repeats.json`。配对指标 `paired_effects` 逐轮计算。主表排除待裁定样本，其数据单列在对应的 `pending_adjudication`。实际返回的模型名记录在 `returned_models`。
- 配对指标仅比较正式细则。拦截精确率等于原判错误且转复核的点数除以全部有唯一数值原判且转复核的点数，分母为零时为空。缺项、重复、无有效原判和原本待复核的点单列。自动放行错点按整题已出分且分值与标注不符的点计数。聚合纠正要求逐点分值不变且整题状态、小计、终分从有误变为全对。自动出分数和正确自动出分数的变化均取校验后减校验前。
- 需要保存原始模型文本时可用 `--save-raw`。原文可能含敏感信息，单独存入 Git 忽略的 `data_private/inferences/`，默认只保留结构化结果。发布前仍应检查证据和理由是否已脱敏。
- [Real v1.1 候选版](eval/datasets/real_scans_v1_1/README.md) 保留原文和教师总分，单列两份待裁定样本。新增[分档边界集](eval/datasets/tier_boundaries/README.md)含四类共 12 份作答。建议同时回归 Hard 的 Q03_C02、Q05_C05、Q06_C03、Q08_C04。隔离检查可捕捉案例 ID 与较长原句的直接复用，语义相似仍须人工审阅。

### 批改与复核接口

- `GradingPipeline.grade()` 仍可直接使用。需要同源对照时先调用 `infer()`，再将结果传给 `materialize_unverified()` 和 `verify_inference()`。
- `apply_human_override()` 保存改判并重算，空列表不触发锁分。教师确认整题时调用 `confirm_final_score(result, question, reviewer="teacher")`，要求全部点已有合法分档。该动作单独记录为 `confirm_final_score`，仅在会话和导出记录中保存。导出评测样本会按自动评分的规则重新聚合，草案保持试判，互斥组按能否改变最高分决定复核。入库前核对人工补分的证据锚点。
- 运行 `python3 web/server.py` 启动本地网页。服务按数据集版本读取题目并在内存组装回放数据，不覆盖仓库中的历史静态数据包。新增批次后重启服务即可。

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

实时推理和离线评测共同调用 Python 核心引擎。提示词动态加载根目录的 `SKILL.md` 和评分示例，程序另加 JSON 契约。网页离线改判使用 `web/scoring.js`，与 Python 共用回归样本。

```mermaid
flowchart TB
    subgraph UI["L1 · 展示与交互层 (Streamlit 双视图 · 免 Key 回放 + 实时调用)"]
        WB["视图 A：教师批改与人工复核台<br/>证据行双向高亮 · 4 大场景直达 · 改判并确认锁分"]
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
        AUD["审计记录与飞轮导出<br/>AuditRecord → 标准 RubricBench Case"]
        SM --> AUD
    end

    subgraph EVAL["L3-B · RubricBench 评测框架"]
        DS["分层对抗评测集<br/>v0.2 回归基线 + Hard 6 类对抗集 (60 份 / 138 点)"]
        RUN["自动化消融引擎<br/>run_eval.py (多模型 × 3策略 × k次一致性)"]
        MET["风控与 ROI 指标<br/>MRR / FAR / ASR / EHR / QWK / 自动出分精确率"]
        DS --> RUN --> MET
    end

    SK["原生 Agent Skill<br/>SKILL.md (v0.5) & references/"] -. "判分规则" .-> INF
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
| **引文真伪核验** | 正分无证据、编造行号、把题干/参考答案抄成学生原句 | 严格连续原文核验失败即降级 `review`（`UNGROUNDED_QUOTE`） |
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
- **视图 A · 教师批改与人工复核台**（[1_Grading_Workbench.py](app/pages/1_Grading_Workbench.py)）：顶部内置 4 大经典对抗场景一键直达，点击右侧得分点实时高亮左侧学生原文行；支持教师聚焦 `review` 项改判并确认锁分（`finalized`）、生成审计记录并一键导出为 RubricBench 飞轮用例；支持填入 DeepSeek API 或本地 Ollama 现场改写学生作答测试防注入。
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
  --output-dir eval/runs/deepseek-chat-hard-v05

# 3. 本地 GPU（例如 RTX 4070 + Ollama 运行 Qwen3.5-9B）
python3 eval/run_eval.py \
  --model qwen3.5:9b \
  --base-url http://localhost:11434/v1 \
  --api-key ollama --reasoning-effort none --retry-policy adaptive --workers 1 --verbose \
  --output-dir eval/runs/qwen35-9b-hard-v05

# 4. 汇总 eval/runs/ 下全部真实评测为跨模型对比榜单
python3 eval/summarize_runs.py --output eval/LEADERBOARD-v05.md
```

---

## 仓库结构

```text
rubric-grader/
├── SKILL.md                         # 原生 Agent Skill 入口（v0.5）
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
