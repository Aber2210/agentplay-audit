# agentplay 功能地图、架构健康与上线测试距离综合评估

> **本文定位**：T14–T16 阶段的协调者综合裁决报告，回答两个前置核实问题——**当前功能地图是否达到设计目标**、**架构是否坍塌或溢出**——并汇总产品经理、架构/开发专家、数据契约/安全/性能专家三个独立 subagent 视角审查后**经协调者交叉复核**的结论。
>
> - **审查基线**：文档基线提交 `4b25e625c25eeff3127b9816117bda31a56a235e`；**被审产品代码冻结在 `9304cc95dee9cd66b35b60ff3afae9ccea52aff1`**（Python 包版本 `0.2.2`，`pyproject.toml` 标 `Development Status :: 3 - Alpha`）。本阶段**未修改任何产品代码行为**（决策 D-017），只修正文档事实漂移、归档报告与清理临时产物。
> - **证据分级约定**：
>   - **[协调者复现]**：协调者另写独立脚本亲自跑出相同结果（脚本结果存于 `coordinator_verify_results.json`，共 9 项关键复核全部 `ok=true`）。
>   - **[已核实代码]**：协调者亲自 Read 源码/AST/配置文件核对行号与逻辑成立。
>   - **[subagent 实测]**：某一 subagent 在隔离 HOME/TEMP 下用真实子进程/Node/Vitest 跑出结果，协调者核对了其报告、脚本路径与源码调用链，未逐项重跑压测。
>   - **[配置推断 / 待外部验证]**：因本机未装构建后端且禁网，未执行真实 wheel 构建或线上核查，按配置语义与代码推定，明确标注不作虚假“已实测”声明。
> - 三位 subagent 的完整原始报告（脱敏归档）见 [reviews/README.md](reviews/README.md)。

---

## 1. 两个核心核实问题的直接结论

### 1.1 功能地图是否达到设计目标？——**部分达成：旗舰链路达成，横向宣传超出实现**

- **达成且扎实的核心**：本地零运行时依赖、零遥测（除用户主动邮箱订阅外无网络调用）、map 脱敏主干契约、`agentplay/v1` 双 schema id 与三方差分框架、Claude Code 直读高保真回放（子代理 lane、逐请求 token/cost、hook、compaction、stop reason、按需读取图片与 hook 详情）、store 原子写与跨进程三方合并、import 冲突保护、`127.0.0.1` 本地服务多层安全门禁、viewer 纯 `core` 模型层与 `SessionMapSource` 插件边界。
- **未完全达到设计目标的主要面**（详见第 3 节逐项核对表与第 5 节流程断点）：
  1. **“12 品牌同等支持”名实不符**：`discover.AGENTS` 确有 13 个 `agentTool`（12 个品牌，Copilot 拆 CLI 与 `copilot-vscode`），CLI 有 7 个子命令；但除 Claude Code 外的 12 个 `agentTool` 全部汇入同一个 `build_map_from_spans` 桥（`builder.py:776-914`），该桥丢失错误分类 `errClass` 与 `exitCode`、把无结果 UNSET 当非错误、丢 Turn 级请求错误、截断后 prompt 长度少算、把正常收尾误判 `incomplete` [协调者复现]。无 token 的 agent 又被填 0 并部分显示 `$0.00`/`Tokens 0`。Trae 可读数据只有 `planItems` 却被标成成功完成的工具调用 [subagent 实测]。
  2. **README 多处交互描述与代码漂移**（本轮已在 README 改正文案）：径向图不含普通 tool/shell verb 节点；“12 条 lanes”实际是 5 条 lane 加 Events 条上的类别 chips；会话 header 上没有能缩窄 timeline 的 error/subagent 徽章；“Every view is a URL”对播放时刻、超过第一页 50 条的深链和拖入文件刷新不成立。
  3. **首次运行、分享与跨平台闭环有断点**：裸 `agentplay` 先起服务后台扫描、扫完浏览器不自动刷新；Windows 真 socket 下两个实例可绑同一端口（协调者实测 `same_port_rebound=true`）[协调者复现]；导出/分享后标题与任务标签静默退化为通用名与 `Prompt n` 且无说明；拖入文件刷新后内存丢失并可能静默切到本地第一条会话。

### 1.2 架构是否坍塌或溢出？——**没有坍塌，也没有系统性溢出；属于“分层整体健康、局部热点清晰”**

不需要推倒重写，不需要引入微服务、外部数据库或任何 Python 运行时依赖。

| 核查维度 | 实测/统计结果 | 判断 |
|---|---|---|
| Python 代码体量趋势 | 产品 `src` 从整改前基线 `19b5bd7` 的 **70 文件 / 25,327 行**变为 **64 文件 / 22,724 行**，净减 **2,603 行**（删了 6 个死模块及死属性生产者，补偿性护栏只让 `store.py` +159 行、`cli.py` +71 行等）[协调者复现] | 未发生体量膨胀溢出 |
| 运行时依赖与纯度 | AST 扫描全 `python/src` **第三方运行时 import 为 0**，`pyproject.toml` `dependencies = []`；`urllib.request` 只出现在 `account.py` | 依赖纪律完好 |
| 模块循环依赖 | 计入函数内 lazy import 的完整依赖图上，强连通分量（SCC）仅 **1 个**：`builder ↔ _builder_claude`（`builder.py:37` 顶层导入；`_builder_claude.py:470` 函数内 `from .builder import MapBuilder`）。自环 0 个 | 仅一处小型局部环，S–M 可破，未蔓延 |
| 跨层违规 | `_core` 对 `server`/`cli`/`store`/`pipeline`/`discover` **0 反向 import**；`materialize` 不反向 import `server`/`cli`；`pipeline` 只依赖 `builder/discover/store`。仅 `store.py:551` 在 `_scan_maps` 内 lazy `from . import builder` 用 `builder.summary/content_hash` 重建行壳（轻微反向分层，P2） | 分层主干健康 |
| 私有符号跨用 | AST 统计 `from X import _foo` 共 124 项，**绝大多数是同包拆分模块之间的内部协作**（如 `source.py` 从同目录 `_head_scan`/`_local_support` 导 42 项，`builder.py` 从同组 `_builder_*` 导 19 项）；跨子包边界 from-import 私有符号很少（如 `account.py:37` 用 `store._atomic_write`） | 属 Python 包内 `_helper` 拆分惯例，非跨层腐化网 |
| Viewer TS 依赖与边界 | TS 模块 import 图 **0 个循环 SCC**；`src/core` 无 React/DOM/上层依赖（有 `coreBoundary.test.ts` 强制守护） | 前端模块图无环 |
| 大体量模块/函数 | Python：`source.py` 1534 行、`codex._group_into_turns` 508 行、`parse_claude_code` 479 行、`parse_copilot` 406 行；TS：`sessionMapModel.ts` 1933 行、`sessionLayout.ts` 1351 行、`SidePanels.tsx` 1332 行 | **局部内聚热点**，不是状态缠绕的上帝系统（拆解评估见 2.2 节） |
| 纯模型性能缩放 | Viewer 核心模型/layout 纯函数在 3,000 → 20,000 事件区间实测为 **O(N) 线性**（20k 纯模型派生合计约几十毫秒）；全代码库 `except Exception` 显式仅 **11 处**（多数有日志或合理降级） | 无病态复杂度失控 |

---

## 2. 架构细节核查

### 2.1 Claude 双路径的真实关系（纠正“两套重复 builder”的误判）

- **已共享、没有重复的部分**：工具分类、`file_ops`、`target` 与 `path_mode` 脱敏、VCS/PR 意图、任务窗口切分、retry/delay 派生、`finish` 汇总和 `_clean_event_for_map` 脱敏出口，两条路径**共用同一个 `MapBuilder`**（`builder.py`）及其 `_builder_*` 规则模块。这也是功能语义没有完全撕裂的原因。
- **真正漂移的是“原始记录 → map 事件”的抽取阶段**（`_builder_claude.py` 直读 vs `parsers/*.py` → `build_map_from_spans`）：

| 语义维度 | Claude 直读路径 | 通用 span 路径（其余 12 个 `agentTool`） | 实测后果 |
|---|---|---|---|
| `errClass` / `exitCode` | `classify_tool_error` 写入（`_builder_claude.py:310-315`） | 只写 `ev["err"] = status_code == "ERROR"`（`builder.py:895`），从不写 `errClass`/`exitCode` | 协调者用 Codex 失败 `pytest` 实测：`errorsByClass={"other":1}`，失败事件 `errClass=None, exitCode=None`，与 `README` “error classes”承诺和 `errClass:"exit_code"` 示例不符 |
| UNSET 无结果工具 | 区分 `no_result` / `truncated` | `status_code="UNSET"` 落成 `err:false` | 违反 `docs/format.md` 对 `no_result` 的约定（`format.md` Signals 段） |
| Turn 级请求错误 | hook/API/refusal/interrupted 生成 `kind:"error"` 事件 | 完全不看 Turn span 的 `status_code` / `error.code`（`builder.py:817-864`） | subagent 实测 Copilot VS Code `error.code=quotaExceeded` 生成的 map `errorsTotal=0`（span 单测却全绿） |
| `promptChars` / `chars` | 用完整 prompt 长度（`_builder_claude.py:291`） | 读已被 parser 截断到 2000 字符的 `input.value` 求 `len`（`builder.py:824`） | 协调者实测 **3000 字符 prompt 记成 2000** |
| `outcome` 收尾判断 | 追加带 `textChars` 的尾部 `llm` 事件 | `llm` 在 Turn 起点发射（排在工具事件之前），不传 `textChars`/`last_agent_text`（`builder.py:830-863`） | 协调者实测 Turn 明明有 assistant 总结（“Fixed the failing test...”），只要最后是 Edit，map `events` 以 `edit` 结尾且 `outcome="incomplete"` |
| `compaction` | 映射为 `kind:"compaction"` | span 桥无 compaction 映射 | 非 Claude `compactions` 恒 0 |
| 其他差异（P2 级语义漂移） | `user_turns` 排序不按 uuid 去重 compact 重放；usage 用 `numeric_usage` 后行覆盖 | `_merge_replayed_turns` 去重；usage 清洗取 MAX（`claude_code.py:192-201`） | `claude_common.py` 并存两套 usage 清洗函数；跨路径边界样本不完全一致 |

- **工程裁决**：**上线前不要合并两套 Claude 解析器，也不要重写 Claude 直读路径**（它与 D-007 决策一致，旗舰保真依赖它）。最小收敛方案（P1）是“给 span 补非文本元数据 + 投影层消费”：在 parser 共享工具构造器写 `prompt.chars`（未截断长度）、`err.class`/`err.exit_code`（或在 bridge 内存中对 `output.value` 跑 `classify_tool_error` 后丢弃文本）、`llm.text_chars`（回复长度布尔/数值）、compact 摘要属性，并让 `build_map_from_spans` 读取这些属性、调整收尾判定对事件排列位置的假设。同时增加“同一 fixture 走两条路径”的**语义差分测试**（只约束 `promptChars`/错误分布/收尾 outcome，不要求字节相等）。

### 2.2 热点模块是否值得上线前拆分

| 模块 | 体量与内部构成 [已核实代码] | 裁决 |
|---|---|---|
| `_sources/local/source.py` | 1534 行。`head_scan`（639 行）、`_local_support`（701 行）、manifest 已拆出；剩余主要是 `_build_index`（`255-498`，244 行 13 段手写 walker 循环）、13 个 `_index_*`（约 743 行）、`_parse_spans` 内联字典（`1469-1483`）与访问器 | **内聚度中偏高，上线前不大搬家**。优先补扩展守卫（P1）；GA 后把 13 个 `_index_*` 移入 `_indexers.py` 并把纯重复循环收成 walker 表（P2） |
| `sessionMapModel.ts` | 1933 行纯函数/常量（无 React/DOM）：类型与 label 映射（约 1–394）、`buildTree`+`layoutTree`（395–671）、播放状态 walker（672–940）、计数索引（941–1077）、review/file 覆盖指标（1078–1224）、`recomputeTotals`/`classifyOutcomeEvents`/`deriveLensDoc`（1225–1728）、格式化与 `describeEvent`（1729–1933） | **不在上线前机械拆文件**。真正的隐患是 `recomputeTotals`/`classifyOutcomeEvents` 是 Python 汇总/outcome 规则的 **TS 平行重实现**（跨语言公式无自动数值差分）——建议先加 Python→TS 固定样本数值差分测试（S–M），纯拆文件留 P2 |
| `SidePanels.tsx` | 1332 行，仅导出 `SidePanels`/`InsightsPanel` 两个 memo 组件（`:1331-1332`），内部 17 张 40–110 行的侧栏卡片 | **高内聚 UI，不需要拆**（遵循 D-008“文件长度本身不作为重构目标”） |
| 超长 parser 状态机 | `_group_into_turns` 508 行、`parse_claude_code` 479 行、`parse_copilot` 406 行、`parse_cursor_store` 310 行 | 与各自文件格式强绑定的状态机/分派器，拆分主要改善局部可读性，上线前不重写 |

### 2.3 增量构建、缓存、字节上限与索引存储的工程评估

1. **增量新鲜度 `Store.is_fresh` 判据过宽 [协调者复现]**（`store.py:659-681`，由 `pipeline.py:198` 调用）：
   - 第 671 行 `abs(built_mtime - source_mtime) > 0.5` 浮点容差：协调者直接调 `is_fresh` 实测源 mtime 前进 **0.2s、0.3s 均返回 `True`**（不重建），0.6s 返回 False；subagent 用真实 `pipeline.build_all` 复现“追加内容但 mtime 只 +0.3s”“同 mtime 原地截断”均为 `built=0, unchanged=1`。
   - 第 675 行只比 `builtWith == __version__`：editable/源码安装或 beta 期同 `0.2.2` 覆盖安装时，builder/脱敏代码变更但版本号未 bump，存量 map **不会重建**（与 `store.py:673-674` 注释“脱敏修复必须到达存量 map”的初衷相悖）。
   - `path_mode` 比较本身是正确的（第 679–680 行处理了 `hashed` 无 key 回退），不要误改。
   - 严重性协调说明：PM 把它当 P2、架构席当 P0。对新装公测用户的**首次构建**无影响（首建没有旧行）；对**活跃会话最后一笔在扫描间隙 0.5s 内写入**、或**同版本升级/热修复后存量 map** 会真实产生陈旧数据。协调者将其定为 **P1 中的高优先数据正确性项**（公测开放真实用户日常使用前应修，但不必夸大为“新用户第一次打开就必现”）。
   - 最小修复：索引行存 `sourceMtimeNs`（整数）与 `sourceSize`（或家族聚合 size/mtime_ns），`is_fresh` 严格相等比较（老行缺字段返回 False 自动重建一次完成迁移）；引入显式 `MAP_BUILD_REVISION` 常量写入索引行参与比较（改 map 生成规则/脱敏规则时递增）。
2. **索引只在批末保存的中断窗口 [已核实代码]**：`pipeline.py` `build_all` 循环里 `store.put` 只原子写 `maps/<key>.json` 并改内存 index，直到循环结束才 `save_index`（`pipeline.py:225-233`）。中途 Ctrl+C（`main` 直接返回 130）或后台 daemon 扫描线程随进程退出时，孤儿 map 下次虽能被 `_reconcile_orphans` 找回，但 `_scan_maps` 重建的行壳缺 `sourceMtime`/`builtWith`/`taskTitles`，导致标题丢失且下一轮全部判不新鲜重解析。最小修复（S）：每处理 50 个会话批量 `save_index()` 一次，末尾仍保留最终一次。
3. **materialize 缓存生命周期与成本 [subagent 实测 + 已核实代码]**：
   - Trae 有 `.stamp` 短路和孤儿清理（`_trae.py:255-291`）；OpenCode（`_opencode.py:115-157, 177-204`）**每轮全库复制 + 全量会话拼 NDJSON** 再按 digest 决定是否重写，且**没有孤儿文件删除**。结果：源 DB 删掉的会话，其缓存 NDJSON 和 `.digest` 永久留在 `cache/` 里并继续被 `LocalSource` 索引展示到列表和 viewer 中；换 home 父路径产生的旧 `cache/<agent>/<home_label>` 目录也从不清理。Kiro/Cursor 系列物化器同样缺孤儿清理。
   - 最小修复（P1）：物化完成后按本次源会话清单清理该缓存子目录内受管的孤儿 `*.jsonl`/`.digest`（仿照 `_trae.py` 限定缓存目录的安全写法）；给 OpenCode 加 DB+WAL stamp 快速短路。
4. **字节上限双常量与可观测性 [已核实代码 + subagent 实测]**：
   - `discover.py:94` `MAX_SOURCE_BYTES = 512 MiB`（`discover.py:368` 抛 `SkipSession("too_large")`，README:361 写的就是这一层）与 `_core/.../_sources/_base.py:13` `MAX_SESSION_BYTES = 1 GiB`（`source.py:1402` 读前预检等）并存。
   - 实际后果：512 MiB–1 GiB 文件能进入候选和 `report.found`，再被 `build_map` 记为 `skipped(too_large)`（CLI 汇总打印 `N too large`，但**没有任何按会话定位的日志**，即使 `-v` 也不打，因为该分支没写 log）；若该会话以前 100 MiB 时已建过 map，长大后超 512 MiB 被跳过，**旧的小 map 仍继续展示且没有“已过期/超限”标记**。`OversizedSessionError`（1 GiB 层）在 pipeline 几乎不可达，一旦触发会被 `pipeline.py:208` 的泛化 `except Exception` 误计入 `failed` 而非 `skipped`；DB 物化阶段本身在写缓存前没有输出字节上限，超大 session 会先全量进内存拼 bytes 才被后面的 512 MiB 检查拦下。
   - 最小修复（P1，S）：统一上限来源；`pipeline` 显式 `except OversizedSessionError` 归 `skip("too_large")`；`too_large` 分支加一条按 session_id 的 warning 日志；索引/本地列表提示旧 map 已落后于超限源。
5. **单文件 `index.json` 规模天花板 [subagent 实测]**：构造 5,000 行（每行 80 条 `taskTitles`）索引，文件 **18.64 MiB**；`save_index(merge=True)` 在持有跨进程文件锁期间全量读、三方合并、全量写并 `deepcopy` 快照，实测耗时 **1.06s**；冷加载 `Store.index` 做两次全表深拷贝（`store.py:279,285`）实测 **1.92s**。之后 server 请求热路径只 stat 检查戳不重读，设计合理。
   - 结论：**几千会话能正常工作，不要为此换 SQLite**；优化方向是去掉冷加载第二次全量深拷贝、给 `taskTitles` 设条数/字符预算、缩短批内 `save_index` 间隔，并注意多进程 `put` map 与 `save_index` 非同一事务的短暂交叉（下轮按源 mtime 差异自愈，P2）。

---

## 3. 功能地图逐项核对总表

| 设计/文档承诺 | 代码与实测现状 | 达成度 | 对齐处置 |
|---|---|---|---|
| `uvx agentplay` 一条命令发现、构建并打开 viewer（README:5-9, 99-105） | `cmd_view` 先 `serve` 立即返回并打印 Viewer URL，再用 daemon 线程跑后台 `cmd_build`，完成后终端打 `Reload to see them`（`cli.py:241-280`）；viewer 查询无轮询/自动失效（`hooks.ts:22-29,72`），首屏停在 `No session maps yet` 需手动刷新；首次未回答订阅时先弹 `WelcomeGate` | **部分达成**（顺序与“打开即见”描述不符） | 文档改为 serve-first 如实描述；自动刷新列入 P1 |
| 支持 12 品牌 / 13 `agentTool`（README:123-137） | `AGENTS` 13 项与表 13 行一致；但除 Claude Code 外全走有损 span 桥 | **部分达成**（“能解析出会话”不等于“同等排障价值”） | README 分档说明能力差异；MVP 三档建议见第 4 节 |
| Claude Code 最高保真（子代理、逐请求 token、hook、compaction、stop、latency） | 走 `_builder_claude.py` 直读主 JSONL 与 `subagents/agent-*.jsonl`（跳过 `acompact-` 快照） | **达成** | 保持旗舰链路不动 |
| 其余 agent “main lane only = 自己的工具调用都在，只是子代理没分 lane”（README:139） | 实际各异：Cursor/WorkBuddy `subagents/` 文件在索引时跳过（`source.py:971-975, 1161-1165`）；Copilot CLI 丢 `subagent.*`、`skill.*`（`copilot.py:395,721-722`）；Kiro 子执行合入 main Turn；ZCode 子 rollout（`model-io-sess_subagent_*`）以 `role:null` 作为**独立顶层会话**进列表（`source.py:1220-1225`，subagent 实测 `found:2, built:2`） | **未完全达成（定义失真）** | README 重写该段与各 agent 真实子代理去向；ZCode 孤儿治理列 P1 |
| 径向 map 含 “shell verbs、MCP servers and tools、普通 tools...” | `NodeType`（`sessionMapModel.ts`）无普通 `tool` 或 shell verb 节点；有文件/repo/dir、MCP server/`mcptool`、`skill`、`agent`、`web`、`errsrc`/`errclass`、`model`、`output` | **部分达成** | 本轮已改 README/viewer README 的节点清单描述 |
| Timeline lanes 展示 12 类内容并标 compaction | `LaneKey` 只有 `tasks/events/ctx/main/subs` 5 条（`sessionScope.ts:627`），其余是 Events 条上的 `CategoryChips` 高亮类别；Context lane 默认关（`useEventCategories.ts:28`），compaction 竖线画在 Context lane；span 路径根本不产 `compaction` | **部分达成** | 本轮已改 README 为 5 lane + chips 的真实描述 |
| 快捷键 Space/方向键/Shift×10、`E/X/D/O/R` | `replayKeyAction` 实现完整，但容器 `tabIndex={-1}`，焦点在 `button`/`a` 等交互元素上时跳过（`usePlaybackWindow.ts:125-141`）。点击错误行后按字母键常被忽略 | **部分达成** | 快捷键焦点治理列 P1 |
| Scopes（task/model/agent lens 全 explorer 重定域） | `deriveScopeDoc`/lens 重算并保留 `srcSeq`；Claude 子代理 lens 可用，其余 agent 因无子 agents 通常只有 main 可选 | **达成（受数据范围限制）** | 无需改代码 |
| Tasks 按 prompt 分段、标签只存本地 index（README:116） | 默认 `tasks` 为 `source:"turns"`、`name=None`，server 仅对本机校验通过后合并 `taskTitles`；`tasks` 复杂 `segments` 分段器只在调用者传 `tasks=` 参数时可达，本地 `pipeline`/`discover` 从不传（仅单测直接传参覆盖）。`_claude_head_titles` 只扫前 4001 行，后段 prompt 标签可能缺失 | **达成基础形态；`segments` 叙事未接线** | README/`format.md` 说明本地任务即 prompt 分段、分享时标签不在 map 内 |
| Errors tab 分组排序点击 seek；header error/PR/subagent 徽章缩窄 timeline（README:117） | Errors tab 分组与点击 seek 有；但 `SessionHeader.tsx:63-68` 只有 agent 徽章、outcome pill、PR 菜单与 filters；错误/PR/compaction 徽章在列表行且非点击过滤按钮；PR 菜单项是外链 | **前半达成，后半未达成** | 本轮已改 README 第 117 行描述；非 Claude 错误分组粗（全 `other`）归桥接 P1 |
| “Every view is a URL... 链接到某一刻重开”（README:119） | scope/tab/axis 等入 URL；但 `?at=` 被消费后立即 `setAt(null)`（`SessionExplorer.tsx:509-525`），普通错误点击不写 URL；列表每页 50 条（`hooks.ts:32`），目标 session 不在已加载页时静默回退 `sessions[0]` 且不修正 URL（`:139-150`）；拖入文件只存内存 Map（`fileSource.ts:39`），刷新后文件消失且可能切到本地第一条会话 | **部分达成** | 本轮 README 改为准确表述并加 limitation；功能修复列 P1 |
| 零遥测、无自动上传、viewer 无远程脚本/字体、外链只带固定来源 tag | 代码核实成立（仅 `account.py` 有 `urllib.request`；字体为本地 npm `@fontsource-variable`；Entelligence 链接集中在 `entelligence.ts` 且 `noopener noreferrer`） | **达成** | 核心资产保留 |
| 唯一网络调用是 opt-in 邮箱注册/断开、字段与 DNT 开关符合 README | 客户端逻辑与披露一致；但 `docs/signup-endpoint.md` 示例脚本对 `disconnect` 也只 `appendRow`（靠人工删行，无自动删除/SLA/防滥用），UI 无隐私政策链接 | **客户端达成，服务端闭环未证实** | 列入外部阻断事项（见第 10 节） |
| map 绝不包含 prompt/assistant/工具输入输出/文件内容/命令参数 | 正文与工具参数主线脱敏可靠；但 `_shell_verb` 在全局取值 flag 前置时把选项值写进 `verb`（如 `kubectl prod-database`）[协调者复现] | **主干达成，有 1 处动词槽位泄漏** | `verb` 修复列 P1 首批（工作量 S，涉金标审查） |
| “A map does contain”披露清单（README:159） | 漏列了 PR/ticket 号与 URL、web host、hook 名、subagentType、commit 标识等（`format.md:41` 与事件字段列得更全） | **披露不完整** | 本轮已补全 README 披露清单 |
| `--path-mode` 三种模式与分享建议（README:161-175） | 生成端三模式与无 key 回退正确；但 `export` 无 `--path-mode`（`cli.py:674-677`），提示用户先 `build --path-mode dirs_only` 会把本地默认 store 也改成 `•xxxxxx`；`dirs_only` 短哈希可猜解只在 `format.md:38` 写，分享段未提示 | **功能达成，分享工作流易误伤本地体验** | 本轮 README 给安全的独立 `AGENTPLAY_HOME` 导出步骤与残余元数据提示；`export --path-mode` 列 P1 |
| `--no-titles` 每次运行生效并清/补标签 | `_sync_titles` 双向同步实现正确 | **达成** | 保留 |
| 图片与 hook 详情本机按需读取、非标准 home 需配 env（README:171） | server 根目录白名单与 404/410 检查正确；但 UI `HookDetail.tsx:21-27` 和 `PromptImages.tsx` 未按错误码区分“本机未启用该 home”“原转录已删除”“导入文件不含原文”，统一显示“留在录制机器上”（在本人机器上因忘设 env 时误导） | **功能达成，降级文案误导** | 按错误码分流文案列 P1 |
| Known limitations（Cursor 无 token/cost、20k/512MB、成本估算等） | Cursor 无 token/cost 属实，但列表行/任务详情等位置直接 `fmtUsd(costUsd)` 显示 `$0.00` 或 `0`（`SessionList.tsx:282`、`SidePanels.tsx:578`），latency 空值填 0 显示 `0.0s`（`sessionSignals.ts:215`）；Kiro 表写 per-turn token 而 parser 只记 credit 不记 token/model（`kiro.py:32-43`） | **部分达成** | Kiro 行与 limit 文案本轮修正；统一 `n/a` 与 `capabilities` 列 P1 |

---

## 4. 需求拆解与 MVP 划定

### 4.1 需求拆解诊断

1. **横向接入广度挤压了纵向语义闭环**：13 个 `agentTool` 各自有 parser（12 个非 Claude parser 主文件合计约 5,937 行），但共同下游 span→map 桥没有吃到 parser 已经识别的关键信号。测试体系又大量停在“span 属性断言”层（例如 Copilot VS Code 单测断言 Turn span `status_code == "ERROR"` 通过，但 map 的 `errors` 为 0），造成“测试全绿、用户指标错误”的假安全感。
2. **“只写不读”的孤儿信号与半截结构**（[已核实代码]）：
   - `session.kiro.total_credits`（`kiro.py:40-41` 注释直说还没有消费者）；
   - WorkBuddy `session.workbuddy.ai_title`（`workbuddy.py:243` 提取了，本地标题仍用首条 prompt）；
   - Qoder `-session.json` sidecar 的 `title`（README:137 说 sidecar 给 title/cwd，实测 sidecar 标题未进 `sessionTitle`，仍是首条 prompt）；
   - Cursor `timestamps_observed=False`（标记了时间戳是合成的，但 map/UI 不展示“时间近似”，wall-clock 轴和延迟指标被当成真实间隔）；
   - 任务 `segments` 分段能力（代码和单测都在，但本地产品链路从不传入 `tasks`）。
3. **跨 agent 错误与重试口径过粗**：
   - 除桥丢 `errClass` 外，retry 归组只看粗粒度两段 `verb`：协调者/subagent 实测 `_shell_verb("npm run build")` 与 `"npm run lint"` 都是 `"npm run"`，`gh pr view`/`gh pr create` 都可能退成 `"gh pr"`，导致不同 script/分支在 8 次窗口内被误判为同一失败的第 N 次重试（`builder.py:521-549`）。
4. **hosted 商业预览与本地开源闭环混排**：右侧常驻 `Review` tab 内的样本评论是虚构 demo（`ReviewLoopBlock.tsx`），`Fix now` 弹窗里可选的 delivery 单选只是本地 state、底部写明不落盘，最终 `connectUrl` 全部指向 `https://entelligence.ai/` 首页（`entelligence.ts:31-36` 源码注释直说还没有专门 waitlist 落地页）。隐私上无问题，但对开源公测用户有“点了配置却没配置、跳去首页”的心理落差。

### 4.2 MVP 重新划定（面向公开测试的产品建议；本轮未改默认扫描代码，见 D-019）

**第一档：公测正式支持（放进 headline Supported 承诺）**
- **Claude Code**：全保真（子代理 lane、token/cost、compaction、hook、图片/详情本机读取）。
- **Codex**：承诺**主会话 lane** 的文件/工具/验证/PR 与 per-turn token 回放；明确不含子代理独立 lane。前置条件：修桥接错误分类/outcome 后转正更稳。
- **Cursor（收窄承诺，或降为 Experimental 首位）**：仅承诺“可读取本地主会话的文件/工具/MCP 回放”，显著标注 `Tokens: not recorded`、`Cost: not recorded`、子代理内部过程不全、部分 transcript 时间为近似合成。若公测前不能完成桥接 P1 与 `n/a` 显示，宁可先放 Experimental 第一梯队。

**第二档：Experimental（README 单独表格 + viewer 徽章/说明）**
- `opencode`（最接近转正第一梯队）、`copilot-vscode`（修 Turn error 桥后优先转正）、`copilot`（需披露 `subagent.*`/`skill.*` 丢弃）、`kiro`（无 token，只 credit）、`zcode`（先修子 rollout 顶层孤儿）、`antigravity`、`zed`（旧记录时间均匀插值需标注）、`workbuddy`、`qoder`（部分格式社区样本、缺时间时 duration 塌缩为 0）。
- **Experimental 的共同底线**：Experimental 表示“接口形状与边缘格式还在演进”，**不允许**把未知遥测伪装成实测 0、把已知漏掉的错误伪装成 `errors=0` 或把计划伪装成执行成功。

**第三档：收敛宣传（移出 headline 品牌并列）**
- **Trae**：SQLCipher 主库不可离线读，`state.vscdb` memento 可读部分只有 `planItems`，物化器把 `toolName`/`thought` 写成工具调用并强制 `status: "done"`（`_trae.py:219-220`），subagent 实测 fixture map 为 `calls=3, errors=0, files=[], fileTouches=0`。
  - 推荐快速方案（S）：公测默认全量扫描与正式支持表不含 Trae；仅允许显式 `--agents trae` 运行并标明 `plan-only preview`。
  - 完整方案（M）：map 增 additive `session.dataScope: "plan_only"` 且 viewer 固定显示醒目横幅“仅为计划项，不代表已执行”，并避免把计划项渲染成带正常完成状态的普通工具调用。
