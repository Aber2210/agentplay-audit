# 无限上下文机制与强制门禁（必须遵从）

本仓库用磁盘保存可恢复的长期工作上下文。对话只是可随时丢弃的缓存；任何关键判断、证据、决策、风险与下一步，只有写入磁盘台账并通过门禁后才算成立。

> **适用范围**：本文件约束在本仓库中执行任务的 AI agent 会话与维护者上下文延续工作流。人类贡献者的代码提交规范见 `CONTRIBUTING.md`：外部贡献者做纯代码验证可运行 `make lint test` 与 `python3 scripts/check_clean.py --strict`，非任务本身需要时不应在代码 PR 中改动 `docs/context/`。`make check` 与 CI 目前仍按第 5 条执行最终台账门禁（在任务未全部 `done`/`deferred` 时按设计返回非零）。

## 权威文件

- 策略：`docs/context/STRATEGY.md`
- 机器可读唯一事实来源：`docs/context/LEDGER.json`
- 人类可读台账：`docs/context/LEDGER.md`（只能由 `scripts/context_gate.py` 生成，禁止手工编辑）
- 门禁脚本：`scripts/context_gate.py`

## 强制门禁（未执行不得声称完成）

1. **恢复上下文 / 开始新会话时**：
   - 先读本文件与 `docs/context/STRATEGY.md`；
   - 运行 `python scripts/context_gate.py check --repo .`，再读 `docs/context/LEDGER.md`（重点看顶部「全局下一步」与各任务 `next_action`）；
   - 运行 `git status --short` 与 `git rev-parse HEAD` 对照台账中的 commit 与证据；摘要说与磁盘不一致时以磁盘复核结果为准。
2. **每个节点 / 里程碑**（完成一个可验证任务或一批修改、做出影响范围的决策、准备开始下一批，或**预计上下文即将压缩 / 即将进行大批量工具调用前**）：
   - 回顾当前上下文策略是否仍适用（哪些信息只在对话里没落盘？有哪些新风险/取舍？沙箱或 hook 行为是否变化？），需要调整时先更新 `docs/context/STRATEGY.md`；
   - 更新 `docs/context/LEDGER.json`：任务状态（`in_progress` 必须写清当前进展 `notes` 与 `next_action`，`done` 必须写非空 `evidence` 与 `verification`，`deferred` 必须写原因 `notes` 与恢复触发条件 `next_action`）、追加 `decisions`、`verification` 命令结果、`risks`；
   - 立即执行：
     `python scripts/context_gate.py checkpoint --repo . --title "<节点>" --strategy-review "<策略回顾结论>" --stage "<阶段>" --next-action "<压缩恢复后第一步做什么>"`
     （脚本写入 `LEDGER.json`、追加带 `git_head` 的 checkpoint、重建 `LEDGER.md` 并自检一致性）；
   - 确认 `python scripts/context_gate.py check --repo .` PASS。
3. **禁止手改 `LEDGER.md`**：`check` 会比对 JSON 与 Markdown 渲染结果，发现漂移直接 FAIL；若需改内容，改 `LEDGER.json` 后立刻 `checkpoint`。
4. **最终交付前**：所有任务必须为 `done` 或带理由和恢复触发条件的 `deferred`（`blocked`/`pending`/`in_progress` 一律不得交付），运行 `python scripts/context_gate.py check --repo . --final` 必须 PASS。
5. `make check` 与 CI 都会执行 `context_gate.py check --repo . --final`；任务证据命令必须真实运行过，禁止口头完成。

## 任务执行原则

- 先评估可行性再动手；可行项按批次实现并配测试，高风险或超出范围的大改动可带理由 `deferred`，但必须写明触发条件与决策依据。
- 不因小问题停下等待确认：用户已授权自行评估推进直至目标完成；只有不可逆的外部副作用（如推送远端、对外发消息、删除他人数据）或真正硬阻塞才停下并如实报告。
- 本机环境纪律：沙箱开启时临时文件与复现脚本只写仓库内 `.remediation-work/`（已被 gitignore）；不要把脚本放到含同名 `inspect.py` 的外部临时目录；自定义脚本用 `python -I <绝对路径>` 运行；工具偶发 `PreToolUse ... timed out after 3000ms` 时减少并行调用数并重试。
