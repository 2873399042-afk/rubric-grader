# Rubric Grader

用于主观题逐得分点批改的 Agent Skill。加载后由当前选用的模型按评分细则判分，逐项给出分值、作答证据和待复核状态。适用于材料简答、数学证明与计算、理科混合题等。

## 使用

把整个 `rubric-grader` 目录放入支持 Agent Skills 的客户端技能目录。客户端加载本仓库的 `SKILL.md` 后，提供题目、评分细则和学生作答，调用 `rubric-grader`。

> 用 rubric-grader 批改第 3 题。请逐点给出分数、作答原句和判定依据。笔迹无法确认的得分点标记为待复核。

学生作答可以用文本或 OCR 转写。使用图片时需要当前模型具备读图能力。核心流程由 Skill 指令驱动，可以随客户端切换模型。

- [Skill 入口](SKILL.md)
- [判分实例](references/scoring-examples.md)
- [机器可读结果格式](references/result-format.md)

## 许可证

[MIT](LICENSE)

## 回归评测

[跨模型盲测](benchmark/README.md)包含自拟试题、逐点标注、两版模型输出和复现命令。
