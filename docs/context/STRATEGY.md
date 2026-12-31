# 无限上下文策略（优化版）

## 1. 目标与原则

让任何一次新会话、宿主重启、进程被杀或上下文压缩后的恢复，都能只读磁盘在几分钟内重建：当前目标、基线 commit、已完成批次、每批真实测试证据、关键取舍与风险、**明确的下一步动作（`next_action`）**。
对话上下文只是寄存器/缓存，不作事实来源。

## 2. 磁盘结构与读写纪律

| 路径 | 角色与写入规则 |
|---|---|
| `AGENTS.md` | 入口与强制门禁摘要，约束所有接手 agent |
| `docs/context/STRATEGY.md` | 本策略：状态模型、节点、压缩恢复、环境纪律 |
| `docs/context/LEDGER.json` | 唯一机器事实来源；人工/agent 只改 JSON，随后立即 `checkpoint` |
| `docs/context/LEDGER.md` | 由 `scripts/context_gate.py` 渲染；`check` 强制校验与 JSON 同步，禁手改 |
| `scripts/context_gate.py` | 门禁脚本：`init` / `check [--final]` / `checkpoint` |
| `.remediation-work/` | 本机临时脚本、复现证据 JSON、压测日志（gitignored，位于仓库内，兼容开启的沙箱）。属临时目录：正式报告应先归档进 tracked `docs/reviews/` 或评估文档，清理时严禁穿透 Junction |
| `.audit/`、`_tpir/` | 审查证据目录（gitignored，不是任务状态来源） |

## 3. 状态模型与字段要求

- 任务状态：`pending` → `in_progress` → `done` / `deferred`（`blocked` 仅用于外部硬阻塞，交付前必须消除或转为带理由的 `deferred`）。
- `done`：必须同时有非空 `evidence`（改了哪些文件、机制变化）和 `verification`（实际运行的命令与真实结果，含通过数/退出码），二者缺一 `check` 拒绝。
- `in_progress`：必须写 `notes`（当前已做/卡在哪）与 `next_action`（下一步具体动作），否则无法安全压缩恢复。
- `deferred`：必须写 `notes`（为什么延期：风险/兼容性/超出范围依据）与 `next_action`（触发恢复的条件）。
- 顶层 `next_action`：只要存在非终态任务，就必须非空，`checkpoint --next-action` 在每次节点显式刷新。
- `decisions`：追加式记录（`id/at/decision/rationale`），不删旧决策，改主意时新增决策说明取代关系。
- `verification`：追加每次关键命令验证结果（`at/command/result`）。
- `risks`：记录风险、缓解与状态（台账实际使用 `open`/`mitigated`/`closed`；外部环境无法本机闭环的风险保持 `mitigated` 并写明边界）。

## 4. 节点与压缩协议（强制）

节点定义：完成一个独立可验证批次、落地一批修改并跑过测试、做出影响范围/兼容性的决策、准备开始下一批、或预感到上下文将满/即将做大工具调用突发。

步骤（顺序不可省）：
1. 回顾策略：本阶段是否有只存在于对话、未落盘的信息？是否有新的环境/工具坑需要写进策略？范围是否需要带理由调整？
2. 更新 `LEDGER.json`（任务证据/验证/next_action、决策、验证记录、风险）。
3. 运行：
   `python scripts/context_gate.py checkpoint --repo . --title "<节点名>" --strategy-review "<回顾结论>" --stage "<阶段>" --next-action "<下一步具体动作>"`
4. 运行 `python scripts/context_gate.py check --repo .`（checkpoint 内部已含 check，单独跑一遍确认 shell 退出码 0）。

## 5. 恢复协议

1. 读 `AGENTS.md` 与本文件，运行 `python scripts/context_gate.py check --repo .`。
2. 读 `docs/context/LEDGER.md` 顶部「全局下一步」与首个非终态任务的 `notes`/`next_action`。
3. 运行 `git status --short`、`git rev-parse HEAD`、`git log --oneline -5` 核对台账最后一个 checkpoint 的 `git_head`；若磁盘上有未提交改动，先看 `git diff --stat` 判断是已验证未提交批次还是中断现场。
4. 不凭记忆续作，从台账 `next_action` 继续；若台账与实际磁盘冲突，以可复现命令结果为准并立即 checkpoint 修正。

