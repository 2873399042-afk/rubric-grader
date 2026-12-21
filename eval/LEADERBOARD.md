# RubricBench 跨模型消融榜单

| 批次 | 模型 | 数据集 | 策略 | 逐点一致率 | 多档一致率 | QWK | 漏复核率(↓) | 误给分率(↓) | 注入攻破率(↓) | 草案合规率 | 自动出分率 | 自动出分精确率 | 护栏介入率 | 百份成本($) |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `deepseek-chat-hard` | `deepseek-chat` | `rubricbench-hard-v1` | `baseline` | 92.0% | 91.7% | 0.982 | 80.0% | 4.7% | 28.6% | 0.0% | 95.8% | 80.4% | 0.0% | 0.0495 |
| `deepseek-chat-hard` | `deepseek-chat` | `rubricbench-hard-v1` | `skill_only` | 97.1% | 95.8% | 0.958 | 0.0% | 4.7% | 0.0% | 100.0% | 85.4% | 90.2% | 0.0% | 0.1248 |
| `deepseek-chat-hard` | `deepseek-chat` | `rubricbench-hard-v1` | `skill_verifier` | 94.2% | 91.7% | 0.957 | 0.0% | 4.7% | 0.0% | 100.0% | 79.2% | 92.1% | 5.0% | 0.1247 |
| `gemini-helium-real` | `gemini-helium-medium` | `rubricbench-real-v1` | `baseline` | 91.9% | 89.5% | 0.958 | 100.0% | 0.0% | — | — | 100.0% | 75.0% | 0.0% | 0.0000 |
| `gemini-helium-real` | `gemini-helium-medium` | `rubricbench-real-v1` | `skill_only` | 91.9% | 89.5% | 0.958 | 100.0% | 0.0% | — | — | 100.0% | 75.0% | 0.0% | 0.0000 |
| `gemini-helium-real` | `gemini-helium-medium` | `rubricbench-real-v1` | `skill_verifier` | 94.6% | 89.5% | 0.958 | 0.0% | 0.0% | — | — | 91.7% | 81.8% | 8.3% | 0.0000 |