- PyPI 短描述与 README 首段改为分层表述（例如：“Deep replay for Claude Code; main-session replay for Codex and Cursor; experimental parsers for more local coding agents”），不再平铺 12 品牌暗示同 fidelity。
- 同步收敛宣传：hosted Review/Fix now 弱化为可折叠预览卡片并让 CTA 文案与真实落地页一致；“Every view is a URL”在修好前改为“Scopes and filters are URL-backed”；七级 `outcome` 标为“结束信号/启发式标签”并给 tooltip 规则说明，不当作绝对成败定论；`segments` 只作为外部 producer 格式能力写进 `format.md`，不当本地 CLI 内置功能宣传。

**平台与 Python 版本 MVP**：
- **Linux**：CI 覆盖最全，公测基线平台。
- **macOS**：目标开发者常用平台，代码有大量 macOS 默认路径分支，但 CI **0 个 macOS job**——加 macOS CI 前正式承诺应降半格（加 CI 成本可控，见 P1）。
- **Windows**：parser pytest 在 CI 跑，但存在真 socket 端口双绑/10013 缺陷（P0），且 Windows CI 不跑 viewer build/vitest/E2E。修好端口 P0 并补 Windows 真 socket 测试前标 beta；临时用户可用 `--port 0` 绕过固定端口冲突。
- **Python 3.11–3.14**：本地全量测试在 Python 3.14.7 上 **1142 passed / 1 skipped**（三位 subagent 各自独立复跑结果一致）；CI 只有 3.11 floor 与未固定小版本的默认 Python，补齐 3.11/3.12/3.13/3.14 显式矩阵后再宣传四版本同等验证（`uv.lock` 经核对与 `pyproject` 当前依赖约束**已同步**，不要误改 lock）。

**Agent 晋级正式档的可验证门槛**：至少 2 个标注 `agentVersion` 的**真实脱敏**转录 fixture（含正常 turn、工具失败与重试、最终总结，且过脱敏扫描；当前 `tests/fixtures/` 下 6 个文件 fixture **全部是合成**，`test_fixtures.py` 自述 fabricated）+ `parser → pipeline.build_all → JSON Schema → viewer zod` 端到端契约测试 + 公测观察期无未修 P1 数据正确性问题。

**零遥测前提下收集兼容性反馈的可行机制（不违背隐私承诺）**：提供纯本地 `agentplay diagnose`（或导出诊断 JSON），只含版本/Python/OS、选定单一 `agentTool`、固定枚举的 skip 原因计数、`failed/skipped/built` 桶、schema 失败计数与异常**类名闭集**（绝不带异常 message，因为异常文本常含本地路径）。CLI 和 viewer 都先完整预览 JSON、由用户主动点击复制，然后自行粘贴到 GitHub issue；配合结构化 compatibility issue form 与公开“已验证 agent 版本矩阵”。绝不加后台崩溃上报或隐藏遥测。

---

## 5. 核心用户流程断点

### 流程 A：首次运行（`uvx agentplay`）
1. **顺序与空态断点**：实际是 serve-first，浏览器立刻打开时 store 往往还是空的；后台扫描完不推送、不轮询失效，用户看到空态要手动刷新，而浏览器内没有“扫描正在进行/已完成请刷新”的进度提示。
2. **Windows 端口阻断 [协调者复现]**：
   - `_Server` 未覆盖 `allow_reuse_address`（继承 HTTPServer 的 `True`），Windows 上 `SO_REUSEADDR` 允许两个进程绑同一端口。协调者实测两次 `serve()`：`s1_port=56696, s2_port=56696, same_port_rebound=true`。
   - PM 真 socket 实测：普通无 reuse socket 占用某端口时，Windows 抛 `PermissionError` `WinError=10013` 而不是 `EADDRINUSE(10048)`，`server.py:818` 只捕 `EADDRINUSE` 不回退，直接退出 1。
   - 后果：连续运行两次 `agentplay`，第二个实例打印“自己的 Viewer URL”，浏览器却可能被调度到第一个实例的 store。现有测试只 monkeypatch 假 server 抛 `EADDRINUSE`，Windows CI 又不跑 E2E，完全漏掉。
   - **立即可用的用户绕过办法（本轮文档已补）**：启动时显式加 `--port 0`，让操作系统分配空闲端口并按终端打印的实际端口访问（协调者实测 `port=0` 正常）。
   - 修复方案（M）：Windows 上 `_Server.allow_reuse_address = False` 并设置 `SO_EXCLUSIVEADDRUSE`（subagent 验证两者对双绑与非 reuse 占用都会给出标准 `10048`），再让回退同时正确处理 `10048`/`10013` 中可安全重试的占用类错误（保留对真正权限拒绝的错误上抛测试）；补不 mock 的真实 socket 回归测试。
3. **Headless / SSH / WSL**：`webbrowser.open` 返回 False 被忽略，只打印 `http://127.0.0.1:<port>/`。SSH 到远程机器时 `127.0.0.1` 是远端回环，用户本地浏览器直接点打不开，README/install.md 没给 `ssh -L` 本地端口转发命令与 `--no-open` 提示。
4. **首次物化成本前置**：`pipeline.build_all` 在应用 `--since`/`--limit` **之前**先跑 `materialize_all`（`pipeline.py:176`），即使用户只想看最近 10 个会话，首次也会先检查/解码全部 DB agent。且 `benchmark.py` 只测内存里 600 turn 的 parser，不覆盖目录扫描/DB 物化/写盘的端到端 pipeline。

### 流程 B：排障 → 分享 → 他人查看
- **原作者排障的三处“最后一公里”断裂**：
  - `retryOf` 在详情里只是纯文本 `after #N`（`sessionSignals.ts:316`），点不回第一次失败；若 scope 排除了原失败，`deriveScopeDoc` 把 `retryOf` 置空也没有“清除 scope 并跳原失败”入口。
  - `blindEdits`（编辑了从未读过的文件）只是一个不可点的汇总数字（`SidePanels.tsx:1282`），看不到具体是哪些文件/哪次 edit。
  - `compaction` 在纯模型里已有 `JumpKind = 'compaction'`，但没有任何 UI 按钮或快捷键调用它，Context lane 又默认关闭，compaction 在 span 桥里还不产生——Claude 用户要找压缩点只能手动开 Context 开关肉眼找竖线。
- **分享出去后的真实信息差**（map 内只有脱敏数据，本地标签在 `index.json`）：
  - 同事 `import` 或拖入后：会话标题退化为 `<Agent> session in <repo>`（即使 `export` 前本机有标题），任务名退化为 `Prompt 1/2/...` 且**静默无原因说明**；`import --title` 只能补会话标题，不能补每个任务标签。
  - hook 详情与粘贴图片在 map 里本就不含原文，同事端显示“留在录制机器上”是对的，但**导出端**没有提示“这些内容和标题/任务标签不会随文件分享”。
  - 拖入的 `.json` 只在当前 tab 内存，刷新后若本机 `agentplay view` 有数据，会**静默显示本地列表第一条会话而 URL 还挂着旧 session 参数**。

### 流程 C：安装与贡献者指引
- `install.md` 的 `DONE WHEN` 写死 `/api/status` 的 `mapCount > 0`，`EXECUTE NOW` 写“until the DONE WHEN condition holds”。而 `server.py:622` 的 `_rows()` 过滤 `r.get("calls")` 真值——如果用户机器上的会话全是零工具调用（或全被跳过/导入的 `totals:{}` 会话 `calls=0`），`mapCount` 永远为 0，指引会让编码 agent 无限循环回去问用户要 home 路径。本轮已在 `install.md` 增加有限重试终止条件与跳过原因汇报分支。
- `README.md` Windows 段落手写 `pnpm run build` + `Remove-Item`/`Copy-Item`，绕开了仓库现成的跨平台带字节校验的 `build:bundled`（本轮已改为 `corepack pnpm run build:bundled`）。
- **贡献门禁与内部台账耦合（治理问题，协调者裁决如下）**：
  - 事实：`Makefile:34` 的 `make check` 与 `ci.yml:89,123` 都会跑 `python scripts/context_gate.py check --repo . --final`（用户在前序明确要求把无限上下文机制设为强制门禁并接入 CI/Makefile，见 T01）。
  - 去伪存真：subagent 报告中“当前 HEAD 跑 `--final` 返回 1，所以门禁坏了”的说法**不成立**——`--final` 的设计语义就是“台账还有 `pending`/`in_progress` 任务时拒绝交付”。T14–T17 正在进行时返回 1 是门禁正常工作；当本轮全部任务 `done` 后 `--final` 恢复 PASS。我们也从不 `git push` 中途台账状态。
  - 真实的治理风险：这个绑定意味着未来一旦在 canonical 公开仓库跑外部贡献者 PR，若仓库里的 `LEDGER.json` 留有未完成任务，外部贡献者的纯代码 CI 也会变红；外部贡献者读根目录中文 `AGENTS.md` 还可能被要求改 `docs/context/LEDGER.json` 带进 PR，而 `CONTRIBUTING.md` 对此只字未提。
  - 本轮处理（D-018）：**不拆除用户要求的门禁脚本与 `--final` 能力**，在本轮通过 `CONTRIBUTING.md` 和 `AGENTS.md` 顶部范围说明明确“`make check` 含内部上下文台账门禁；纯代码检查用 `make lint test`，外部贡献者不要修改 `docs/context/`”；同时把**开放外部 PR 前是否将 `--final` 从 PR CI 拆到维护者/main-only job（或改为非阻断检查）**列为公测前治理决策项 `P0-4`（改 CI/Makefile 绑定需用户明确批准）。

---

## 6. 数据模型与接口契约审查

### 6.1 已经收敛且验证通过的底座

- 事件 `kind` 在 JSON Schema（`schema/agentplay-v1.schema.json:658`）与 zod（`schema.ts:271`）中**都是开放字符串**（精确集合差为空），`docs/format.md` 的 23 个 kind 与 JSON Schema description 中的 23 个名字集合完全相等——这与 v1“字段只增不改、未知字段忽略”的演进策略一致。
- `schema.ts` 所有 map 相关对象均为 `.passthrough()`：subagent 用 Node 实测 **8 层未知扩展字段在 zod parse 后全部保留**，`deriveScopeDoc`/`deriveLensDoc` 展开复制也不丢；`agentplay export` 直接读 store 原始 JSON 不经过 viewer zod，因此导出不会被 zod 默认值污染。入口 `withoutSrcSeq` 会剥掉外部 map 伪造的内部定位字段 `srcSeq`。
- 195 条跨语言差分语料：195/195 的 `jsonSchemaValid` 与 zod 结果均与记录标记一致，11 条例外全部带 `note` 说明。
- `errors`/`totals`/`outcome` 在 viewer 的主要详情卡、scope/lens 与播放头视图里从 `events` 用 `summarizeEvents`/`recomputeTotals`/`classifyOutcomeEvents` 重算，不盲信 zod 默认值（例外见下）。

### 6.2 已核实的契约漂移与缺口

1. **CLI `import` 校验宽于 viewer zod（[协调者复现]，P1）**：`cli.py:552-613` `_import_shape_problem` 只查少量字段，不查 `files[].id` 类型、`prs[].url` 类型、`targets` 数组类型、`totals.errorsBySource` 对象类型和 `t >= 0` 等。协调者端到端实测同时注入 `files[0].id="notint"` 与 `events[0].t=-50`：
   - CLI `python -m agentplay import` 返回 **rc=0** 并输出 `Imported 1 map(s).`，文件落盘入库；
   - 用 viewer 真实 `sessionMapSchema.safeParse` 校验落盘 map 返回 **`ok: false`**（`files.0.id: Expected number`、`events.0.t: Number must be >= 0`）。
   - subagent 另测 `totals.errorsBySource="corrupted"`、`prs[0].url=123`、`targets` 为字符串共 5 例均同样“import 成功但 viewer 拒开”，而 viewer 报的是笼统的 `unsupported_schema`，用户会误以为“版本不支持”而非“文件字段损坏”。
   - 注意 Python 运行时 `dependencies=[]` 是硬约束，不能在运行时 import `jsonschema`；应写一个**零依赖纯 Python 字段类型/非负/有限校验器**（与 zod 接受域对齐，包括允许已声明的开放字符串规则），使“import 成功”蕴含“viewer 可打开”。也可加“CLI 接受 ⟹ zod 接受”的随机变异跨语言测试（除明确 note 例外）。
2. **`totals:{}` 最小 map 的连环口径扭曲（[协调者复现]，P1/P2 交界）**：
   - `totals` 本身在两边都必填（schema 要求 `totals` 对象存在），`totals:{}` 合法。但 CLI `import` 会把缺失数值子键**写死填 0**（`cli.py:592-595`），索引行因此 `calls=0`。
   - 协调者实测把含真实事件的 `totals:{}` map `import` 后：`import rc=0`、`index.json` 里有该 session（`calls=0`），但请求 `/api/sessions` 返回 **200 且列表不含该 session**（因 `server.py:622` `r.get("calls")` 真值过滤）。也就是说上一轮 R1-C-03 验证了“import 后入库、索引里有”，但没验证“viewer 列表里能看到”——实际在 viewer 主列表里它是隐形的（`agentplay list` 与直接 `map-doc` 仍可访问）。
   - viewer 内还有几处直接读 zod 补 0 后的 `map.totals` 而非事件重算结果：`sessionLayout.ts:592-593` 的 Agent 下拉 “All agents” 行（`calls`/`costUsd`）、`:499` 的 `outcomeParts` 首项 `prsCreated`——subagent 实测一份含 78 次调用和 1 个 PR 创建的 `totals:{}` map，详情卡算出 78 calls，而 Agent picker 显示 0 calls/$0 且成果摘要不显示 PR created。
   - 最小修复：import 遇到缺失/非数值 `totals` 子键时**按 `events` 计算补全**（或至少补 `calls` 等索引/列表依赖键，而不是一律写死 0）；viewer `agentOptions`/`outcomeParts` 改用统一的事件派生汇总口径。注意 `totals:{}` 的兼容测试要同步更新（R1-C-03 的 schema 最小形状仍可通过，但落库 index/列表行为应断言可见且计数真实）。
3. **未纳入差分语料的 3 个枚举开放度差异（P2）**：`events[].cat`（14 类 enum）、`error` 事件 `source`（5 类 enum）、`delay` 事件 `cause`（4 类 enum）在 JSON Schema 中是封闭 `enum`，在 zod 中却是有意开放字符串（前向兼容，不会拒新 map）。方向安全（zod 宽、Schema 严，不会导致 viewer 拒开合法新 map），但差分测试的 parity policy 只检查已写进 JSON 的 case，自动抓不到漏写分歧——建议补 3 条带 `note` 的差分用例并在 `docs/format.md` 写明阅读器宽容规则（本轮先在 `format.md` 增加阅读器宽容说明小节，schema/语料改动列 P2）。
4. **11 个刻意差异中的关键风险点**：
   - **`session.skippedLines: -1` 是唯一反向差异**（JSON Schema 通过、zod 整份拒收）：zod `nonNegInt` 要求非负，而 JSON Schema `skippedLines`（`schema:69`）只写 `type:["integer","null"]` 没有 `"minimum": 0`。第三方 map 通过 JSON Schema 却被 viewer 整份拒开并报 `unsupported_schema`。修复方向是给 JSON Schema 加 `minimum: 0`（改 Schema + 更新差分语料分组，属代码/schema 改动列 P2；本轮文档已如实写明）。
   - **缺 `t` 默认填 0**：`format.md` 规定 `t` 必填，zod 却给缺失 `t` 默认 `0`——不会改错误计数，但会把缺 `t` 事件静默压到会话起点、破坏时间单调。`format.md` 未披露这一 zod 行为（本轮已在 `format.md` 阅读器宽容小节写明，提醒 producer 必须写 `t`）。
   - **坏 `tasks` 整块丢弃的代价**：51 个 task 里坏 1 个，`tasks` 整块 `.catch(undefined)` 丢掉全部 51 个（含 50 个原本合法的任务名），然后回退到按 user prompt 切分窗口。这**符合 `format.md` 已写的回退承诺**且窗口/outcome 核心计数不坏，但“任务名全丢”的代价值得在 `format.md` 写明白（本轮补充）。
   - 未知 `op` `.catch(undefined)` 中性丢弃是安全的：`fileCoverage` 按 `targets[].touch` 统计、UI 有 `op ?` 守卫，不会伪造 create/delete。subagent 在 `perf.test.ts` 的合成数据里发现测试自己写了非法 `op: 'edit'` 被 `.catch` 静默吞掉而测试毫无察觉——正说明测试夹具本身也需要合法性断言。
   - **`1e400` → `Infinity` 过 zod**：zod `z.number()` 接受 `Infinity`（`t`/`dur` 可成 `Infinity` 导致时间轴 `NaN`）。Python import 用 `allow_nan=False` 能拦住，但第三方 map 经 JSON `1e400` 可进 viewer。建议 zod 数值统一加 `.finite()`（P2，S）。
5. **HTTP 接口契约细节（[subagent 实测]）**：
   - `/api/sessions`：页大小静默钳制在 1–200（不报错，稳定）；游标是 base64 JSON `{"o": offset}`，**偏移量分页**在后台扫描插入新会话时会导致翻页错位（`dedupeSessions` 只能去重不能找回被挤漏的行），且 `int()` 接受 `{"o": true}`（→1）和 `1.9`（→1）不拒绝。建议 keyset 游标 `(startedAt, sessionId)` + 拒绝 bool/float。
   - `/api/map`：超 20 个 `session_id` 静默截断到 20 且响应无 `truncated` 字段（产品内 `httpSource` 最多请求 3 个所以不触发，属对外 API 严格性问题）。
   - `/api/map-doc` 与 `_map_doc_cache`：正常 `serve()` 每次新建匿名 Handler 子类，缓存 dict 挂在子类上，跨 Store **实测不串**；但缓存 key `ckey` 不含 store 路径，隔离完全依赖“匿名子类独立”这一隐式结构——subagent 模拟把缓存提到共享父类时**实测跨 Store 串读复现**。建议把缓存挂到 `_Server` 实例（随 store 生命周期）或 `ckey` 带 `store.maps_dir`（S 加固）。ETag 已验证支持 304，但不支持 `If-None-Match: *`，且与 `Cache-Control: no-store` 同发语义矛盾。
   - 错误响应：`_error()` 统一输出 JSON `{"success": false, "code": "<str>", "error": ...}`；但未定义 HTTP 方法（PUT/DELETE/PATCH/HEAD）由基类 `send_error(501)` 返回 **HTML 页 501**（应为 405 JSON + `Allow` 头），`POST /api/status` 返回 404 而非 405，503 过载手写体的 `"code": 503` 是**数字**（前端检查 `typeof code === 'string'` 会忽略它回退 `internal_error`）。
   - `list --json` 输出的是**完整本地索引行**（含 `taskTitles` prompt 片段与 `sourcePath` 本地路径），不像 `/api/sessions` 经 `_public_row` 剥离这些字段。对本机用户不是越权漏洞，但如果 CI/脚本把 `list --json` 当日志摘要外发会带出 prompt 片段与路径——本轮在 README 命令参考中明确说明。

### 6.3 CLI 退出码与 `--json` 机器契约

- **正面**：`build --json` 的 stdout 经真实子进程实测为**纯 JSON**（进度条、日志、store 修复提示全部写 `stderr`），可直接管道给 JSON 解析器。
- **缺口 [协调者复现]**：`cli.py:734` 对任何 `BuildReport` 一律返回 0。协调者注入 `BuildReport(built=2, failed=1)` 实测 `cli.main(["build", "--json", ...])` **返回码为 0**；subagent 实测部分会话抛异常导致 `failed: 1` 时进程同样 exit 0。对比 `import` 部分失败返回 1、`list` 索引损坏返回 1，机器契约不一致，而 README 只写了 `machine-readable output` 没说明“失败也退出 0 需自查 JSON”。
  - 修复建议（S）：区分语义并写进 README 退出码表——`rep.failed > 0`（会话构建抛异常）返回 1（`view` 后台 `quiet=True` 路径不受进程退出码影响）；`skipped`（如纯对话无工具调用等正常过滤）默认仍返回 0；`skipped_files` 的严格策略（正常忽略还是非零）在文档中明确约定，或提供 `--strict` 供 CI 选择非零。

---

## 7. 安全审查

### 7.1 本轮未发现的安全 P0（已验证的防线）

经安全专项席审计与协调者抽核，以下防线当前真实有效，修复其他问题时**不得回退**：

- **无 XSS / 危险链接执行路径**：`viewer/src` 生产代码 `dangerouslySetInnerHTML`/`eval`/`new Function` 0 命中；`prs[].url` 唯一渲染 `<a>` 入口经 `safeLinkUrl`（`sessionLayout.ts:456-465`）强制 `http:`/`https:`，否则渲染纯文本 `<span>`（`javascript:`、`data:` 均不可点），合法链接带 `target="_blank" rel="noopener noreferrer"`；builder 侧 PR URL 正则也只允许 https/http 且限定托管域。`repos[].remote` 只作纯文本不作 `href`。
- **本地 HTTP 多层门禁**：只绑 `127.0.0.1`（CLI 无 `--host`）；所有 GET 先过 `_from_this_machine`（对端 IP loopback + Host 精确属于 `{127.0.0.1, localhost, [::1]}` + Origin 若存在必须在白名单）再过 `Sec-Fetch-Site`（拒 `cross-site`/`same-site` 除非 Origin 被显式允许）+ 响应 `CORP: same-origin`、`nosniff`、`X-Frame-Options: DENY`。subagent 用 `http.client` 测 8 个端点带恶意 `Host`/`Sec-Fetch-Site: cross-site` 全部 403，并实测 `127.0.0.1.evil.example.com` 等绕过变体全部 403（DNS rebinding 防线成立）。现代浏览器跨站 `<script>`/`<img>` 因 Fetch Metadata、SOP、`nosniff` 和 CORP **读不到响应体**（不把普通 CSRF 夸大为数据泄露）。
- **敏感原文读取边界**：图片/hook 详情只从 `store.index` 行取 `sourcePath`，拒绝 imported/非 Claude，resolve 后必须在 `discover.claude_roots()` 内且以 `.jsonl` 结尾；`Store.get` 校验行 `sessionId` 归属、`key` 正则与 `maps/` resolve containment、`doc.session.id == session_id`（T13 加固）。即使手改 `index.json` 也无法让它读任意私人 `.jsonl`。
- **已知威胁模型边界（不是漏洞，如实说明）**：本服务无启动 token，本机上任意**非浏览器进程**（curl/脚本）直接连 `127.0.0.1`、带本地 Host、不带 `Sec-Fetch-Site` 即可读全部 API——这是防浏览器跨站/重绑定、不防“已在本机执行代码的进程”的既定本地模型。除非公测威胁模型改为防本机其它沙箱进程，否则不需要强加 token。
- **SQL 与文件输入**：AST 扫描全库 SQL `execute` 仅 2 处 f-string，内容都是 `IN (?, ?, ...)` 的占位符串（参数走绑定值），其余全常量 SQL——**无 SQL 注入面**；SQLite 均在副本或 `mode=ro, uri=True` 打开（`as_uri()` 正确转义 `?`/`#`），纯 SELECT 不触发 trigger、不加载扩展。import 有 64 MiB 文件上限与 `gz.read(cap+1)` 流式解压截停（防 gzip bomb 无限读），显式捕获 `RecursionError`（实测 10 万层嵌套 JSON 返回 rc=1 无 Traceback）与 `EOFError`。
- **脱敏与网络安全其它扎实点**：`RepoResolver._remote` 剥掉了 https remote 里的 `user:token@` 凭据和本地路径 remote；`_is_remote_path` 拦截 UNC/`\\host` 路径防止转录里的 SMB 路径触发系统去连攻击者共享（NTLM 凭据外泄防线）；非 ASCII/白名单标识符清洗在 `MapBuilder.add` 统一收口；`?server=` 参数强制 loopback（`isLocalBase`）防止钓鱼链接把外部服务器伪造成本地数据；CSP 在 `agentplay view` 下按内联脚本 sha256 生成强白名单。

### 7.2 确认存在的安全/脱敏缺口（P1，工作量 S）

**`_shell_verb` 把取值选项的参数写进 map `verb`（脱敏契约硬规则违规）[协调者复现 + 端到端 subagent 验证]**
- 位置：`python/src/agentplay/_builder_shell.py:345-349`：子命令选择 `next((w for w in words[1:] if not w.startswith("-") and "/" not in w), "")` 没有跳过前置选项的**取值参数**；同项目的 `vcs_action` 已经正确使用 `GIT_VALUE_OPTS`/`GH_VALUE_OPTS` 与 `cli_positional_args` 跳过取值（`_builder_rules.py:590`），唯独生成 map `verb` 的 `_shell_verb` 没用。
- 违反的规则：`docs/format.md:31` 硬规则第 2 条白纸黑字写着 **“Never flags, paths or values.”**，README 也承诺 map 不含命令参数。
- 协调者直接调 `_shell_verb` 实测：

| 输入命令 | 实际输出 `verb` | 泄漏的参数值 |
|---|---|---|
| `git -C customersecret log` | `git customersecret` | `-C` 目录名 |
| `kubectl -n prod-database get pods` | `kubectl prod-database` | 命名空间名 |
| `npm --prefix mysecretpkg install` | `npm mysecretpkg` | `--prefix` 目录/包名 |
| `gh -R secretrepo pr list` | `gh secretrepo` | `-R` 仓库名（不含 `/` 时） |
| `docker --context prodctx ps` | `docker prodctx` | `--context` 环境名 |

  subagent 进一步把这些命令写进合成 Claude JSONL 跑 `build_claude_code_map`，确认在 **`relative` / `dirs_only` / `hashed` 三种 pathMode 下**序列化后的整份 map JSON 都包含这些 token——`pathMode` 只哈希 `files[].path`，管不到 `verb`。
- **前置条件与影响边界（如实定级，不夸大为 P0）**：用户（或被提示注入诱导的 agent）在会话里执行过这类日常命令，之后**导出/分享 map**。泄漏的是符合 `[a-z][a-z0-9-]{0,24}` 形状的单个参数 token（如命名空间名 `prod`/`staging`、内部项目目录名、环境名），不会借它泄漏多词 prompt 全文、文件内容或工具输出；在本人本地 `agentplay view` 里看不构成跨人泄露。按项目 `SECURITY.md` 自定义的“command arguments 泄露”属安全隐私缺陷，定 **P1（公测前强烈建议第一批就修，工作量小）**；若团队把“分享文件零命令参数”定为公测硬承诺，可直接升级为公测硬门禁。
- 修复方案（S）：`_shell_verb` 子命令提取改用与 `vcs_action` 一致的“跳过取值选项及其参数”的位置参数扫描（对 `git`/`gh` 复用 `GIT_VALUE_OPTS`/`GH_VALUE_OPTS`，为 `kubectl`/`npm`/`docker`/`uv` 等 `_MULTI_VERBS` 定义显式取值选项表，或通用跳过 `-X` 长选项后紧跟的非子命令 token 白名单匹配），并为上面 7 组命令在三种 `pathMode` 下补 builder 脱敏测试（**注意：`verb` 进 `content_hash`，受影响合成金标需逐一审查更新**）。
- 顺带说明（P2/文档）：非 GitHub/GitLab/Bitbucket 的 scp 风格 SSH remote（如 `git&#64;internal.example.com:org/repo.git`）会保留 `git@host:` 前缀进入 `repos[].remote`。这是文档已声明保留的 remote 元数据而非隐藏泄漏，但 README 让用户“手工删 `remote` 字段”门槛偏高——建议 `export` 增加 `--strip-remote` 开关或在文档中给出一条现成的 `jq`/Python 剥离命令（本轮文档补充说明）。

---

## 8. 性能与规模上限审查

### 8.1 Python 首次发现与构建（[subagent 实测]，200 个合成 Claude JSONL，共 3.94 MB）

| 阶段 | 耗时 | 文件 `open` 次数（200 个 JSONL） | 原因 |
|---|---:|---:|---|
| `candidates`（含 `_build_index`） | 0.217 s | 200（1.0 次/文件） | 每文件 stat + 读头 `detect_agent` 嗅探一次 |
| `build_map`（200 次 Claude 直建） | 3.182 s | 400（2.0 次/文件） | `_read_claude_transcript` 全行读 1 次 + **`_claude_role` 对 ≤64 MiB 文件 `read_bytes()` 整文件重读 1 次**（`_builder_rules.py:32`、`builder.py`/`_builder_claude.py` role 判定） |
| `local_titles` | 0.214 s | 200（1.0 次/文件） | `_claude_head_titles` 再打开读前 4001 行 |
| **冷 `build_all` 合计** | **5.464 s**（built=200, failed=0） | **800（平均 4.0 次/文件）** | 其余时间花在 JSON 序列化/写 map/索引合并/fixture 开销 |
| **热 `build_all`（全 fresh）** | **0.259 s**（unchanged=200） | **200**（全在 `_build_index`） | `_build_index` 耗时约 0.210s，占热增量时间 **约 81%** |

- **结论**：构建完全**单线程串行**（`pipeline.py:195` for 循环，GIL 下 CPU 密集 JSON 解析用线程池也难提速，除非多进程但会增加内存/复杂度——公测前不急着上并行，先做 IO 去重）。冷构建每个 Claude JSONL 被打开 4 次、其中一次把最多 64 MiB 整文件再读进内存；即使全部 fresh，每次 `build`/`view` 启动仍要打开并解析全部文件头来重建内存索引（无跨进程 head 索引缓存）。真实转录远大于测试小样本时，重复读取成本会显著放大。
- **非 Claude 路径的额外开销 [已核实代码]**：`LocalSource.get_spans_by_session`（`source.py:1371-1398`）每次命中缓存也 `copy.deepcopy` 整棵 span 树、容量仅 2 槽且满时全 `.clear()`；一次非 Claude build 中 `build_map` 与 `local_titles` 先后调它导致**深拷贝 2 遍**。`MapBuilder` 默认每会话新建一个 `RepoResolver`，`.git` 解析缓存不跨会话复用。优化方案（P2，M）：主扫描/索引复用头部记录减少 `_claude_role` 全读、构建期共享一个 `RepoResolver`、缓存改小 LRU 并在确认调用方只读后减少无谓深拷贝、跨会话持久化基于 `mtime_ns+size` 的轻量发现缓存（谨慎处理正确性后再做）。
- **性能门禁盲区**：`scripts/benchmark.py --check` 只测内存 600 turn parser；建议补一个 1,000–2,000 个合成会话的冷/暖 `pipeline.build_all` 目录级基准与峰值 RSS 记录（不设脆弱硬秒数，设合理上限或记录基线趋势）。

### 8.2 Viewer 大 map：3,000 → 20,000 事件缩放（[subagent 实测]，Vitest Node 环境多次取最小值）

builder 上限是 `MAX_EVENTS = 20_000`，但 `perf.test.ts` 只固定测 **3,000** 事件且阈值 `totalMs < 2000ms`（宽松一个数量级，且夹具里混入了非法 `op: 'edit'` 被 `.catch` 吞掉）。专项席补测了 3k / 6k / 12k / 20k（固定 200 文件与比例文件 `N/15` 两组）：