## 6. 修复工程的不可违反约束（来自 README / CONTRIBUTING / SECURITY）

1. **隐私脱敏硬规则**：map、日志、API 响应不暴露 prompt 文本、assistant 文本、工具输入输出、文件内容、命令参数（verb 以外）、凭据。
2. **零新增外联**：唯一网络调用是用户 opt-in 的 `account.py` 邮件订阅，且受 `DO_NOT_TRACK`/`AGENTPLAY_NO_NETWORK` 阻断；测试订阅只用 `127.0.0.1` 本机假端点或 `AGENTPLAY_NO_NETWORK=1`，禁止打真实外部地址。
3. **零 Python 运行时依赖**：`pyproject.toml` `dependencies = []` 保持为空；只用标准库，且兼容 Python 3.11（不引入 3.12+ 语法/独有 API；`ast.parse(..., feature_version=(3,11))` 可复核）。
4. **格式只增不改语义**：`agentplay/v1` 字段不随意改名/改用途；`docs/format.md`、`schema/agentplay-v1.schema.json` 与 viewer `src/core/schema.ts` 必须同步一致。
5. **卫生门禁 `check_clean.py --strict`**：
   - 不要在受跟踪代码/注释/测试里写 `2–5 个大写字母 + 横线 + 2–5 位数字` 的工单样式字符串（脚本白名单如 `CP-001`、`UTF-8` 除外）；
   - 测试家目录路径用白名单用户（如 `you`、`user`、`dev`、`example`），邮箱用 `@example.com`/`@example.org` 等测试域名，假密钥避免 24 位以上 `sk-` 连续字符；
   - 不要写入个人真实家目录路径或私有链接。
6. **覆盖率与性能门禁**：Python `coverage` 行覆盖率 ≥77%，Viewer vitest 覆盖率 ≥92/80/90/93；`scripts/benchmark.py --check` 必须通过。

## 7. 本机运行环境适配经验（落盘防重踩）

- 当前会话安全沙箱开启：所有临时脚本、压测临时 HOME/AGENTPLAY_HOME、pytest `--basetemp` 都放在仓库内 `.remediation-work/`（如 `pytest --basetemp=../.remediation-work/pytest-tmp -p no:cacheprovider`），避免写仓库外被沙箱拒绝。跑 pytest 前设 `PYTHONDONTWRITEBYTECODE=1`。
- 外部 `PreToolUse` hook 偶发 3s 超时：并行工具调用控制在 2–3 个以内；单发重试即可；不要并发 5 个以上 hook 互相争抢。
- 不要在 Bash 双引号 `python -c "..."` 字符串里写反引号（会被 shell 当命令替换）；复杂脚本一律先用 Write 写成 `.py` 文件再执行。
- Windows 中文环境下子进程捕获输出显式 `encoding="utf-8"`（不要裸 `text=True` 默认 GBK）；脚本打印特殊符号前 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")`（`python -I` 会忽略 `PYTHONIOENCODING`）。
- 自定义脚本放 `.remediation-work/` 并用 `python -I` 运行；清理目录 junction（如 node_modules 链接）只能用 `os.rmdir`/`fs.unlink` 删链接本身，禁止递归删除穿透链接目标。禁止对 `_tpir/round-01/work`（含指向 `node_modules` 的 Windows Junction）做无保护的 `rglob`/递归体积统计（会导致遍历不收敛）；体积统计应跳过 `FILE_ATTRIBUTE_REPARSE` 且默认不逐文件遍历 `.venv`/`node_modules`。后台命令被 `TaskStop` 后，外层 shell 死了不代表子进程 python 已退出，须用 `Win32_Process.CommandLine` 精确匹配脚本名核查并结束残留孤儿进程。
- 每完成一个可验证批次且测试全绿可做本地 git commit（便于按 commit 回滚与做 delta 对账），但不 `git push`（除非用户明确要求）。
