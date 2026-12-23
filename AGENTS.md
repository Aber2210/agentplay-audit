# 无限上下文机制与强制门禁

本仓库用磁盘保存可恢复的长期工作上下文，避免长任务依赖对话缓存或上下文压缩摘要。

## 权威文件

- 策略：`docs/context/STRATEGY.md`
- 机器可读台账：`docs/context/LEDGER.json`（唯一事实来源）
- 人类可读台账：`docs/context/LEDGER.md`（由脚本生成，不手工编辑）
- 门禁脚本：`scripts/context_gate.py`

## 必须遵从的门禁

以下要求是强制的，不是建议。未执行门禁不得声称节点或任务完成。

1. **恢复上下文时**：先读本文件、`docs/context/STRATEGY.md`，再运行
   `python scripts/context_gate.py check --repo .`，然后查看 `git status --short` / `git diff`。
   摘要或记忆与磁盘、台账冲突时，以磁盘和复核结果为准。
2. **每个节点/里程碑完成时**（一项任务完成、一批修改落地、重要决策产生、准备开始下一批）：
   - 回顾当前上下文策略是否仍适用，并记录结论；
   - 更新 `docs/context/LEDGER.json`：任务状态、证据、验证、决策、风险；
   - 运行
     `python scripts/context_gate.py checkpoint --repo . --title "<节点>" --strategy-review "<回顾结论>"`
     让脚本写入 JSON、追加 checkpoint 并重新生成 `docs/context/LEDGER.md`；
   - 运行 `python scripts/context_gate.py check --repo .` 确认通过。
3. **预计上下文即将压缩、或单轮工具调用/改动量较大时**：立即把未完成项、决策、证据与下一步写入台账并执行上述 checkpoint；恢复后从台账重建认知，不凭记忆续作。
4. **最终交付前**：运行 `python scripts/context_gate.py check --repo . --final`，所有任务必须为 `done` 或带理由的 `deferred`，否则不得结束。
5. `make check` 会执行 `scripts/context_gate.py check --final`；CI 也执行同一门禁。

## 任务执行原则

- 先评估可行性再动手；可行项按批次实现并测试，高风险/大范围重构可带理由 `deferred`，但必须写入决策台账。
- 每个 `done` 任务必须有证据（文件/测试/命令）和验证结果，不接受口头完成。
- 不因小问题停下等待确认（用户已授权自行评估推进）；仅不可逆外部动作或硬阻塞才停止并如实报告。
