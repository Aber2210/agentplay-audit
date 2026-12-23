# 无限上下文策略

## 1. 目标

让任何一次新会话、压缩后的摘要或中断后的恢复，都能只读磁盘就重建：
当前目标、已完成/未完成项、关键决策、证据与验证结果、下一步。对话上下文视为可随时丢弃的缓存。

## 2. 磁盘结构

| 文件 | 作用 |
| --- | --- |
| `AGENTS.md` | 入口与强制门禁 |
| `docs/context/STRATEGY.md` | 本策略：恢复、检查点、压缩与台账规范 |
| `docs/context/LEDGER.json` | 结构化事实来源：阶段、任务、决策、风险、验证、checkpoint |
| `docs/context/LEDGER.md` | 由 `scripts/context_gate.py` 从 JSON 生成的可读台账 |
| `.audit/` | 外部审计报告与机器发现（审查证据，不是任务状态来源） |
| `.workbuddy/memory/` | 本机跨会话笔记（被 `.gitignore` 忽略，不能替代项目台账） |

## 3. 状态模型

- **任务状态**：`pending` → `in_progress` → `done` / `deferred` / `blocked`。
- `done` 必须同时有 `evidence`（改了什么、在哪）与 `verification`（如何验证、结果）。
- `deferred`/`blocked` 必须写明原因或阻塞条件。
- 决策追加到 `decisions`，风险记录在 `risks`，命令验证结果追加到 `verification`。
- 每个 checkpoint 都记录 `strategy_review`，说明为什么当前策略仍适用或做了哪些调整。

## 4. 节点与检查点协议

节点定义为：完成一个可独立验证的任务、完成一批相关修改、做出影响范围的架构/取舍决策、开始下一批前、或预计上下文即将压缩时。

每个节点必须执行：

1. 读取当前任务与未决事项，确认下一步范围。
2. 回顾上下文策略：当前对话中是否还有只在对话里、未落盘的关键信息？是否有新的风险/取舍需要改计划？
3. 更新 `docs/context/LEDGER.json`（任务状态、证据、验证、决策、风险）。
4. 运行：
   ```bash
   python scripts/context_gate.py checkpoint --repo . \
     --title "<节点标题>" --strategy-review "<策略回顾结论>" [--stage "<阶段>"]
   ```
   脚本写入 JSON、追加 checkpoint、刷新 `updated_at` / `context_strategy.reviewed_at` 并重建 `LEDGER.md`。
5. 运行 `python scripts/context_gate.py check --repo .`，必须 PASS。

收尾前必须运行 `python scripts/context_gate.py check --repo . --final`；`make check` 与 CI 也会执行该门禁。

## 5. 压缩 / 恢复协议

**压缩前（或预感到上下文将满时）**：

- 立即停止扩展新工作；把正在进行的任务的当前判断、已改文件、未验证项、下一步写入台账；
- 执行一次 checkpoint，把任何仅存在于对话中的信息固化到 JSON / 决策 / 证据中；
- 如上下文已经接近极限，宁可提前 checkpoint，不要等到无法完整落盘。

**恢复时**：

1. 读 `AGENTS.md`、本策略、`docs/context/LEDGER.md`。
2. 运行 `python scripts/context_gate.py check --repo .`。
3. 运行 `git status --short` / `git diff --stat` 核对磁盘真实状态与台账一致。
4. 如有冲突，以磁盘/可复现命令为准，立即修正台账并 checkpoint。
5. 从台账中第一个非终态任务继续，不凭记忆重建已完成工作。

## 6. 可行性评估与范围调整

- 每批开始前评估：改动是否局部、是否有测试接缝、是否影响公开格式/隐私/无网络/无运行时依赖四条项目约束。
- 低风险、可验证的缺陷优先；大范围风险（删除公共模块、合并两套解析器、拆分巨型文件、改公共 API）可延期，但必须在 `decisions` 写明原因和后续触发条件。
- 范围调整必须更新台账，并以 checkpoint 记录策略回顾。

## 7. 门禁语义

`scripts/context_gate.py check` 校验：

- 策略文件存在；
- 任务状态合法、`done` 有证据和验证、`deferred/blocked` 有原因；
- 决策/验证记录非空、checkpoint 存在且最新 checkpoint 的策略回顾与 `context_strategy.reviewed_at` 一致；
- `gate.last_checkpoint` 与最新 checkpoint 一致。

`--final` 额外要求所有任务处于 `done` 或 `deferred`，用于最终交付与 `make check`。