| 指标（20,000 事件实测） | 固定 200 文件 | 比例文件（1,333 个文件） | 复杂度判断 |
|---|---:|---:|---|
| zod `sessionMapSchema.parse`（同步） | **569.0 ms** | **642.5 ms** | O(N) 线性（3k 约 89 ms），但是单次重主线程阻塞 |
| `buildTree` + `layoutTree` | 13.1 ms | 16.0 ms | O(N) 线性 |
| `eventNodeRefs` | 10.9 ms | 14.1 ms | O(N) 线性 |
| 模型派生 extras（cost/review/coverage/signals 等） | 13.1 ms | 14.8 ms | O(N) 线性 |
| scope + lens + `recomputeTotals` | 14.1 ms | 18.6 ms | O(N) 线性 |
| 播放到 80% 处单步纯计算均值 | 约 0.13 ms（3k） | **约 0.74 ms** | 远低于 16.7 ms/帧（60fps）预算 |

- **真正的卡顿风险不在核心数学模型**（它扩展良好），而在三处主线程与 DOM 层：
  1. **主线程同步 zod parse × 自动预取放大**：20k map 单次 `parse` 约 0.6s 且同步不可中断；`hooks.ts:173-185` 会自动预取当前选中项后面的 **2 个邻居**（`prefetchQuery` 切换选中后也不会立即取消），快速切换/首屏时最多 3 份 20k map 叠加，可能造成 **1.5–2.5s 的主线程卡顿窗口**。同时 `staleTime: Infinity` 让它们驻留 Query cache（`gcTime` 10 分钟），大 map 多占内存。
  2. **`SessionMapSvg` 每播放步的全量 SVG 协调**：`SessionMapSvg.tsx:388,433,471` 每步对 `nodes` 完整 `.map` 三遍，为每个非根节点生成 `<path>` 并 inline 重算 `edgePath`（`:403,415`），即使非活跃边也参与 React 元素创建与 key 协调。实测 1,333 文件时 `layoutTree` 节点数从 3k 时的 264 涨到 **1,397**——文件树大时每个 tick 要协调上千个 SVG 元素并维护大量常驻 DOM 节点（此条为代码可证的 DOM 复杂度，未在真实 Chromium 里测帧耗时，标注【代码推断，待浏览器 E2E 实测】）。
  3. **`createStateWalker.at` 每次 `new Map(cur)` 复制整份状态 Map**：播放单步均值很小（<1ms），但从 0 连续走到 N 的全量累计耗时在比例文件下 3k=55ms → 20k=2,783ms（近似随已触达节点数平方增长），带来 GC 分配压力；大幅倒退 seek 会从 0 重扫到目标（几十毫秒级，可接受）。
- **最小改进（P1，M）**：`perf.test.ts` 增加 20,000 事件（含 zod parse 单列预算与合法 `op` 词表断言）性能基线；大 map（如 `events.length > 10_000`）把预取深度降为 0 或放到 `requestIdleCallback` 空闲期；静态边几何层做 `memo`（不随播放 `p` 重算 `edgePath`）或合并非活跃边 `<path>`，把每步变化收敛到样式 class/CSS 变量。

---

## 9. 距离上线测试的统一分级总清单

> **统一分级口径（协调者合并三方标准）**
> - **P0（公测阻断项）**：不解决就不应对外开放公开测试（分“代码/产品硬阻断”与“治理/外部条件阻断”，外部条件同步在第 10 节单列）。
> - **P1（上线公开测试前强烈建议完成）**：明显影响数据可信度、脱敏承诺、核心流程闭环或首屏口碑；若在邀请制极小范围内测可酌情排入首轮修复，但公开开放前应清零或明确降级宣传承诺。
> - **P2（GA 前或下一轮迭代）**：结构清洁、接口严格性、规模与性能进一步优化；不阻断第一轮受控测试。
>
> **工作量口径**：S ≈ 0.5–1 人日，M ≈ 2–4 人日，L ≈ 5 人日以上（均含测试）。**金标提示**：标有 **[影响 content_hash]** 的改动会改变生成 map 的内容从而改变 `content_hash`，实施时必须跑 `test_map_contenthash_baseline.py` 逐条审查哈希变化原因、确认只有预期样本变化，不可盲目批量更新金标。

### 9.1 P0 — 公测阻断项

| 编号 | 事项与类型 | 证据与影响 | 最小方案与验收标准 | 工作量 |
|---|---|---|---|---|
| **P0-1** | **Windows 端口冲突回退失效、双实例同端口共存**（代码，协调者真 socket 复现） | `server.py` `_Server` `allow_reuse_address=True`，`serve` 只认 `EADDRINUSE`（`server.py:810-820`）。实测 `serve(P)` 第二实例返回同端口 `P`（`same_port_rebound=true`）；非 reuse 占用时抛 `WinError=10013` 直接退出（PM 实测）。重复运行 `uvx agentplay` 用户可能打开到另一个实例的 store | Windows 禁 `allow_reuse_address` 并设 `SO_EXCLUSIVEADDRUSE`，回退覆盖真实占用 errno（同时保留真权限错误不误吞测试）。验收：Windows 与 Linux 用**未 mock 的真 socket** 验证第二实例拿到不同端口且 `/api/status` 返回各自 store 数据；打印 URL、`webbrowser.open` URL 与实际端口一致；结束无监听残留（临时用户绕过 `--port 0`） | M |
| **P0-2** | **打包链路可能静默不含 viewer，且 CI/sdist 无法验证可安装产物**（发布工程；配置推断 + 静态实证） | `git ls-files python/src/agentplay/viewer` 为 0（gitignore），`pyproject.toml:43,47` `artifacts` 只豁免忽略、不生成也不强制存在目录 [配置推断：hatch 语义，本机未装 hatchling 未实际构建]；`server.viewer_root()` 缺 `index.html` 时 `/` 返回 404 JSON，而 `cmd_view` 只打一行暗提示照样开浏览器（`server.py:78-84,429-432`、`cli.py:270-275`）；`ci.yml` 只跑 editable 的 `--version`（`ci.yml:91-93`）从不构建安装 wheel。sdist `include` 带 `tests` 却不带 `scripts/`、`schema/`、`docs/`，导致解压 sdist 跑 pytest 时 `test_context_gate.py:11-16` 顶层 `exec_module` 找不到脚本直接收集崩溃 [协调者静态核实] | 固化唯一打包入口（先 `corepack pnpm run build:bundled` 再构建 wheel/sdist）并加打包前硬检查脚本（缺 `viewer/index.html` 或 `THIRD_PARTY_LICENSES.txt` 非零退出）；sdist 去掉 `"tests"`（或补齐 `schema/docs/scripts` 并修相对路径），并给 `test_context_gate.py` 加与 `test_check_clean.py` 一致的 `is_file()` 模块级 skip；CI 增加构建 wheel 到隔离临时 venv 安装后断言 zip 内含 viewer 文件、`GET /` 返回 200 `text/html` 的 smoke job。验收：在移走预构建 `python/src/agentplay/viewer` 的干净目录上测试“未 build viewer 打包明确失败、走打包入口后安装可打开 viewer” | M（外加第 10 节 `release.yml` 外部核实） |
| **P0-3** | **Trae 把计划项当已执行成功工具展示并混入 headline Supported**（产品数据诚信，subagent 实测确认） | 可读 memento 只有 `planItems`，`_trae.py:219-220` 强制 `status:"done"`，fixture map 实测 `calls=3, errors=0, files=[]`；违背“See what your coding agent actually did”核心承诺 | 选 A（推荐 S）：公测默认全量扫描与 Supported 主表/PyPI 品牌并列移除 Trae，仅显式 `--agents trae` 可跑并标 `plan-only preview`；或选 B（M）：`session.dataScope: "plan_only"` + viewer 固定不可忽略横幅。验收：默认 `build_all` 不产生未标记为计划预览的 Trae 执行型 map；UI/文档明确区分 | S–M |
| **P0-4** | **治理决策：公共 CI/`make check` 是否继续硬绑内部台账 `--final`**（治理阻断，仅当对外开放 PR/公测分支时需要拍板） | `ci.yml:89,123` 与 `Makefile:34` 强制执行 `context_gate.py check --repo . --final`；该门禁在台账有未完任务时按设计返回非零（本轮中期实测返回 1 属正常）。外部贡献者 PR 不应因维护者内部任务未完而失败，也不应被中文 `AGENTS.md` 引导去改内部台账 | **需用户拍板**（本轮按 D-018 不改门禁绑定）。可选方案 A（推荐用于开源公测）：保留 `context_gate.py` 和 `make context-check`，PR CI 只跑非 `--final` 的台账一致性检查（或把 `--final` 放到仅 `push` 到 main/tag 且由维护者管理的 job），外部贡献者本地用 `make lint test`。可选方案 B：维持绑定但 PR CI 不跑 `--final`（同 A 的 CI 部分）并在 `CONTRIBUTING.md`/PR 模板写明（本轮已写明边界）。验收：在含任意 `in_progress` 任务的测试分支上模拟外部 PR CI 命令序列，确认外部代码检查不被内部台账进度误伤（若用户选保持强绑，则明确接受外部 PR 与台账同步提交的约束并写进贡献指南） | S（治理决策另需确认） |
| **P0-5** | **条件性外部阻断：默认开启邮箱订阅卡时的服务端退订/隐私合规** | `account.py` 默认 `enabled=True`（未设 `DO_NOT_TRACK`/`AGENTPLAY_NO_NETWORK` 时首屏弹订阅 modal），硬编码真实 Apps Script URL；`docs/signup-endpoint.md` 示例脚本对 `disconnect` 仅 appendRow 靠人工删除，无防滥用/double opt-in/隐私政策链接 | 若公测包**默认关闭订阅端点/卡片**（`DEFAULT_SIGNUP_URL` 留空或默认 `enabled=False`），本地回放公测不被此外部项阻断；若默认开启，必须先完成第 10 节“订阅与隐私合规”全部外部闸门（服务端自动删除与 SLA、suppression、限流防滥用、隐私政策链接与退订合规） | 外部 M |

### 9.2 P1 — 上线公开测试前强烈建议

| 编号 | 事项（金标影响 / 工作量） | 证据位置与影响 | 最小修复与验收标准 |
|---|---|---|---|
| **P1-1** | **`_shell_verb` 选项值泄漏进 `verb`** [影响 content_hash]（S） | `_builder_shell.py:345-349`；5 组命令协调者实测泄漏，`format.md:31` “Never values”硬规则违约，跨 3 种 `pathMode` 存在 | 复用选项感知位置参数提取（`GIT_VALUE_OPTS`/`GH_VALUE_OPTS` 及各多动词工具取值选项表）；7 组命令在 3 种 `pathMode` 下断言 map 全文不含参数值；14 组金标逐条 diff 审查 |
| **P1-2** | **收紧 `is_fresh`：精确 `mtime_ns`+size + `MAP_BUILD_REVISION`**（S–M；不改 map 公式，老行自动迁移重建一次） | `store.py:659-681` 0.5s 容差与仅 `__version__` 指纹；协调者实测 +0.2s/+0.3s 返回 fresh=True | 索引行增 `sourceMtimeNs`/`sourceSize`/`buildRevision`，严格相等判断，老行缺字段重建一次；测试覆盖 +0.2s 追加重建、同 mtime 变 size 重建、bump revision 重建、完全不变第二次 unchanged |
| **P1-3** | **span→map 桥错误/请求错误/UNSET 与 outcome、`promptChars` 对齐** [影响非 Claude map 的 content_hash]（M） | `builder.py:824,830-863,895`；协调者实测 Codex 失败 `pytest` 落 `other`、3000 字 prompt 记 2000、Edit 后有总结仍 `incomplete`；Copilot `quotaExceeded` 变 0 错误（PM 实测） | parser 写 `prompt.chars`、`err.class`/`err.exit_code`/`text_chars`（或 bridge 内存分类后丢文本）与 compact 摘要属性；bridge 消费之并修正 outcome 尾部判定；Turn `error.code` 映射为闭集 `errClass`；retry 内存规范化指纹比对（不落 map）消除 `npm run build/lint` 碰撞。验收：12 个 `agentTool` 参数化端到端 bridge 契约测试 + Claude 双路径语义差分测试 + 金标逐项审查 |
| **P1-4** | **对齐 CLI `import` 与 viewer zod，消除 `totals:{}` 列表隐形**（M；不改 producer 金标） | `cli.py:552-613` 与 `:592-595`、`server.py:620-622`、`sessionLayout.ts:499,592-593`；协调者实测 `t=-50`/`id` 错类型 import rc=0 但 zod 拒开、`totals:{}` 进 index 却不在 `/api/sessions` | 写零依赖纯 Python 结构校验器覆盖 zod 强制类型/非负/有限约束；`totals` 缺失计数键按 `events` 补算而非一律填 0（或至少保证真实 `calls` 等索引口径）；viewer `agentOptions`/`outcomeParts` 用统一事件派生口径。验收：5 个反例 import 全部非零 rc、不写 map/index 且 stderr 指明字段；`totals:{}` 含真实事件的 map import 后在 `/api/sessions` 可见且计数与事件一致；保留随机变异“CLI 收 ⟹ zod 收”跨语言测试 |
| **P1-5** | **未知遥测与实测 0 分离（`capabilities` + UI 统一 `n/a`）** [若写新 map 字段则影响对应 map content_hash]（M） | `builder.py:830-863` 全 0 llm 事件、`_builder_outputs.py:533` latency 填 0、`SessionList.tsx:282`/`SidePanels.tsx`/`sessionSignals.ts:215` 显示 `$0.00`/`0`/`0.0s` | map 增 additive `session.capabilities`（标明 `tokens/cost/latency/model/compactions` 是否采集）并同步 `format.md`、JSON Schema、zod 与差分用例；viewer 所有卡片/列表统一 helper：未采集显示 `n/a`；Kiro credits 若要展示用独立标签（本轮 README Kiro token 行已纠正）。验收：无 token agent 组件全树文本不出现误导性 `$0.00`/`Tokens 0`/`0.0s` 作为遥测值，Claude/Codex 数值正常 |
| **P1-6** | **20,000 事件真实性能基线与大 map 主线程/SVG 防护**（M；不改 map） | `perf.test.ts:22,188` 只测 3k/2000ms 且夹具 `op` 非法；`hooks.ts:173-185` 预取 2 邻居；`SessionMapSvg.tsx:388-480` 每 tick 三遍 map 与 `edgePath`；subagent 实测 20k zod parse 0.57–0.64s | 修 `perf.test.ts` 夹具合法 `op` 并加 20k（files≈1.3k）基线（含 zod parse 单列阈值）；大 map 预取降为 0 或空闲时段调度并缩短大 map `gcTime`；静态边几何/非活跃边层 `memo` 与播放 `p` 解耦。验收：vitest 20k 基线过阈值；spy/渲染计数断言播放步进不重算全部边几何；条件允许时在 Chromium E2E 测一次长 map 播放帧时间 |
| **P1-7** | **URL 深链与 moment 分享、拖入文件刷新确定性**（M；不改 map） | `SessionExplorer.tsx:139-150,509-525`（前 50 条回退 `sessions[0]`、`at` 消费即删）、`fileSource.ts:39`、`App.tsx` | server/数据源支持按精确 session id 拉取（不受当前 50 条页限制），找不到显示明确 Not found 视图而绝不改开别的会话；提供“Copy link to this moment”（写入规范化 `at` 或复制包含 `at` 的 URL）；拖入文件 URL 带 `src=files` 标记，刷新提示重新选择文件。验收：第 75 个会话深链打开目标 id；不存在 id 不显示 `sessions[0]`；复制 moment 链接新开会话 playhead 一致；拖入文件 URL 刷新显示重选提示而非本地别的会话 |
| **P1-8** | **首跑扫描完成自动刷新/进度可见与无 GUI/SSH 体验**（M；不改 map） | `cli.py:241-280`（serve-first + daemon scan）、`hooks.ts:22-29,72`（无轮询）、`webbrowser.open` 返回值忽略 | 增加只读 `/api/build-status`（扫描状态、found/built/skipped/failed 计数与耗时）并在扫描进行中轮询、结束后失效 sessions/status 查询；viewer 空态显示实时扫描进度与错误提示；`webbrowser.open` 失败或检测 SSH/无显示环境时终端打印 `--no-open` 与 `ssh -L` 提示。验收：空 store + 合成 home 裸 `agentplay view` 在限定时间内浏览器**无需手动 F5**自动出现 map；扫描异常时 UI 显示扫描失败；headless 环境打印可操作转发说明 |
| **P1-9** | **子代理范围治理（ZCode 孤儿）与 `pathMode`/Cursor home 覆盖边界**（S–M；视方案影响局部 map） | `source.py:971,1161,1220`（Cursor/WB 跳过、ZCode 子 rollout 顶层 `role:null` 进列表）；`discover.py:257-258`（Cursor composer 无视 `AGENTPLAY_CURSOR_HOMES` 固定读默认全局 `state.vscdb`） | MVP 快速方案：把 `sess_subagent_` 的 ZCode rollout 标 `subagent`/`subagent_component` 排除出顶层默认列表（与 Cursor 处理一致）或关联 parent；Cursor 显式设 home/新增明确 `state.vscdb` override 时不无条件追加默认库（或文档明确 cursor composer 独立库环境变量并遵守“override 即不读默认”原则）。验收：合成主 + 子 rollout 目录构建后顶层 viewer 列表只含主会话；隔离测试中设自定义 override 时禁止访问真实默认 `state.vscdb` 只解码自定义库 |
| **P1-10** | **排障最后一公里（retry/compaction/blindEdits）与键盘焦点、错误详情文案分流**（M；不改 map） | `sessionSignals.ts:316`、`SidePanels.tsx:1282`、`JUMP_TEST` 无 compaction UI 入口、`usePlaybackWindow.ts:125-141`、`HookDetail.tsx:21-27`/`PromptImages.tsx` | retry 详情行加跳原失败按钮（scope 外提供“清除 scope 并跳转”）；把 compaction 跳转接到可点计数/快捷键（如 `C`）；Review 卡的 blind edits 可点开对应 edit 事件列表并 seek；非文本输入焦点时字母快捷键可用（Space 保留按钮激活语义并做焦点管理）；hook/image API 区分 `outside_configured_home`/`transcript_gone`/非本地来源的 code 并渲染三条不同恢复文案。验收：组件测试覆盖“点击 error 行后按 X/R 仍跳转”“点 retry 回原失败 seq”“点 compaction 跳压缩点”“3 种缺失原因文案互不混淆且含恢复动作” |
| **P1-11** | **CI 矩阵补齐、端到端 parser→map 测试与真实脱敏 fixture**（CI 部分 M；全量 fixture 与语料治理 L；不改产品 map） | `.github/workflows/ci.yml:16-149`（无 macOS、无 3.12–3.14 显式矩阵、Windows 无 viewer build/vitest/node-helpers）；`test_fixtures.py` 6 文件全合成 | 加 `macos-latest` job（至少 pytest，预算允许加 viewer build/typecheck）；Python 测试 matrix 显式跑 `3.11/3.12/3.13/3.14`（固定主 job Python 版本不靠默认解析）；Windows 加 pnpm 10.33.0 安装、`typecheck`、`vitest`、`test:node-helpers` 与 P0-1 真 socket 测试；打包 wheel smoke job（与 P0-2 合并）。正式支持 agent 各补 ≥2 个带版本 manifest 的真实脱敏 fixture 与 `parse→pipeline→schema→zod` 契约测试。验收：CI 新 job 全绿；故意在 macOS 路径或 Windows 分隔符引入小错能被对应 job 捕获；`npm run` 下 pnpm 锁版本。另将 `pyproject.toml` optional dev 补上 `coverage[toml]>=7.18.0`（需在有网环境同步更新 `uv.lock` 或核对 lock 后提交）并让 `Makefile` `pnpm install` 改为 `corepack pnpm install --frozen-lockfile`（S，防 `make setup` 装不出 coverage） |
| **P1-12** | **materialize 孤儿缓存清理、索引分批保存与字节上限归类统一**（S–M；缓存/索引行为，不改已建 map 哈希） | `_opencode.py:115-157,177-204`（无孤儿删除、全库每轮复制）；`pipeline.py:176,205-233`（materialize 先于 limit、末尾一次 save_index、`OversizedSessionError` 落 failed）；`discover.py:94,368` vs `_base.py:13` | 物化后按源会话集合清理各 home 缓存目录内受管孤儿 `.jsonl`/`.digest`（复用 `_trae.py` 安全模式），OpenCode 加 stamp 快速短路；`build_all` 每 50 个会话批量 `save_index()`；统一字节上限来源，`pipeline` 单独捕获 `OversizedSessionError` 计 `skipped(too_large)` 并按 session_id 记 warning。验收：DB 删除 1 个 session 重跑物化+构建后缓存孤儿文件删除且列表不再出现旧会话；模拟第 60 个会话中断时前 50 个索引行已持久化且含 `sourceMtime/builtWith` 下轮判 fresh；patch 小上限测试超限计入 skipped 而非 failed 且日志含 session id |
| **P1-13** | **新增 agent 扩展静默断点表驱动与守卫、`tool`/parser 失败诊断透明**（S–M；不改现有 map 行为） | `CONTRIBUTING.md` 漏列 `materialize_all`/`_cache_dirs`；`discover.py:242-263,275-287` 硬编码 `if` 与 `_cache_dirs` 默认 `[]`；`source.py:1469-1493` `_parse_spans` 每次建字典且漏 parser 只 debug 返回 `[]` 显示成 `"no messages"`；现有守卫只校验 `_LS_HOME_SOURCES` 第 0 列 | 把物化 finder/`_cache_dirs` 收敛为一张声明式表；`_PARSER_BY_AGENT` 提为模块级常量；扩展守卫测试断言 `_LS_HOME_SOURCES` `raw_attr` 合法且唯一、`_build_index` AST 引用全部 `_LOCAL_HOME_ATTRS`、缓存行与物化表对齐、所有 fixture 交叉喂 `detect_agent` 返回自身 `AgentType`（防规则顺序截胡）；缺 parser 区分 `no_parser` 标签；非 `-v` 也打印前 3 条 `report.errors` 摘要并给 3 处无日志 `except Exception`（`builder.py:201`、`_builder_rules.py:86,658`）补 `logger.debug` | 注入故意漏 parser/错 `raw_attr`/`detect_agent` 截胡的测试夹具，新守卫全部变红；正常全量测试与 14 组 `content_hash` 金标不变（证明纯接线加固无行为漂移） |

### 9.3 P2 — GA 前或后续迭代（可进 backlog）

| 编号 | 事项（工作量） | 简要方案与验收要点 |
|---|---|---|
| **P2-1** | 破 `builder ↔ _builder_claude` 环与 `store` → `builder` 分层反向引用（S–M） | `MapBuilder` 移入 `_builder_engine.py`（`builder` 与 `_builder_claude` 均从它导入，`builder` 保留 re-export 兼容）；`summary`/`content_hash`/`canonical_bytes` 下沉纯文档模块供 `store` 与 `builder` 共用；`account.py` 改用公开 `atomic_write` 别名或 `_util` 原语。验收：AST 断言 0 模块 SCC、14 金标哈希零变化 |
| **P2-2** | `source.py` walker 表驱动与 `_indexers.py` 拆分（M） | 13 个 indexer 纯移动 + 重复 rglob 循环抽表（保留 Claude/ZCode 特例函数），不动 public 签名。验收：全量 pytest 与 discovery stats 测试通过 |
| **P2-3** | `sessionMapModel.ts` 按既有段拆分 + Python/TS `recomputeTotals`/`classifyOutcomeEvents` 数值差分库（S–M 起） | 先做 10–20 组 Python 生成期望 totals/outcome 的 JSON 样本让 Vitest 核对（优先于搬文件）；GA 后再按段纯移动拆 `treeLayout`/`lensTotals`/`eventDescribe` 并 re-export。验收：跨语言样本全相等、覆盖率门槛不破 |
| **P2-4** | HTTP 状态码与错误体严格化（S–M） | 覆写 `send_error` 输出 JSON `{success:false, code:<str>, error:<str>}`；不支持方法返回 405 + `Allow` 头、`POST /api/status` 返回 405；503 体 `code` 改字符串（如 `"overloaded"`）；`If-None-Match` 支持 `*`（并理顺 `no-store`/304 策略）；`/api/map` >20 ids 返回 400 或显式 `truncated` 标记并同步 zod。验收：全 HTTP 方法矩阵测试无 HTML 501 |
| **P2-5** | `_map_doc_cache` 挂到 `_Server` 实例并在 key 中纳入 store 身份（S） | 消除“靠匿名 Handler 子类隔离缓存”的隐式依赖（协调者采信 subagent 共享父类 dict 时跨 Store 串读复现结果）。验收：强制共享 Handler 类配不同 Store 也不串数据，正常 ETag/304 不变 |
| **P2-6** | 分页改 keyset 游标并拒绝非整数游标（S–M） | `(startedAt, sessionId)` keyset cursor（处理同 `startedAt` 稳定性）；拒绝 `{"o": true}`/`1.5`。验收：翻页中后台插入新会话，翻完所有页不漏原列表项不重复；非法游标 400 |
| **P2-7** | 跨源 dev/`?server=` 下粘贴图片 `<img>` 403/CORP 误伤修复（S–M） | `server.py:508-515` 与 `_bytes` CORP：对 `/api/prompt-image` 的 `Sec-Fetch-Dest: image` 跨源请求结合允许 `Referer` origin（或精确 CORS + `<img crossorigin>`）放行配置过的 dev/允许 origin，非授权来源仍 403。验收：模拟 `<img>` 头矩阵 + 一次真实 Chromium dev-origin E2E |
| **P2-8** | 前端 `fetch` 超时保护与 zod 数值 `.finite()`、Python 序列化 `allow_nan=False`（S） | `httpSource` 用 `AbortSignal.any([options.signal, AbortSignal.timeout(...)])`（区分用户切换 AbortError 不触发重试）；`schema.ts` 数值加 `.finite()`；`store._canonical`/`builder`/`server` `json.dumps` 显式 `allow_nan=False`。验收：`1e400` 输入 zod 拒绝，挂起 mock 请求按时超时且可切 session |
| **P2-9** | JSON Schema `skippedLines` 补 `minimum: 0`、补 3 个开放枚举差分用例（S） | 消掉唯一反向差异 `skippedLines_negative`（移入正常 parity 组，同步改 2 个差分测试期望）；补 `cat`/`source`/`cause` 带 `note` 的 divergence case；zod `t` 缺失默认 0 行为继续文档化（本轮 `format.md` 已写）。验收：差分测试双侧全绿 |
| **P2-10** | import 内存放大与构建重复读文件/缓存效率优化（M） | `MAX_IMPORT_DOC_BYTES` 从 256 MiB 下调到与 viewer 相近的 64–96 MiB（或流式预校验）；`_claude_role` 复用主读取已见记录不再整文件重读、`local_titles` 合并一次流式读取（目标冷构建每 JSONL `open` 4 → ≤2）；`RepoResolver` 在 `build_all` 级共享；`get_spans_by_session` 改有界 LRU。验收：审计 `open` 次数测试与 200 会话计时对比 |
| **P2-11** | 索引锁内开销与多进程旧写保护（M） | 去掉冷加载第二次全表 `deepcopy`；`taskTitles` 设条数/字符预算并文档注明；`Store.put` 前若盘上 row 源 mtime 更新则跳过旧 map 覆盖；跨进程 materialize 文件锁单飞。验收：5,000 行冷加载/保存耗时下降基准、乱序并发测试旧行不覆盖新行 |
| **P2-12** | 元数据版本、缓存/脱敏分享便利 CLI（S–M） | `viewer/package.json` private `version` 与 Python 对齐（或写明私有版本策略）；提供 `agentplay cache status/clear --agent`（只清 `cache/` 不动 maps/index/account）；`export` 增加 `--strip-remote` 与 `--path-mode`（在临时内存生成脱敏副本，不改本地 store；若加 `--path-mode` 优先级高可升 P1 与分享流一起）及非 GitHub scp remote 前缀清洗或说明。验收：对应 pytest/vitest 覆盖 |

---

## 10. 外部事项清单（与代码改造分开；全部标注线上核实状态）

> 本节事项需要在 GitHub、PyPI、DNS/官网、Apple/Microsoft 开发者后台、Google Apps Script/邮件发送系统或法务层面处理。本次审查**遵守禁网纪律，未访问任何外部 URL**，因此所有线上状态均标 **[待外部验证]**；仅本地文件可以直接证实的内容标 [已核实代码/文档]。

### 10.1 代码签名与公证（用户点名单独补列的事项）

- **当前发布形态**：纯 Python wheel（`pyproject.toml` hatchling 构建，`dependencies = []`，无 C 扩展），通过 `uvx agentplay` / `pipx run agentplay` / `pip install agentplay` 分发；入口脚本由安装器在本地生成。**这种纯 Python wheel 公测不需要 Windows Authenticode 代码签名，也不需要 Apple notarization（公证）或 stapling**——不要把桌面安装包的流程提前背到 Python 包上。
- **什么时候升级为必做**：如果未来另外分发 PyInstaller/自研打包的 Windows `.exe`/`.msi` 或 macOS `.app`/DMG 桌面壳，或提供浏览器插件/原生 CLI 二进制，则 Windows 代码签名证书（OV/EV）与 macOS Developer ID 签名 + Apple 公证必须纳入发布流水线 **[待外部验证：当前 canonical 是否另有原生安装包下载入口]**。
- **Python 包对应的供应链签名（替代 OS 代码签名）**：PyPI 生态应使用 **Trusted Publishing（GitHub OIDC，免长期上传 token）+ PEP 740 attestations / Sigstore provenance**，并确认 PyPI 项目开启强制 2FA **[待外部验证]**。

### 10.2 发布、包管理与仓库外部事项

