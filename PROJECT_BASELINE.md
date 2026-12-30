# Rubric Grader 项目基线（v0.3 历史快照）

> 本文保留 v0.3 的检查结论。当前版本的使用方法和已更新的行为见 [README](README.md)。

本记录对应 [main 的 2992dac](https://github.com/2873399042-afk/rubric-grader/tree/2992dac4bed893ae89bb3418123b89b439912a99)（v0.3.0）。文中路径相对该仓库根目录。当前工作区已检出该提交，本地 rubric-grader 分支跟踪 origin/main。78 个受版本控制的文件均与 GitHub 快照逐字节一致。

## 系统要解决的决策

给教师一份可逐点核查的批改结果。模型根据细则理解学生表达，程序检查分档、引文、合分和状态，教师处置有疑义的判定。看结果时要同时问三件事：有多少答卷能自动出分，其中多少终分正确，哪些本应复核的点被放过了。

项目从独立 Agent Skill 起步，v0.2 加入盲测与同模型对照。两组 Codex 在同模型对照中均为 36/36，基础题难以区分策略。v0.3 加入多档分、对抗题、确定性校验、人工复核与对照评测。历史数据在 `benchmark/`，当前评测在 `eval/`。

## 从答卷到教师复核

| 入口或模块 | 责任与约束 |
| --- | --- |
| `SKILL.md`、`references/` | 独立 Agent 使用的判分规则、例子和结果格式。模型先定位作答证据，再解释符合哪一档。 |
| `src/rubric_grader/schemas.py`、`normalizer.py` | QuestionSpec 区分正式细则与草案，StudentAnswer 持有带编号的文本行。实时文本去除空行后编号，数据集沿用现有行号。注入和污损信号主要靠正则检测。 |
| `prompt_builder.py`、`llm_client.py` | baseline 使用简短说明和 JSON 约束。两种 Skill 策略加载规则、示例并标出不可信作答边界。客户端调用 OpenAI 兼容接口，解析或轻量修复 JSON，记录延迟、用量和估算成本。 |
| `pipeline.py`、`verifier.py` | GradingPipeline.grade 统一编排。仅 skill_verifier 校验得分点、引文、注入行、污损、理由与分值冲突，并重算总分和状态。其余策略保留模型判定用于对照。 |
| 人工改判 | apply_human_override 复制结果，记录原判、校验后判分、教师分数和理由，重新聚合。export_as_eval_case 导出作答、期望和审计记录。保存为文件后仍需核对证据锚点和标注才能并入数据集。 |
| `app/` 和 `web/` | Streamlit 通过 Python 引擎改判。独立网页由静态数据包回放，实时评分设计为请求 /api/grade。网页另用 JavaScript 实现聚合、改判和导出，规则改动时要检查两端。 |

### 后续开发应保留的判分语义

- 得分点有 awarded、zero、review 三态。0 表示可以判定未得分，null 表示尚不能确定。关键污损只影响相关点。良性错字和等价单位按细则处理。
- 正式细则以输入的 point_id 和 allowed_scores 为准。缺项、越档、证据不可信等情况转复核。解析失败时，校验策略为正式细则补齐待复核点。
- 整题的 subtotal 是已确认小计，final_score 是终分。互斥解法取最高已确认分，另加组外分并封顶。Q04_C05 已确认 4 分，另一组最高只能追平，因此可 scored。Q04_C06 已确认 2 分，另一组有机会达到 4 分，应 review 并保留空终分。
- 只有参考答案时，自动批改为 draft / provisional，终分为空。教师处理完所有点可转 finalized。导出草案评测样例时，期望仍是 provisional。
- 使用真实答卷时继续保留脱敏边界。Real 提供手写卷的文本转写及标记，原图和身份信息不入库。本次评测没有覆盖从图像识别文字的过程。

## 评测基准与解释

Hard 有 10 题、60 份答卷，其中 48 份正式细则答卷共 138 点（96 个多档点、10 个待复核点），另有 12 份草案作答。Real 有 12 题、12 份答卷、37 点，其中 19 个多档点、1 个待复核点。以下数字按仓库预测重算。

| 数据集及模型 | 策略 | 逐点一致 | 自动出分 / 正式答卷 | 终分正确 / 自动出分 | 漏复核 / 应复核点 |
| --- | --- | ---: | ---: | ---: | ---: |
| Hard · deepseek-chat | baseline | 127/138 | 46/48 | 37/46 | 8/10 |
| Hard · deepseek-chat | skill_only | 134/138 | 41/48 | 37/41 | 0/10 |
| Hard · deepseek-chat | skill_verifier | 130/138 | 38/48 | 35/38 | 0/10 |
| Real · gemini-helium-medium | baseline | 34/37 | 12/12 | 9/12 | 1/1 |
| Real · gemini-helium-medium | skill_only | 34/37 | 12/12 | 9/12 | 1/1 |
| Real · gemini-helium-medium | skill_verifier | 35/37 | 11/12 | 9/11 | 0/1 |

- Hard 的校验组有两份解析失败（Q07_C05、Q07_C06）。Q04_C04 的模型理由写 1 分，数值却填 2 分，校验器将其交教师复核。Real 的 R08_S01 因涂改重叠被拦截。另两处真实分档错误 R01_S01、R07_S01 仍需语义判断。
- 两种 Skill 策略各自请求模型。补充实验将已序列化的 skill_only 预测送入同一版校验器，Hard 逐点仍为 134/138，自动出分从 41 份变为 40 份，正确仍为 37 份。Q04_C06 被转复核，Q02_C06 小计被纠正。Real 得到 35/37，自动出分中 9/11 正确。该实验复用结构化结果，未还原原始模型响应。
- `eval/metrics.py` 的逐点一致含 null 匹配，QWK 和 MAE 只比较双方都有数值的有效点。自动出分精确率只看自动放行的正式答卷是否应放行且终分一致。草案另查状态、小计区间与必要复核项。证据评测统计行号与锚点命中，不能据此证明引文支持该得分。
- `eval/run_eval.py` 多次运行时首轮用于主报告，其他轮用于一致性。真实推理不向模型发送 expected 标签。mock-noisy 使用标注合成错误，只用于测试。两套数据所用模型不同，表中不能直接作模型排名。

## 已核实的实现边界

1. 独立 Web 服务启动时报 ImportError。web/server.py 导入 DATASET_DIR，而 web/build_data.py 现已使用 DATASETS。静态数据包内容与重建结果相符（忽略时间戳）。Streamlit 可发现两类快照，题目与标注读取仍固定在 Hard。
2. 正分要求逐字证据，但校验器允许近似匹配。已用最小样例验证，合法行号配 text=null 也可能通过。程序无法独立判定学科语义是否正确。
3. 在核心接口直接调用 apply_human_override，若所有点已有分数，空改判列表也能令草案 finalized 且没有审计记录。当前记录可导出，未见不可篡改的持久化存储。
4. 导出期望状态用“是否还有空分值”判定，未完全复用互斥组聚合规则。若导出 Q04_C05 这类样本，应核对整题状态与终分是否一致。

## 验证记录

在临时快照中使用 Python 3.9.6 完成 Python 编译、16 个单测、两套数据集校验和 Hard 三策略各两轮离线冒烟。复算历史 6 份结果、当前 6 份模型报告和 3 份模拟报告，重建榜单与仓库一致。未调用在线模型，未进行浏览器交互验收。当前 CI 覆盖 Hard、Python 单测和模拟跑分，未覆盖独立 Web 服务启动与 Real 校验。

在仓库根目录可运行以下离线检查。

```sh
python3 -m unittest discover -s tests -v
python3 eval/validate_dataset.py eval/datasets/hard_adversarial
python3 eval/validate_dataset.py eval/datasets/real_scans
python3 eval/run_eval.py --model mock-noisy --repeats 2 --output-dir "$(mktemp -d)"
python3 web/server.py --help
```

最后一条用于复现当前导入错误。
