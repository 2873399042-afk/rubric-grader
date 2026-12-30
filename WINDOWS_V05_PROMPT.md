# Rubric Grader v0.5.0 · Windows 本地评测任务

> 将本文件交给 Windows 端的 Codex 或其他能操作终端的编程助手，发送「请按 WINDOWS_V05_PROMPT.md 执行默认评测，完成后给我结果和交接压缩包路径」。也可以直接粘贴全文。

请在这台 Windows 主机上**实际运行并跟踪评测直到结束**。仓库为 [2873399042-afk/rubric-grader](https://github.com/2873399042-afk/rubric-grader)，固定版本 `v0.5.0`。使用本机 Ollama 的 `qwen3.5:9b`，目标环境为 RTX 4070 12 GB、单并发、16K 上下文。请用中文汇报。

## 1. 保护原有工作

- 旧 Windows 仓库可能有本机适配代码和未同步的 `eval/runs/qwen35-9b-hard`、`eval/runs/qwen35-9b-real`。只读检查并记录这两个目录是否存在。不要在旧目录执行拉取、重置、清理、覆盖、提交或推送。旧结果单独保留，不并入本次报告。
- 在独立目录检出标签。若本次任务已中断，回到同一目录核对版本后续跑。不要用其他代码版本接续断点。不要替换模型、调用云端接口、修改细则或标注、自动下载模型、保存原始回复或上传结果。
- 以下命令适用于 PowerShell 5.1 或 7。在同一会话运行。先确认 Git、Python 3.9+、Ollama 可用。若 Python 命令为 `py -3`，请统一替换下文的 `python`。每步检查退出码，失败先定位原因。

```powershell
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"
$env:PYTHONDONTWRITEBYTECODE = "1"
$repo = Join-Path $HOME "rubric-grader-v050-windows"
if (-not (Test-Path -LiteralPath $repo)) {
    git clone --branch v0.5.0 --single-branch https://github.com/2873399042-afk/rubric-grader.git $repo
    if ($LASTEXITCODE -ne 0) { throw "Clone failed" }
}
Set-Location -LiteralPath $repo
$sha = git rev-parse HEAD
if ($LASTEXITCODE -ne 0) { throw "Not a Git checkout" }
$tagSha = git rev-parse "refs/tags/v0.5.0^{commit}"
if ($LASTEXITCODE -ne 0 -or $sha -ne $tagSha) { throw "Unexpected version" }
git remote get-url origin
git status --short
git diff --quiet HEAD --
if ($LASTEXITCODE -ne 0) { throw "Tracked files were modified" }
python -c "import sys; print(sys.version); assert sys.version_info >= (3,9)"
if ($LASTEXITCODE -ne 0) { throw "Python 3.9+ required" }
python -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { throw "Unit tests failed" }
python eval/check_isolation.py
if ($LASTEXITCODE -ne 0) { throw "Isolation check failed" }
foreach ($ds in @("hard_adversarial","real_scans_v1_1","tier_boundaries")) {
    python eval/validate_dataset.py "eval/datasets/$ds"
    if ($LASTEXITCODE -ne 0) { throw "Dataset check failed" }
}
```

确认远端属于上述项目。若目录已被其他项目占用或有本地代码改动，保留它，改用新的空路径。检查 README、`eval/handoffs/2026-12-29-qwen35-9b.md` 和 `eval/run_eval.py --help`。本版预期 43 项单测通过。

## 2. 核实 Ollama

若服务已在运行，先检查服务状态。若需启动，另开一个 PowerShell 窗口执行下面两行，保留该窗口。已有服务占用端口时不要重复启动或强制结束其他任务。

```powershell
$env:OLLAMA_CONTEXT_LENGTH = "16384"
ollama serve
```

回到评测窗口。记录实际版本、模型摘要、量化和显卡信息。旧交接记录中的模型 ID 前缀为 `56671c2ab938`，如有变化请注明。`--context-length` 只记录元数据。用 `ollama ps` 在模型加载后核实实际上下文。若未达到 16384，先处理服务配置，再用新目录正式跑分。

```powershell
ollama --version
ollama list
ollama show qwen3.5:9b
$models = (Invoke-RestMethod -Uri "http://127.0.0.1:11434/api/tags" -TimeoutSec 15).models
$model = $models | Where-Object { $_.name -eq "qwen3.5:9b" } | Select-Object -First 1
if (-not $model -or -not $model.digest) { throw "Local qwen3.5:9b missing" }
$model | Select-Object name,digest,details
if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) { nvidia-smi }
```

## 3. 先做两份冒烟，再执行四组正式评测

先跑下方公共设置和 `smoke`。在第二个终端执行 `ollama ps`，检查上下文、设备占用和响应。若两份均失败、服务持续报错或实际配置不符，先解决环境问题，再开始正式批次。禁止仅凭进程退出码判定成功。正式评测中个别失败应保留记录，继续其他作答。

```powershell
$common = @(
    "--model","qwen3.5:9b","--base-url","http://127.0.0.1:11434/v1","--api-key","ollama",
    "--model-version",$model.digest,"--context-length","16384","--reasoning-effort","none",
    "--temperature","0","--seed","42","--max-tokens","1600","--workers","1","--repeats","1",
    "--ablation-mode","paired","--retry-policy","adaptive","--max-retries","2",
    "--max-regenerations","1","--timeout-seconds","180","--checkpoint-every","5","--verbose"
)
if ($model.details.quantization_level) {
    $common += @("--quantization",$model.details.quantization_level)
}
$batch = "qwen35-9b-v050"
function Invoke-RubricEvaluation {
    param([string]$Name, [string]$Dataset, [string]$PromptProfile, [string]$Mode,
          [string[]]$Extra = @(), [switch]$RetryFailed)
    $dir = "eval/runs/$batch-$Name"
    $params = $common + @("--dataset","eval/datasets/$Dataset","--prompt-profile",$PromptProfile,
                          "--output-mode",$Mode,"--output-dir",$dir) + $Extra
    if (Test-Path -LiteralPath "$dir/manifest.json") {
        if ($RetryFailed) { $params += "--retry-failed" } else { $params += "--resume" }
    }
    python eval/run_eval.py @params
    if ($LASTEXITCODE -ne 0) { throw "Run interrupted: $Name" }
    $report = Get-Content -LiteralPath "$dir/comparison.json" -Raw -Encoding UTF8 | ConvertFrom-Json
    $report.meta.usage_all_repeats | Format-List
    if ($report.meta.usage_all_repeats.final_failures -gt 0) {
        Write-Warning "Inspect $dir/failures.jsonl"
    }
}
$probe = @("--strategies","skill_only","skill_verifier","--cases","Q06_C02","Q08_C03")
Invoke-RubricEvaluation -Name smoke -Dataset hard_adversarial -PromptProfile adaptive -Mode point_only -Extra $probe
ollama ps
```

正式批次按下表顺序串行运行。每份作答单独请求 Baseline，两种 Skill 策略共用一次推理。四组合计 **192 次计划推理**，另有 2 次冒烟，重试和重新生成另计。

| 批次 | 作答数 | 计划推理 | 目的 |
| --- | ---: | ---: | --- |
| hard | 60 | 120 | 48 份正式细则和 12 份草案，核查注入、污损与互斥聚合 |
| real11 | 12 | 24 | 主表 10 份，R01_S01、R07_S01 两份单列 |
| tiers-points | 12 | 24 | 同一分档边界集的逐点对照 |
| tiers-criteria | 12 | 24 | 启用条件分档，和上一组逐题比较 |

```powershell
$overlay = @("--rubric-overlay","eval/rubrics/tier_boundaries.json")
Invoke-RubricEvaluation -Name hard -Dataset hard_adversarial -PromptProfile adaptive -Mode point_only
Invoke-RubricEvaluation -Name real11 -Dataset real_scans_v1_1 -PromptProfile adaptive -Mode point_only
Invoke-RubricEvaluation -Name tiers-points -Dataset tier_boundaries -PromptProfile compact -Mode point_only
Invoke-RubricEvaluation -Name tiers-criteria -Dataset tier_boundaries -PromptProfile compact -Mode criteria -Extra $overlay
```

**恢复规则**　终端中断后重新执行环境设置、公共参数、函数及相同批次命令。函数对已存在清单的批次自动使用 `--resume`。清单不匹配时不要修改清单、删断点或强行合并。若要完整重测，另设 `$batch`。保留首次失败情况、原因和用量。确认为短暂服务故障时，先把对应目录完整复制到仓库外，再在同一命令末尾加 `-RetryFailed` 补跑一次。保留首跑与补跑两套结果，禁止循环重跑筛选高分。

默认只执行以上任务。若我另行要求分析提示词和输出格式的单独贡献，可用以下两个对照。它们各增加 120 次计划推理，和 hard 组使用相同模型及数据。

```powershell
Invoke-RubricEvaluation -Name hard-full -Dataset hard_adversarial -PromptProfile full -Mode full
Invoke-RubricEvaluation -Name hard-adaptive -Dataset hard_adversarial -PromptProfile adaptive -Mode full
```

## 4. 验收并生成交接包

1. 逐组核对 `manifest.json`、`checkpoint.jsonl`、`failures.jsonl`、`comparison.json`、`comparison.md`，以及每种策略的 `predictions.json` 和 `report.json`。从 `meta` 核实模型和策略、`shared_skill_inference=true`、答卷数、实际请求数、重试次数、最终失败数、总 token 数。核对每个策略预测 ID 完整无重复。零字节的失败清单表示没有终态失败。
2. 在仓库外新建带时间戳的交接文件夹，写入 UTF-8 的 `rubricbench_handoff_memory.md`。记录 Git SHA、标签、模型摘要、量化、服务版本、实际上下文、GPU、运行参数、每组开始和结束时间、总耗时、异常与重跑情况。标明 `reasoning_effort=none` 是发送的参数。未确认的服务行为请标为未知。
3. 按批次和策略汇总逐点一致率、多档一致率、QWK、漏复核率、错误放行数、自动正确出分数及分母、自动出分精确率、人工处理数和归一化总分 MAE。重点引用 `release_metrics` 与 `paired_effects`。列出校验器拦截错点、误拦正确点以及放行错点的案例 ID。空指标写「无可比分母」。不要相加共享响应的两行用量。
4. 单列 R01_S01、R07_S01，核查 Q06_C02、Q08_C03 是否仍有解析失败。比较两组边界题的条件判断、可能分档和误判原因。历史 Real v1 与本次 v1.1 的主表分母不同。旧 Qwen 记录是独立请求实验，不能将跨版本差异直接归因于校验器。
5. 将本次四个正式批次和冒烟目录按原相对路径 `eval/runs/...` 复制到交接文件夹，若有补跑再附首跑副本。仅复制本任务生成的结果与交接说明。排除凭据、`.git`、原始模型回复、旧历史批次、图片和个人信息。生成 SHA-256 文件清单并压缩为 ZIP，解压到临时目录校验清单。若旧 Qwen 两个批次存在，请单独报告路径，避免混批。
6. 最后给我中文结论、各组完成情况、失败项、交接 Markdown 和 ZIP 的绝对路径及 ZIP 的 SHA-256。若受阻，列明已完成批次、断点位置与具体恢复命令，保留现场。不要替我推送到 GitHub。