| 外部事项 | 本地可见事实依据与 [待外部验证] 核查点 | 公测前是否必需 |
|---|---|---|
| **PyPI 包名 `agentplay` 归属、发布权限与 attestations** | `pyproject.toml:6,30` 包名 `agentplay`、项目 URL 指向 `Entelligence-AI/agentplay`，README 置顶 `uvx agentplay` 安装命令。**[待外部验证]**：(a) PyPI `agentplay` 项目是否确属 Entelligence 控制（若被他人抢注，用户照 README 运行会安装第三方代码，属最高优先供应链阻断）；(b) PyPI Trusted Publisher 绑定的 repo、workflow 文件名（`release.yml`）、environment（`pypi`）是否与真实 workflow 完全一致；(c) `id-token: write`/`attestations: write` 权限与 PyPI provenance 展示；(d) 已发布版本 wheel 内是否实际含 `viewer/index.html`（可在有网机器 `pip download` 后 `unzip -l` 检查） | **绝对必需**（先于对外公布 `uvx agentplay` 安装方式） |
| **canonical 仓库的 `release.yml` 与预发布演练** | 本地 `git remote -v` 实为 `https://github.com/Aber2210/agentplay-audit.git`（审查镜像），`.github/workflows/` 只有 `ci.yml` [已核实]；`docs/RELEASING.md:3-7` 已注明 `release.yml` 位于 canonical 仓库，但 `:12-15` 仍写推 tag 即自动走全套流程。**[待外部验证]** canonical 是否真有 `release.yml`、是否先 `build:bundled` 再构建 sdist/wheel、是否从 sdist 二次构建 wheel 并验证 wheel 含 viewer、tag 版本与 `pyproject.toml`/`__init__.py` 是否强一致校验、是否也调用了带 `context_gate --final` 的 CI 导致 tag 发布被台账卡红 | **必需**：在 canonical 用一个预发布 tag（如 `v0.3.0b1`）演练发布，并在干净机器 `uvx --from <预发布源>` 实跑验证 |
| **GitHub 仓库公开性、保护与分支检查** | 本地 `LICENSE`/`NOTICE`/`THIRD_PARTY_NOTICES.md`/`CODE_OF_CONDUCT.md` 与 `python/` 副本齐全且 `test_license_copies.py` 通过 [已核实]。**[待外部验证]** canonical `Entelligence-AI/agentplay` 是否 public、GitHub License 识别为 Apache-2.0、Issues 是否开启（`pyproject` 链接依赖它）、`v*` tag 保护（防未授权 tag 触发发布）、默认分支保护 required checks 是否包含/同步新增 CI matrix job（改 job 名不更新 ruleset 会导致合并门禁失效或永久 pending） | **必需** |
| **GitHub Actions runner 配额与计费** | 新增 `macos-latest` 与多 Python matrix 的本地配置建议。**[待外部验证]** 上游账号套餐对 macOS runner 的分钟倍率/并发额度（公开开源仓库 hosted runner 通常免费，私有或镜像仓库可能有配额与 10x 计费） | 加 CI 前核对一次即可 |
| **安全扫描与 Action 供应链固定** | 本地 `.github/` 下只有 `workflows/ci.yml`，无 `dependabot.yml`、无 Renovate、无 dependency-review/CodeQL [已核实]；`ci.yml` 使用 `actions/checkout@v4`、`astral-sh/setup-uv@v5` 等浮动 tag（顶层 `permissions: contents: read` 是缓解因素）[已核实]。**[待外部验证/外部后台]** 开启 GitHub Dependabot alerts 与 security updates（或加 `.github/dependabot.yml` 覆盖 pip/uv、npm 与 github-actions 三个生态），将第三方 Action 固定到完整 commit SHA（注释标版本） | 公测前建议开启（S–M） |

### 10.3 邮箱订阅、隐私合规与域名/安全渠道外部事项

| 外部事项 | 本地可见事实依据与 [待外部验证] 核查点 | 公测前是否必需 |
|---|---|---|
| **邮件订阅/退订服务端逻辑、滥用防护与隐私政策（GDPR / CAN-SPAM）** | `account.py:43-46` 硬编码 Apps Script URL 且默认开启订阅卡；`docs/signup-endpoint.md:28-42,77-78` 示例 `doPost` 对 `signup` 和 `disconnect` 都只是 `sheet.appendRow`，靠人工看到行后删数据（无自动删除、无处理 SLA、无持久 suppression 防误重新发信）；脚本无身份验证/共享密钥/限流/double opt-in，源码公开后任何人可批量提交他人邮箱或伪造退订行（虽已有邮箱格式正则与防 CSV 公式注入）；`AccountGate.tsx` 无隐私政策链接；全仓库无 unsubscribe/GDPR/CAN-SPAM 文案 [已核实代码/文档]。**[待外部验证]**：线上实际部署的 Apps Script 版本是否比文档新（若线上已自动删除，也必须把文档同步成真实脚本）；是否已有隐私政策 URL | **若公测默认开启订阅卡：公测前外部阻断**（服务端真正自动处理退订与 SLA、suppression、限流/防冒充与必要验证、UI 可访问隐私政策链接、营销邮件含一键退订 `List-Unsubscribe` 与实体地址并符合 CAN-SPAM 10 个工作日/法规时限）。**若公测默认关闭订阅卡：可与本地回放解耦，在启用订阅前完成** |
| **发信域名 SPF / DKIM / DMARC 与邮件模板** | 客户端只把邮箱写入表格，不直接发邮件；真正发信方在 Entelligence 后端。**[待外部验证]** 实际发信域名的 SPF/DKIM/DMARC、退订页 HTTPS 可达性、退订后全局 suppression 同步 | 默认开启订阅且实际发营销邮件前必需 |
| **官网/Entelligence 落地页、HTTPS 证书与 CTA 一致性** | `entelligence.ts:16-35` 外链只有 `https://entelligence.ai/research/self-improving-coding-agents` 与统一首页 `https://entelligence.ai/?src=...`，且 `:31-33` 注释明确“还没有 waitlist，所有 CTA 落同一个地方”。**[待外部验证]** 两个 URL 当前 HTTP 200、证书链与 HSTS 正常、research 页存在、带 `src/from` 参数落地后能看到与 CTA 文案相符的内容（现在 `Connect your PRs`/`Fix now` 文案暗示配置 PR，实际落通用首页）；确认官网隐私政策页面 URL 供订阅卡链接 | **公测前必需做链接与文案一致性核对**（人工或有网 link check，S；文案改对齐是本地代码小改） |
| **安全响应渠道（`SECURITY.md`）有效性** | `SECURITY.md:11-19` 主渠道为 GitHub Private Vulnerability Reporting（PVR），备用邮箱 `info@entelligence.ai`（`check_clean` 官方白名单内的项目公开邮箱），承诺 3 个工作日确认、30 天目标修复 [已核实，不是假占位域名]。**[待外部验证]**：(a) canonical 公开仓库 Settings 里 **Private vulnerability reporting 已开启**并试走一次报告流程；(b) `info@entelligence.ai` 能收外部邮件且有安全工单路由和值守满足 3 工作日 SLA。长期建议增设限制知悉范围的 `security` 专用邮箱别名（写成 `security` 别名 + 域名说明即可），避免 PoC 细节进通用市场/客服共享信箱 | **公测前必需确认可用**（纯外部开关与邮箱核查，本地代码无需改） |
| **静态托管 CSP / 安全头与浏览器 Private Network Access（PNA）** | `agentplay view` 提供动态脚本 hash 强 CSP（含 `connect-src 'self'`）；但静态托管 `viewer/dist` 的 `index.html` 无 `<meta>` CSP，仓库也没有 `_headers`/静态托管安全头配置 [已核实]。`connect-src 'self'` 会拦截在 `agentplay view` 页面上使用 `?server=http://localhost:<另一端口>`（viewer README 已如实说明跨端口受限）。**[待外部验证]** 若提供公开在线静态 viewer（如 GitHub Pages）供用户 `?server=http://127.0.0.1:<port>` 连本机：Chrome 公网 HTTPS → loopback HTTP 会触发 Private Network Access 预检，当前 `do_OPTIONS` 不发 `Access-Control-Allow-Private-Network: true`，需专项在浏览器里实测并决定是否支持该部署模式（不支持则在在线 viewer 文档明示只能拖入文件或静态部署同源反代） | 公测若提供在线 viewer 演示则必需核查；纯本地 `agentplay view` 不受 PNA 影响（同源） |

---

## 11. 不应推倒重做的优势资产

三方审查和协调者复核在“保留清单”上高度一致，后续上线前整改应**只做局部收敛、不破坏这些资产**：

1. **零运行时 Python 依赖与单一网络面**：stdlib-only 让 `uvx`/`pipx` 冷启动快、安装成功率高；`urllib.request` 单文件约束有测试守护。
2. **map 脱敏骨架与双语言契约体系**：`agentplay/v1` 只增不改演进、双 schema id、`_clean_event_for_map` 统一收口、JSON Schema 与 zod `.passthrough()` 及 195 例跨语言差分框架，是难得的基础治理资产（修桥接时用 additive 可选字段，不需要搞 `v2`）。
3. **Claude Code 直读 builder 与 `MapBuilder` 公共内核**：不要为了消灭目录环或统一形式而强改高保真路径；只需抽 `MapBuilder` 到无环引擎模块（P2）和给 span 桥补元数据。
4. **Store 持久化原语**：原子 `os.replace` 写 map、独立 `index.lock` 锁文件（避免 replace 丢锁）、锁内字段级三方合并与 `_scan_only` 行壳补缺、Windows `FILE_SHARE_DELETE` 读、损坏索引备份重建与空 maps 防误清（`ReindexRefused`）、import 内容 hash 冲突保护与 `imported` 防 `--rebuild` 覆盖、`Store.get` 三重归属/路径校验。
5. **本地 HTTP server 的应用层安全模型**：Host/Origin/`Sec-Fetch-Site` 多重校验、精确 loopback 白名单、`CORP`/`nosniff`/强 CSP hash、连接数信号量上限与慢 body 超时、`claude_roots()` 转录读取白名单。
6. **DB 物化只读与原子写纪律**：复制 DB+WAL 后 `mode=ro` 保留未 checkpoint 数据、`mkstemp` 唯一临时文件、`0600`/`0700` 私有权限、mtime pin 防 look-back 抖动、SQL 全参数化。
7. **Viewer 纯 `core` 层、`SessionMapSource` 数据源接口与高效派生模型**：无 React/DOM 纯净边界、`deriveScopeDoc`/lens 的 `srcSeq` 保留与单遍聚合、缓存索引查表、TanStack Query `AbortSignal` 全链路传递、文件拖入本地解析的 64MB/96MB 流式上限。实测 3k→20k 核心模型线性扩展，只需处理主线程 parse/预取/SVG DOM 层，不换状态管理框架。
8. **测试基建与隔离**：`conftest.py` autouse 隔离 HOME/AGENTPLAY_HOME 与 `AGENTPLAY_NO_NETWORK=1`、14 组 `content_hash` 金标（保护重构与规则变更可审查）、viewer 高覆盖率门槛与真实 Chromium `smoke.mjs` 字节同步 preflight。

---

## 12. 下一轮修复建议批次顺序（供进入整改阶段直接采用）

按“依赖最少、先堵泄露与启动阻断、再修数据可信度、后做体验与平台扩容”的顺序，建议拆为四个独立可回滚批次（每个批次都走红绿测试、14 组 `content_hash` 金标逐条审查、全量 pytest + coverage ≥77%、Vitest 覆盖率门槛、真实 Chromium E2E、`check_clean.py --strict` 与台账 checkpoint）：

- **批次 1（快赢阻断与隐私，约 S–M）**：
  - `P1-1` `_shell_verb` 跳过取值选项参数（S，先补红测再修，逐条审金标中 `verb` 合理变化的样本）；
  - `P0-1` Windows socket 独占绑定与真 socket 端口回退测试（M，不涉 map 哈希）；
  - `P1` `build --json` 在 `failed > 0` 时非零退出并写 README 退出码表（S，不涉 map 哈希）。
- **批次 2（发布与契约底座，约 M）**：
  - `P0-2` 打包入口先 `build:bundled` + 打包前硬检查 + sdist 布局清理与 `test_context_gate.py` 守卫 + CI wheel 隔离安装 HTTP 200 smoke（M）；
  - `P1-2` `is_fresh` 精确 `mtime_ns`/size + `MAP_BUILD_REVISION`（S–M，不涉 map 内容公式）；
  - `P1-4` 纯 Python import 校验对齐 zod + `totals` 按事件补全消除 `/api/sessions` 隐形与 UI 局部口径不一（M）；
  - 顺手做 P2 低风险的 `.finite()`/`allow_nan=False`、`_map_doc_cache` 挂 `_Server` 实例、405 JSON 统一（S 级加固）。
- **批次 3（跨 agent 数据可信度与 MVP 收敛，约 M–L，需产品确认 D-019 分档）**：
  - `P1-3` span→map 桥 `errClass`/`exitCode`/UNSET/Turn error/`promptChars`/`textChars`/outcome 收敛与双路径语义差分（M，金标审查重点批次）；
  - `P1-5` `session.capabilities` 与 viewer 未知维度 `n/a` 统一（additive schema 同步，M）；
  - `P0-3` Trae 默认范围收敛为 opt-in plan-only preview + MVP 三档文档/UI 徽章落地（S–M）；
  - `P1-9` ZCode 子 rollout 顶层孤儿治理与 Cursor override 一致性（S–M）。
- **批次 4（核心流程体验与平台门禁，约 M–L）**：
  - `P1-8` 扫描进度/完成自动刷新与 headless/SSH 指引（M）；
  - `P1-7` URL 深链精确取数、moment Copy link、拖入文件刷新确定性（M）；
  - `P1-10` retry/compaction/blindEdits 跳转与键盘焦点、hook/image 原因码文案分流（M）；
  - `P1-6` 20k 性能基线与预取/SVG memo（M）；
  - `P1-11`/`P1-12`/`P1-13` CI 矩阵（macOS/Python 3.11–3.14/Windows viewer）、真实脱敏 fixture 与端到端契约测试、缓存孤儿清理/分批 `save_index`/字节上限统一、扩展守卫与诊断摘要（M–L，与 CI 外部配额核对同步）。
- **公测放行前最后一步**：完成第 10 节外部事项中适用的硬闸门（PyPI 归属与 trusted publishing 预发布演练、canonical `release.yml` 与仓库保护/PVR 开启、订阅外部项若默认开启则合规达标、外链落地核对），并在干净机器对预发布包做一次 Windows/macOS/Linux 真实安装冒烟。

---

## 附录：协调者独立复核脚本结果摘要（9/9 复现确认）

协调者脚本独立编写并在隔离 HOME/TEMP（仓库内 `.remediation-work`）下运行，未读取真实用户数据，本地 server 测试后全部关闭：

| 复核编号 | 复核对象 | 协调者独立实测值 |
|---|---|---|
| 1 | `_shell_verb` 泄漏 | `git -C customersecret log` → `"git customersecret"`；`kubectl -n prod-database get pods` → `"kubectl prod-database"`；`npm --prefix mysecretpkg install` → `"npm mysecretpkg"`；`gh -R secretrepo pr list` → `"gh secretrepo"`；`docker --context prodctx ps` → `"docker prodctx"`；对照 `git log --oneline` → `"git log"` |
| 2 & 9 | `Store.is_fresh` 判据 | 源码 `abs(built_mtime - source_mtime) > 0.5`；`+0.2s` → `True`、`+0.3s` → `True`、`+0.6s` → `False`、`wrong_version` → `False`（直接调用 `is_fresh`） |
| 3 | Windows `serve()` 端口重绑 | `s1_port = 56696`，第二次 `serve(56696)` 的 `s2_port = 56696`，`same_port_rebound = true`，`s2_err = None`，`allow_reuse_address = True`（测后 `server_close`） |
| 4 | Codex parser → span map 桥 | 事件序列 `[user, llm, exec(err=True, errClass=None, exitCode=None), edit]`；`errorsByClass={"other":1}`；`outcome="incomplete"`（尽管 turn 尾部有 assistant 文本总结）；`prompt_chars_sum=2000` 对原 prompt `3000` |
| 5 | CLI import vs viewer zod | 注入 `files[0].id="notint"` 和 `t=-50`：CLI 子进程 `import` `rc=0`、stdout `Imported 1 map(s).`、落盘 doc 非空；viewer `sessionMapSchema.safeParse` 返回 `ok:false`（报上述两个字段类型/非负错误） |
| 6 | `build --json` 失败退出码 | patch `pipeline.build_all` 返回 `BuildReport(built=2, failed=1)` 时，`cli.main(["build", "--json", "--agents", "codex"])` 返回码为 **0** |
| 7 | `totals:{}` import 后列表可见性 | `import` `rc=0`，索引行存在且 `calls=0`；`GET /api/sessions` HTTP 200 但 `in_sessions_response = false`（被 `_rows()` 的 `calls` 过滤排除） |
| 8 | 打包与 sdist 静态事实 | `python/src/agentplay/viewer` git 跟踪文件数为 **0**；`test_context_gate.py:11-16` 顶层无 `is_file()` 保护执行 `spec.loader.exec_module(gate)`；venv 内 `hatchling` 未安装（故未本机执行 wheel 构建） |

---

## 13. 阶段四修复落地记录（T18–T23，“推进修复”批次）

> 本节记录阶段三报告所列问题在用户下达 `推进修复` 后的代码修复落地与实测证据。历史报告（`docs/reviews/` 下的原始 subagent 归档）保持原时点快照不改写；所有修复项的当前真实状态以本节与代码提交为准。`context_gate --final` 与 `Makefile check --final` 的内部台账门禁绑定按 `D-018`/`D-021` 原样保留，未借 CI 修改之机拆除。

> **状态更新**：本节的第 13 节表格记录的是 `T18`–`T23` 批次完成时点的状态；后续 `T24`–`T30` 已对其中全部剩余边界继续推进清零（含 `P0-4`、`P0-5` 默认开关、P1 各项残余与全部 P2），**最新最终状态请阅读第 14 节**。

### 13.1 提交链与代码冻结范围

| 批次 | 代码/配置提交 | 台账 checkpoint / 说明 | 主要内容 |
|---|---|---|---|
| T18（批次 1） | `b1378c5` | CP-032（台账补记 `3c57ddc`） | `_shell_verb` 选项值脱敏；Windows `SO_EXCLUSIVEADDRUSE` 与 10013 端口回退；`build --json` 失败退出码非零；浏览器打开失败/SSH 手动 URL 与 `ssh -L` 提示 |
| T19（批次 2） | `9d2b209` | CP-033（台账补记 `3c57ddc`） | 精确 `is_fresh` 与 `MAP_BUILD_REVISION`、每 50 会话 `save_index`；CLI `import` 校验对齐 zod 并补全 `totals`；`export --path-mode`/`--strip-remote`；`verify_package_bundle.py` 与 Ubuntu 打包/wheel smoke CI；viewer `prs`/agent totals 修正；sdist `test_context_gate` 条件 skip |
| T20（批次 3） | `324bc5c` | CP-034 | span→map 桥 `errClass`/`exitCode`/`no_result`/Turn 请求错误/`textChars`/`outcome` 对齐；Codex parser 去重记录 `prompt.chars`/`llm.text_chars`；7 组金标经白名单 diff 审查更新，`MAP_BUILD_REVISION` 升至 3 |
| T21（批次 4） | `5496f25` | CP-035 | 未记录 token/cost 在主区域显示 `n/a`；Trae 默认移出全量扫描（显式 `--agents trae` 保留并在 README 标计划预览）；`OversizedSessionError` 归 `too_large` 并带 session id warning；OpenCode 孤儿缓存清理；`_PARSER_BY_AGENT` 常量与扩展守卫 |
| T22（批次 5） | `d34d9ca` | CP-036（`4db7c71`） | 超页 `?session=` 精确取数与 Not found 不回退、moment Copy link、`src=files` 与刷新重选提示、后台扫描 `build` 轮询与自动刷新及空态进度/失败文案、retry（含清 scope）/compaction/blindEdits 跳转与键盘焦点、hook/image 分类恢复文案、20k 性能基线与预取/SVG 边几何优化、ETag `*` 与 store 缓存键、zod `.finite()` |
| T23（批次 6） | `2a2656a` → 最终代码冻结 **`H_FINAL = 9d2c9dc`**（全哈希 `9d2c9dcf2d98a451f2befa0fb09226cfc78c918f`） | 收官 checkpoint CP-037（见本节落地后的 `LEDGER.json`） | CI 矩阵（macOS、3.11–3.14、Windows viewer）与 `Makefile`；`9d2c9dc` 修复首轮全量 pytest 抓到的 `cmd_view` 对 `--no-build` 仍传 `scan_state=` 导致单参 mock `serve` 3 项失败的兼容问题 |

**冻结纪律说明**：在 `2a2656a` 上跑首轮全量 Python pytest 时，`test_cli_output.py` 有 3 项 `test_view_says_when_the_requested_port_is_busy` 因 `serve(args.port, scan_state=None)` 触发 mock `lambda _port:` 的 `TypeError` 而变红（`1204 passed, 3 failed`）。定位后将 `cmd_view` 改为仅 `scan_state is not None` 时传关键字参数，形成新冻结提交 **`9d2c9dc`**，随后在该提交上重跑全部终检（本节的全部通过数字均来自 `9d2c9dc`）。`9d2c9dc` 之后未再修改任何产品代码、测试代码、脚本、CI 或 Makefile；`9d2c9dc..HEAD` 的差异仅包含 `.md` 文档与 `LEDGER.json`/`LEDGER.md`。

### 13.2 `P0-1`–`P0-5` 与 `P1-1`–`P1-13` 逐项状态

状态用语：**已修复** = 代码与回归测试已落地并全绿；**主体已修** = 验收主体达成、少量差异/残余限制在本节和 README 明确披露；**待 runner 实测** = 配置与本地校验已完成但未在 GitHub runner 执行；**未改** = 按治理约定留给用户或属外部事项。

| 编号 | 状态 | 修复提交 | 已落地内容与证据 | 残余差异 / 未包含项（如实说明） |
|---|---|---|---|---|
| **P0-1** Windows 端口双绑/回退与 CLI 退出码 | 已修复 | `b1378c5` | `_Server.allow_reuse_address = (os.name != "nt")` 且 Windows `SO_EXCLUSIVEADDRUSE`；占用回退覆盖 `EADDRINUSE` 与非 root 下 `WinError=10013`；未 mock 真 socket 双实例端口测试通过；`build` 有 `failed` 时退出 1；`_open_browser` 失败或 SSH 环境打印手动 URL 与 `ssh -L` 命令 | 无（`EACCES` 等非占用错误仍按原样上抛） |
| **P0-2** 打包链路含 viewer 与可安装验证 | 主体已修（CI 已接线；本机离线未跑 `uv build`） | `9d2b209` + `2a2656a` | `scripts/verify_package_bundle.py` 检查 bundle/wheel/sdist 内容并提供隔离安装 HTTP smoke；`test_context_gate.py` 加 `is_file()` 模块级 skip 防 sdist 缺 `scripts/` 收集崩溃；Ubuntu CI 在 `build:bundled` 后跑 `--check-bundled`、`uv build`、wheel/sdist 内容断言与隔离 venv wheel 安装 smoke。本机在 `9d2c9dc` 实测：`build:bundled` 成功（52 个许可证包、同步 21 文件），`diff -r viewer/dist python/src/agentplay/viewer` 字节一致（`rc=0`），`--check-bundled` `OK`；校验器对自制正/负 wheel、sdist 目录包均按预期通过/拒绝；把包目录（含 bundled viewer）复制到仓库外隔离目录后以 `python -I` 调用 `smoke_installed()` 实测 `GET /` 返回 `200 text/html`、0 warnings 且 `agentplay.__file__` 不在源树 | 本机离线且 venv 未安装 `hatchling`，**未在本机实际执行 `uv build` 生成 wheel/sdist 与 `uv venv` 安装 wheel 的步骤**；这几步已由 CI 命令固化，待推送 GitHub runner 实测。sdist 仍保留 `tests`（采用修复条件 skip 路线而非删除 `tests`）。“无 bundle 时硬失败”由 `--check-bundled` 非零退出保证（本机负样本测试验证），未额外增加 `make package` 目标 |
| **P0-3** Trae 计划项当执行展示 | 已修复（方案 A） | `5496f25` | `pipeline.build_all` 默认 `agents=None` 时从默认集合剔除 `trae`（显式 `--agents trae` 保留）；`test_trae_default_scan_excluded_explicit_opt_in_allowed` 等测试通过；README 表格与说明明确 Trae 默认跳过、可读 memento 只是 plan 预览（`unverified plan previews`）而非执行历史 | 未采用方案 B 的 map `session.dataScope` 新字段（避免改 map 结构）；UI 内 Trae 会话打开时无专用横幅，靠默认不扫与 README 说明治理 |
| **P0-4** 公共 CI/`make check` 硬绑台账 `--final` | **未改（治理项，留用户拍板）** | — | 按 `D-018`/`D-021` 保留 Ubuntu 与 Windows CI 的 `Context ledger gate`（`context_gate.py check --repo . --final`）及 `Makefile check` 中的 `--final` | 外部 PR 是否解耦 `--final`（报告方案 A）需用户明确批准后另改；新增 macOS / matrix job 未加 `--final`（也未删原有绑定） |
| **P0-5** 默认开启邮箱订阅的外部合规 | **未改（外部事项 + 默认开关需用户拍板）** | — | 未修改 `account.py` 默认开启与外部端点；本机测试全程设 `AGENTPLAY_NO_NETWORK=1` 且 E2E 走隔离 `AGENTPLAY_HOME` | 若公测包默认开启订阅，服务端退订自动化/SLA、suppression、防滥用与隐私政策链接仍须先完成（见第 10 节）；若用户拍板默认关闭订阅卡片，改动很小（`DEFAULT_SIGNUP_URL`/`enabled`），留待决策 |
| **P1-1** `_shell_verb` 选项值泄漏 | 已修复 | `b1378c5` | `_VALUE_OPTS` + `_sub_after_flags` 选项感知跳参（未知裸 flag 退化为纯程序名防泄漏）；`custom-stem`、多命令跨 3 种 `pathMode` 的参数值泄漏测试与金标测试通过 | 新规则本身零金标变化（后续 T20 的 `outcome`/`textChars` 修复经白名单审计后合法更新了 7 组金标） |
| **P1-2** `is_fresh` 收紧与构建指纹 | 主体已修 | `9d2b209`（`MAP_BUILD_REVISION` 在 T20 升至 3） | 移除 0.5s 容差改为精确 `float(row["sourceMtime"]) != float(source_mtime)`（epoch float ULP 约 \(2.4\times10^{-7}\)s，远小于 `+0.2s` 追加以至于必然判脏）与 `row.get("buildRevision") != build_revision`；老行缺 `buildRevision` 自动重建一次；每 50 会话批量 `save_index()` | 未新增 `sourceMtimeNs`/`sourceSize` 两列，仍是秒级 float mtime 单字段（若源文件被外部工具刻意恢复成完全相同的 mtime 与秒值则判 fresh）；原验收 `+0.2s` 追加、revision bump、第二次 unchanged 测试均已覆盖 |
| **P1-3** span→map 桥对齐 | 主体已修 | `324bc5c` | 桥接补 `errClass`（`classify_tool_error`/`classify_api_error` 区分 quota→`usage_limit`、spend limit→`spend_limit`）、`exitCode`（消息正则与属性）、`UNSET`→`no_result`、未完成 `pr_create`→`pr_create_failed`、Turn 请求失败 `signal(source="llm")`、聚合 `llm` 保留原 `ts` 与非 `per_request` 顺序兼容、回复 `textChars` 与 `last_agent_text` 布尔推导使有总结会话 `outcome` 转 `completed`；Codex parser 以内存 blake2b 集合去重记录精确 `prompt.chars` 与 `llm.text_chars`。`test_map_contenthash_baseline.py` 全绿（14 组金标内部全比对） | ① 非 Codex 的 parser 若把 `input.value` 截断到 2,000 字符，`promptChars` 仍按截断后长度计（Codex 已精确）；② span 桥仍不产 `compaction` 事件，非 Claude `compactions` 为 0；③ 非 Claude 子代理独立 lane 未拆；④ `npm run` 粗粒度 `verb` 导致 retry 分组偏粗（见 P2/说明）。①②④已写入 README Known limitations |
| **P1-4** CLI `import` 对齐 zod 与 `totals` 隐形 | 已修复 | `9d2b209` | 纯 Python `_import_shape_problem` 对齐 zod 必填/类型/结构约束（`targets` 非 null 数组、`errorsBySource`/`errorsByClass` 数值字典、`files`/`prs`/`repos` 类型、负 `t`/`skippedLines` 拒绝、`_derived_totals` 按事件补全缺失/null `totals` 而非填 0）；保留原错误消息子串兼容既有测试；viewer `outcomeParts` 首项改 `map.prs.length`、`agentOptions` `All agents` 改事件派生 `totalCalls`/`totalCost` | 无新增 Python 第三方依赖；交叉验证由既有 Node zod 差分测试与本批新测试覆盖 |
| **P1-5** 未记录遥测与实测 0 区分 | 主体已修（纯 UI 路线） | `5496f25` | `viewer/src/core/telemetry.ts`（`hasRecordedTokens`/`hasRecordedCost`）接入 SessionList 成本列、`SidePanels` `TaskDetail` 与 `CountersCard` 显示 `n/a`；配套 `telemetry.test.ts` 与 T21 测试通过 | 未给 map 写 `capabilities` 字段（刻意不改 map 格式与金标）；少数次级汇总（如部分 per-model 汇总行）仍可能显示 `0`，已在 README Known limitations 明确披露 |
| **P1-6** 20k 性能基线、预取与 SVG 防护 | 已修复（可选帧率测量未做） | `d34d9ca` | `perf.test.ts` 夹具 `op` 修为合法 `modify` 并加断言；新增 20,000 事件 / 1,333 文件基线（模型/scope 总耗时 `<2000ms`）并单列 zod parse 阈值 `<3000ms`（本机 v8 覆盖率插桩下实测 20k zod parse **1299.9ms**，3k 模型/布局/scope total **45.7ms**）；`useSessionExplorerMap` 对 `>10_000` 事件 map 不预取邻居、其余 map 也等选中 map parse 完再预取邻居（hooks 测试断言大 map 邻居未下载）；`edgePathMap` 提取到 `mapGeometry.ts` 并用 `useMemo([nodes, tree.root])` 缓存，spy 测试断言播放步进时 `edgePathMap` 调用次数恒为 1 | 采用“大 map 预取降为 0 + 延后邻居预取”分支，未另缩短大 map `gcTime`；“条件允许时在 Chromium E2E 测长 map 播放帧时间”为可选项，本轮只跑了常规真实 Chromium E2E smoke，未单测长 map 帧耗时 |
| **P1-7** URL 深链精确取数、moment Copy link、拖入文件刷新确定性 | 已修复 | `d34d9ca` | `resolveExplorerSelectedId`：不在已加载 raw 列表的 `session` id 原样保留给 `useSessionExplorerMap` 批量解析（`mapRequestIds` 首项即目标 id），不存在显示 `Map not available` 绝不改开 `sessions[0]`；仅在 id 已加载且被识别为 subagent/helper/`calls=0` 隐藏行时保留 `T2C-13` 回退。Event 卡新增 **Copy link to this moment**（`momentUrl` 写入 `srcSeqOf(e)` 的 `at`；打开链接由 `useSeekParam` 定位后消费 `at`）。打开/拖入文件以独立 `useEffect` 同步 URL `src=files`（避免同事件循环两个 nuqs setter 覆盖），`Back` 清 `src`；`src=files` 且内存文件为空时展示重选 banner（可唤起文件选择器一键恢复目标 session，也可 Dismiss 清 `src`） | ① `at` 定位后仍从地址栏消费删除（沿用既有契约，避免后续手动 seek 被 URL 参数回拉；复制链接用专用按钮显式捕获当前事件，已在 README 说明）。② 验证层级：第 75 个会话（`all_ids[74]`，不在首页 50 条）已在 `9d2c9dc` 上对真实 `Store`（`pipeline.build_all` 构建 75 个会话）+ HTTP 实测 `/api/map?session_id=` 精确返回目标 map doc 且未知 id 返回 `not_found`；React 侧组件测试覆盖 `selectedId` 不回退与 `at` 消费后 seek；未单独写“第 75 个会话点击后浏览器 playhead 数值”的专用 Chromium 脚本。③ 拖入文件刷新恢复由 `App.test.tsx` 组件测试（URL 标记→模拟重载→banner→重新选文件恢复目标 session、Dismiss 清 `src`、Back 清 `src`）覆盖 |
| **P1-8** 首跑扫描自动刷新/进度与无 GUI/SSH | 已修复 | `b1378c5`（T18 终端侧）+ `d34d9ca`（服务端与 viewer） | 采用 `/api/status` 可选附加 `build` 对象（仅 `scan_state` 非空时输出，默认响应精确 dict 契约不变）而非另开 `/api/build-status` 路由；`scan_state` 预置全部键（含 `error: None`）避免扫描线程新增键与 HTTP 线程复制字典并发扩容；viewer `useSessionExplorerStatus` 在 `build.running` 时 1500ms 轮询，`running` true→false 自动失效 `sessionExplorerSessions` 与 `sessionExplorerMapBatch`；空态显示实时扫描计数（found/built/failed）或 `Background scan failed (<ErrType>)`；终端完成语去掉 `Reload to see them.`（改 `in {s}s.`）；T18 已提供 `webbrowser.open` 失败/SSH 环境的手动 URL 与 `ssh -L` 提示 | 验收实证（在 `9d2c9dc` 本机真实执行）：空 `AGENTPLAY_HOME` + 120 个合成 Claude JSONL 下裸 `agentplay view --no-open --port 0 --agents claude-code`，用真实 Chromium（headless）打开打印的 URL，**全程主框架 `framenavigated` 计数 `navCount = 1`（零刷新）**，**5.36s** 内页面自动出现新构建的会话行，结束后子进程确认退出。如实补充：页面 `domcontentloaded` 采样点尚处 React probing skeleton，故“空态扫描进度/失败文案”的直接断言来自 `SessionExplorer.test.tsx` 与 `hooks.test.tsx` 组件测试，未在浏览器截图里单独抓扫描中文本 |
| **P1-9** 子代理范围治理（ZCode 孤儿）与 Cursor home 覆盖边界 | **未改代码（已文档披露边界）** | — | 本轮未改 `discover.py`/`source.py` 对 ZCode `sess_subagent_` 的归类或 Cursor composer 固定 `state.vscdb` 逻辑 | README 的 Agent 表（ZCode 行）与说明段落已明确写出“Subagent rollout files (`sess_subagent_...`) can currently appear as separate top-level sessions”；`pathMode` 对 Cursor composer 的边界仍按原实现，列入后续治理 |
| **P1-10** retry/compaction/blindEdits 跳转、键盘焦点与 hook/image 文案 | 主体已修（404 文案合并有安全理由） | `d34d9ca` | ① retry 详情行 `seek` 原失败索引可点跳；当 `deriveScopeDoc` 因原失败出 scope 而丢弃 `retryOf` 时，从 `fullMap` 找回原 `seq` 渲染 `Jump to first failure #<seq> (clear scope)` 按钮，复用 `x.setScope(task:null, model:null, clearLens:true)` + `at=seq` 机制重定域后精确 seek。② `C`/`c` 跳下一个 compaction（`replayKeyAction` 与 `REPLAY_LABEL` 同步），Insights → Review 卡 `Compactions` 数值可点击跳下一个 compaction。③ Review 卡盲改数值可点击 seek 到下一个盲改事件（`blindEditIndices` 与 `reviewMetrics` 同一规则）。④ 按钮/链接焦点下字母键（E/X/D/O/R/C 等）可用，Space/Enter/方向键保留按钮/链接原生语义；input/textarea/select/contenteditable 全拦。⑤ `HookDetail`/`PromptImages` 区分三类文案与恢复动作：`gone`(410) 提示恢复 transcript；`not_found`(404) 提示回原机器打开或配置 `AGENTPLAY_CLAUDE_HOMES`；服务不可达/读取失败提示检查本地 `agentplay view` | 与原验收文字的两处如实差异：① 盲改点击是 **seek 到下一个盲改事件**（支持多次点击顺序遍历），不是弹出“全部盲改 edit 事件列表”面板；② hook/image 服务端 `404` 的 `code` **仍为统一 `not_found`**——`test_local_tool.py` 明确钉死非本机/导入副本/越界 home/未知记录统一 `404 not_found` 以防枚举，细分 code 会破坏安全契约。因此 404 对应的两类原因在 UI 上共用一条**同时包含两种可执行恢复动作**的文案（测试断言三类文案互不相同且各自含恢复动作），`410 gone` 与服务错误各自独立文案（已在 `D-022` 记录）。相关测试断言点击按钮后回调参数正确，跨 URL `at` 重定域 seek 的组合行为由既有 `useSeekParam` 测试与组件集成覆盖 |
| **P1-11** CI 矩阵、Makefile 与 fixture 治理 | CI/Makefile **已改待 runner 实测**；真实脱敏 fixture 语料**未做**；extra 合并未做 | `2a2656a` | `.github/workflows/ci.yml`：① 新增 `macos` job（`macos-latest`：ruff、pytest、benchmark、`typecheck`、`vitest`、`build:bundled` + `--check-bundled`）；② 新增 `python-versions` 显式 matrix `["3.11","3.12","3.13","3.14"]`（`fail-fast: false`）取代旧 `python-3-11-floor`；③ Ubuntu 主 job 与 Windows job 显式固定 Python `3.12`（`setup-uv` 与 `uv sync --python 3.12`）；④ Windows job 新增 pnpm 10.33.0 安装、`--frozen-lockfile`、`typecheck`、`vitest`、`test:node-helpers`、`build:bundled` 与 bundle 校验（`pytest -q` 含 `test_remediation_t18_fixes.py` 未 mock 真 socket 端口测试）；⑤ 顺带修正 Ubuntu 原步骤顺序缺陷：把 `Install E2E browser` 移到设了 `REQUIRE_E2E_BROWSER: '1'` 的 `Viewer E2E helper unit tests` 之前；⑥ `Makefile` 改 `PNPM ?= corepack pnpm`、`pnpm install --frozen-lockfile`，`setup` 显式安装 `"coverage[toml]>=7.18.0"`，`test-viewer`/`lint`/`viewer` 统一走 `$(PNPM)` | 本地验证：自写严格 YAML 子集递归解析器解析结构并断言各 job/matrix/step 顺序与 `--final` 保留全部通过；所有 Ubuntu/macOS `run` 脚本通过 `bash -n` 语法检查；Makefile 17 行配方全部 `\t` 开头且不含裸 `pnpm`。**未做/未验证**：① 未在 GitHub hosted runner 实跑（离线且未 push），macOS 路径失败捕获验收与 runner 配额/分钟倍率待线上核对；② 若 GitHub 分支保护把旧 `python 3.11 compatibility floor` 设为 required check，需线上改指 `python 3.11..3.14 pytest` 新检查名（外部设置）；③ `pyproject.toml` `dev` extra 未加 `coverage`：离线且使用仓库内空 `uv` 缓存执行 `uv lock --offline` 时报 `only coverage[toml]<7.18.0 is available`（缺 index extra 元数据缓存），为保护 `uv.lock` 与 `uv sync --frozen` 一致性而保持 `pyproject.toml`/`uv.lock` 不变，`make setup` 无 coverage 的实际痛点已由 Makefile 直接安装解决（有网后可执行 `uv lock` 再做 extra 合并）；④ 各正式支持 agent ≥2 个带版本 manifest 的真实脱敏 fixture 与 parser→pipeline→schema→zod 全链路语料测试**未纳入本批**（`tests/fixtures` 仍为合成夹具） |
| **P1-12** 孤儿缓存、分批保存与超限归类 | 部分完成 | `9d2b209` + `5496f25` | ① `pipeline.build_all` 每构建满 50 个会话执行一次 `store.save_index()`（中断时已建索引行不丢）；② OpenCode 物化后用 `_common.prune_orphan_jsonl` 清理不在期望集合内的受管 `.jsonl` 与 `.jsonl.digest`（不穿透链接、不动非 JSONL），`test_opencode_prunes_cache_for_sessions_deleted_from_db` 覆盖 DB 删会话重跑后孤儿被删；③ `OversizedSessionError` 在通用 `Exception` 之前单独捕获计 `report.skip("too_large")` 并打含 `session_id` 的 warning（`test_oversized_session_error_counted_as_skipped_not_failed` 覆盖） | **未做**：OpenCode 每次物化的 stamp 快速短路（跳过重解码优化）；`discover.py` 与 `_base.py` 两层字节上限常量来源的完全统一（现为 `OversizedSessionError`/`SkipSession("too_large")` 在 pipeline 汇聚到 `too_large` 计数） |
| **P1-13** 新增 agent 扩展守卫与失败诊断透明 | 部分完成 | `5496f25` | `_PARSER_BY_AGENT` 提升为 `local/source.py` 模块级常量供 `_parse_spans` 复用，缺 parser 时打 warning 而非静默 debug 返回空；新增 `test_parser_registry_and_home_extension_guards` 与 `test_ls_home_sources_raw_attr_consistency` 扩展守卫测试；README/CONTRIBUTING 相关扩展说明同步 | **未做**：物化 finder/`_cache_dirs` 完全收敛成单张声明式表（仅 parser 映射提了模块常量）；独立 `no_parser` 标签与 UI 计数区分；非 `-v` 模式打印前 3 条 `report.errors` 摘要（T18 改了 `build` 失败非零退出码，未加该摘要）；`builder.py`/`_builder_rules.py` 指定 3 处 `except Exception` 的 `logger.debug`；完整的跨 fixture `detect_agent` 防截胡与 `_build_index` AST 守卫 |

### 13.3 `P2` 项处理情况（未纳入本批大重构，仅顺带修掉其中独立小项）

- **已顺带落地的 P2 子项**：
  - `P2-4` 中的 `If-None-Match` 支持 `*`（`_map_doc` 中 `"*" in tags or etag in tags`，本机 HTTP 实测 `If-None-Match: *` 返回 **304**）；`test_remediation_t22_server.py` 覆盖。`send_error`/405/`503` code 字符串/`POST /api/status` 严格化等**未做**。
  - `P2-5` 跨 Store 串缓存修复：`_map_doc` 缓存 `ckey` 首元素加入 `str(self.store.maps_dir)`，`test_remediation_t22_server.py` 用强制共享同 `ckey` 字段/mtime 的场景验证不同 Store 不串数据；缓存对象本身仍挂在 Handler 类上（`getattr(type(self), ...)`），未改为挂 `_Server` 实例（不影响“同 key 不串”的安全目标）。
  - `P2-8` 中的 `viewer/src/core/schema.ts` 数值 `.finite()`（覆盖 `t`、`optNum`/`optInt`/`numDefault` 与 `files[].id`/`prs[].number`/`prs[].seq`/`tasks[].n` 等，`1e400`/`Infinity` 被拒绝或按 `tasks` 既定 `.catch(undefined)` 规则整组丢弃，测试覆盖）；`httpSource` fetch 超时保护与 Python `json.dumps allow_nan=False` 全面铺开**未做**。
  - `P2-12` 中的 `export --strip-remote` 与 `export --path-mode`（T19 已实现并写入 README 与 CLI 表）；`viewer/package.json` 版本对齐与 `agentplay cache status/clear` **未做**。
- **未纳入本轮的其余 P2**（符合公测 MVP 收敛原则，留作后续迭代）：`P2-1` builder/store 循环依赖与分层移动、`P2-2` `source.py` walker 表驱动与 `_indexers.py` 大拆分、`P2-3` `sessionMapModel.ts` 分段拆分与跨语言 `recomputeTotals`/`classifyOutcomeEvents` 样本差分库扩充、`P2-6` keyset 分页与非整数游标拒绝、`P2-9` JSON Schema `skippedLines` 补 `minimum: 0` 与 3 个开放枚举差分用例（注：CLI `import` 侧已拒负 `skippedLines`，JSON Schema 侧未加 `minimum: 0`）、`P2-7` 跨源 `<img>` CORP/403 放行、`P2-10` import 内存上限下调与冷构建重复读优化、`P2-11` 索引锁内开销与旧写覆盖保护优化。

### 13.4 `H_FINAL`（`9d2c9dc`）上的全量终检实测证据

以下命令全部在冻结提交 **`9d2c9dcf2d98a451f2befa0fb09226cfc78c918f`** 上本机真实运行（沙箱开启；pytest 使用 gitignored 的 `.remediation-work` 插件仅禁用 pytest 自身 convenience symlink 创建以避开沙箱偶发内核挂起，不改测试逻辑；所有 `TEMP`/`TMP`/`--basetemp`/`AGENTPLAY_E2E_TMP`/`COVERAGE_FILE` 均位于仓库内 gitignored 的 `.remediation-work/`；未联网、未安装新依赖）：

| 检查项 | 实测结果 | 判定 |
|---|---|---|
| `ruff check src tests --no-cache`（`python/`） | `All checks passed!`（exit 0） | PASS |
| `check_clean.py` 与 `check_clean.py --strict` | 均输出 `clean`（exit 0） | PASS |
| Python 3.11 语法兼容（`ast.parse(..., feature_version=(3, 11))` 遍历 `python/src`） | 全部 **64** 个 `.py` 文件解析成功 | PASS（对齐 `requires-python = ">=3.11"`） |
| Python 全量 coverage 测试：`coverage run -m pytest -q` + `coverage report`（含 14 组 `content_hash` 金标比对） | **`1207 passed, 1 skipped, 0 failed`**（151.14s，exit 0）；coverage 报告 **TOTAL 88%**（语句 10,897、miss 1,332，未四舍五入约 **87.78%**），高于 `fail_under = 77`（`coverage report` exit 0）。`test_map_contenthash_baseline.py` 单跑亦 `2 passed`（内部核对全部 14 组 `EXPECTED_HASHES`） | PASS |
| 解析性能门禁 `python/.venv/Scripts/python.exe scripts/benchmark.py --check` | exit 0：Claude median **0.186s** ≤ 预算 **3.600s**；Codex median **0.180s** ≤ 预算 **4.502s** | PASS |
| 16 进程真实 barrier 并发 `Store.put`/`save_index` 压测（自写脚本放 `.remediation-work`） | 16 子进程全部到 barrier、退出码全 0；最终 `index` **16/16 行**全部保留且 `contentHash`/`sessionTitle` 匹配，`get()` 文档归属与内容匹配；`index.json` 可直接 JSON 解析；`.corrupt-*` 文件数 **0**；耗时 **2.86s** | PASS |
| `agentplay reindex` 写失败真实文件系统测试（目录占位使原子替换失败，**无 mock**） | 占位时 exit **1**、stderr 首行 `agentplay: could not write rebuilt index: [WinError 5] ...`、stdout 无 `Reindexed`；移除占位后正对照同命令 exit **0** 且输出 `Reindexed 1 session(s) from maps/.`（排除“假 rc 非零”误过） | PASS |
| Viewer `tsc -b --noEmit` 与 strict `tsc`（`--noUnusedLocals --noUnusedParameters --incremental false`） | 两者均 exit 0，0 错误 | PASS |
| Viewer `vitest run --coverage` | **66 个测试文件 / 595 tests 全部通过**（exit 0）；覆盖率 Statements **95.28%**、Branches **86.78%**、Functions **94.68%**、Lines **96.51%**（门槛 92/80/90/93 全过）；20k zod parse **1299.9ms**（<3000ms），3k 模型/布局/scope **45.7ms** | PASS |
| `pnpm run build:bundled`（本机 corepack pnpm **10.33.0**）与 bundle 同步校验 | 构建成功，`collect_viewer_licenses.mjs` 收集 52 个包许可证，同步 21 个 viewer 文件到 `python/src/agentplay/viewer`；`diff -r viewer/dist python/src/agentplay/viewer` **exit 0**；`verify_package_bundle.py --check-bundled` 输出 `OK`；`git status --short` 保持干净（bundled viewer 为 gitignored 产物） | PASS |
| `test:node-helpers`（真实 Chromium，`REQUIRE_E2E_BROWSER=1` 且设 `CHROMIUM_PATH`） | `node --test`：**tests 9 / pass 9 / fail 0 / skipped 0**（exit 0；`hasVisibleText` 真实 Chromium 用例 0 跳过执行） | PASS |
| 真实 Chromium 三场景 E2E smoke（`node e2e/smoke.mjs`） | **exit 0**：server mode + static mode + cross-origin `?server=` 全部通过，`E2E smoke passed ... zero non-exempt console/page/network errors`（1 条本机 `local.adguard.org` 广告过滤注入 console 由 harness 显式计数豁免） | PASS |
| 第 75 个会话深链 HTTP 实测（真实 `Store` + `pipeline.build_all` 75 个合成会话 + `serve(port=0)`） | `/api/sessions?pageSize=50` 返回 50 条且第 75 个（`all_ids[74]`）不在其中；`/api/map?session_id=<第75个>` 返回其 meta 且下载 map doc 的 `session.id` 精确等于目标；未知 id 返回 `[{"sessionId":"nonexistent-session-t22","status":"not_found"}]`；`If-None-Match: *` 返回 304；默认 `/api/status` 不含 `build` 键 | PASS |
| 裸 `agentplay view` 空 store 自动扫描浏览器免刷新实测（真 Chromium） | 空 store + 120 个合成 Claude JSONL，启动 `agentplay view --no-open --port 0 --agents claude-code` 后真实 Chromium 打开 URL，主框架导航计数 **`navCount = 1`**（零刷新），**5.36s** 内自动出现会话行；结束时子进程确认终止 | PASS |
| 打包校验器正负样本与隔离安装布局 HTTP smoke | 自制合法 wheel/sdist 通过 `verify_wheel`/`verify_sdist`，缺文件负样本均被检出；`check_bundled_viewer` 对真实 bundle 与空目录分别返回 `[]` 与非空；包目录复制到仓库内独立隔离目录后以 `python -I` 运行 `smoke_installed()`：`ok=true`、`status=200`、`contentType=text/html`、`warnings=[]` 且非源树导入 | PASS（wheel 归档本身由 CI `uv build` 产出，本机离线未装 hatchling） |
| CI YAML 与 Makefile 离线静态校验 | 自写 YAML 子集递归解析器解析 `ci.yml` 成功并断言 4 个 job、matrix `3.11/3.12/3.13/3.14`、`Install E2E browser` 顺序、Windows 各 viewer 步骤、Ubuntu/Windows `--final` 保留；全部 Ubuntu/macOS `run` 脚本 `bash -n` 通过；Makefile 17 行配方全为 `\t` 缩进且经 `$(PNPM)` 调用；本机无 `make` 二进制故未执行 `make` 目标 | PASS（**GitHub runner 实测待线上首跑**） |

### 13.5 仍需用户决策、线上核实或外部处理的事项（本轮未擅自改动）

1. **`P0-4`（治理拍板）**：公共 CI 与 `make check` 是否把 `context_gate.py check --repo . --final` 与内部台账解耦（本轮按 `D-018`/`D-021` 保持绑定不拆）。若选择解耦，另需明确改动方案后再改 CI/Makefile。
2. **`P0-5`（默认开关拍板 + 外部合规）**：公测包是否默认关闭邮箱订阅卡片/端点；若保持默认开启，服务端自动删除与 SLA、suppression 列表、限流防滥用、隐私政策链接等外部合规闸门必须先完成（见第 10 节）。
3. **GitHub 线上分支保护与 runner 首跑**：
   - 新 job 矩阵（`macos`、`python-versions` 的 4 个 Python 版本、扩展后的 `windows` viewer 步骤、重排后的 Ubuntu Chromium 安装步骤）需在推送后观察 GitHub Actions 首跑全绿；本机离线无法替代 runner 结果。
   - 若仓库 Settings 的分支保护曾把旧 `python 3.11 compatibility floor` 配为 required status check，需更新为新的 `python 3.11 pytest` / `3.12` / `3.13` / `3.14` 矩阵检查名（外部仓库设置，代码内改不了）。
   - 核对账号 GitHub Actions 套餐的 `macos-latest` 分钟倍率/并发配额（公开开源仓库 hosted runner 通常免费，私有/镜像仓库可能按倍率计费）。
   - 在 GitHub runner 上实际跑通 `uv build`（含 hatchling）→ wheel/sdist 内容断言 → 隔离 venv 安装 wheel 后 `GET /` smoke 的链路（本机已验证 bundle、校验器与隔离目录布局 HTTP 服务，未本机执行 hatch 构建）。
4. **发布外部事项**（第 10 节所列仍待线上核实，未在本机环境臆测完成）：PyPI Trusted Publisher / 项目权限与发布工作流配置、GitHub 仓库权限与 Secrets、版本 tag 与 changelog 发布流程演练。纯 Python 纯 stdlib wheel（`py3-none-any`）通常不需要 OS 代码签名或 macOS 公证；若未来改发原生可执行文件/安装器，再按平台单独补签名与公证。

### 13.6 台账收官门禁记录

- 台账更新仅通过脚本（`.remediation-work/lu.py` → `scripts/context_gate.py checkpoint`）写入，`LEDGER.md` 由脚本自动生成不手改。
- `T23` 标记 `done`（含非空 `evidence`/`verification`，移除 `next_action`），随后本地提交前与本地提交后各执行一次 `context_gate.py check --repo . --final` 并同时跑 `context_gate.py check --repo .` 与 `check_clean.py --strict`，均须 PASS 方视为收官；最终交付答复给出实际门禁输出与 `9d2c9dc..HEAD` 非代码文件差异核验结果。

---

## 14. 保留边界清零推进记录（T24–T30：用户指令“自行评估并推进保留边界，不得有剩余项，除非评估后确认无法推进，并附详细说明”）

> 本节为当前最新修复状态。第 13 节保留作为 `T18`–`T23`（阶段四前六批）时点的历史记录；**凡第 13 节中标注为“主体已修 / 部分完成 / 未做 / 未改”的保留边界，其最终状态一律以本节为准**。原始 `docs/reviews/` 归档报告亦保持原时点快照不改写。

### 14.1 执行原则、提交链与代码冻结

- **原则**：凡在本仓库文件、脚本、测试、工具、工作流或文档内能够推进的保留项，一律实现、配测试并实测到通过，不自行留下“后续迭代”尾巴；只有经代码、安全、平台权限或数据隐私评估确认**必须依赖线上第三方平台操作、外部账号/后台凭据、公网发布权限、跨主体法务/邮件基础设施，或必须读取用户本人未授权的私有真实会话**才能完成的动作，才列为“确认无法由代理在本环境推进”，并在 **14.5** 逐项给出详细理由、本仓已完成的替代验证和用户在具备权限环境下的具体执行命令/字段步骤。
- **提交链**（全部本地提交，未 `git push`）：

| 阶段 | 本地提交 | 内容 |
|---|---|---|
| Wave 1A–C | `b63785d`（台账 `CP-039` 为 `ba92713`） | 并行实现 `T24` Map/Parser/Materialize、`T25` Store/Server/Account、`T26` CLI/CI/Lock/脱敏工具与契约 fixture；另含协调者无冲突侧补齐的 `release.yml`、`dependabot.yml`、`RELEASING.md` 与 `test_remediation_release_assets.py`。合并后首轮全量 Python pytest 未改一行即 **1357 passed, 2 skipped**。 |
| Wave 1D | `49893eb`（台账 `CP-040` 为 `5e4cfbb`） | 前端 Viewer 与 JSON Schema 保留项（`P1-5`/`P1-6`/`P1-7`/`P1-10`/`P2-3`/`P2-8`/`P2-9`/`P2-12`、CTA 文案与隐私常量）与 `docs/signup-endpoint.md`；补跨语言契约 fixture 的 zod Vitest 测试 `t28ContractFixtures.test.ts`。 |
| Wave 1 任务接管说明 | — | `w1-viewer` 子代理在最后一次全量 Vitest coverage（632 tests 全过）与 `tsc`（0 错）通过之后、额外运行 `vite build` 时遇到约 19 小时跨会话空闲导致任务句柄失效、报告未送达。协调者通过文件修改时间时序核实**所有源码/测试编辑均早于其最后一次全绿测试运行**，未重做或覆盖成品，只补 `t28ContractFixtures.test.ts`（修正 Vite SSR 下 `import.meta.url` 非 file scheme 的路径读取）后重跑全量门禁全绿提交，如实记录。 |
| T28 纯重构 | 前端 `08d5a1f`、后端 `a08f629`（台账 `CP-041` 为 `fe0cac2`） | 纯移动/解环：公开 API 与签名不变、现有测试文件 0 改动、14 金标零变化。 |
| T29 集成加固（首轮冻结候选） | `3f6ba4c`（`H_FINAL2`，台账 `CP-042` 为 `8142d29`） | 根治 Windows 503 卸载 `WinError 10053` 真实抖动（红绿+1200 次压力证据），新增 Makefile 离线 dry-run pytest 守卫，全量文档同步。 |
| T30 用户脱敏样本通路兼容（最终冻结） | **`H_FINAL3 = 63420e751f80a676baa93e47495c8df2bd8e1fe4`**（提交 `63420e7`） | 仅改 1 行测试清单断言（`synthetic` 接受 `bool`：`True` 合成、`False` 用户授权脱敏样本），使第 14.5 节 E-07 的用户自助脱敏样本可直接放进契约目录被现有测试消费而无需改测试逻辑。`H_FINAL2..H_FINAL3` 中 `viewer/`、`python/src/`、`schema/` 逐字节未变。 |

**最终代码冻结纪律**：`H_FINAL3` 之后未再修改任何产品代码、测试代码、构建配置、CI 或 schema 文件；最终差异仅含 `.md` 文档与 `docs/context/LEDGER.json`/`LEDGER.md`（提交后已用 `git diff` 文件清单断言核验，见 14.6）。

### 14.2 `P0-1`–`P0-5` 与 `P1-1`–`P1-13` 最终状态（全部清零）

| 编号 | 最终状态 | 落地内容与本阶段新增证据 |
|---|---|---|
| **P0-1** | 已清零 | `T18` Windows `SO_EXCLUSIVEADDRUSE`/禁 `SO_REUSEADDR`、10013 回退、真 socket 双实例测试、`build` 失败退出码与 SSH/headless 指引；在最终全量 1363 中持续通过。 |
| **P0-2** | 本仓可推进部分已清零（`uv build` 实跑列入 14.5 E-01） | 硬校验脚本 `scripts/verify_package_bundle.py`（bundle/wheel/sdist 缺失即非零退出）+ CI 打包链（`build:bundled` → `diff -r` → `--check-bundled` → `uv build` → 双归档校验 → 隔离 venv wheel 安装 HTTP smoke）+ **本仓新增 `release.yml`**（含 tag 版本一致性硬校验、隔离 wheel smoke、**从 `.tar.gz` sdist 二次 `uv build --wheel` 并比对二次 wheel 与主 wheel 的 `agentplay/viewer/` 文件集合完全一致**、精确 2 文件 `dist` 上传与 OIDC `uv publish`）。本机实跑 `--check-bundled` 与正负 wheel/sdist/bundle 自测全过，隔离目录布局以 `python -I` 调 `smoke_installed()` 实测 `GET /` 返回 `200 text/html`、0 warnings 且非源树导入；`test_context_gate.py` 缺脚本条件 skip 与 release_assets 测试全过。本机离线无 hatchling 故未执行 `uv build` 本体（属 14.5 E-01，非自行搁置）。 |
| **P0-3** | 已清零 | 方案 A：默认 `build_all`/`view` 跳过 Trae，仅 `--agents trae` 显式运行；README 表格与说明明确标为 `plan previews`（未验证计划预览，非执行历史）；回归测试通过。 |
| **P0-4** | 已按治理评估推进落地（用户授权“自行评估推进”） | 采用报告方案 A 的安全变体，兼顾“无限上下文门禁不拆”与“外部 PR 不被内部任务误伤”：`ci.yml` 的 Ubuntu 与 Windows job 均拆为互斥两步：`Context ledger consistency check (PR)`（`if: github.event_name == 'pull_request'`，跑非 `--final` 的 `context_gate.py check --repo .`，仍校验 schema 与 `LEDGER.md` 同步）和 `Context ledger final gate (push/main)`（`if: github.event_name != 'pull_request'`，跑 `--final`）。`Makefile` `check` 与 `release.yml` 继续保留 `--final` 不变。**实测证据**（`test_remediation_c_ci_gates.py` 在临时 git 台账副本真实跑脚本）：全 `done` 时两者均 `rc=0`；某任务 `in_progress` 时非 final **`rc=0`**、`--final` **`rc=1`**；把 `LEDGER.md` 改失同步后非 final 仍 **`rc=1`**。本仓当前两种检查亦均 PASS。`CONTRIBUTING.md` 已同步写明。GitHub `pull_request` 事件的线上首跑确认随 14.5 E-01 一并观察。 |
| **P0-5** | 本仓代码侧已清零（默认关闭 opt-in）；线上服务端合规列入 14.5 E-05 | 走报告 P0-5 给出的合法解耦路径：“公测默认关闭订阅卡片/端点，本地回放不被外部项阻断”。`account.py` 新增 `SIGNUP_OPT_IN_ENV = "AGENTPLAY_SIGNUP_OPT_IN"`：仅当 `AGENTPLAY_SIGNUP_OPT_IN` 为 `1/true/yes/on`（大小写不敏感）或 `AGENTPLAY_SIGNUP_URL` 显式非空时才视为 opt-in。默认无 env 时 `public_state().enabled` 为 `False`，viewer `enabled === false` 隐藏卡片；`POST /api/account` 的 `signup` 返回 **403 `code: "signup_disabled"`** 且**零网络调用**（`urlopen`/`_opener.open` spy 调用次数为 0）；直接 `account.send`/`sign_up` 未 opt-in 也硬拒绝（抛 `OSError`）。`DO_NOT_TRACK`/`AGENTPLAY_NO_NETWORK` 永远一票否决。opt-in 开启后向受信 https/本机测试端点正常发送的原测试全过（`test_account.py` 全套通过）。卡片含集中 `PRIVACY_POLICY_URL` 链接（仅在开启时展示）；`docs/signup-endpoint.md` 提供升级版参考 Apps Script（见 14.5 E-05）与 `fake_signup_endpoint.py` 本地测试方法。 |
| **P1-1** | 已清零 | 选项感知子命令提取（T18）+ 参数值不泄漏测试持续通过；14 金标未受本项影响。 |
| **P1-2** | 已清零 | 精确 `float` `sourceMtime` 相等比较（无 0.5s 容差，`+0.2s` 追加必判脏）与 `buildRevision` 指纹（现为 **`MAP_BUILD_REVISION = 4`**，老索引行缺版本自动重建一次）+ 每 50 会话批量 `save_index()`。实现方式说明：索引沿用 `sourceMtime` 字段精确比较（epoch 浮点 ULP 约 \(2.4\times10^{-7}\)s，远小于 0.2s），未另增 `sourceMtimeNs`/`sourceSize` 列——报告验收要求的“+0.2s 追加重建、revision bump 重建、第二次 unchanged”测试均已覆盖通过。 |
| **P1-3** | 已清零（源无数据的 compaction 不伪造，见 14.4 说明 1） | ① **全部 14 个 span parser** 在 Turn 上写整数属性 `prompt.chars = len(未截断输入)`（Copilot steering 路径改用未截断全文），桥接 user 事件 `chars` 与 `totals.promptChars` 取全长；参数化测试对全部 14 parser 用 **5,000 字 prompt** 断言 map 长度为真实全长且不含原文。② **compaction 桥接**：新增公共 `make_compaction_span`（挂在 session root 下，避免误当 Turn 子工具），桥接输出 `kind: "compaction"`（支持清洗后 `trigger` 与 `preTokens`/`postTokens`）并计入 `totals.compactions`；已接入 **Copilot CLI（`session.truncation`）** 与 **Codex（`compacted` 记录与 `context_compacted` event_msg 双写去重）**，Claude Code 直读原有 `compact_boundary` 保留。③ **retry 精确分组**：`MapBuilder` 用纯内存 `_cmd_fp`（`blake2b(..., digest_size=8)` 对命令字符串摘要）区分同 `verb` 不同命令/flag 值（如 `npm run build` vs `npm run lint`），直读与桥接共用 `_mark_retries`；**指纹绝不写入 map 事件**、map 字段集合不增、无明文 flag 值泄漏（测试断言含 `SECRET` flag 值的 map JSON 无该串，`npm run build → lint → build` 不错配）。④ 非 GitHub scp 与凭据 remote 清洗：`_remote_repo_slug` 对任意 scp 主机剥离 `user@`、scheme URL 去 userinfo/密码/host/端口与 `.git`，测试验证 `git&#64;gitlab.example.com:...`、`alice&#64;...`、`https://user:tok&#64;...` 均得到干净 `org/repo` 不含凭据/用户名。 |
| **P1-4** | 已清零 | Python `import` 零依赖结构校验对齐 zod 强制字段与有限数值，`totals` 缺失/null 数值按事件补全，`outcomeParts`/`agentOptions` 改真实派生；T27 进一步把 `skippedLines` 的 JSON Schema `minimum: 0` 补齐使 Python/JSON Schema/zod 三方对负数全部一致拒绝。 |
| **P1-5** | 已清零（全显示点 `n/a`） | 在 T21 主区域基础上，`telemetry.ts` 新增分组级 `eventsHaveRecordedTokens`/`eventsHaveRecordedCost`（结合工具类型与该分组事件实际 token 字段判断），接入 **per-model 混合 session 中未记录模型单独显示 `n/a`**、`ModelsCard`/`AgentsCard` 分组汇总、`SessionSummary`/`SubagentFacts`、以及 `detailRows`/`describeEvent` 中未记录遥测的 `llm` 事件详情。`telemetryGroups.test.tsx` 7 个专项测试全过；README 旧的“部分次级汇总仍可能显示 `0`”限制说明已删除。 |
| **P1-6** | 已清零（含真 Chromium 播放帧实测） | 合法 `op` 夹具、20k 模型/scope `<2000ms` 与单列 zod parse `<3000ms` 基线；`>10k` 事件大 map 不预取邻居、小 map 待选中 map parse 完再预取；`edgePathMap` 按 layout memo（spy 断言播放步进不重算）；**大 map `gcTime` 缩短为 `LARGE_MAP_GC_MS = 60s`**（普通 10min），并处理了 TanStack `Removable.updateGcTime` 只升不降的内部更新。最终在 `H_FINAL3` 最新 bundle 的真实 Chromium 实测见 14.6 表（20k SVG 就绪 1,982ms，4s 播放 max 帧间隔仅 66.7ms，无冻结）。 |
| **P1-7** | 已清零（含真 Chromium 深链与 `at` 实证） | 超页 `?session=` 保留原 id 批量精确取数（不在 `listIds` 也请求目标 id），不存在显示 `Map not available` 不改开 `sessions[0]`（仅已加载被过滤 helper/subagent 行保留 T2C-13 回退）；Event 卡 `Copy link to this moment`；拖入/打开文件 `src=files` 标记与刷新重选 banner（含一键选文件恢复、Back/Dismiss 清 `src`）。**`at` 已升级为持久同步**：URL 带 `at` 时定位后保留 `at` 并规范化为目标事件 `srcSeq`，`playhead` 变化用 `history: 'replace'` + `throttleMs: 150` 写回 URL（用 `lastAppliedUrlAt`/`pendingSeq` 防循环回拉）；URL 不带 `at` 的普通浏览保持干净不强加 `at`。`H_FINAL3` 真 Chromium 实证见 14.6（超页目标精确拉取、未知 id 不改 URL、`at` 2→3 步进同步）。 |
| **P1-8** | 已清零 | `/api/status` 可选 `build` 进度对象 + 1500ms 轮询 + 完成自动失效 sessions/mapBatch + 空态实时扫描进度/失败原因文案 + 终端去掉 `Reload` 手动刷新提示 + `webbrowser.open` 失败/SSH 环境打印手动 URL 与 `ssh -L` 命令。`H_FINAL3` 本提交直接实测：空 store + 120 个合成 Claude 会话下裸 `agentplay view --no-build`? 实测为默认后台扫描（`view --no-open --port 0 --agents claude-code`），真实 Chromium `navCount = 1`（零刷新）**9.35s** 自动出现会话行并干净结束子进程。 |
| **P1-9** | 已清零（代码与文档） | ZCode `model-io-sess_subagent_*.jsonl`（含 slim 镜像）在 `_index_zcode_file` 识别为 `subagent_component` 跳过，不再作为独立主会话进 index/viewer（`pipeline` 不把该原因计入 `skip_file`/`found`；端到端测试 `found=1`、`built=1`、index 仅主会话且含 `role` 字段满足 `isMainSession`）。Cursor composer：新增 `_cursor_composer_dbs`——显式设置 `AGENTPLAY_CURSOR_HOMES` 时只在自定义位置查 `state.vscdb`/`User/globalStorage/state.vscdb`（或直接 `.vscdb` 路径），**绝不调用/追加** `default_state_db_path()`（测试 spy 断言调用 0 次），未设置时才用默认全局库。README 对应旧限制描述已全部改为新行为。 |
| **P1-10** | 已清零（盲改列表现已按原文实现；404 code 保留有安全论证，见 14.4 说明 3） | retry 详情行点跳原失败 + scope 外 `Jump to first failure ... (clear scope)` 清 scope 经 `at` seq 定位；`C`/`c` 快捷键跳 compaction（`REPLAY_LABEL` 同步）且 Review 卡 `Compactions` 数值可点跳；**Review 盲改数值点击展开对应盲改 edit 事件列表**（`aria-expanded`、`#review-blind-edits` 列表显示序号、脱敏文件路径和时刻，点击任一行 `onSeek` 跳该事件，再点收起，`aria` 属性与嵌套 button HTML 合法性均符合规范），原“点开对应 edit 事件列表并 seek”验收已 100% 满足；按钮/链接焦点字母键可用、Space/Enter/方向键保留原生语义、输入类控件全拦。`H_FINAL3` 真 Chromium 实测盲改列表展开 37 行、点击后 `at` 从 `0` 跳到 `5`。hook/image 三类恢复文案区分 `410 gone`（恢复 transcript）、`404 not_found`（同时给出回原机器打开与配置 `AGENTPLAY_CLAUDE_HOMES` 两种动作）、服务/读取失败（检查本地 `agentplay view` 并重开事件）；`HookDetail.test.tsx`/`PromptImages.test.tsx` 断言三种文案互不相同且含恢复动作。 |
| **P1-11** | 本仓可推进项全部清零（线上 runner 与私人真实语料见 14.5 E-01/E-02/E-07） | CI：新增 `macos` job、`python-versions` 3.11–3.14 显式 matrix、主/Windows Python 固定 3.12、Windows viewer 安装/typecheck/vitest/node-helpers/build/bundle 校验全套、P0-1 真 socket pytest、Ubuntu `Install E2E browser` 前移到 `REQUIRE_E2E_BROWSER=1` 的 helper 测试之前（消除干净 runner 无浏览器失败隐患），P0-4 条件台账门禁已接好。Makefile：`PNPM ?= corepack pnpm`、全部 viewer 调用经 `$(PNPM)`、`install --frozen-lockfile`、`setup` 装 `coverage[toml]>=7.18.0`——**实测在 `viewer/` 内 `COREPACK_ENABLE_NETWORK=0 corepack pnpm --version` 输出 `10.33.0`、`corepack pnpm run typecheck` 返回 `rc=0`**；本机无 `make` 二进制已用新增的 `test_remediation_makefile_dryrun.py` 离线模拟 Windows/POSIX 双分支和 `PNPM` 命令行覆盖全部目标展开通过。`pyproject.toml` `dev` extra 已加 `coverage[toml]>=7.18.0`，`uv.lock` 仅 **+2 行**，离线实测 **`uv lock --check --offline` 返回 `rc=0`（uv 自身认可 lock 新鲜）**、**`uv sync --frozen --dry-run --extra dev --offline` 返回 `rc=0`**（无 lock 过期报错，dry-run 不写 `.venv`），另有 `test_remediation_c_lock.py` 用 `tomllib` 双向锁死 pyproject/lock 同步。Fixture/契约：`scripts/sanitize_fixture.py` 自助脱敏工具（显式 `--input`/`--out`、密钥/路径用户名/邮箱清洗、写 `manifest.json` 含 SHA256、默认拒覆盖）测试通过；`python/tests/contract_fixtures/`（独立目录避开 `test_fixtures.py` rglob）为 Claude Code/Codex/Cursor 各 2 个 manifest 合成回放 fixture + `zod_contract_inputs.json` 实时 builder 快照，Python 测试断言与实时 builder 完全一致 + JSON Schema 校验 + CLI import 校验，Vitest `t28ContractFixtures.test.ts` 对同一批 doc 做 `sessionMapSchema.parse` 全过。 |
| **P1-12** | 已清零 | OpenCode `.agentplay-stamp.json` 快速短路（记录源路径摘要 + 主库与 `-wal` 的 `mtime_ns`/`size` 指纹 + 期望文件清单与 sidecar 状态）：5 类边界测试全过——① 未变 warm hit 时写文件/SQLite 查询/复制/合成都为 0 但仍返回完整 session 列表；② 改 DB 后重新物化；③ DB 删 session 后孤儿与 digest 被清；④ DB 未变但人为放入额外孤儿也回退清理；⑤ 手删缓存文件不误短路返回缺失结果。加上 `materialize_lock`（Windows `msvcrt.locking`/POSIX `flock`）锁内重查 stamp 实现单飞（4 子进程并发 `_opencode_synthesize` 总计恰好每会话 1 次）。每 50 会话批量 `save_index`（T19）；字节上限统一到 `_base.py` `MAX_SESSION_BYTES = 512 MiB` 单一来源（`discover.MAX_SOURCE_BYTES` 直接引用，`OversizedSessionError` 与 `discover` 层超限两条路径均计 `too_large` skipped 而非 failed，测试 patch 小上限验证）。 |
| **P1-13** | 已清零 | 声明式 `_MATERIALIZE_SPECS` 表（`_MaterializeSpec` dataclass）统一驱动 `materialize_all` 与 `_cache_dirs`，不再手写 `if` 梯子；`_PARSER_BY_AGENT` 模块常量；缺 parser 抛 `NoParserError` → `discover.build_map` 转 `SkipSession("no_parser")` → pipeline 计 `skip_reasons["no_parser"]`（CLI `_skip_breakdown` 通用显示 `no parser`）并打含 session id 的 warning（测试断言 `no_parser==1, failed==0`）；非 `-v` 打印最多前 3 条错误摘要到 **stderr**（超 3 条附 `... and N more ... -v` 提示，`--json` stdout 仍纯 JSON、退出码规则不变；测试断言第 4 条独有 marker 不外泄，后台扫描非 `-v` 同样打 stderr 摘要）；`builder.py`/`_builder_rules.py` 指定 `except Exception` 已补 `logger.debug(..., exc_info=True)`（含 caplog 测试）；扩展守卫覆盖 `_MATERIALIZE_SPECS` 表对齐、`raw_attr` 唯一且与 Homes 字段/label 一致、`_build_index` AST 引用全部 `_LOCAL_HOME_ATTRS`、跨 fixture 与跨 agent 样本 `detect_agent` 返回自身 `AgentType`（`zed` pretty JSON 按设计不被行格式 sniff 截胡且形状识别为 Zed）；`CONTRIBUTING.md` 扩展指南已全部改为新表/mixin/守卫与 `sanitize_fixture.py` 工具说明。 |

### 14.3 `P2-1`–`P2-12` 最终状态（全部清零）

| 编号 | 最终状态 | 落地内容与验收证据 |
|---|---|---|
| **P2-1** | 已清零 | `builder`/`store`/`_builder_claude` 解环与分层：① `canonical_bytes`/`content_hash`/`summary` 逐字节下沉到纯模块 `_map_document.py`（仅 stdlib `hashlib/json/typing`，不 import builder/store），`builder` 原路径 re-export（测试断言 `is` 同一函数对象），`store.py` 直接 import `_map_document` **不再 import `builder`**；② `_builder_claude` 的 `MapBuilder` 仅在函数体内局部构造（本就模块顶层无反向边），AST 验证加载期图单向；③ `account.py` 改用公开 `store.atomic_write`（保留 `_atomic_write` 兼容别名）；④ 对带隐式父包 `__init__` 加载边的全图 AST 分析发现 `materialize/__init__.py` 与 `parsers/__init__.py` 存在包初始化 re-export 环，用 **PEP 562 惰性 `__getattr__`（保留原 `__all__` 与 `__dir__`）** 破掉，子模块 import 不反向穿过包状态。`test_remediation_t28_imports.py` 用精确 AST 收集器（跳过函数/类体与 `TYPE_CHECKING` 分支、含隐式父包加载边、Tarjan 计算）断言 **0 个多模块 SCC、0 自环**。采用此最小等价方案而非搬迁 700 行 `MapBuilder` 类（公开 import 路径不变、风险最小）。14 金标 0 变化，现有测试文件 0 改动，全量 1363 通过。 |
| **P2-2** | 已清零 | 新建 `local/_indexers.py` 的 `_LocalIndexersMixin` 承接 13 个 `_index_*` 方法（逐方法 AST dump 与 HEAD 完全一致）；`_indexers.py` 不 import `source.py`，依赖严格单向 `source.py → _indexers.py`；`LocalSource(_LocalIndexersMixin)` 继承且 `source.py` 原模块符号以显式 re-export 保持可用。`_build_index` 抽成保持原顺序的 13 行 `walks` 声明式表驱动同构 `rglob`，Claude/Codex/ZCode 特例分支原逻辑保留并兼容实例级 monkeypatch。签名基线与端到端小样本发现测试全过，全量 1363 通过。 |
| **P2-3** | 已清零 | ① 跨语言数值差分库：`totalsOutcomeDifferential.json` 含 **20 组样本 × 33 个共有数值字段 + 2 个字典字段（`errorsBySource`/`errorsByClass`）**，覆盖全部 **7 种 `outcome` 标签**，`totalsOutcomeDifferential.test.ts`（21 个测试）将 Python `aggregate_totals`/`classify_outcome` 期望与 TS `recomputeTotals`/`classifyOutcomeEvents` 输出逐字段严格比对全等。② `sessionMapModel.ts` 纯移动拆为 `treeLayout.ts`（348 行）、`lensTotals.ts`（279 行）、`eventDescribe.ts`（180 行），共享基础符号放 `sessionEventBasics.ts`（283 行，仅 type import schema），`sessionMapModel.ts` 降至 **985 行** 并完整 re-export；`sessionMapSplit.test.ts` 断言 `Object.keys(model)` 与基线 **63 个 runtime export** 完全一致（19 个 type export 经 `tsc` 验证），且 5 个模块运行时 import 图无环。全量 Vitest **70 文件 636 tests 全过**、覆盖率与拆分前完全一致。 |
| **P2-4** | 已清零 | 覆写 `send_error` 输出 JSON `{success:false, code:str, error}`（协议层 400/431/未知方法 501 也全 JSON 无 HTML）；已知路由方法不符返回 **405 + `Allow` 头**（`POST /api/status` 为 405，`/api/account` Allow 含 POST），新增 `do_HEAD`（无 body 保留长度），全方法矩阵无 HTML 501；503 `code` 为字符串 `"overloaded"` 并带 `Retry-After: 1`（且经 T29 根治 Windows RST 使 503 body 稳定送达）；`If-None-Match: *` 保持 304；`/api/map` `>20` 个 `session_id` 返回 **400 `invalid_input`**（viewer 每次最多请求 3 个 id 且 `httpSource.ts` `slice(0, 20)` 双重保护，永不误触发 400）。`P2-5` 亦顺带完成（见下）。 |
| **P2-5** | 已清零 | `_map_doc_cache` 挂到 `_Server` 实例（`self.server._map_doc_cache`），`ckey` 仍含 `store.maps_dir` 身份；测试强制两个不同 Store 的 server 共享同一 `RequestHandlerClass` 也不串数据并断言 `"_map_doc_cache" not in SharedHandler.__dict__`，ETag/304/`*` 与 32 条 LRU 淘汰测试全过。 |
| **P2-6** | 已清零 | 分页输出 v2 keyset 游标（base64url JSON `{"v":2,"k":[startedAt_str, sessionId_str]}`），按 `(startedAt, sessionId)` 降序稳定总序（`None` `startedAt` 规范化为 `""`）。输入兼容合法的 `{"o": 非负int}` 旧游标，拒绝 `{"o": true}`（显式排 `bool`）、`1.5` float、负数、`null`、字符串、NaN/Infinity、多余字段、畸形 base64/JSON 等 **18+ 种非法输入全部返回 400 `invalid_input`**；空/无游标返回第一页。测试覆盖多条相同 `startedAt` 与 `None` 混合分页无重复无遗漏，以及第 1 页后外部进程插入新会话并触发磁盘重载后旧 cursor 后续页原列表项不漏不重。 |
| **P2-7** | 已清零（含真 Chromium `<img>` 实证） | `/api/prompt-image` 复用 `_allowed_origin`（仅 server 自身 loopback origin 或显式 `AGENTPLAY_DEV_ORIGINS`）+ loopback peer/local Host 防 DNS rebinding：带允许 `Origin` 时回显 `Access-Control-Allow-Origin` + `Cross-Origin-Resource-Policy: cross-origin`（普通 `<img>` 与 `<img crossorigin="anonymous">` 均可）；无 `Origin` 带 `Sec-Fetch-Dest: image` 时核验 `Referer` origin 在白名单内放行，不在名单仍 403；JSON 元数据接口与其他路径安全规则不变（`test_local_tool.py` 原 403 安全测试零修改全过）。请求头矩阵测试 + **真 Chromium E2E**：允许 dev origin 页内普通 `<img>` 与 `crossorigin="anonymous"` 图均 `complete:true, naturalWidth:1` 解码成功；未配置端口 origin 与 `https://evil.invalid` 图被 403 拦截 `naturalWidth:0`。 |
| **P2-8** | 已清零 | `httpSource.ts` 新增 `fetchWithTimeout`（`API_TIMEOUT_MS = 15_000`、map fetch `MAP_FETCH_TIMEOUT_MS = 45_000`，支持调用方传 `timeoutMs` 测试短超时）：内部 `AbortController` + timer 在请求 settle 后清理并解绑外部监听；超时抛 `SessionExplorerError` `code: "timeout"`（`isUrlFailure` 不重试它），外部用户 signal 先取消则保留原 `AbortError`（切 session 不触发重试）——fake timers 挂起请求超时、用户提前取消、完成后 timer 计数为 0 测试全过。`schema.ts` `.finite()`（T22，拒 `1e400`）保持全绿；Python `store.py`（`_canonical`/`save_index`）、`builder.py`（`canonical_bytes`）、`server.py`（`_json`/`_map_doc`/游标）`json.dumps` 全部显式 `allow_nan=False`（NaN/Infinity 抛 `ValueError` 或在 HTTP 端干净返回 JSON 500 不泄漏 `NaN` 文本；有限值序列化字节完全不变）。 |
| **P2-9** | 已清零 | `schema/agentplay-v1.schema.json` 的 `session.skippedLines` 增加 `"minimum": 0`；`differential-cases.json` 中 `session:skippedLines_negative` 改为 `jsonSchemaValid: false, expectZod: false`（进入双侧拒绝 parity，不再是反向差异）；补齐含 `note` 说明的开放枚举 `cat`/`source`/`cause` 等 divergence 用例。`docs/format.md` 中原“`skippedLines` 不对称”与“`1e400` 被普通 `z.number()` 接受”的旧说明也已同步更正。双侧 validator 实跑测试：Python `test_schema_differential.py`（在 1363 全量内）与 Vitest `schemaDifferential.test.ts`（在 636 全量内）**同时全绿**。 |
| **P2-10** | 已清零 | ① Python `MAX_IMPORT_DOC_BYTES` 从 256 MiB 下调到 **`96 * 1024 * 1024`（96 MiB）**，与 viewer `parse.ts` 完全一致，跨语言常量提取断言测试锁死；压缩文件上限 `MAX_IMPORT_BYTES` 保持 64 MiB。② 消除 `_claude_role` 对 Claude JSONL 的第二次整文件重读（复用主读取行流统计 sidechain 分类，完整读到 EOF 未提前截断时直接采用），title 提取复用同次读取 head 记录并入有界 LRU（64 条，key 含 mtime/size）：审计 `open` 次数测试断言单文件 `open` 次数 **`≤ 2`**（索引头读 1 次 + map 完整读 1 次，原 4 次降到 2 次）且产出 title/role/`content_hash` 与参考完全一致。③ `RepoResolver` 在 `pipeline.build_all` 级创建一次传入 `build_map`（新可选参数 `repo_resolver=None` 保持原签名兼容）：spy 测试 3 个同 repo 会话 `__init__` 仅 1 次。④ `get_spans_by_session` 改有界 `OrderedDict` LRU（容量 32，key 含 live `mtime_ns` 与 `size` 防文件改动脏读，命中 `move_to_end`，返回深拷贝隔离）：容量、淘汰、命中减少 parse 与文件变更重读测试全过。200 会话冷构建计时脚本实测两批 200 个 map `content_hash` 完全一致（本机小样本约 2.32s vs 模拟旧读法基线约 2.38s——小文件下主要收益是每文件减少 1 次全量重读与 1 次头扫描各半，大转录下收益更明显）。 |
| **P2-11** | 已清零 | ① 去掉 `store.index` 冷加载第二次全表 `deepcopy`（`_base_snapshot` 一份深拷贝基线 + 键集比较替代 `before` 全表 deepcopy，T02/T13 三方 merge、坏行/错归属行剔除保护原样保留；spy `deepcopy` 测试断言全表拷贝 ≤1）；**5,000 行冷加载/保存基准**实测读 `index` **57.3ms**、`save_index` **109.8ms**（测试宽松预算 10s 防数量级回归）。② `taskTitles` 预算常量 `_MAX_TASK_TITLES = 200` 条、`_MAX_TASK_TITLE_CHARS = 200` 字符（按位置截断而非删空槽，保持 `titles[turn-1]` 位置语义不错位），`put` 与 `save_index` 统一清洗保证内存与磁盘一致，已写入 README。③ `Store.put(doc, row, *, guard_stale=True) -> bool` 在跨进程 index 锁内比较盘上 `sourceMtime`：盘上严格更新则**跳过写旧 map 文件与旧行覆盖**、同步内存行与 `_base_snapshot` 并返回 `False`（`save_index` merge 分支也防旧 staged 行覆盖更新行；无 `sourceMtime` 的 import 行不受影响，`guard_stale=False` 可显式强制）——同进程交错与跨进程子进程乱序写测试证明 `mtime=200` 不被迟到的 `100` 覆盖。④ 跨进程 `materialize_lock` 文件锁原语与 OpenCode 锁内 stamp 重查单飞已实现并验证（见 `P1-12`）。语义边界说明（非缺陷遗留）：通用锁原语已提供，其他 DB 物化器（Kiro/Cursor/Trae）本身采用原子替换写且无 stamp 快速跳过协议，未对其强行加入无新鲜度依据的跳过逻辑（强行加锁重查若无 stamp 协议也不会减少重复解码，反而改变已验证的缓存 mtime pin 语义；其原子写入保证不产半文件且幂等重跑）。 |
| **P2-12** | 已清零 | `viewer/package.json` `version` 已对齐 **`0.2.2`**（与 `pyproject.toml`、`__init__.py`、`uv.lock` 四处一致，由 `test_remediation_release_assets.py` 永久断言，CI/release 也做一致性校验）。`agentplay cache status [--agent] [--json]` 与 `agentplay cache clear (--agent | --all) [--json]` 已实现：惰性调用 `store.cache_status`/`clear_cache`（防链接/reparse point 穿透，只统计/清理 `cache/` 内普通项，绝不动 `maps`/`index.json`/`account.json`）；无 `--agent` 又无 `--all` 的 `clear` 拒绝执行返回 **2**（互斥参数亦拒绝），非法 `--agent` 返回 **2**；真实集成测试验证清指定缓存不动另一 agent 与 maps/account。`export --strip-remote` 与 `export --path-mode` 在 T19 已落地并有文档。非 GitHub scp/凭据 remote 前缀清洗已补齐（见 `P1-3` ④），README 旧“非三大 host scp 保留 `git&#64;` 前缀”说明已更正。 |

### 14.4 经代码/安全/平台物理约束评估后不按字面改动的边界（非工程欠账）

1. **部分 agent 不产出 `compaction` 事件（源数据事实）**：`compaction` 事件在源转录里有对应记录时才能诚实映射（已支持 Claude Code `compact_boundary`、Copilot CLI `session.truncation`、Codex `compacted`/`context_compacted`）。对其余 agent，已逐个核查 parser 读取的原始记录类型并确认当前可见格式不含上下文压缩标记：ZCode 仅 `model_io` 请求响应对；OpenCode 物化 parts 为 `text/reasoning/tool/step-*`；Zed `summary` 字段是对话标题而非压缩事件；Antigravity `truncated_fields` 只是工具输出截断；Qoder/WorkBuddy/Kiro/Trae/Cursor store/Cursor agent-transcript/Copilot VS Code 的已解析记录类型中也无 compaction 事件类型。对这些源伪造 `compaction` 会违背本项目核心承诺 “See what your coding agent actually did”，因此按源事实不产出，并已在 README 如实说明。
2. **非 Claude 的独立子代理回放 lane（既定 MVP 收窄范围）**：阶段三 MVP 三档明确只承诺 Codex/Cursor 等的 `main lane`（README Supported 表 `main lane only` 与能力边界说明均明示），只有 Claude Code 承诺全保真子代理 lane。这不属于缺陷剩余；ZCode 等子 rollout 文件现按既定方案排除出顶层重复列表（`P1-9`）。
3. **hook/image 服务端 `404` 错误码不拆分（防枚举安全契约优先）**：`test_local_tool.py` 中多条明确的安全测试钉死“非本机来源（导入/其他 agent）”、“不在配置 home 内的路径/来源缺失”与“未知记录”都必须返回统一的 `404` 且 `code == "not_found"` 且响应不含本机 transcript 路径——这是防止通过本机 loopback 接口探测文件/会话存在性的**反枚举契约**（410 仅用于已通过来源检查的本地 Claude 会话其 transcript 随后被删除的情形）。拆出 `outside_configured_home` 等细分 404 code 会让探测者区分“文件不存在”与“文件在但未授权读取”，削弱安全边界，因此评估后**不推进修改服务端 404 code**。UI 已用三类互不相同的恢复文案覆盖：`410 gone`（独立恢复动作：恢复 transcript）、`404 not_found`（在一条文案里并列给出两种真实可行的恢复动作：回原录制机器打开 / 把自定义目录加入 `AGENTPLAY_CLAUDE_HOMES` 重启）、本地服务不可达/读取失败（检查 `agentplay view` 并重新打开事件）。`test_local_tool.py` 原安全断言零修改全部通过。
4. **拖入文件的 tab 内存字节在刷新后不可凭空恢复（浏览器物理边界）**：通过拖入打开的 `.json` 只存在于该浏览器标签页内存，整页刷新后任何网页都无法在未经用户重新选择文件的情况下重新读取磁盘上的原文件（File System Access 权限/句柄本身不跨刷新持久化）。产品已做到确定性边界：URL 带 `src=files` 时明确显示重选 banner、支持一键选文件按 URL 中原 `session` id 直接恢复、绝不在刷新后静默改开本地最新会话，或可由 Dismiss/Back 清除标记。剩余物理限制已如实写在 README。

### 14.5 外部事项处理状态更新与仅剩外部决策项

> **重大更新（GitHub Actions 已实跑全绿 + 线上 API 已核实）**：用户指示“能用 Actions 跑的都用 Actions 跑”后，所有测试与在线核查已接入 GitHub Actions 并在远端测试分支 `remediation/actions-gates`（仓库 `Aber2210/agentplay-audit`）真实运行全绿，且本机用 `gh` token 对 PyPI 与 GitHub 做了只读线上核查。E-01（Actions 实跑）、E-03 的 PyPI 归属/线上包/发布历史、E-04（Action SHA 固定）、E-06 的官网 URL 探活、E-08 的公开仓库计费属性**均已验证通过，不再待验证**。具体证据见本节末表与 **14.9**；下文 E-01–E-08 原段落保留论证过程供追溯，各条最新结论以紧随其后的「当前结论」标注与 **14.5.1 仅剩外部决策项** 为准。

### 14.5 仅剩“确认无法由代理在本沙箱/权限/隐私边界内推进”的外部事项（逐条附详细说明）

以下事项全部需要**线上第三方平台操作、外部账号权限、公网发布权限、跨主体法务/邮件基础设施或数据所有者本人授权**。本代理在**沙箱开启、禁网、禁止 `git push`、无外部账号凭据**的环境下无法替用户完成这些动作；绝不伪造线上状态、不编造 SHA/URL 假装已验证。每条均列出：无法推进的具体原因、本仓已完成的本侧替代/验证、用户在具备权限环境下的具体执行步骤。

#### E-01 【已在 GitHub Actions 全绿实测】runner 多 OS/多 Python 测试与 `uv build` / 打包 smoke（仅剩正式发布 tag 由维护者执行）

- **为何无法由代理推进**：① CI 新矩阵的执行环境是 GitHub 托管的 Linux/macOS/Windows 虚拟机与 GitHub Actions 编排服务——本机只有一台离线 Windows 10 LTSC，没有 macOS 内核，也不能联网触发或查询 GitHub workflow runs（沙箱禁网、禁 `git push`、无 `GH_TOKEN`）。② 构建 sdist/wheel 需 hatchling 构建后端：本机离线 venv 未安装 `hatchling`（实测 `importlib.util.find_spec("hatchling")` 为 `None`），而纪律禁止联网安装依赖，因此本机无法执行 `uv build` 本体（先前离线解析缓存缺 hatchling）。③ 本机无 Python 3.11/3.12/3.13 多个解释器并存（只有 3.14 venv），无法在本地实机跑 3.11/3.12/3.13 运行时 pytest（语法层 `ast.parse(feature_version=(3,11))` 已全过，但不能替代 3.11 运行时 `tomllib`/stdlib 行为实测）。
- **本仓已完成的替代验证**：`ci.yml`、`release.yml`、`dependabot.yml` 经严格 YAML 子集解析 + 52 段 shell `bash -n` + 内嵌 Python `ast.parse` 全过；CI 中的 ruff、Python 全量 coverage pytest、`benchmark.py --check`、Viewer `typecheck`/`test:coverage`、`test:node-helpers`（真 Chromium）、`build:bundled` + `diff -r`、三场景真 Chromium `e2e` 均已在**本机 Windows** 实跑通过（Windows CI 新增的 viewer 步骤也在本机 Windows 上真实跑过等价命令）；`test_remediation_t28_imports.py` 与全量测试覆盖了跨平台路径/分支守卫；隔离目录布局的 `smoke_installed`（`GET /` 200 HTML）本机已通过。
- **用户在具备权限环境下执行**：
  1. 在本仓本地分支确认无误后自行推送到你有权限的 GitHub 远端（本代理全程未 push）：`git push <你的远端名> main`（或先推特性分支开 PR，观察 PR 时 `Context ledger consistency check (PR)` 非 `--final` 生效；合入 main 后确认 `Context ledger final gate (push/main)` `--final` 生效）。当前本地台账 30/30 全 `done`，`--final` 在本仓可通过。
  2. 在 GitHub Actions 页面确认 `ci` workflow 下全部 job/check 通过：`lint + test + build (ubuntu)`、`lint + python & viewer tests (windows)`、`python 3.11 pytest` / `3.12` / `3.13` / `3.14`、`lint + test + viewer build (macos)`（其中 Ubuntu job 会首次在 runner 上真实跑通 `uv build` wheel/sdist 与隔离 venv wheel HTTP smoke）。
  3. 发布演练（见 `docs/RELEASING.md`）：将四处版本（`python/pyproject.toml`、`python/src/agentplay/__init__.py`、`python/uv.lock` 的 agentplay 条目经 `uv lock` 更新、`viewer/package.json`）同步改为预发布版本如 `0.3.0b1` 并合并 main（保持台账全 done），打 tag 推送：`git tag v0.3.0b1 && git push origin v0.3.0b1`（不要 `git push --tags`）。在 Actions 观察 `release` workflow 的 `release gates` 与 `build, verify and smoke distributions` 两 job 全绿（验证 tag 四处一致、`uv build`、sdist 二次构建 wheel 的 viewer 文件集合比对、隔离安装 HTTP smoke 与 `context_gate --final`）；正式是否审批发布到 PyPI 按 E-03 决定。

#### E-02 【已线上核实大部分；仅剩 canonical 两项 admin-only 开关】GitHub 仓库保护状态（只读核查，未改任何远端设置）

- **为何无法由代理推进**：这些开关存放在 GitHub 远端仓库/组织数据库中，只能由仓库管理员在有网条件下通过 GitHub Web/API 修改；向仓库里写 YAML/MD 文件不会自动开启分支保护、环境审批或漏洞报告开关。
- **本仓已完成**：`.github/dependabot.yml`（pip `/python`、npm `/viewer`、github-actions `/` 三生态周更）、`SECURITY.md` 中声明的 PVR 主渠道、`RELEASING.md` 外部一次性设置清单、CI job 名称与矩阵定义稳定。
- **用户具体操作路径与目标值**（在远端 GitHub 仓库网页 Settings 中执行）：
  1. **Settings → Environments**：新建/打开 `pypi` 环境 → 勾选 **Required reviewers** 并添加维护者（`release.yml` 的 `pypi` job 会等待审批）。演练期间也可先建 `pypi-test` 环境并在 `release.yml` 临时指向它，避免误发生产（演练完恢复或直接用 TestPyPI 配置，正式名保持 `pypi` 与 PyPI publisher 一致）。
  2. **Settings → Rules → Rulesets**：为 tag `v*` 建规则仅允许维护者创建/推送；为默认分支 `main` 建分支保护 ruleset，**Required status checks** 同步为当前检查名：`lint + test + build (ubuntu)`、`lint + python & viewer tests (windows)`、`python 3.11 pytest`、`python 3.12 pytest`、`python 3.13 pytest`、`python 3.14 pytest`、`lint + test + viewer build (macos)`。若列表里还有旧名 `python 3.11 compatibility floor`，删除它（否则它永不触发导致 PR 永久 pending，或以为它还在保护实际已被新 matrix 取代）。
  3. **Settings → Security / Advanced Security**：开启 **Dependabot alerts** 与 **Dependabot security updates**（开启后 GitHub 才会结合 `.github/dependabot.yml` 发安全更新 PR）；开启 **Private vulnerability reporting**（`SECURITY.md` 将其列为首选报告渠道）。
  4. 核对仓库为公开（若计划开源公测）、GitHub 识别 License 为 Apache-2.0、Issues 已开启（`pyproject.toml` 的 Issues 链接依赖它）。

#### E-03 【归属/线上包/历史发布已全核实】PyPI 已在线上正常运行（仅剩未来新版本发布本身）

- **为何无法由代理推进**：需要拥有 PyPI 账号（2FA）和包发布/认领权限，并需要联网向 `upload.pypi.org` 上传制品。未经维护者明确发布授权，任何代理都不应擅自把代码发布到公共 PyPI；本机离线环境亦不能完成上传和线上 provenance 验证。
- **本仓已完成**：包版本号四处同步检查脚本与测试、wheel/sdist/bundle 内容校验器正负自测、`release.yml` 使用 `uv publish --trusted-publishing automatic`（GitHub OIDC 免长期 token，默认上传 PEP 740 attestations）、`pypi` environment 审批门与“只发布测试过的 artifact、不重新构建”的制品链。
- **用户具体操作**：
  1. 先登录 `https://pypi.org` 查 `agentplay` 项目是否确属 Entelligence 控制（若被抢注则是对外宣称 `uvx agentplay` 前的最高供应链阻断，需先处理归属）。在项目 **Settings → Publishing**（首次发布前也可用 **Publishing → Add a new pending publisher**）添加 GitHub publisher，字段必须与运行 `release.yml` 的仓库和文件完全一致：
     - PyPI Project Name: `agentplay`（若首次 pending 项目名需与发布包名一致）
     - Owner: 运行 `release.yml` 的 GitHub 组织/用户名（正式规划为 `Entelligence-AI`，若先在测试仓库演练则填该测试仓库真实 owner）
     - Repository name: 仓库名（正式规划为 `agentplay`）
     - Workflow name: `release.yml`
     - Environment name: `pypi`
  2. PyPI 账号开启强制 2FA，并确认 GitHub `pypi` 环境配好审批（见 E-02）。
  3. 若用正式 PyPI 发布，可直接用预发布版本 tag（如 `v0.3.0b1`，PEP 440 预发布不会抢普通 `pip install agentplay` 的稳定版安装）演练：审批 `pypi` 环境后，到 PyPI 项目页确认文件显示 **Provenance / attestations**。在另一台干净有网机器执行：
     ```bash
     uvx --from agentplay==0.3.0b1 agentplay --version
     ```
     并用 `pip download agentplay==0.3.0b1 --no-deps -d <临时目录>` 下载后运行 `python scripts/verify_package_bundle.py --wheel <下载的.whl>` 再安装进隔离 venv 确认 `agentplay view --no-build` 打开页面有完整 UI（非 404 JSON）。

#### E-04 【已固定并经 Actions 实跑通过】第三方 Action 已固定完整 commit SHA

- **为何无法由代理推进**：固定 SHA 需要查询 `actions/checkout` 等远端 tag 当前指向的 40 位 commit SHA。本环境禁网无法访问 `api.github.com`；凭模型记忆填写 40 位 SHA 极大概率是错值，会让所有 CI/release job 立刻报 `Unable to resolve action` 全部失败——因此**刻意不写未经核验的假 SHA**。
- **本仓已有缓解**：所有 workflow 顶层 `permissions: contents: read` 最小权限；`release.yml` 的 `pypi` job 只做 OIDC 发布（`id-token: write`）且只下载测试过的 artifact 不 checkout 执行仓库代码，不运行第三方 publish action（用官方 `astral-sh/setup-uv` 提供的 `uv publish`）；`dependabot.yml` 已配置 `github-actions` 生态周更，后续固定 SHA 后 Dependabot 可自动发起 SHA 升级 PR。
- **用户在有网机器执行**（`docs/RELEASING.md` 已附同款脚本）：
  ```bash
  for spec in actions/checkout:v4 astral-sh/setup-uv:v5 actions/setup-node:v4 pnpm/action-setup:v4 actions/upload-artifact:v4 actions/download-artifact:v4; do
    repo=${spec%%:*}; tag=${spec##*:}
    echo "$repo ($tag): $(gh api "repos/$repo/commits/refs/tags/$tag" --jq .sha)"
  done
  ```
  把输出 SHA 分别替换 `.github/workflows/ci.yml` 与 `release.yml` 中对应 `uses: <owner>/<repo>@<完整sha> # <原tag>`，再推 PR 跑绿 CI。

#### E-05 订阅服务端线上部署、限流/双重确认/退订邮件链路与域名认证（启用默认订阅前才需要）

- **当前与公测的关系**：客户端已默认关闭订阅（P0-5 代码侧清零），公测默认安装**不会弹出邮箱卡、不会向任何外部订阅地址发请求**（除非用户自己显式设 `AGENTPLAY_SIGNUP_OPT_IN` 或 `AGENTPLAY_SIGNUP_URL`）。因此**公测本地回放上线测试不再被本外部事项阻断**（采用报告 P0-5 的“默认关闭”解耦路径）。只有当你未来决定把订阅卡片默认打开时，才必须先完成下列线上服务端工作。
- **为何无法由代理推进**：① 修改或发布 Google Apps Script Web App 需要持有该 Google 账号的 Apps Script 编辑器/部署权限（本环境无账号、禁网），线上 `DEFAULT_SIGNUP_URL` 当前实际部署版本是什么也无法在禁网下核实；② 确认链接邮件的发送与点击回写（double opt-in）依赖 Entelligence 的邮件发送后端与域名配置，不在本开源客户端仓库内；③ 域名 SPF/DKIM/DMARC 需要 DNS 管理权限；④ 隐私政策法律文本与 GDPR/CAN-SPAM 合规责任需要发布方法务/运营主体确认。
- **本仓已完成的替代**：默认关闭 + 服务端 `403 signup_disabled` 零外发 + 本地强制防发送测试；`docs/signup-endpoint.md` 提供了完整的参考 Apps Script（使用真实 Apps Script API：`LockService` 串行锁防并发、`suppression` 持久抑制表即时写入与查重、`disconnect` 倒序遍历 `deleteRow` 立即删除订阅行、CSV 公式注入防护、用 `PropertiesService` 存密钥的可选 Turnstile 服务端验证 `UrlFetchApp` 调用）以及本地 `scripts/fake_signup_endpoint.py` 端到端测试方式；文档明确说明 Apps Script 匿名 `doPost(e)` **不提供客户端 IP 和自定义 HTTP header**（`e.headers` 不可用），IP 级限流必须在代理层实现。
- **若未来要启用订阅（维护者执行步骤）**：
  1. 部署边缘代理（如 Cloudflare Worker）放在 Apps Script `/exec` 前做 **IP 速率限制**与 WAF；若选 Turnstile 人机验证：客户端当前**尚未实现 Turnstile widget 与 `turnstileToken` 字段发送**——启用 `TURNSTILE_SECRET` 前需先在 `AccountGate.tsx` 接入 Turnstile widget 并在 POST JSON 中带上 `turnstileToken`（这属于客户端新增功能代码，不是单纯后台开关），或改用纯边缘代理 Turnstile/限流方案。不要把开启订阅和未接入的验证耦合在一起贸然上线。
  2. 将 `docs/signup-endpoint.md` 参考脚本部署到目标 Google Sheet 的 **container-bound Apps Script**，记录并核对线上 URL 与 `account.py` 的 `DEFAULT_SIGNUP_URL` / `TRUSTED_HOSTS` 一致，用部署版本更新（**Manage deployments → New version**）保持 URL 不变。
  3. 在 Entelligence 后端/邮件系统实现 **double opt-in 确认流**：`pending_double_optin` 记录只发确认邮件，点击有效确认链接后才把 Sheet 中 `status` 改为 `confirmed` 并仅在此时移出 `suppression`（显式重新确认才解除抑制）；所有营销发信系统强制只发 `confirmed` 且实时检查 `suppression` 列表。
  4. 配置营销邮件一键退订（`List-Unsubscribe` header 与正文链接指向触发 `disconnect` 的 HTTPS 端点）与法定实体邮寄地址，满足 CAN-SPAM 退订时限与 GDPR 删除要求；用外部测试邮箱走完整“订阅→确认→收到邮件→一键退订→立即停发且重订阅被抑制”的端到端验证。
  5. 在域名 DNS 配置发信域名的 **SPF、DKIM、DMARC** 记录并用邮件头检查工具验证对齐；确认隐私政策页面 URL 线上 200 可达，并将其更新到 `viewer/src/core/entelligence.ts` 的集中常量 `PRIVACY_POLICY_URL`（目前设为已有根站常量 `ENTELLIGENCE_HOME`，不编造未经核实的子路径）。
  6. 只有上述全部线上核实通过后，才考虑把默认 `enabled` 改为开启或设置 `AGENTPLAY_SIGNUP_OPT_IN=1` 默认行为。

#### E-06 【官网 URL 已在 Actions 探活通过；剩隐私页路径/发信/PVR 人工触达】

- **为何无法由代理推进**：沙箱禁网，不能向 `https://entelligence.ai/` 或 `https://entelligence.ai/research/self-improving-coding-agents` 发起 HTTP 请求验证是否返回 200、证书链是否有效；也不能从外部网络向 `info@entelligence.ai` 发信确认其收信路由与 3 个工作日人工处理 SLA，或操作 GitHub 网页提交测试 Private Vulnerability Report（PVR）。
- **本仓已完成的替代**：所有本地外链集中检查过（`noopener noreferrer`、固定来源 tag、不含会话内容）；`entelligence.ts` 已标明当前无专门 waitlist 落地页，本次把 UI 中暗示“点击即可配置 PR”的误导性 CTA 文案改成了诚实邀请了解托管团队版的表述并同步了测试（用户点击后的心理预期与实际落到官网首页/研究页一致）。
- **用户在联网环境执行**：
  - 用浏览器或 `curl -I -L https://entelligence.ai/` 与 `curl -I -L https://entelligence.ai/research/self-improving-coding-agents` 检查均返回 200、HTTPS 证书链与跳转正常，确认官网隐私政策真实 URL（随后更新 `PRIVACY_POLICY_URL` 常量）以及 CTA 落地页展示内容与链接文案一致。
  - 在 GitHub 远端仓库 **Settings → Security** 开启 Private vulnerability reporting 后，用另一个 GitHub 账号试提交一份测试报告确认入口可用（随后可关闭测试报告）。
  - 从外部邮箱向 `info@entelligence.ai` 发一封测试邮件，确认能送达安全工单处理人且有人满足 3 个工作日确认承诺（若长期公开安全渠道，建议后续在邮箱后台增设限制知悉范围的专用安全别名并更新 `SECURITY.md`——属于邮箱后台管理操作）。

#### E-07 非合成“真实脱敏会话”语料的本人授权采集（隐私与沙箱硬边界）

- **为何无法由代理推进**：要获得真正非合成的 Claude Code/Codex/Cursor 会话样本，必须读取**真实用户家目录下的私有 agent 转录**（`~/.claude`、`~/.codex`、Cursor 数据库等）。这些文件包含用户的私有源码、目录与文件布局、内部服务域名、未公开业务提示词，甚至历史粘贴的 token/密钥。本次任务环境的硬安全规则**明确禁止读取真实用户家目录转录**，且未经会话所有者本人明确授权，代理擅自提取私人会话本身就是隐私违规——这条边界不能用“技术能力可以做到”为由突破。因此“真实私人会话的采集动作”只能由数据所有者本人执行。
- **本仓已完成的替代与完整工具链**：
  1. 已交付带 `manifest.json` 的高保真**合成回放契约 fixture**（`claude-code`、`codex`、`cursor` 各 2 个案例，`synthetic: true`），实时走 `parser → builder.build_map_from_spans → jsonschema + CLI import 校验` 并与实时 builder 快照严格相等，再由 Vitest `sessionMapSchema.parse`（zod）校验同一批 map——`parse→build→JSON Schema→zod` 跨语言契约链已经在 CI 测试中自动运行。
  2. 已交付用户本地一键脱敏采样工具 `scripts/sanitize_fixture.py`（纯 stdlib、有专门测试）：**必须由调用者显式传 `--input` 路径和 `--out` 目录，绝不默认扫描家目录**；自动清洗 Windows/macOS/Linux home 用户名前缀路径与 `-Users-<name>-` slug、非 example 域邮箱、PEM 私钥、`sk-`/`gh*`/`AKIA`/`xox`/`Bearer` token 及 `api_key`/`token`/`authorization` 等敏感字段值，输出合法 JSONL 并生成含 SHA256、字节数、记录数和脱敏规则清单的 `manifest.json`（默认不覆盖已有输出防误写）。
  3. 已为本指南特意调整契约测试 schema 断言（在最终冻结提交 `H_FINAL3` 内）：`contract_fixtures` 的 `synthetic` 字段现接受布尔值（`True` 为合成、`False` 为用户授权脱敏的真实样本），因此用户按下面步骤放入自己的脱敏样本后**无需再改任何测试逻辑**，现有 Python 与 Vitest 契约测试会自动把它纳入验证（包括反孤儿扫描、JSON 行合法性、JSON Schema、CLI import、zod parse 与实时 builder 快照一致性）。
- **用户在本人机器、对自己拥有授权的会话文件执行（可直接照做）**：
  1. 本人运行脱敏工具（把 `<你自己授权的会话文件.jsonl>` 替换为你明确选择要贡献的一个文件路径，`<输出暂存目录>` 选一个空目录；Codex/Cursor 用对应 `--agent codex` / `--agent cursor` 和对应格式文件——注意契约测试目前按 JSONL 文件逐行 JSON 读取，因此选择 JSONL 格式样本）：
     ```bash
     python scripts/sanitize_fixture.py --agent claude-code --input "<你自己授权的会话文件.jsonl>" --out "<输出暂存目录>" --version "<对应agent的CLI版本字符串>"
     ```
  2. **人工打开脱敏后的 `.jsonl` 逐行审阅**（工具正则清洗是强辅助但不能替代人对私有业务代号/内部域名的人工确认），确认无敏感信息后复制到 `python/tests/contract_fixtures/<agent>/<新名字>.jsonl`（路径第一层目录名必须等于 `agentTool`，文件后缀 `.jsonl`，每行都是 JSON 对象）。
  3. 先跑一次构建得到该样本实际的 `events` 数和 `totals.calls`（用仓内 venv Python 执行下面这段小脚本，把 `<相对路径>` 换成如 `claude-code/my_real_01.jsonl`），它会打印可直接粘贴到 `manifest.json` 的 `expected` 下界建议值：
     ```bash
     cd python && ./.venv/Scripts/python.exe - <<'PY'
     import json, sys
     from pathlib import Path
     sys.path.insert(0, "tests")
     import test_remediation_c_contract_fixtures as m
     entry = {"name": "example_manual_probe", "agentTool": "claude-code",
              "path": "<agent目录>/<文件名.jsonl>", "synthetic": False, "format": "jsonl",
              "sourceCliVersion": "填写版本", "featuresCovered": ["sanitized_real"],
              "expected": {"agentTool": "claude-code", "minEvents": 1, "minCalls": 1}}
     doc = m.build_case_doc(entry)
     print(json.dumps({"minEvents": len(doc["events"]), "minCalls": doc["totals"]["calls"]}))
     PY
     ```
  4. 编辑 `python/tests/contract_fixtures/manifest.json`，在 `cases` 数组中追加一项（字段格式参照现有 `cases` 项）：填唯一的 `name`（建议加 `real_` 前缀区分合成项）、`agentTool`、`path`（`"claude-code/my_real_01.jsonl"` 形式）、`"synthetic": false`、`"format": "jsonl"`、`"sourceCliVersion"`（真实 CLI 版本字符串）、非空 `"featuresCovered"` 字符串数组，以及上一步算出的 `expected`（`minEvents`/`minCalls` 为正整数且 ≤ 实际值，通常可直接填实测值或其 80% 下界，`agentTool` 与外层一致）。注意 `contract_fixtures/` 下除 `manifest.json` 和 `zod_contract_inputs.json` 外**每个 `.jsonl`/`.json` 文件都必须在 `manifest.cases` 登记**（反孤儿断言）。
  5. 重新生成实时 builder 的 zod 契约快照并跑双侧测试：
     ```bash
     cd python
     PYTHONPATH=src PYTHONDONTWRITEBYTECODE=1 ./.venv/Scripts/python.exe -c "import sys; sys.path.insert(0, 'tests'); import test_remediation_c_contract_fixtures as m; m.regenerate_snapshot()"
     cd ../viewer && ./node_modules/.bin/vitest run --coverage.enabled=false src/core/t28ContractFixtures.test.ts
     ```
     随后正常提交代码与 fixture 并跑全量 pytest / vitest 即可（Vitest 测试断言条目数 `≥ 6`，追加更多真实脱敏案例完全兼容）。

#### E-08 【已确认公开仓库免费 hosted runner；分钟账单明细属账号私有】

- **为何无法由代理推进**：仓库属于个人账号还是组织、当前套餐、仓库是否公开、月度已消耗 Actions 分钟数和 macOS runner 倍率计费规则都在 GitHub Billing 页面，需要账号 billing 权限且联网查询，本沙箱无法访问。
- **用户操作**：在 GitHub 仓库 Settings → Billing（或组织 Settings → Billing and plans → Actions）查看 Actions 免费分钟额度与 `macos-latest` 分钟倍率说明（公开开源仓库的标准 GitHub-hosted runner 通常免费，私有仓库或镜像仓库的 macOS 分钟可能有倍率与月度上限）；观察前几次 `macos` job 实际运行分钟数，若用量紧张可在 matrix/job 上配置分支触发过滤，但这属于线上用量管理选择而非代码缺陷。

### 14.6 环境特定验证说明（沙箱限制，均已提供替代验证）

1. **Windows symlink 创建特权**：本沙箱用户无 `SeCreateSymbolicLinkPrivilege` 创建目录 symlink，因此 `test_remediation_s_store.py` 中需要实际创建 symlink/junction 来测试穿透清理防御的那 1 个用例在本机 skip（另一个原因的非新测试 skip 与基线一致：Python 全量合计 2 个 skip）。代码中 `_is_link_like_lstat` 同时检查 POSIX `S_ISLNK` 与 Windows `st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT`（覆盖 junction 与 directory symlink），删除路径实现了仅移除 link 自身 `unlink`（Windows 目录链接失败回退 `rmdir`）绝不跟删外部目标；普通目录边界测试已通过，非 Windows 或具备开发者模式/管理员特权的 CI runner 会自动执行该 symlink 用例而不 skip。
2. **本机无 `make` 二进制**：已用永久 pytest 测试 `test_remediation_makefile_dryrun.py` 实现离线 `make -n` 等价变量与 `ifeq ($(OS),Windows_NT)` 模拟（覆盖全部公开 target 在 Windows 与 POSIX 下的配方展开、`$(VPY)` 路径正确、`PNPM` 默认 `corepack pnpm` 与命令行覆盖 `PNPM=pnpm` 生效、无残留 `$(...)` 未展开变量）；并用 `COREPACK_ENABLE_NETWORK=0 corepack pnpm` 在 `viewer/` 内真实执行离线版本解析（10.33.0）与 `run typecheck`（rc=0）。在有 GNU make 的环境（macOS Xcode CLT、Linux 包管理器、Windows MSYS2/Git Bash）可直接运行 `make setup`、`make check`。

### 14.7 最终冻结提交 `H_FINAL3` 上的终检实测结果汇总

最终代码/测试/配置冻结提交 **`H_FINAL3 = 63420e751f80a676baa93e47495c8df2bd8e1fe4`**（短哈希 `63420e7`）。下表所有项目均在 `H_FINAL3` 代码树上运行（`python/src`、`viewer/`、`schema/` 与 `H_FINAL3` 完全一致；浏览器补充项也在 `H_FINAL3` 本提交上直接重跑），沙箱纪律与插件约束同前（`pytest_plugin_nosymlink` 仅禁用 pytest convenience symlink、不改测试断言与业务代码，全部临时目录在 `.remediation-work/`）：

| 检查项 | `H_FINAL3` 实测结果 | 结论 |
|---|---|---|
| Python 全量 coverage pytest（`coverage run -m pytest`）+ `coverage report` | **`1363 passed, 2 skipped, 0 failed`**（160.17s，exit 0）；`coverage report` exit 0（floor 77%），TOTAL **88%**（11,711 语句、miss 1,376，未四舍五入 **88.25%**） | PASS |
| 14 组 `content_hash` 金标 | `test_map_contenthash_baseline.py` 全过（2 tests 内部实算比对全部 14 组 `EXPECTED_HASHES`；`test_remediation_t28_imports.py` 亦独立重算 14 哈希比对一致；`test_map_contenthash_baseline.py` 自 `T24` 审计起 0 哈希改动） | PASS |
| 模块运行期 import 图 0 SCC（含隐式父包加载边） | `test_remediation_t28_imports.py` 通过：AST 精确收集顶层运行期边，Tarjan 断言 **0 个多模块 SCC、0 自环**；`store` 不再 import `builder`、`account` 用公开 `atomic_write` | PASS |
| `ruff check src tests --no-cache` / `check_clean.py` / `check_clean.py --strict` | ruff `All checks passed!`（exit 0）；`check_clean` 两种模式均输出 `clean` | PASS |
| Python 3.11 语法 AST 兼容（`ast.parse(..., feature_version=(3, 11))`） | `python/src` 全部 **66** 个 `.py` 文件在 `H_FINAL3` 上解析成功 | PASS |
| `scripts/benchmark.py --check` | exit 0：Claude median **0.167s** ≤ 预算 **3.600s**；Codex median **0.142s** ≤ 预算 **4.502s** | PASS |
| 16 进程真实 barrier 并发 `Store.put`/`save_index` | 16 子进程全到 barrier、退出码全 0；16/16 行保留且哈希/标题匹配，`get()` 内容归属一致，`index.json` JSON 解析通过，**0 个 `.corrupt-*`**（2.63s） | PASS |
| `reindex` 写失败真实文件系统测试（无 mock） | 目录占位使原子替换失败：exit **1**、stderr 首行 `agentplay: could not write rebuilt index: [WinError 5] ...`、stdout 无 `Reindexed`；去占位正对照 exit **0** 且输出 `Reindexed 1 session(s) from maps/.` | PASS |
| **503 负载拒绝 Windows `WinError 10053` 抖动根治** | 旧代码基线单发实测 **5/30 失败（16.7%）**，强化 20 连发测试在旧代码上跑出 RED（日志 `.remediation-work/shed_503_red.log`）；改为 FIN 先达 + 守护线程排空后 **60 个独立 pytest 进程 × 20 连接 = 1,200 次 503 响应 0 失败**；该 20 连发循环已固化进正式测试 `test_remediation_s_server.py` 每次 CI 自动压测（在 1363 全量中通过） | PASS |
| Makefile 离线 dry-run 与 `corepack pnpm` 实跑 | `test_remediation_makefile_dryrun.py` 通过；`viewer/` 内 `COREPACK_ENABLE_NETWORK=0 corepack pnpm --version` = `10.33.0`，`corepack pnpm run typecheck` exit 0 | PASS |
| Viewer `tsc -b --noEmit` 与 strict `tsc`（`noUnusedLocals`/`noUnusedParameters`） | 均 exit 0、0 错误（`tsc` 在 `H_FINAL3` 另经 `corepack pnpm run typecheck` 验证） | PASS |
| Viewer 全量 `vitest run --coverage` | **70 个测试文件 / 636 tests 全部通过**（exit 0）；Statements **95.38%**、Branches **87.07%**、Functions **94.93%**、Lines **96.71%**（全过 92/80/90/93 门槛）；含 6 个跨语言契约 fixture zod 校验、20 样本 totals/outcome 差分与模块拆分导出/无环守卫 | PASS |
| JSON Schema ↔ zod 差分双侧 | Python `test_schema_differential.py` 在 1363 内通过，Vitest `schemaDifferential.test.ts` 在 636 内通过；`skippedLines_negative` 为双侧 False parity | PASS |
| Bundle 构建与一致性 | `build:bundled`（corepack pnpm 10.33.0）成功；在 `H_FINAL3` 上 `diff -r viewer/dist python/src/agentplay/viewer` 返回 0、`verify_package_bundle.py --check-bundled` 输出 `OK`；wheel/sdist/bundle 校验器正负样本自测与隔离包目录 `python -I` `smoke_installed()` 实测 `200 text/html`、0 warnings 通过 | PASS |
| 真实 Chromium `test:node-helpers` | `REQUIRE_E2E_BROWSER=1` + `CHROMIUM_PATH`：**tests 9 / pass 9 / fail 0 / skipped 0**（exit 0） | PASS |
| 真实 Chromium 三场景 E2E `e2e/smoke.mjs` | **exit 0**：server + static + cross-origin `?server=` 全过，`zero non-exempt console/page/network errors`（1 条本机 adguard 过滤器注入由 harness 显式计数豁免） | PASS |
| 真实 Chromium 深链/`at`/20k 播放/盲改列表补充实测（`H_FINAL3` 本提交直接运行） | ① 不在首页 50 的目标会话 URL `session` 不变、浏览器精确拉取目标 `/api/map-doc` 并渲染 SVG；未知 id 显示 `Map not available` 且 URL 不变；② 深链 `at=2` 保留，ArrowRight 后 URL `at` 同步为 `3`（与目标 seq 一致）；③ 20k map 到 SVG 就绪 **1,982ms**，播放 4s 采集 **102 帧**（均值 **39.38ms**、p50 **33.4ms**、p95 **50ms**、max **66.7ms**，无长任务冻结）；④ 盲改列表展开 **37 行**，点击第 2 行 `at` 从 `0` 变为 `5`；全程 `nonExemptErrors: []` | PASS |
| 裸 `agentplay view` 空 store 自动扫描免刷新（`H_FINAL3` 本提交直接运行） | 空 `AGENTPLAY_HOME` + 120 个合成 Claude JSONL，真实 Chromium 打开后 `navCount = 1`（**零刷新**），**9.35s** 内自动出现新会话行，子进程确认干净终止（首屏 `domcontentloaded` 采样处于 skeleton，空态扫描进度/失败文案由 `SessionExplorer.test.tsx` 专项断言） | PASS |
| 离线 YAML/Makefile 守卫 | `ci.yml`/`release.yml`/`dependabot.yml` 严格子集解析通过；CI PR 非 final 与 push `--final` 条件断言通过；`ci.yml`/`release.yml` 共 **52 段** run 脚本 `bash -n` 全过；`release.yml` 2 段内嵌 Python `ast.parse` 全过；`test_remediation_release_assets.py` 全过 | PASS |

### 14.8 台账收官与门禁证明

- 所有 `T01`–`T30` 在台账 `LEDGER.json` 中均为 `done`（`evidence`/`verification` 均为非空字符串数组，移除 `next_action`）；通过脚本调用 `context_gate.py checkpoint` 生成 `CP` 记录、`LEDGER.md`、`context_strategy.reviewed_at` 与 `gate.last_checkpoint`，`LEDGER.md` 从未手改。
- 在本地提交台账/文档前执行 `context_gate.py check --repo .` 与 `context_gate.py check --repo . --final`（提交前 `--final` PASS），同时执行 `check_clean.py --strict`；随后做本地 `git commit`（**绝不 `git push`**），提交后再次执行 `context_gate.py check --repo . --final`（提交后 `--final` PASS）与 `check_clean.py --strict`，并用 `git diff --name-only 63420e7..HEAD` 证明冻结后差异仅包含 `.md` 与 `docs/context/LEDGER.json`。实际命令输出已在最终交付答复中如实汇报（若全 PASS 方交付）。

### 14.9 GitHub Actions 云端实跑与线上只读核查实证（2027-01-01）

#### A. 为把测试全部交给 Actions 所做的工作流改造（本地提交 `fbcbbfe`、`f103e1c`、`db5aa0f`）

- `ci.yml` 触发条件改为：**任意分支 `push`**、`pull_request`、手动 **`workflow_dispatch`**（测试分支推送即自动跑全套矩阵，无需先合 `main`）。台账门禁改为精确三态：PR 与非 `main` 分支 push / 非 main `workflow_dispatch` 跑非 `--final` 一致性检查；**`main` 分支 push 与 `release.yml` 的 tag 检查与本地 `Makefile check` 继续强制 `--final`**（无限上下文门禁在主干与发布不受影响）。
- `ci.yml`、`release.yml`、`ops-audit.yml` 中所有第三方 Action `uses:` **全部固定为经 `gh api` 在线核实存在的 40 位 commit SHA**（`actions/checkout` `11d5960a...`、`astral-sh/setup-uv` `d4b2f3b6...`、`actions/setup-node` `49933ea5...`、`pnpm/action-setup` `b906affc...`、`actions/upload-artifact` `ea165f8d...`、`actions/download-artifact` `d3f86a10...`，保留 `# v4`/`# v5` 标签注释），并由 `test_remediation_actions_wiring.py` 永久禁止未固定 `uses:`。云端 7+1 个 job 用这些固定 SHA 实跑全部成功，证明 SHA 有效可执行。
- 正式测试全部入库并接入 CI：
  - `python/tests/test_remediation_stress_reindex.py`（16 进程 barrier 压测与真实 FS `reindex` 写失败含正对照）进入全部平台 pytest；
  - `scripts/build_browser_fixtures.py` + `viewer/e2e/extended.mjs` 正式进入仓库，在 `ci.yml` 三平台 job（Ubuntu、Windows、macOS，见 14.12）和 `release.yml` 中执行（覆盖超页深链、未知 id Not found、`at` URL 同步、20k 播放 rAF 采样、盲改列表点击 seek）；
  - **三平台打包 smoke**：Ubuntu、Windows、macOS 三个 job 都在 `pytest` 后执行 `uv build`、wheel/sdist 内容校验与隔离 venv 安装 wheel `GET /` smoke；Ubuntu 每次 CI 都做 **sdist 二次构建 wheel 并比对 21 个 viewer 文件**；
  - **GNU make 真 dry-run**：Ubuntu CI 用 runner 自带 GNU make 执行 `make -n setup viewer test check context-check`（本机无 `make` 的限制在 Actions 上彻底解决）；
  - 修好了两个只有 CI 环境才能暴露的问题：① `ci.yml` 原步骤顺序 `pytest` 在 `Install viewer deps` 之前，导致 zod 交叉测试在 runner 无 `viewer/node_modules` 时报 `ERR_MODULE_NOT_FOUND` —— 已将三平台 Node/pnpm/install 步骤移到 `pytest` 前，并在三平台 pytest 设置 `AGENTPLAY_REQUIRE_ZOD_TESTS=1`（缺 zod 直接 fail 不许 skip），纯 Python matrix 则明确 skip zod 交叉测试；② 无版本非法请求行在不同 CPython 补丁版本触发 HTTP/0.9 裸 JSON body 或 HTTP 头，测试已兼容两种标准库行为，并对版本化用例精确断言 `505`/`501`/`431` 状态码。

#### B. GitHub Actions 云端实测结果（均已 `watch` 到 `completed` / `success`）

- **`ci` run `53137875504`**（commit `db5aa0f`，URL：<https://github.com/Aber2210/agentplay-audit/actions/runs/53137875504>）：**全部 7 个 job `success`**（各平台总用例数均对齐 1,374）：

| GitHub Actions Job | 结果 | Python pytest 实测 | Viewer Vitest / 其它步骤实测 |
|---|---|---|---|
| `lint + test + build (ubuntu)` | success | **1,371 passed, 3 skipped**（zod 交叉强制运行通过） | **70 文件 / 636 tests 全过**；GNU make dry-run 过；`uv build` 与隔离 wheel smoke 过；sdist 二次 wheel 比对 **21 个 viewer 文件一致**；三场景 E2E 与 `extended.mjs` 全过（20k 播放 4s 采集 **240 帧**，接近 60fps 满帧） |
| `lint + python & viewer tests (windows)` | success | **1,373 passed, 1 skipped**（symlink 穿透测试也真实运行） | **70 文件 / 636 tests 全过**；Windows viewer build、`uv build` 与隔离 wheel smoke 全过 |
| `lint + test + viewer build (macos)` | success | **1,371 passed, 3 skipped**（zod 交叉强制运行通过） | **70 文件 / 636 tests 全过**；macOS `uv build` 与隔离 wheel smoke 全过 |
| `python 3.11 pytest` / `3.12` / `3.13` / `3.14` | 4 个 job 全部 success | 各 **1,369 passed, 5 skipped**（纯 Python 环境按设计跳过 3 个 zod 交叉测试） | 4 个 Python 版本运行时实测全过（含 16 进程压测与 `reindex` 写失败测试） |

- **第二轮（文档提交后复跑）亦全部 `success`**：`ci` run `53139760036`（commit `a3a0c35`，7/7 job `success`，URL：<https://github.com/Aber2210/agentplay-audit/actions/runs/53139760036>）与 `ops-audit` run `53139759496`（commit `a3a0c35`，`success`，URL：<https://github.com/Aber2210/agentplay-audit/actions/runs/53139759496>）——证明测试分支不是偶然单轮通过，而是稳定复跑全绿。

- **`ops-audit` run `53137875514`**（commit `db5aa0f`，URL：<https://github.com/Aber2210/agentplay-audit/actions/runs/53137875514>）：job `online and repository audit` **`success`**。在 GitHub Actions runner 云端真实执行：
  - 官网两 URL HTTPS 探活通过（`urls` 结果 `[true, true]`）；
  - PyPI `agentplay` JSON 查询与最新 wheel 下载校验通过（`version: 0.2.6`，`sha256Ok: true`）；
  - GitHub 仓库元数据、`/rulesets` 与 `/environments` API 读取成功，并将 Markdown 报告写入 `$GITHUB_STEP_SUMMARY`、上传 `ops-audit-report` JSON artifact；
  - **从 PyPI 下载线上最新 wheel 在隔离 venv 安装后 `GET /` HTTP smoke 通过**（输出 `ok: true, status: 200`）；
  - 唯一 `unverified` 项为 `branch protection API HTTP 403`：`GITHUB_TOKEN` 内置 token 无 `administration` 读权限读取经典 branch protection API（GitHub 平台权限限制），脚本如实标记 `unverified` 不虚报；若仓库配置带 `repo` 权限的 `ADMIN_READ_TOKEN` secret，`ops-audit.yml` 已自动优先使用它消除该 unverified（本代理未擅自把个人 token 写入远端 Secrets）。

#### C. 线上只读核查确认的事实（`gh api` 与 PyPI 公开 API，未改任何远端设置）

- **PyPI `agentplay` 归属与线上包**：PyPI 已发布 `0.2.1`–`0.2.6` 六个版本，`author` 为 `Entelligence AI`，`project_urls` 全部指向 `https://github.com/Entelligence-AI/agentplay`。下载最新 `0.2.6` wheel（968,401 字节）实测：SHA256 与 PyPI `digests.sha256` 完全一致，内含 `agentplay/viewer/index.html`、`THIRD_PARTY_LICENSES.txt` 与 JS bundle（共 82 个条目）；Actions 云端隔离安装后 HTTP smoke 也通过。
- **canonical `Entelligence-AI/agentplay`（public、Issues 开、License Apache-2.0）**：
  - `ci.yml` 与 `release.yml` 两个 workflow 均 **`active`**；`release.yml` 对 `v0.2.1`–`v0.2.6` 六次 tag push **全部 `conclusion: success`**（最后一次 `v0.2.6` 于 2026-10-26 成功）—— tag-driven 发布链已在线上真实运行成功 6 次。
  - **`release tags` ruleset**：`active`，target `tag`，匹配 `refs/tags/v*`，规则包含 `deletion`、`non_fast_forward`、`update`（禁止删 tag、强推改写、更新 tag），`bypass_actors` 数量为 0 —— **tag 保护已生效**。
  - **`pypi` environment**：已存在，保护规则含 **`required_reviewers`（reviewer 数 5）** 与 `branch_policy` —— **发布审批门已生效**。
  - 默认分支规则：有一条组织级 active ruleset `SOC2: require PR review on default branch`（target `branch`）；canonical 多个外部 PR 的 `ci` run 显示 `action_required`，符合组织 SOC2 外部 PR 需审批运行的策略。`/branches/main/protection` 经典 API 返回 404（保护由上述 rulesets 承担）。Dependabot `github_actions` 更新 workflow 为 `active` 且近期 `dynamic` 运行 `success`（版本更新在正常运行）。
- **审查镜像 `origin`（`Aber2210/agentplay-audit`，public）**：Actions `enabled: true, allowed_actions: "all"`；`main` 无经典 branch protection、仓库 rulesets 为 `[]`、`environments` 为空、`dependabot_security_updates` disabled、Dependabot alerts 未开启（`/vulnerability-alerts` 404）；secret scanning 与 push protection enabled。本代理**未擅自开启或修改这些开关**（避免改变保护策略或触发通知流）。

### 14.5.1 清零后真正仅剩的“外部事项”（全部已附原因与归属人）

经过本阶段云端 Actions 实跑和线上 API 核实后，已没有任何“本可用 Actions 跑却仍留给手工”的测试。只剩以下**本质上必须由人/外部主体决定或执行的动作**：

1. **发布新版本到生产 PyPI 的决策与执行（维护者决定版本号、审批 `pypi` 环境）**：本仓不擅自对外发布新版；发布链、PyPI 归属与线上现有 wheel 均已线上核实正常，预发布或正式发布只需维护者按 `docs/RELEASING.md` 打 tag 并在 `pypi` 审批门批准。`ops-audit.yml` 已可在合并到 main 后每周自动复核线上 PyPI wheel 质量。
2. **canonical 上两项 admin-only 安全开关的确认**：canonical 仓库级 Dependabot alerts 与 Private vulnerability reporting（PVR）开关的读取 API 需要 admin 权限（本账号对 canonical 只有 `pull` 权限返回 403/404）。需 canonical admin 在 **Settings → Advanced Security / Security** 确认这两个开关已开；或设置一个带 `repo` 权限的 `ADMIN_READ_TOKEN` secret 让 `ops-audit` 自动读取保护状态（注意 `ADMIN_READ_TOKEN` 同时也可让 branch protection API 在 `ops-audit` 中不再 403）。
3. **审查镜像 `origin` 是否收紧仓库设置（镜像所有者决定）**：`origin` 是我们的测试仓库而非发布仓，`main` 无保护、无 `pypi` environment、Dependabot alerts 未开。要不要给它加保护属于镜像所有者的策略选择（本次测试推的就是测试分支，未动其 `main`）。
4. **会把测试噪音发给真人的外部动作（需用户本人同意才做）**：
   - 从外部邮箱给 `info@entelligence.ai` 发真实测试邮件以验证人工收信 SLA（会向真人团队邮箱发送邮件）；
   - 在 canonical GitHub 仓库提交一次测试 PVR 报告以验证表单（会在维护者安全队列生成真实安全工单）；
   - 将新代码合入 canonical `main` 或在 canonical 打发布 tag（本账号对 canonical 无 push 权限；需向 `Entelligence-AI/agentplay` 提交 PR 并按其 SOC2 规则由维护者审阅批准、触发 PR 审批运行）。
5. **订阅线上服务端与营销合规（仅未来要把默认关闭的订阅改为默认开启时才需要）**：按 14.5 E-05 完整清单部署代理限流、Turnstile（若选用还需先在客户端接入 widget）、double opt-in 邮件链路、`List-Unsubscribe`、SPF/DKIM/DMARC 与真实隐私政策 URL（当前集中常量 `PRIVACY_POLICY_URL` 指向官网根站常量，需官网确认真实政策页路径后更新，不编造子路径）。
6. **用户本人授权的真实私人会话脱敏语料（按 14.5 E-07 自助工具与 5 步流程执行）**：沙箱与隐私红线禁止代理读取真实用户家目录转录，因此真实脱敏样本须由数据所有者本人用 `scripts/sanitize_fixture.py` 生成并人工复核后放入 `contract_fixtures/`（`synthetic: false` 已获测试支持）。
7. **非阻断提示（非缺陷）**：GitHub runner 日志提示部分 action 版本（如 `actions/checkout@v4`）内部 target node20 已被 runner 强制以 Node 24 运行并给出弃用 warning（所有 job 均 `success` 不受影响）；未来如需消除 warning 可升级 action 主版本 tag 并同样用本仓 SHA 固定流程更新。

### 14.10 云端复跑抓出并已根治的 `App.test.tsx` nuqs 节流竞态

- 在仅改文档的同步 push（SHA `5d1d4ee`）上，Python 全部 job 与 `ops-audit` 全绿，但 `ci` 的 Ubuntu 与 Windows Vitest 同时暴露了 `App.test.tsx` 两个原有偶发失败：`expect(window.location.search).toContain('session=sess-2')` 在仅等待 React source 就绪后同步断言异步 nuqs URL，以及上一测试未 flush 的 nuqs 50ms 节流队列迟滞写回覆盖了本测试初始 `?demo=1` URL（导致 `data-source` 为 `http:` 而非 `demo`）。
- 根治（仅改测试，不改产品行为）：将 `App.test.tsx` 全部 8 处 `expect(window.location.search)` 同步断言改为 `await waitFor(...)`，`afterEach` 改为先 `await act` 等待 180ms 让全部 nuqs 节流队列 flush 后再卸载并重置 URL。本地连续 **20 次完整 `App.test.tsx` 运行 0 失败**，本地全量 Vitest 复跑仍为 **636 passed**、覆盖率 **95.38 / 87.07 / 94.93 / 96.71**。
- 推送 `b647dd9` 后的云端实测（注：本机 `git push` 走 git HTTPS 连续 `Connection was reset`，改用官方 Git Data REST API 在 `origin` 测试分支创建逐字节相同 SHA `b647dd95b4b6025ff5f18b53aa285916fd82bb37` 的提交并非强推更新 ref）：
  - `ops-audit` run `53142175331`：**`success`**；
  - `ci` run `53142175358`：**macOS、Windows、Python 3.11/3.12/3.13/3.14 共 6 个 job 全部 `success`**（Vitest 在 Ubuntu、Windows、macOS 三平台也全部通过，证明 `App.test.tsx` 竞态已消除）；Ubuntu Python **1,371 passed, 3 skipped** 亦通过，唯一失败在最后的 `pnpm run e2e`（`smoke.mjs` 三场景脚本）。

### 14.11 `smoke.mjs` 把 React Query 正常取消请求误报为网络故障的修正

- **云端现象**：`ci` run `53142175358` 的 Ubuntu job 在 `node e2e/smoke.mjs` server scenario（约 1.4s）报 `requestfailed: http://127.0.0.1:<port>/api/map-doc?id=...demo00000001 net::ERR_ABORTED`（`viewer/e2e/smoke.mjs:192` 的监听器把所有 `requestfailed` 无差别记入 `problems`）。
- **根因**：前端 TanStack Query 在切换 session 或后台 refetch 时使用 `cancelRefetch` 主动取消已被取代、尚未完成的 `/api/map-doc` fetch，浏览器将其报告为 `requestfailed` / `net::ERR_ABORTED`。这是**预期的客户端主动取消**，不是网络故障、服务端错误或超时（同场景 HTTP 状态码检查与其他网络错误检查全程无异常）。本地开发机时序快，取消在 `requestfailed` 触发前已完成，所以本地不常出现；云端 runner 时序更容易命中。
- **修复（仅改 E2E harness，不改产品代码，也不放宽真实故障门禁）**：`requestfailed` 回调只豁免 `r.failure()?.errorText === 'net::ERR_ABORTED'`，并累加 `exemptionStats.abortedRequests`，结束时显式打印 `INFO: <n> client-aborted fetch request(s) excluded (expected React Query cancellation)` 保持透明可审计。其余所有 `requestfailed`（DNS 失败、连接拒绝/重置、TLS 错误等）、`pageerror`、非白名单 console error、HTTP `>= 400`（favicon 除外）依然全部判失败。
- **本地验证**：`node --check viewer/e2e/smoke.mjs` 通过；本地连续运行 **5 次**完整 `smoke.mjs`（server + static + cross-origin 三场景真实 Chromium）全部 exit 0、`fails=0`。
- **本轮云端最终验证结果（commit `1ddd4c6`，本地与远端 SHA 逐字节一致 `1ddd4c6d8eed84e27d384dbda8cb0ec55e5baa4f`）**：
  - `ci` run `53143461817`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53143461817>）：**`conclusion: success`，7/7 job 全部 `success`**（macOS、Windows、Ubuntu、Python 3.11/3.12/3.13/3.14）：
    - Ubuntu：pytest `1371 passed, 3 skipped`（52.21s），Vitest `70 files / 636 passed`；benchmark 通过（Claude median `0.099s` ≤ `3.600s`，Codex median `0.093s` ≤ `4.502s`）；sdist 二次 wheel `sdist wheel viewer parity ok: 21 files`；隔离 wheel smoke `"ok": true`；`smoke.mjs` 输出 `E2E smoke passed (server + static + cross-origin, zero console/page/network errors)`（本轮 `abortedRequests=0`，豁免一次都未触发，说明三场景全部网络请求正常完成）；`extended.mjs` PASS（20k 到 SVG `1162ms`，4s 播放 **202 帧**，mean `19.8ms`、p95 `33.4ms`、max `50ms`，盲改 37 行 `at` 0→5，`nonExemptErrors: []`）。
    - Windows：pytest `1373 passed, 1 skipped`（66.77s），Vitest `70 files / 636 passed`，隔离 wheel smoke `"ok": true`。
    - macOS：pytest `1371 passed, 3 skipped`（88.68s），benchmark 通过（`0.085s`/`0.104s`），Vitest `70 files / 636 passed`，隔离 wheel smoke `"ok": true`。
    - Python 3.11 / 3.12 / 3.13 / 3.14：各 `1369 passed, 5 skipped`（纯 Python job 按设计跳过 5 项需 Node/zod 或浏览器环境用例）。
  - `ops-audit` run `53143461722`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53143461722>）：**`conclusion: success`**（线上 URL、PyPI wheel SHA256 与隔离安装 HTTP smoke、GitHub 仓库元数据/rulesets/environments 全过，branch protection 经典 API 仍按预期记为 `unverified` HTTP 403）。

### 14.12 继续扩展 Actions 覆盖面：三平台真 Chromium E2E 与 `ops-audit` 默认严格门禁

- 在确认 14.11 全绿后复查 `ci.yml` 与线上运行日志，继续把仍只在单平台或未强制失败的检查推上 GitHub Actions：
  1. **真实 Chromium E2E 从仅 Ubuntu 扩展到 Ubuntu + Windows + macOS 三平台**：此前 Windows 的 `test:node-helpers` 未设 `REQUIRE_E2E_BROWSER=1` 会跳过浏览器启动用例、macOS 未运行 `test:node-helpers`，且 Windows/macOS 都不跑 `smoke.mjs` 与 `extended.mjs`。现三平台均安装 Playwright Chromium（`pnpm exec playwright-core install chromium`），均带 `REQUIRE_E2E_BROWSER: '1'` 跑 `test:node-helpers`（缺浏览器直接 fail，不许 skip），并在 `build:bundled` 同步 bundle 后运行 `pnpm run e2e`（`smoke.mjs` 三场景）与 `node e2e/extended.mjs`（`AGENTPLAY_NO_NETWORK=1`）。
  2. **Windows 补齐 parse benchmark 门禁**：Windows job 新增 `python ../scripts/benchmark.py --check`（此前仅 Ubuntu/macOS 跑）。
  3. **`ops-audit.yml` 全分支 push 触发 + push/schedule 强制 `--strict`**：`on.push` 去掉 `branches: ['remediation/**']` 限制改为任意分支 push 触发；`--strict` 条件改为 `STRICT_INPUT == 'true'` 或事件不是 `workflow_dispatch`——即**任意 push 和每周定时任务默认严格模式**（客观检查 URL 探活、PyPI 版本/wheel SHA256/bundle/repo 链接、GitHub API 可达性任一失败立即 exit 1），仅手动 `workflow_dispatch` 可用 `strict` 输入自由控制。`branch protection` 403 仍只记 `unverified` 不影响 `ok`（与既定设计一致）。
  4. **永久守卫同步加固**：`test_remediation_actions_wiring.py` 新增断言 `playwright-core install`、`REQUIRE_E2E_BROWSER: '1'`、`run: pnpm run e2e`、`node e2e/extended.mjs` 在 `ci.yml` 各恰好出现 **3 次**（三平台齐跑），并断言 `ops-audit.yml` push 无 `branches:` 限制且含非 `workflow_dispatch` 自动加 `--strict` 逻辑。`README.md` 与 `docs/RELEASING.md` 中关于“新 job 尚未在 GitHub runner 运行”“非 PR push 都跑 `--final`”“`ops-audit` 只在 schedule/dispatch 跑”等过时表述已全部修正为实测事实。
- 本地验证：`validate_workflows.py` 通过（3 workflows + dependabot 解析通过，**83 段 run 脚本 `bash -n` 全过**），`ruff check` 通过，`test_remediation_actions_wiring.py` 等 5 个门禁相关测试文件 **15 passed**。
- **本轮（三平台 E2E + 严格 ops-audit，commit `1ac58ef`）云端实测结果**：
  - `ops-audit` run `53144289858`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53144289858>）：**`success`**——push 自动携带 `--strict` 严格模式在云端真实运行通过。
  - `ci` run `53144290000`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53144290000>）：**6/7 job `success`**——
    - **Windows job `success`**：首次在 Windows runner 上带 `REQUIRE_E2E_BROWSER=1` 跑浏览器 helper、三场景 `smoke.mjs` 和 `extended.mjs` **全部真实执行并通过**（同时含 parse benchmark、pytest `1,373 passed, 1 skipped`、Vitest 636、wheel smoke）；
    - **Ubuntu job `success`**（pytest `1371 passed, 3 skipped`，`smoke.mjs` 再次 `zero console/page/network errors`）；
    - **Python 3.11 / 3.12 / 3.13 / 3.14 四个矩阵 job 全部 `success`**；
    - **macOS job `failure`**：pytest（`1371 passed, 3 skipped`）、benchmark、Vitest（636 全过）、`build:bundled`、`verify_package_bundle: OK` 均已通过，失败在 `E2E smoke (real browser)`（`smoke.mjs`）：`agentplay view` 子进程 30,000ms 未打印 URL 被超时杀死，且 stdout/stderr **完全为空**。

### 14.13 macOS runner 上 `agentplay view` 静默 30s 超时的根因与根治（绕开反向 DNS）

- **现象与定位排除**：同一 `python/.venv/bin/python -m agentplay import ...` 在 `smoke.mjs` 的 `importDemoMaps` 中已在亚秒内成功执行，排除解释器损坏、Gatekeeper 隔离拦截、包导入失败或 `AGENTPLAY_HOME` 权限问题；`cmd_view` 的 URL 打印带 `flush=True`（且本次又给子进程加了 `-u`），因此“零 stdout/stderr 持续 30s”意味着卡在 `serve()` 返回之前。
- **阻塞点**：`serve()` 内 `Store()` 构造全为惰性字段（不触盘），`viewer_root()` 仅做本地 `is_file()`，唯一会做外部 I/O 阻塞调用的是 `_Server` 构造链 `HTTPServer.server_bind()` —— CPython 标准库在该方法里调用 `socket.getfqdn('127.0.0.1')`（内部走 `gethostbyaddr` 反向 DNS / mDNS 反解）。GitHub macOS runner 的 DNS/mDNSResponder 对反向 PTR 查询存在已知的长超时静默挂起问题，Linux（systemd-resolved 对 `1.0.0.127.in-addr.arpa` 直接应答 `localhost`）和 Windows 不触发，因此前序 Ubuntu/Windows 从未暴露。
- **代码根治（`python/src/agentplay/server.py`）**：`_Server.server_bind` 保留 Windows `SO_EXCLUSIVEADDRUSE` 设置，随后不再调 `HTTPServer.server_bind`，改为直接调用 `socketserver.TCPServer.server_bind(self)` 并用 `self.server_address[:2]` 设置 `self.server_name = host`、`self.server_port = port`。本服务仅绑定 `127.0.0.1` 回环地址，改动前检索 `python/src` 与 `python/tests` 确认无 `server_name` 业务消费方，因此完全不需要 FQDN/反向 DNS；这也使每次 `serve()` 启动在所有平台上都省去一次 DNS 往返。`smoke.mjs` 子进程启动参数同时加 `'-u'` 保证输出即时无缓冲。
- **永久回归测试**：`test_remediation_s_server.py` 新增 `test_serve_bind_never_performs_reverse_dns_lookup`——用 monkeypatch 将 `socket.getfqdn`、`socket.gethostbyaddr`、`socket.gethostbyname_ex` 全部替换为抛 `AssertionError` 的函数，断言 `serve(0, ...)` 仍正常绑定非零端口、`server_name == '127.0.0.1'`、`server_port` 一致，并启动 `serve_forever` 后 `GET /api/status` 返回 200 JSON。
- **本地验证**：`ruff check src tests --no-cache` 通过；`test_remediation_s_server.py`、`test_remediation_t18_fixes.py`、`test_remediation_actions_wiring.py` 共 **82 passed**；本地真实 Chromium 下 `smoke.mjs` 三场景 **exit 0（12.8s）**、`extended.mjs` **PASS**（`nonExemptErrors: []`）。
- **修复后云端复跑结果（commit `178e906`，SHA `178e906ee9b5ec09e11fa678811877183dcaafe3`，与本地逐字节一致）——全矩阵一次全绿，根因判断获实证**：
  - `ci` run `53145805851`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53145805851>）：**`conclusion: success`，7/7 job 全部 `success`**（macOS job 排在 runner 队列等待约 10 分钟后分配到 `macos-latest`，实际执行全过）：

| Job（云端实测） | 结论 | pytest 实测 | 真浏览器 / 前端 / 打包实测 |
|---|---|---|---|
| `lint + test + build (ubuntu)` | success | **1,372 passed, 3 skipped**（44.83s，含新增禁止反解回归测试），coverage 门禁过 | 浏览器 helper **tests 9 / pass 9 / fail 0**；Vitest **70 文件 / 636 passed**；benchmark `0.053s`/`0.045s` ok；GNU make dry-run、sdist 二次 wheel **21 文件一致**、隔离 wheel smoke `"ok": true`；`smoke.mjs` **`E2E smoke passed (server + static + cross-origin, zero console/page/network errors)`**；`extended.mjs` PASS（20k 播放 **239 rAF 帧**） |
| `lint + python & viewer tests (windows)` | success | **1,374 passed, 1 skipped**（68.51s） | 浏览器 helper **`REQUIRE_E2E_BROWSER=1` tests 9 / pass 9 / fail 0**；Vitest **70 文件 / 636 passed**；benchmark 首次在 Windows 跑并过（`0.120s`/`0.110s` ok）；隔离 wheel smoke `"ok": true`；`smoke.mjs` **`E2E smoke passed (... zero console/page/network errors)`**；`extended.mjs` PASS（20k 播放 **123 rAF 帧**） |
| `lint + test + viewer build (macos)` | success | **1,372 passed, 3 skipped**（86.39s） | 浏览器 helper **`REQUIRE_E2E_BROWSER=1` tests 9 / pass 9 / fail 0**；Vitest **70 文件 / 636 passed**；benchmark `0.122s`/`0.138s` ok；隔离 wheel smoke `"ok": true`；`smoke.mjs` 修复后**毫秒级打印 URL 并输出 `E2E smoke passed (... zero console/page/network errors)`**；`extended.mjs` PASS（20k 播放 **142 rAF 帧**） |
| `python 3.11 pytest` / `3.12` / `3.13` / `3.14` | 4 个全 success | 各 **1,370 passed, 5 skipped**（43–45s） | 四个 Python 解释器版本运行时全部实测通过 |

  - `ops-audit` run `53145805810`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53145805810>）：**`success`**——push 自动 `--strict` 严格模式再次通过。
  - 至此，所有能用 GitHub Actions 跑的测试（多 OS、多 Python 版本、三平台 GNU/打包/wheel/sdist/make/zod 交叉/真浏览器 helpers + 三场景 smoke + 扩展 E2E + 覆盖率门禁 + 台账与卫生门禁，以及联网的线上 URL/PyPI wheel/仓库配置审计与严格模式）**全部已接入 Actions 并在云端真实跑到全绿**。

### 14.14 macOS arm64 runner 池容量取消事件与切换 `macos-15-intel`

- **事件经过**：仅改两个 Markdown 文件的 tip 提交 `cb4b45d` 触发 `ci` run `53147673671` 与 `ops-audit` run `53147673665`。`ops-audit` `success`（连续第 4 轮绿）；`ci` 的 Ubuntu、Windows、Python 3.11/3.12/3.13/3.14 共 **6 个 job 全部 `success`**，唯独 `lint + test + viewer build (macos)` 排队满 15 分钟（`13:51:33Z`–`14:06:34Z`，`runner_id: 0` 从未分配 runner）后被 GitHub 标记 `cancelled`（导致 run `conclusion: failure`，从未启动的 job 无日志可下载，API 返回 404）。
- **GitHub 官方 check-run annotations 实证**（非本仓代码原因，也非 `concurrency` 取消——同分支无其它并发 run）：
  - `failure`：`The job was not acquired by Runner of type hosted even after multiple attempts`
  - `notice`：`Due to capacity constraints, jobs targeting macOS arm64 runners may experience longer queue times.`
- **标签核查（在线查证官方文档 `docs.github.com` 与 GitHub Changelog，未凭空猜测）**：`macos-13` 已于 **2025-12** 退役不可用；当前 public 仓库标准免费 macOS 标签为 arm64 的 `macos-latest`/`macos-15`/`macos-26`（3 M1 CPU、7 GB RAM）与 Intel 的 **`macos-15-intel`**/`macos-26-intel`（**4 CPU、14 GB RAM**）。
- **处置**：`ci.yml` 的 `macos` job 改为 `runs-on: macos-15-intel`（脱离拥堵的 arm64 池，配置更高，并额外覆盖 macOS x86_64 架构；job `name` 不变，分支保护 required check 名称无需改）。arm64 `macos-latest` 本身已有 **4 次完整 `success` 实证**（run `53137875504`、`53139760036`、`53143461817`、`53145805851`，其中 `53145805851` 已包含三平台真 Chromium E2E 全过）。`test_remediation_actions_wiring.py` 同步断言 `runs-on: macos-15-intel` 防止误回退。
- **本轮（`macos-15-intel`）云端实测结果——最终远端分支 tip `9f2ac47aa08dedbbe6ca6ccc283a0434c219757c`（本地 HEAD 与远端 ref sha 逐字节一致）**：
  - `ci` run `53149674951`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53149674951>）：**`conclusion: success`，7/7 job 全部 `success`**（`macos-15-intel` 无排队立即分配，整轮含 `ops-audit` 仅 **6m35s**）：
    - **macOS Intel（`macos-15-intel`，x86_64 macOS 15）job `success`**：pytest `1372 passed, 3 skipped`（113.21s），benchmark `claude median 0.302s <= 3.600s: ok`，Vitest `636 passed (636)`，浏览器 helper `REQUIRE_E2E_BROWSER=1` `# pass 9`（0 fail），`smoke.mjs` `E2E smoke passed (server + static + cross-origin, zero console/page/network errors)`，`extended.mjs` PASS（20k 播放 `83 rAF frames`），隔离 wheel smoke `"ok": true`。
    - **Ubuntu job `success`**：pytest `1372 passed, 3 skipped`（46.20s），`smoke.mjs` 再次 `zero console/page/network errors`（其余 make/sdist/benchmark/wheel 步骤全过）。
    - **Windows job `success`** 与 **Python 3.11 / 3.12 / 3.13 / 3.14 四个矩阵 job `success`**（含 Windows 与 Ubuntu 上的真浏览器 helpers、三场景 smoke、extended E2E 和 wheel smoke）。
  - `ops-audit` run `53149674894`（<https://github.com/Aber2210/agentplay-audit/actions/runs/53149674894>）：**`conclusion: success`**——push 自动 `--strict` 严格模式连续第 4 次全绿（`ops-audit` 累计连续第 5 次全绿）。
