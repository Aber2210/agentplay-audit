
> **归档说明（协调者补记）**
> 席位：**架构与开发专家席（Architecture / Senior Dev）**
> 对应协调者总报告：[docs/architecture-and-beta-review.md](../architecture-and-beta-review.md)
> - 本文件是三份并行独立审查中某一席的原始报告归档，审查基线为 HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`（其中产品代码与 `9304cc95dee9cd66b35b60ff3afae9ccea52aff1` 完全一致，Python 包版本 0.2.2）。
> - 审查纪律：全程未联网、未读取真实用户转录、未修改任何 git 跟踪文件，所有临时 HOME/TEMP/脚本均在 `.remediation-work/` 下隔离执行，本地 HTTP 测试仅绑 `127.0.0.1` 临时端口并已关闭。
> - **协调者裁决优先级**：各席报告保留了审查当时的独立判断，个别分级、严重性定性或局部段落之间存在互相矛盾（例如架构席一处段落称端口冲突“已妥善处理”，与其自身 P0 及真实 socket 测试相反；“台账未收官时 `--final` 返回非零”被部分报告误读为门禁本身故障）。综合裁决、独立复核结果与统一分级以 **[协调者综合评估](../architecture-and-beta-review.md)** 为准。
> - 仓库卫生规整：原文路径前缀已归一为 `<repo>`；正文中会被仓库卫生门禁误判为邮箱/家目录路径的字面样例改用等价 Markdown 转义或 `you` 占位用户名（不改变含义）；未改写任何审查结论。

---


# 架构与工程实现审查报告

- 审查仓库：`<repo>`
- 审查基线：HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`（产品代码即 `9304cc9`）
- 审查方式：只读源码核查 + AST 静态依赖/符号统计脚本 + 隔离环境动态实测（所有 HOME/USERPROFILE/AGENTPLAY_HOME/TEMP/TMP/pytest basetemp 均指向 `.remediation-work/arch-work/`，禁网 `AGENTPLAY_NO_NETWORK=1`）
- 纪律核对：未修改任何 git 跟踪文件，未执行任何 git 写操作，未安装依赖、未联网；审查结束后 `git status --short` 为空、HEAD 不变；全量 pytest 无残留子进程（测试后系统中另有一组 `--basetemp=.../pm-work/pytest-base` 的 pytest 进程属于并行 PM 审查会话，未触碰）。
- 证据标记约定：**【实测】**=亲自 Read 代码并/或运行脚本/测试确认；**【判断】**=基于代码事实的架构权衡判断；**【未验证】**=受禁网、本机平台或缺少构建工具限制未能直接验证的事项。

---

## 1. 执行摘要：架构是否“坍塌 / 溢出”？

**总体判断：架构没有坍塌，也没有系统性溢出；属于“整体分层健康、边界清晰，但存在若干局部热点（双路径语义漂移、超大聚合文件、单文件 JSON 索引规模上限、增量指纹粒度不足）与上线工程缺口”的结构。** 不需要推倒重写，不需要引入微服务、第三方存储引擎或任何运行时依赖。

量化论据（全部亲自用 AST/脚本复核）：

1. **模块规模与依赖基线健康【实测】**
   - Python `src` 64 个模块、共 22,724 行（非空行/含注释全行口径），零第三方运行时 import（AST 扫描所有 `import`/`from` 顶层根模块均属于标准库或包内模块）。`dependencies = []`（`python/pyproject.toml:27`）与代码一致。
   - 计入函数内 lazy import 的完整 import 图上，模块级强连通分量（SCC）**只有 1 个**：`builder` ↔ `_builder_claude`（`builder.py:37-42` 顶层导入，`builder.py:470` 在 `_builder_claude.py` 中函数内 lazy 导入 `MapBuilder`）。`materialize` 各子模块之间无真实模块级环（`__init__.py` 是单向 facade；之前朴素脚本把 `from .. import store` 误解析成包自引用会产生 `materialize` 假环，修正解析后环消失）。
   - 分层方向总体正确：`server.py` 只依赖 `account/discover/hook_detail/prompt_images/store`（`server.py:45-46`）；`pipeline.py` 只依赖 `builder/discover/store`（`pipeline.py:14-15`）；`_core` 内部**零**反向 import `server`/`cli`/`store`。发现的唯一反向分层依赖是基础设施 `store.py:551` 在函数内 lazy `from . import builder` 调 `builder.summary/content_hash`（无环，属局部可解耦点，P2）。
   - TS 非测试文件 73 个，import 图 **0 个 SCC**；最大文件 `sessionMapModel.ts` 1933 行、`sessionLayout.ts` 1351 行、`SidePanels.tsx` 1332 行。`core` 纯层边界由测试强制（无 React/window 依赖）。
2. **私有符号跨用存在，但不是跨层腐化【实测】**
   - AST 统计 `from X import _foo` 私有符号导入共 124 项，但高度集中在**同包拆分模块之间**的明确内部协作：`source.py` 从同目录 `_head_scan`（27 项）与 `_local_support`（15 项）导入 42 项私有辅助函数（`source.py:45-92`）；`builder.py` 从同组拆分文件 `_builder_rules`/`_builder_shell`/`_builder_outputs` 导入 19 项私有符号（`builder.py:50-100`）；`materialize/_*` 从 `_common` 共享私有写文件/摘要原语。
   - 真正跨子包边界的私有符号 from-import 很少：`account.py:37` 导入 `store._atomic_write`；map builder 系列模块间互导私有函数（同属 builder 簇）。跨模块属性式私有访问发现 1 处：`discover.py:485` 调 `builder._parse_ts`。
   - 因此，“私有函数公共化使用”在本项目中主要是 Python 包内 `_helper` 模块的常见组织方式（目录分层与符号可见性标注不一致，属命名卫生问题），**并未形成跨层深路径私有调用网**。比目录分层更值得警惕的反而不是 `_` 数量，而是下文证实的“双路径语义漂移”和“增量跳过指纹太弱”。
3. **工程测试基线扎实【实测】**
   - 在本机 Windows + venv Python 3.14 环境跑全量 pytest：`1142 passed, 1 skipped in 186.11s`（`-p no:cacheprovider`，独立 `--basetemp`）。
   - 脱敏出口统一收口在 `MapBuilder.add -> _clean_event_for_map`（`builder.py:105-137, 238`），span 属性宽字符串截断集中在 `_common.py`（`TRUNCATE = 2000`），map 文档 `content_hash` 有 14 组金标回归保护。
4. **真正的上线阻断点不在“代码结构烂”，而在：**
   - **P0-1 打包链路可能静默产出不含 viewer 的 wheel**，且本 checkout CI 无任何 wheel/sdist 构建与安装后 `/` 页面验证；`agentplay view` 遇到缺 viewer 只打一行暗色提示并照常打开浏览器进入 404 JSON 页。
   - **P0-2 增量 freshness 判定过于宽松且不含代码构建指纹**：实测 mtime 前进 0.3s（在 0.5s 容差内）或同 mtime 原地截断、以及 builder 代码变更但 `__version__` 仍为 `0.2.2` 时，全部被误判 `unchanged` 不重建，最后一次追加的会话内容可永久缺失。
   - **P0-3 公共 CI/Makefile 绑定内部整改台账 `context_gate.py check --final`**：当前 HEAD 实测直接 exit 1（T14–T17 非终态）；即使本轮清零，外部贡献者 fork/PR 也无法维护内部台账而不触发红灯。

---

## 2. 功能地图与架构映射

### 2.1 数据链路与各层职责实况

```
[磁盘/DB 源]
  ├─ 文件型 agent 原始 JSONL/JSON (~/.claude, ~/.codex, Copilot, Zed, ...)
  └─ DB/目录型 agent (OpenCode/Cursor store/Cursor composer/Kiro/Trae)
         │  materialize/（复制 DB+WAL 到临时目录、只读 SQLite 解码 → NDJSON cache）
         ▼
discover.py（Homes 表、_AGENT_HOME_FIELDS、_LS_HOME_SOURCES、materialize_all、local_source）
         │  构造 LocalSource(*_homes)
         ▼
Core 发现与解析层（_core/ingestion/coding_agent/_sources/local/）
  ├─ source.py：_build_index() 走 13 套目录 walker → detect_agent 头部嗅探 → _FileRef
  ├─ _head_scan.py / _local_support.py：头部元数据/cwd 提取、manifest 身份、去重、子代理合并
  └─ parsers/*.py：parse_<agent>() → (TraceData, list[SpanData])（Turn + tool span，input/output 截 2000 字符）
         │
         ├─ 非 Claude 路径：discover.build_map → source.get_spans_by_session → builder.build_map_from_spans
         └─ Claude Code 直读路径：discover.build_map（c.agent == "claude-code"）→ builder.build_claude_code_map
                                   → _builder_claude._read_claude_transcript（主 JSONL + subagents/*.jsonl）
         ▼
Map 构建层（MapBuilder，builder.py）
  - 共享：tool_event（classify/file_ops/tool_category/vcs_action/output_intents）、target/path_mode（relative/dirs_only/hashed）、
          finish（delay/model_switch/retry/tasks/outcome/totals/agents 聚合）、_clean_event_for_map 统一脱敏出口
         ▼
pipeline.py build_all：is_fresh 增量跳过 → SkipSession / 异常分类计数 → Store.put 写 map → 末尾 save_index
         ▼
store.py：~/.agentplay/index.json（全量 JSON 索引 + 跨进程 index.lock 三方合并）+ maps/<key>.json（原子写）+ cache/
         ▼
server.py（ThreadingHTTPServer，仅绑 127.0.0.1，连接信号量上限 32）→ viewer/（React 19 + zod，src/core 纯模型 / src/data / src/explorer）
```

### 2.2 层间耦合实况要点【实测】

- **深路径跨层引用（模块级或 lazy）**：
  - `_builder_claude.py:29` 深引 `_core.ingestion.coding_agent.claude_common`（`decode_claude_line`, `numeric_usage`）。方向是 map builder → parser 内部模块；目前无环，但使 map builder 依赖 `_core` 私有包目录布局。
  - `_builder_rules.py:85` lazy 引 `_core.pricing`（纯函数费率表，逻辑上属于基础设施，放在 `_core` 包名下导致 builder 每次 `estimate_cost_usd` 都执行一次 import 语句，虽命中 `sys.modules` 但有不必要的层路径耦合）。
  - `_builder_rules.py:650` lazy 引 `_core.ingestion.coding_agent.produced.creation_command_attributes`（PR 意图检测复用 parser 侧生产属性检测器，属合理复用，但同样深跨包）。
  - `discover.py:292, 438` lazy 深引 `_core...source.LocalSource` 与 `_core...parsers.workbuddy.content_text`；加上 `discover.py:459-488` `_claude_head_titles` 自己扫 4001 行 JSONL 计算标题和任务标签，形成 **第三处轻量 Claude 记录扫描逻辑**（前两处是 `parse_claude_code` 与 `_builder_claude`）。三处对“什么算 user turn”的过滤规则并未完全共用同一函数（标题用 `user_turn_text` 但另加 `isCompactSummary`/附件清洗规则，workbuddy 又有 `_workbuddy_turn_titles` 专用分支，`discover.py:431-456, 500-509`）。
- **`store` → `builder` 反向引用**：`store.py:551, 567, 571` 在 `_scan_maps` 中用 `builder.summary` 和 `builder.content_hash` 从 map 文档重建索引行。功能正确，但把“基础设施持久层”绑到了“map 组装层”上；把 `summary`/`content_hash`/`canonical_bytes` 下沉到纯文档工具模块（如 `_builder_document`）即可低成本解耦，无行为变化。

---

## 3. 模块耦合、私有引用与双路径专题

### 3.1 循环依赖与破环最低成本方案

唯一模块环 `builder` ↔ `_builder_claude` 耦合的具体内容是 **`MapBuilder` 这个有状态累加器的非显式协议**：
- `builder.py:37-42` 顶层从 `_builder_claude` 导入 `build_claude_code_map`、`user_turn_text`、`user_turns` 并 re-export（带 `noqa: F401`）。其中 `user_turns` 被 `prompt_images.py`（经 `builder` 命名空间或测试）使用，`build_claude_code_map` 被 `discover.py:371` 经 `builder` 调用。
- `_builder_claude.py:470` 在 `build_claude_code_map` 函数内 `from .builder import MapBuilder`，随后实例化并直接读写 `b.truncated`、`b.skipped_lines`、`b.prs_created`、`b.agents`、`b.last_agent_text`、`b.task_specs` 等内部属性，并调用 `add/tool_event/llm_event/signal/resolve_outputs/finish`（`_builder_claude.py:194-208, 226-238, 350, 428-441, 473-517`）。

**低成本消除环（S–M 工作量，不必合并两套解析器，与 LEDGER D-007 决策相容）**：
- 将 `MapBuilder` 类与 `_clean_event_for_map`（`builder.py:105-760`）原样搬入新模块 `_builder_engine.py`；`builder.py` 改为 `from ._builder_engine import MapBuilder` 并保留 `build_map_from_spans`、`content_hash`、`summary` 等（需要时继续 re-export `MapBuilder`/`build_claude_code_map` 以保持外部导入路径不变）。
- `_builder_claude.py` 顶层直接 `from ._builder_engine import MapBuilder`，删掉第 470 行 lazy import。
- 结果：`builder` → `_builder_claude` → `_builder_engine` 单向无环，`builder` 对外导入路径兼容，14 个 `content_hash` 金标测试可直接证明行为零变化。
- 优先级定位：**P2（纯结构清洁）**，不阻断 beta；若顺手与下文 `MapBuilder` 引擎共用改造一起做则成本极低。

### 3.2 Claude 双路径：哪些已共享，哪些真正重复/漂移

先纠正一个常见误判：**tool 分类、file target、`file_ops`、VCS/PR 意图、路径脱敏（`path_mode`）、`path_mode` 降级、任务窗口划分、retry/delay 派生并没有在两条路径重复实现**，而是统一走 `MapBuilder.tool_event`（`builder.py:247-372`）、`MapBuilder.target`（`builder.py:174-233`）和 `MapBuilder.finish`（`builder.py:552-638`）。真正分叉的是**“原始记录 → map 事件”的抽取阶段**（`_builder_claude.py` vs `parsers/*.py` + `build_map_from_spans`）。

| 语义维度 | Claude 直读路径 | 通用 span 路径（其余 12 个 agent） | 漂移评估 |
|---|---|---|---|
| user turn 判定与 compact 重放去重 | `user_turn_text` 逐行判定（`_builder_claude.py:56-89`），按 ts 排序但**不去重 compact 重放的旧 prompt**（`user_turns` 仅 sort，`108-120`） | `group_into_turns` + `_merge_replayed_turns` 按 `uuid` 合并重放 turn（`claude_code.py:60, 75`；`_claude_code_support.py:47-74`） | 重放场景 userTurns/task 数会不一致 |
| prompt `chars` / `promptChars` | 真实完整长度 `len(turn)`（`_builder_claude.py:291`） | 读 Turn span 的 `input.value`，已在 parser 截断到 2000 字符（如 `claude_code.py:360`、`codex.py` 对应行）→ `len(str(prompt))`（`builder.py:824`） | **实测 3000 字符 prompt：直读 `chars=3000`，span 路径 `chars=2000`**（`totals.promptChars` 同样 3000 vs 2000） |
| usage 清洗与流式去重 | `numeric_usage` 允许 float、拒绝 bool（`claude_common.py:56-64`）；同 `msg.id` **后行覆盖**（`_builder_claude.py:394-397`） | `sanitize_claude_usage` 仅保留 int、清嵌套字段（`claude_common.py:38-53`）；同 id 各分量取 **MAX**（`claude_code.py:192-201`）并处理 5m/1h cache write TTL 拆分 | 同一个 `claude_common.py` 里并存两套 usage 清洗规则，docstring 却声称防止 drift |
| 计费与 `llm` 事件粒度 | 每个 `msg.id` 一条 `llm` 事件，`estimate_cost_usd` 平铺 `cache_write` 费率（不区分 1h 2x TTL，`builder.py:443-446`），ts 取首行（`_builder_claude.py:425-440`） | 每个 Turn 聚成一条 `llm`（ZCode 等有 `llm.requests` 例外，`builder.py:837-863`），优先用 `llm.cost_events` 分请求计价（`_builder_rules.py` `_cost_from_events`） | 粒度不同属设计取舍（README:123-137 已写明 per request vs per turn），但 1h cache write 成本模型两边不一致 |
| 错误分类与 `exitCode` | `classify_tool_error` 写 `errClass` 和 `exitCode`（`_builder_claude.py:310-315`）；额外发 hook/API/refusal/interrupted 的 `kind:"error"` 事件（`247-269, 276-283, 363-371`）；dangling 工具区分 `no_result`/`truncated`（`445-457`） | 仅 `ev["err"] = status_code == "ERROR"`（`builder.py:895`），**从不写 `errClass`/`exitCode`**；`_signal_totals` 将缺失归 `"other"`（`_builder_outputs.py:519`） | **实测同一组失败 Bash 记录：直读 `errorsByClass={"exit_code":1}` 且 outcome `completed`，span 路径 `errorsByClass={"other":1}` 且 `exitCode` 缺失**；与 README:159 承诺 map 含 “error classes” 和 README:253 示例 `errClass:"exit_code"` 不符 |
| `outcome` 末尾收尾判定 | `llm` 事件在循环结束后追加（`_builder_claude.py:425-440`），携带真实 `textChars`；`classify_outcome` rule 6 靠 `textChars` 判断收尾是否有总结（`_builder_outputs.py:481-497`） | `llm` 在 Turn span 位置发射（ts 为 turn 起点，早于工具 ts），排在 `edit/exec` **之前**，且 meta 只传 `latency` 不传 `textChars`（`builder.py:846-863`），`last_text` 也从未写入（`builder.py` span 路径不设 `b.last_agent_text`） | **实测同一段“Edit 失败后 assistant 明确总结已修复”记录：直读 outcome=`completed`，span 路径 outcome=`incomplete`**；任何以 edit/exec 收尾的 span 会话都易被判 `incomplete` |
| compact 事件 | `compact_boundary` → `kind:"compaction"`，含 trigger/pre/postTokens/ms（`_builder_claude.py:218-238`） | `build_map_from_spans` 只识别 Turn 和 Turn 子级 tool span，无 compaction 映射 → `compactions` 恒 0（`builder.py:817-905`；实测 `compactions: 1` vs `0`） | 非 Claude agent 若 parser 产出 compact 信息也会在 map builder 丢失 |
| subagent 挂接 | 扫 `subagents/agent-*.jsonl`（跳过 `acompact-`），追加 `agents[]` 子项、写 `child`/`launchSeq`（`_builder_claude.py:478-535`） | `agent="main"` 硬编码（`builder.py:822,848,857,891`），`b.agents` 不追加子项 → `totals.subagents` 恒 0（`_builder_document.py:136`） | README:123-139 已明确声明非 Claude “main lane only”，属**已披露产品取舍**，非隐性 bug；但对“通用架构公平性”是已知上限 |

**维护成本判断【判断】**：新加一个 agent 走 span 路径，可以复用文件分类、路径脱敏、任务切分等核心能力，新增成本主要在 parser 和 discovery 接线（见第 5 节）。但由于 span 路径在 map 组装阶段是“信息有损的事件投影”，**改 `classify_outcome`、改 `errClass` 分类规则或改 cost 模型时，改一处会静默漏另一处**。例如 README:159 的 error classes 契约对非 Claude 用户实际上退化成了 `other`。

**最小收敛建议（不建议整体合并两套 Claude 解析器）**：
1. 在 span 属性层补齐非文本元数据：parser 侧把已算出的 `errClass`/`exitCode`（或保留原始结果头供 `classify_tool_error`）、`prompt.chars`（未截断 prompt 长度）、`llm.text_chars`、`compaction` 摘要写进 span attributes（仅数值/枚举，不违反脱敏契约）。
2. `build_map_from_spans` 消费这些属性（缺省时回退现有逻辑），并把 `llm` 事件时间戳/排序对齐到调用结束位置或修正 `classify_outcome` rule 6 对 span 投影的假设；统一用 `claude_common` 的一个数值清洗入口（参数控制是否严格 int）。
3. 增加“同一份 Claude fixture 分别走两条路径”的语义差分测试，不断言字节相同，只约束 `userTurns/promptChars/compactions`、无文本收尾时 `outcome`、`errorsByClass` 分布不静默背离。

---

## 4. 巨型模块与超长函数剖析

### 4.1 `source.py`（1534 行，`LocalSource` 27 个方法共约 1343 行）【实测】

T11 之后它**已经不是典型的未拆上帝类**：manifest 读取已下沉 `_local_support._load_manifest_identity`（`source.py:184-188`），头部扫描在 `_head_scan.py`（639 行），索引/manifest/去重原语在 `_local_support.py`（701 行），缓存也只有 2 个槽位的 `get_spans_by_session` memo（`source.py:1371-1396`）。剩余体量分布精确如下：

| 代码段 | 行范围 / 行数 | 职责 |
|---|---|---|
| `__init__` + 发现统计 + `_safe_index` | `160-254`（约 95 行） | home 属性赋值、manifest 加载、`_discovery_stats` 聚合计数 |
| `_build_index` | `255-498`（244 行） | 13 段手写 walker 循环（含 CC 跨 home owner 冲突比较、ZCode full/slim 两遍、Antigravity glob 特例） |
| `_head_and_size` + `_detect_expected_agent` | `500-583`（84 行） | 已抽好的读前预检/读头骨架与嗅探结果记账（高内聚复用，设计良好） |
| 13 个 `_index_<agent>_file` | `585-1327`（约 743 行，单个 35–100 行） | 各格式 session_id 提取、mtime、cwd/project_name 解析、子代理排除门 |
| `discover_sessions` / `get_spans_by_session` / `_parse_spans` / refs 访问器 | `1329-1531`（约 203 行） | session 级读取、2 槽 deepcopy 缓存、`_preflight_transcript_size`、`parsers` 字典分派 |

评估：**内聚度中等偏高（全部围绕“本地目录 → session 索引 → span”一件事），但 `_build_index` 与 13 个 indexer 的平行手写模板过多**。
- 明显小瑕疵：`_parse_spans` 在每次解析会话时都重建 14 项 `parsers` 字典（`source.py:1469-1483`），应提为模块级常量；`get_agent_type` 返回注解是 `str | None`，实际返回 `ref.agent`（`AgentType` StrEnum 实例，行为兼容）。
- 是否上线前拆：**【判断】不值得在上线前做大规模搬家**（纯搬移不改行为，风险/收益比一般）；但**应当先为扩展断点补守卫**（第 5 节 P1）。
- GA 后/有空时拆分（P2，M）：把 13 个 `_index_*_file` 移入 `_indexers.py`，把 `_build_index` 中 9 个纯 `_rglob_homes` + `_safe_index` + `_index_put` 的重复循环收成一张 `(home_attr, walk_agent, indexer, glob_patterns)` 表，CC/WorkBuddy（`projects/` 子树）与 ZCode（full/slim 两遍）保留专用 walker，`_build_index` 可从 244 行缩到约 80 行，`source.py` 降到约 800–900 行。`parsers` 字典提为模块级 `_PARSER_BY_AGENT` 可现在就顺手做（S）。

### 4.2 `sessionMapModel.ts`（1933 行）【实测】

从导出符号与分节注释看（`viewer/src/core/sessionMapModel.ts`），包含约 8 个主题块：
- 类型与 signal/tool category/outcome 词表及 label 映射（约 `1-394`）
- `buildTree`（`395` 起）与径向树几何布局 `layoutTree`（`598` 起，至约 `671`）
- 播放头 `nodeRefsFor`/`stateAt`/`createStateWalker`/`findNext` 等（`672-940`）
- 前缀成本/计数索引 `buildCountersIndex`/`countersAtIndex`（`941-1077`）
- `reviewMetrics`/`fileCoverage`（`1078-1224`）
- 派生 scope/lens 文档：`recomputeTotals`、`classifyOutcomeEvents`、`buildSeqRemap`、`deriveLensDoc`（`1225-1728`）
- 格式化 `fmtTok/fmtUsd/...` 与 `describeEvent`（`1729-1933`）

判断：它是**纯函数/常量集合**，无 React/DOM/window 副作用（T09 有 AST 边界测试 `coreBoundary.test.ts` 守卫），不是状态缠绕的上帝对象。但其中有两处真实的职责杂糅：
1. 径向几何布局 `layoutTree`（与 `sessionLayout.ts` 的几何职责相邻）和纯字符串格式化函数混在数据模型文件里；
2. `recomputeTotals`/`classifyOutcomeEvents`/`deriveLensDoc` 是 **Python `MapBuilder` totals/outcome 的 TypeScript 重实现**（用于浏览器端 agent lens 即时派生而不回源重算）。这属于跨语言语义重复，T09 已修过 `recomputeTotals`/`seq` 对齐并加测试，但后续 Python 端每改一条 outcome/totals 规则都必须手动同步 TS（无自动跨语言差分保证 totals 公式恒等——现有 schema 差分测的是 schema 形状而非公式数值等价）。
- 上线前建议：**不拆文件、不改行为**（P2 留 GA 后按现有注释段拆 `treeModel.ts`/`lensTotals.ts`/`eventFormat.ts` 纯移动即可）。跨语言公式同步风险列入 P1 观察项（先加 5–10 组固定 fixture 的 Python totals/outcome 期望 JSON 由 Vitest 对 `recomputeTotals`/`classifyOutcomeEvents` 做数值差分，S–M，零运行时依赖）。

### 4.3 `SidePanels.tsx`（1332 行）【实测】

仅导出 `SidePanels` 和 `InsightsPanel` 两个 `memo` 组件（`SidePanels.tsx:1331-1332`），内部是 `SidePanelsImpl`（160 起）、`InsightsPanelImpl`（274 起）及 17 个内部卡片子组件（`TaskCard` 315、`UniqueEntitiesCard` 447、`TaskDetail` 547、`SessionSummary` 599、`ProducedList` 643、`ModelsCard` 723、`CountersCard` 779、`SignalsCard` 830、`EventCard` 936、`FeedCard` 1004、`CategoriesCard` 1110、`AgentsCard` 1168、`ReviewCard` 1237 等），每个组件 40–110 行。
判断：**主题高度内聚**（右侧 Details/Insights 侧栏的全部卡片），共享本地小组件与过滤状态，不是跨域上帝文件。LEDGER D-008“文件长度本身不作为重构目标”的判断在这里成立。上线前不拆；GA 后若嫌编辑冲突，可按 tab 拆 `DetailsPanels.tsx`/`InsightsPanels.tsx`（P2，S–M）。

### 4.4 其他超长函数【实测】

全 src AST 统计函数长度 ≥100 行共 32 个。前几位：`_group_into_turns` 508 行（`parsers/codex.py:308`）、`parse_claude_code` 479 行（`parsers/claude_code.py:42`）、`parse_copilot` 406 行（`parsers/copilot.py:124`）、`parse_cursor_store` 310 行（`parsers/cursor_store.py:120`）、`_read_claude_transcript` 281 行（`_builder_claude.py:177`）、`_build_index` 244 行（`source.py:255`）、`detect_agent` 173 行（`parsers/base.py:35`）。
这些基本是“单文件状态机/格式分支分派器”，与同格式强绑定，拆分收益主要是局部可读性，不是消除架构耦合。上线前均不建议重写；`_read_claude_transcript` 若只做破环移动类不需要动它。

---

## 5. 扩展机制（新增 agent）断点与静默失败点核查

对照 `CONTRIBUTING.md:37-53` 的 6 步，实际新增一个 agent 需要手改的真实位置远多于 6 步文字表面：

### 5.1 真实手改清单【实测】

1. parser 文件：`parsers/<agent>.py` 暴露 `parse_<agent>`。
2. `parsers/base.py:14-32` `AgentType` 枚举值；`base.py:35-207` `detect_agent` 加嗅探分支（**顺序敏感**）。
3. `parsers/__init__.py:36-80` import 并加 `__all__`。
4. `source.py`：
   - 顶部 parser import 列表（`25-42`）；
   - `_LOCAL_HOME_ATTRS`（`110-124`）；
   - `__init__` 显式 `*_homes` 参数（`160-175`）；
   - `_build_index` walker 循环与 `self._index_<agent>_file` 方法（`255-1327`）；
   - `_parse_spans` 内联 `parsers` 字典（`1469-1483`）。
5. `discover.py`：
   - `Homes` 字段（`185-197`）、`Homes.default()` 默认路径与 `AGENTPLAY_<AGENT>_HOMES` env（`200-216`）；
   - `_AGENT_HOME_FIELDS`（`55-69`）、`_LS_HOME_SOURCES`（`73-87`）。
6. 若 DB 型 agent，还需手改 **CONTRIBUTING 未列出的三处**：
   - `materialize/<agent>.py` + `materialize/__init__.py` 导出 finder（文档已写）；
   - **`discover.materialize_all` 的硬编码 `if "opencode" ... if "kiro" ...` 任务列表**（`discover.py:242-263`）——文档完全没提；
   - **`discover._cache_dirs` 的硬编码分支**（`discover.py:275-287`，未命中时静默 `return []`）——文档完全没提；
   - `materialize/_common.py:81-89` `AgentKind` 枚举。
7. 特殊构建/标题路径（非必需但有坑）：`discover.build_map` 若需直读 JSONL 要像 Claude 一样硬编码 `c.agent == ...`（`discover.py:370`）；`local_titles` 特殊标题逻辑（`discover.py:500-509`）。
8. 文档：README 两张表（agent 表 `README.md:123-137`、env 表 `README.md:300-315`）、`discover.py` 文件头表（`discover.py:5-25`）、`parsers/__init__.py` docstring（`6-26`）。均无测试核对。

### 5.2 现有守卫到底覆盖到哪、漏掉哪【实测】

`test_agent_home_tables_cover_all_homes_fields_and_local_source_params`（`python/tests/test_remediation_t11b_structure.py:182` 起）只断言：
- `Homes` dataclass 字段集 == `_AGENT_HOME_FIELDS` 字段集；label 集 == `AGENTS`；
- `LocalSource.__init__` 参数中 `*_homes` 集 == `_LOCAL_HOME_ATTRS` == `_LS_HOME_SOURCES` 第 0 列 kwarg 集。

**未覆盖且会静默不工作的漏改场景**（按危险度排序）：

| 漏改位置 | 运行时表现 | 测试是否变红 |
|---|---|---|
| `_LS_HOME_SOURCES` 某行第 3 列 `raw_attr` 写错（如复制上一行忘了改，指向 `"codex"`） | 守卫只看第 0 列 kwarg，照样 PASS；新 agent 拿到别的 agent 目录或空列表，`detect_agent` 判为 `different_agent`，**静默 0 会话且无 warning**（`source.py:580-582` 只记数） | 不变红 |
| `_build_index` 漏加 walker 循环（其他表都加齐） | 守卫全过；`Homes.present()` 显示该 agent 存在（`discover.py:218-225` 只看目录存在），`agentplay agents` 也打 `●`，但 `LocalSource` 从不扫该目录 → `found` 里 0 条，无任何 skip 计数 | 不变红 |
| DB 型 agent 漏改 `materialize_all` 或 `_cache_dirs`（CONTRIBUTING 没要求改） | `_cache_dirs` 返回 `[]` 或缓存目录从未被填充 → `local_source` 喂空目录，0 会话、0 报错、0 skip | 不变红（除非新写的专属 fixture 测试覆盖全 pipeline，但单测 parser 不会红） |
| `_parse_spans` 内联 `parsers` 字典漏加新 `AgentType` | 能索引出 `found`；`_parse_spans` 打 `logger.debug("No parser for agent type: %s")` 返回 `[]`（`source.py:1490-1493`）→ `discover.build_map` 抛 `SkipSession("no_spans")`（`discover.py:374-376`）→ CLI 把 `no_spans` 翻译成 **`"no messages"`**（`cli.py:160`） | 不变红；用户看到的是误导性的“没有消息”而非“未接 parser” |
| `detect_agent` 新规则放在旧宽泛规则之后 | 例如新 agent 记录也是 `type:"message"` + 顶层 `role`（`base.py:111` WorkBuddy 分支先命中）或 `type:"user"`+`sessionId`（`base.py:178` Claude 分支先命中）→ 返回旧 `AgentType`，被 `_detect_expected_agent` 判 `different_agent` 静默排除 | parser 单测直接喂 `parse_<agent>` 不经过 `detect_agent` 就不会红！ |
| `parsers/__init__.py` 漏导出但 `source.py` 改了 import | 模块导入即 `ImportError`（**响亮失败，非静默**）；若 `source.py` 也没改则索引仍走旧分派 → 按上面规则静默失败 | 前者立刻红，后者看 walker 是否接上 |
| README 表 / env 表 / docstring 未更新 | 功能可用，用户不知道 env 变量名 | 不变红 |

补充：`discover.materialize_all` 对 decoding 失败捕获宽 `except Exception` 只打一条 `logger.warning("could not decode %s sessions: %s", agent, exc)`（`discover.py:264-271`），且把 `n=0` 计入 `report.decoded`（`pipeline.py:176`），失败与“该 agent 本来就没会话”在 `decoded` 计数上无法区分。

### 5.3 最小加固方案（P1，S–M，零新依赖）

1. 把 `materialize_all` 与 `_cache_dirs` 改为同一张声明式表驱动（例如 `_MATERIALIZE_SOURCES = (("opencode", "opencode_homes", finder, cache_subdir), ...)`），消除 `if` 梯子与 `_cache_dirs` 静默 `return []`；同步更新 CONTRIBUTING step 4。
2. 把 `_parse_spans` 的 `parsers` 提为模块级 `_PARSER_BY_AGENT`，补一条纯静态/运行时守卫测试：
   - `_LS_HOME_SOURCES` 所有非 None `raw_attr` 属于 `Homes` 字段且互不重复；
   - `_PARSER_BY_AGENT` 键覆盖 `AgentType`（或显式声明免 span parser 例外集）；
   - AST 断言 `_build_index` 源码中每个 `_LOCAL_HOME_ATTRS` 属性名都至少出现一次 `self.<attr>` 读取；
   - `use_cache=True` 的行在 `_MATERIALIZE_SOURCES` 和缓存目录表中都有对应行。
3. 为 `detect_agent` 加“全 fixture 交叉嗅探”参数化测试：每个已入库 parser fixture 喂 `detect_agent` 必须返回自己的 `AgentType`（Zed/Copilot `.json` 等文档声明不支持的格式例外列出），新加 agent 若规则被旧规则截胡立即测试变红。
4. `no_spans` 与“parser 未注册”拆开错误原因：`_parse_spans` 找不到 parser 时打 warning 并返回特殊原因（或抛 `SkipSession("no_parser")`），`_SKIP_LABELS` 加 `"no_parser": "parser not registered"`，不再统一显示 `no messages`。

---

## 6. 核心流程工程风险（含动态实测）

### 6.1 增量构建判定：源码 mtime 浮点容差 + 仅版本号指纹【P0，实测确认】

调用链：`pipeline.build_all`（`pipeline.py:198`）→ `store.is_fresh(c.session_id, c.mtime, built_with=__version__, path_mode=effective_mode)`（`store.py:659-681`）。
`is_fresh` 条件只有四项：`imported` 恒 True、`abs(built_mtime - source_mtime) <= 0.5`、`row["builtWith"] == __version__`、`pathMode` 相等、map 文件存在。**不校验源 size，也不校验 builder/parser/redaction 代码指纹或 map schema/build 修订号**；`pipeline._row` 把 `sourceMtime` 存为发现时的 `cand.mtime` 浮点秒（`pipeline.py:74`）、`builtWith` 存 `__version__`（`pipeline.py:76`）。

在隔离临时目录用合成 Claude JSONL 跑真实 `pipeline.build_all`（结果存于 `arch-work/runtime_results.json`）：

| 场景 | 实测结果 | 后果 |
|---|---|---|
| 首次 build 后追加一条 user 记录，mtime 设为原值 `+0.3s` | `built=0, unchanged=1` | 新追加内容不进入 map |
| 原地截断转录内容、保持 mtime 不变 | `built=0, unchanged=1`，存量 map `userTurns` 保持旧值 | 转录被重写/截断后展示陈旧 map |
| 改变 map 生成行为（monkeypatch `build_claude_code_map`）但保持包版本 `0.2.2` 不变 | `built=0, unchanged=1` | **同版本代码升级（editable/git 安装、beta 期间反复覆盖安装未 bump 版本）不会重建旧 map**，脱敏修复也无法到达存量 map（直接违背 `store.py:673-675` 注释承诺） |
| mtime 回拨 50s | `built=1`（`abs` 判断触发重建） | 回拨能触发重建（这点是健康的） |

为什么这在真实 beta 场景高发：agent 正在活跃写 transcript 时，`build` 发现文件 mtime=T 并读完构建，构建耗时或扫描间隙内 agent 在 T+0.2s 写入最后一条 assistant 总结。下一轮扫描 mtime 变成 T+0.2，落在 0.5s 容差内被永久判 unchanged——直到该文件再发生一次距离原 stored mtime >0.5s 的写入；**如果这恰好是会话最后一笔写入，末尾内容永久丢失**（非 Claude 用 ms 精度 pin 的 OpenCode cache mtime 同理，`is_fresh` 实测前进 200ms 返回 `True`）。

`--path-mode` 检查本身是到位的（`effective_mode` 处理 `hashed` 无 key 回退 `dirs_only`，`pipeline.py:175` 与 `store.py:679` 对齐，且已有测试覆盖），**不要因为 path_mode 误判而误报——path_mode 没问题，问题在 mtime 容差与代码指纹**。

最小修复（P0，S–M）：
- index row 新增 `sourceMtimeNs`（整数 `st_mtime_ns`，老行缺字段时回退旧逻辑一次）和 `sourceSize`（源文件大小），`is_fresh` 要求整数 `mtime_ns` 与 size 完全相等（Claude 家族 mtime 用主+子最大 mtime 或子文件 max `mtime_ns`），去掉 0.5s 浮点容差。
- 新增显式 `BUILD_REVISION`（整数字符串或规则代码 hash，放在 `builder.py` 或 `pipeline.py`，脱敏/builder/parser 规则变更时递增；比运行时扫描源文件 hash 更简单可控）写入 row 并纳入 `is_fresh` 比较，替代仅靠发布版本号。CI/测试用“改 BUILD_REVISION 触发重建”单测验证。

### 6.2 materialize 缓存生命周期与并发【实测】

- 缓存位置与键：`store.root()/cache/<agent>/<home_label>/...`（`_common.py:72-78, 110-111`）；`home_label` 由 home 目录名 + parent 路径 blake2s 3 字节摘要组成（home 直接位于用户家目录下时不带摘要）。换挂载点/改 `AGENTPLAY_*_HOMES` 父路径会生成新目录，**旧缓存目录永不清理**。
- 源 DB 更新失效机制分两类：
  - Trae：按 `.stamp` 记录主库+WAL 的 `st_mtime_ns:st_size`（`_trae.py:255-270`），warm cache 命中跳过解码并清理 `cached - expected` 孤儿文件（`_trae.py:279-291`），冷重算后写新 stamp 覆盖文件清单，下一轮 warm 清理剩余孤儿，**具备最终自清理能力**。
  - OpenCode：**没有 stamp 短路，也没有孤儿删除**。每次 `materialize_all` 都把整个 `opencode.db`（含 `-wal/-shm`）复制到临时目录（`_opencode.py:115-126`），然后对所有 session 逐个查询全部 messages/parts 在内存拼完整 NDJSON bytes（`_opencode.py:77-94, 141-157`），再按 blake2b digest 比较决定是否重写文件（`177-204`）。这带来两个后果：
    1. **DB 中已删除的 session 对应的缓存 NDJSON 与 `.digest` 永久残留**，且 `_cache_dirs` 把缓存目录喂给 `LocalSource` 全目录 rglob（`source.py:322`），残留会话会继续出现在 `list` 和 viewer 里，和“数据库当前真实会话集”不一致（用户只能按 README:173 手动删 `~/.agentplay/cache/`）。
    2. **每轮扫描的 materialize 成本是 O(全库大小)**（磁盘复制 + 全量 JSON 序列化），并未因 NDJSON 已 warm 而省掉解码与内存分配；session 数几千时每次 `agentplay view`/`build` 都有明显 IO/CPU 税（Kiro/Cursor store/Cursor composer 同样未实现孤儿文件清理——grep 全 materialize 目录，非 `.tmp` 的 `unlink` 仅出现在 `_trae.py` 和 `_common.py` 的失败清理中）。
  - mtime pin 细节（好的设计）：`_pin_cache_mtime`（`_common.py:246-289`）把缓存 mtime 对齐源 `time_updated` 并校验 utime 生效，避免重写缓存把 mtime 刷成“当前时间”导致每次重扫。但正因为它 pin 的是源 `time_updated`（毫秒级浮点），恰好放大了 6.1 的 0.5s 容差 bug。
- 并发：无跨进程 materialize 锁，两进程同时解码同一 DB 会重复复制和计算，但所有写盘都走 `_new_tmp_file`（`mkstemp` 同目录唯一临时文件）+ `os.replace`（`_common.py:138-155, 170-189`），无撕裂文件。Trae 两进程拿不同版本 DB 快照交叉写 stamp 时，慢的旧快照后写会短暂把 stamp/缓存回退到旧版本，下一轮因 stamp 与当前 DB 不一致触发重解码自愈（有界抖动，非永久脏数据）。优先级：孤儿清理 + stamp 短路（P1，M），跨进程单飞锁 P2（S，用 `store` 同款 advisory lock 文件按 home 加锁即可，不要引入新依赖）。

### 6.3 字节上限不一致（512 MiB vs 1 GiB）完整调用后果【实测】

- 两个常量：`discover.py:94` `MAX_SOURCE_BYTES = 512 MiB`（`discover.py:368-369` 抛 `SkipSession("too_large")`），与 `_sources/_base.py:13` `MAX_SESSION_BYTES = 1 GiB`（`source.py:1399-1406` 读前预检 + `_local_support.py` 子代理合并预检 + `source.py:1460-1464` 读后总量检查）。
- **512 MiB–1 GiB 文件在 `view`/`build` 中的真实路径**：
  1. 索引阶段 `_head_and_size`（`source.py:500-542`）只检查 `size == 0` 和头部字节，不查 `MAX_SOURCE_BYTES`，所以该文件**能进入索引并成为 `Candidate`**，计入 `report.found`。
  2. `build_all` 先查 `is_fresh`（若此前从未建过或源 mtime 正常变化，不 fresh），调 `discover.build_map` → `source_bytes(c)`（主文件 + Claude 子代理 jsonl 大小总和，`discover.py:340-350`）> 512 MiB → 抛 `SkipSession("too_large")` → `pipeline.py:205-207` 执行 `report.skip("too_large")`。
  3. CLI 输出：`cmd_build` 打印 `Built X new, Y unchanged, N skipped (N too large)`（`cli.py:218-229`，label 来自 `_SKIP_LABELS["too_large"] = "too large"`，`cli.py:161`）；`--json` 含 `skip_reasons.too_large`；`view` 后台扫描也在 stderr 打 `N skipped (N too large)`（`cli.py:252-255`）。
  4. **用户能看到“too large”这一类数量，但看不到被跳过的是哪个会话/文件**（`_record_discovery` 明确只存聚合计数不存路径，`source.py:209-226`；`build_map` 抛 `SkipSession` 时也没有 warning 日志）。于是用户面对“某个会话在 viewer 里找不到”，只能知道有 N 个太大，无法把两者对上（只能 `-v`？也没用，因为 `too_large` 路径根本没写 log）。
  5. 另一个细节：如果某会话先前 100 MiB 时已经建过 map，后来长大到 600 MiB，pipeline 因 `too_large` 跳过它但**不会删除或标记旧 map**，server 继续展示旧的小 map 且列表行看起来正常（无 stale/oversize 徽标）。
- 1 GiB 层在 pipeline 里基本是**不可达死兜底**：`build_map` 的 512 MiB 前置检查更严且先于 `LocalSource.get_spans_by_session` 执行；materialize NDJSON 也一样过 `discover.build_map` 的 512 MiB 检查（DB 解码阶段本身没有输出字节上限，超大 session 会先全量进内存解码落盘，之后才被 512 MiB 跳过）。万一通过直接 API 调用 `get_spans_by_session` 触发 `OversizedSessionError`，它继承普通 `Exception` 而非 `SkipSession`，在 `pipeline.py:208` 会被计入 **`failed`（失败）而不是 `skipped`（超限跳过）**，归类不一致。

最小修复（P1，S）：统一从 `_base.py`（或单一配置常量）导出同一个 512 MiB 上限给 `LocalSource` 预检与 `discover.build_map` 共用；`pipeline.build_all` 显式 `except OversizedSessionError` 归入 `report.skip("too_large")`；在 `too_large` 分支加一条 `logger.warning`（仅在 `-v`/非默认安静级别可控，或只打 `session_id` 与 MB 数——session_id 对本地用户定位已经足够且不含文件内容），在 index row 记录 `skippedTooLarge` 或旧 map 的 stale 状态供本地列表提示（不进 map 文档）。

### 6.4 大文件内存与 server 响应【实测】

- 合成 9,131,475 字节（约 8.7 MiB）的 Claude JSONL（10,500 个 tool_use + tool_result，外加 user/assistant 记录）跑 `build_claude_code_map`：
  - 触发 `MAX_EVENTS = 20_000`（`_builder_rules.py`）截断，`session.truncated=True`，实际输出 20,000 事件；
  - `tracemalloc` 峰值 **28.1 MiB**（Python 分配追踪口径，不含 C 分配器全部碎片，真实 RSS 增量估计为数十 MB 量级——【判断】估算值）；
  - canonical JSON 大小 **3.33 MiB**；构建耗时在 tracemalloc 开启下 12.6s（正常不开 tracemalloc 的 benchmark 基线 600 turn 仅约 0.16–0.17s，故不应拿 12.6s 当性能退化结论）。
  - 截断保护是有效的：`_read_claude_transcript` 在 `b.truncated` 时提前停止主循环（`_builder_claude.py:194-199`），只在截断且有 pending 工具时再做一次线性 `_tool_result_ids` 扫描（`445`）区分 `truncated`/`no_result`（T08 已把这里改成正则线性扫描，O(n) 无病态复杂度）。
- server 侧：
  - `/api/map` 限制 `session_id` 最多 20 个且只返回 URL 元信息（`server.py:665-683`），不会批量回传 map 文档（docstring 里“`GET /api/map` one entry per session_id”与代码一致，任务描述里“`/api/map` batch 返回大响应”的担心经核实**不成立**，真正返回大文档的是 `/api/map-doc`）。
  - `/api/map-doc`（`server.py:685-740`）：每次未命中缓存时 `store.get` 读完整 JSON 文件并反序列化为 dict，`_with_task_titles` 后 `json.dumps` 生成完整 bytes 并做 sha256 ETag；服务端 `_map_doc_cache` 用 `OrderedDict` 上限 **32 条**（`722-723`），只缓存序列化后的 bytes（不缓存 dict）。按单个最大约 3.3 MiB 估算，32 条满缓存序列化字节约 **106 MiB**（再加 `store.get` 当次临时 dict，峰值增加单文档内存）——有界、可控，不构成 OOM 阻断。
  - 不支持 gzip `Content-Encoding`（本地 loopback 带宽廉价，可不优化）；客户端带 `If-None-Match` 且命中服务端缓存时可走 304（`726-730`）；若缓存已逐出但客户端持旧 ETag，仍会先读盘序列化再回 304（CPU 小浪费，非正确性问题）。
  - `/api/sessions` 有 `MAX_PAGE = 200` 上限（`server.py:50, 635`），但 `_rows()` 每次请求都对 `self.store.rows()`（全量排序 `store.py:759`）重新过滤（`server.py:620-652`），几千会话量级下为毫秒级纯内存排序，可接受。

### 6.5 存储与并发架构天花板【实测 + 代码核查】

- `index.json` 单文件全量读写：
  - 索引行含 `taskTitles`（每个 Turn 一个最多 60 字符的标签，`discover.py:391, 526`）以及 `prs`（最多 20 条，`builder.py:974-977`）、`models`/`repos` 等，单行体积不小。
  - 实测构造 5,000 个带 80 条 `taskTitles` 的模拟行：序列化后 `index.json` = **18.64 MiB**（2000 行为 7.4 MiB）。
  - `save_index(merge=True)`（`store.py:612-657`）在持有 `_PROCESS_INDEX_LOCK` + 跨进程 `_exclusive_index_lock`（`622`）期间执行：读盘 `index.json` 全量 `json.loads`（`625`）、逐行字段级三方合并（`628-650`）、全量 `json.dumps` + `_atomic_write`（`653-654`）、**再 `copy.deepcopy(index)` 一份全量快照**（`655`）。实测 5000 行、仅改 50 行的增量场景单次 `save_index` 耗时 **1.06s**（2000 行为 0.23s），这 1 秒全程持跨进程文件锁。
  - 冷加载 `Store.index`（首次访问 `.index`）实测 5,000 行耗时 **1.92s**：期间 `_base_snapshot = copy.deepcopy(sessions)`（`store.py:279`）和 `before = copy.deepcopy(index)`（`285`）做了两次全量深拷贝，加上 `_reconcile_orphans` 的 `maps/*.json` `glob` 与排序（`364-388, 426-428`）。之后 `server.py` 每次 `/api` 请求只做一次 `stat` 检查 `_index_stamp`（`store.py:592-610`，`server.py:519-520`），热路径不重读，设计合理。
  - 复杂度结论：几千会话（README 举例 412 会话乃至重度 2,000–5,000 会话）**能正常工作，不需要换 SQLite**；但锁内全量写 + 双深拷贝意味着索引膨胀到 10,000–20,000 会话或长 taskTitles 会话极多时，每次保存接近秒级持锁。最小优化（P1/P2，S）：冷加载用一次深拷贝 + 浅拷贝列表比较代替两次深拷贝（`before` 只需记录修复前后的键集合/被改行快照）；给 `taskTitles` 设每会话条数或总字符预算；把 `summary`/`content_hash` 从 `builder` 解耦到纯文档函数。不建议在 GA 前把存储迁到 SQLite。
- `build_all` 只在循环结束后 `save_index` 一次的持久化窗口【实测】：
  - `store.put` 在循环中逐个原子写 `maps/<key>.json` 并只改内存 `index`（`store.py:717-730`），`pipeline.py:228-233` 直到全部会话处理完才 `save_index()`。
  - 若中途进程崩溃、断电或用户按 Ctrl+C（`main` 捕获 `KeyboardInterrupt` 直接返回 130，`cli.py:728-729`；`view` 的后台扫描线程是 `daemon=True`，`cli.py:278` 进程退出即被丢弃），已写入的数百/数千个 map 在 `index.json` 中尚无行。
  - 下次任意命令加载 `Store.index` 时 `_reconcile_orphans`（`store.py:364-424`）能找回孤儿 map（不会丢文件，值得肯定），但 `_scan_maps` 重建的行壳（`store.py:566-573`）**不含 `sourceMtime`、`builtWith`、`pathMode`、`taskTitles`**（`sessionTitle` 也置 None）。结果：标题丢失，且下次 `build_all` 因 `is_fresh` 缺 `sourceMtime`/`builtWith` 把这些会话**全部判定不 fresh 重新解析重建一遍**。`reindex` 命令有从旧行继承 `INDEX_ONLY_FIELDS` 的逻辑（`store.py:510-515`），但孤儿行恰恰是没有旧行的情况。
  - 最小修复（P1，S）：`build_all` 循环内每 N 个（如 50）或每 30 秒批量 `save_index()` 一次（保持末尾最终一次 `save_index` 语义），中断后最多损失一小批索引更新。
- 多进程同时 `agentplay view` 与后台 `build` 竞争窗口：
  - 端口冲突：`serve()` 捕获 `errno.EADDRINUSE` 回退到 `port=0` 随机空闲端口（`server.py:815-820`），`cmd_view` stderr 打印 `Port ... is busy; using ... instead` 并输出真实 URL（`cli.py:266-275`），**同端口冲突已妥善处理，不会启动失败**。只有非 `EADDRINUSE` 错误（如 `EACCES`）才上抛并由 `main` 干净打印退出 1。
  - 数据竞争：`save_index` 跨进程锁内三方合并（T03 修复，且台账记录 16 进程压测通过，本次复核合并逻辑按 `base` 差异字段合入最新 disk，行壳 `_scan_only` 只补缺，`store.py:624-651`）能防止丢行。残余窗口有两处：
    1. **重复构建无单飞去重**：两个 `view` 进程同时启动各自 daemon `build_all`，同时 materialize 同一批 DB、同时解析同一批大 transcript、写同一 map 文件（原子替换不会撕裂，但 CPU/IO 成本翻倍）；窗口内没有 per-session 跨进程构建锁。
    2. **`put` 写 map 与 `save_index` 写索引分离导致的短暂交叉不一致**：进程 A（源 mtime=150）与进程 B（源 mtime=200）并发，若执行顺序为 A `put` map(150) → B `put` map(200) → B `save_index` → A `save_index`（A 相对其 base 修改了 `sourceMtime`/`updatedAt`，字段合并后 `sourceMtime` 变回 150），会出现 **map 文件是 B 的 200 版本内容、index 行却写回 A 的 150 摘要/mtime**。因为源当前 mtime 是 200，下一次 `build` 比较 row `sourceMtime=150` 差值 >0.5 会触发一次重建自愈，不会永久损坏，但在下一次 build 之前 viewer 行的 `calls/cost` 摘要与打开的 map 可能短暂不同步。
    - 评估（P2，S）：对本地只读 viewer 属低概率短暂不一致 + 下轮自愈；如需加固，可在 `Store.put` 写 map 前读盘 row 比较 `sourceMtime`（若盘上行已更新且更新鲜则放弃本次旧写入），或把单个会话的 map 写 + 行更新放进一个小锁区。上线前不阻塞。

---

## 7. 上线测试前工程差距清单（CI、打包、依赖、可观测性与 P0/P1/P2 分级）

### 7.1 CI/CD 矩阵与打包完整性核查（证据汇总）

- **CI 矩阵【实测 `ci.yml`】**：
  - Ubuntu 全量 job（`ci.yml:16-94`）：`uv sync --frozen --extra dev`（未固定 Python 小版本，依赖 runner 默认解析），跑 ruff、coverage 门禁、benchmark、viewer typecheck/coverage/node helpers、`build:bundled` + `diff -r`、真实 Chromium E2E、check_clean、context_gate `--final` 和 `agentplay --version`（`:91-93`，在 editable 环境中跑，未构建或安装任何 wheel）。
  - Windows job（`ci.yml:95-123`）：仅 ruff、pytest、check_clean、context_gate。**没有 Node/pnpm 安装、没有 viewer typecheck/vitest、没有 `test:node-helpers`、没有 viewer build/bundled 同步检查，也没有 E2E**。
  - 3.11 floor job（`ci.yml:125-149`）：Ubuntu + Python 3.11 仅 pytest。
  - **完全没有 macOS job**，也没有 3.12/3.13/3.14 显式矩阵（`pyproject.toml:20-24` classifiers 却声明支持 3.11/3.12/3.13/3.14；`discover.py:121-146, 157-164, 171-176` 与 materialize 多处 macOS `Library/Application Support` 路径分支从未在真实 macOS CI 上执行）。README 末段也自认 Windows viewer/E2E 只在源码安装手工跑过。
  - `release.yml` 在此 checkout 不存在（`.github/workflows/` 只有 `ci.yml`，已用 `git ls-files` 验证）。`docs/RELEASING.md:3-7` 明确说明它位于上游 `Entelligence-AI/agentplay` 仓库——因此“上游 release.yml 是否真的先 `build:bundled` 再打包并 smoke wheel”在本仓库**【未验证】**；而本 checkout 的 `ci.yml` 本身确实没有任何打包验证。
- **打包完整性风险【实测代码与 git 跟踪状态；hatch 构建未本机执行——venv 未装 hatchling/build 且禁网】**：
  - `git ls-files python/src/agentplay/viewer` 结果为 **0 个文件**（`.gitignore` 明确忽略 `python/src/agentplay/viewer/`）。
  - `pyproject.toml:41-43` wheel 配置 `packages = ["src/agentplay"]` 加 `artifacts = ["src/agentplay/viewer/**"]`。按 hatchling 语义，`artifacts` 只是豁免 `.gitignore` 排除并声明额外匹配文件的 glob，**目录不存在时不会报错也不会生成 viewer**【高置信配置推断，未本机跑 hatchling 验证，列为此前提下的配置事实】。sdist 配置同样只有 `include = ["src/agentplay", "tests", ...]` + `artifacts`（`pyproject.toml:45-47`）。
  - `python -m build` 默认先构建 sdist 再从 sdist 构建 wheel：若干净 checkout 未先跑 `build:bundled` 就直接 `pip install .` 或 `python -m build`，打出的包**静默不含 viewer**。
  - 安装后表现有代码兜底但用户体验是坏的：`server.viewer_root()` 检测不到 `viewer/index.html` 返回 `None`（`server.py:78-84`）；`/` 静态请求返回 `404` JSON `{"code":"not_found","error":"The viewer is not bundled in this install..."}`（`server.py:429-432`）；`cmd_view` 仅打印一行暗色提示后照常打印 URL、启动后台扫描并打开浏览器（`cli.py:270-280`）→ 用户浏览器里看到 404 JSON 或空白而非 viewer。
  - **没有任何测试兜底打包产物含 viewer**：`test_license_copies.py:11-15` 只校验 3 个 license 副本字节一致（且在非 checkout 环境 `pytest.skip`）；全 `python/tests` grep 无任何 `pyproject`/`artifacts`/wheel 内容检查（`test_robustness.py` 中 `viewer_root` 相关测试是 monkeypatch 出静态目录测路由逻辑）。
  - **sdist 内附带测试不可独立运行**：`pyproject.toml:46` 把 `tests` 塞进 sdist，却不包含 `schema/`、`docs/` 和仓库根 `scripts/`。结果 sdist 解压后：
    - `test_context_gate.py:11-17` 在模块顶层对不存在的 `scripts/context_gate.py` 直接 `spec.loader.exec_module(gate)`，**无 `is_file()` skip 保护**（对比 `test_check_clean.py:8-10` 有 skip），pytest 收集阶段直接抛 `FileNotFoundError`；
    - `test_local_tool.py`、`test_schema_differential.py`、`test_remediation_redaction.py`、`test_remediation_cli_server.py` 引用 `parents[2]/schema/agentplay-v1.schema.json`；`test_account.py`、`test_remediation_outcome_index.py` 引用 `docs/...`——在 sdist 布局下全部指向不存在的外部路径。

- **依赖与环境契约【实测】**：
  - dev 依赖分裂属实：`pyproject.toml:38-39` `[project.optional-dependencies].dev = ["pytest>=8", "ruff>=0.6", "jsonschema>=4"]` vs `:70-73` `[dependency-groups].dev = ["coverage[toml]>=7.18.0"]`。CI 用 `uv sync --frozen --extra dev`（`ci.yml:30`）会同时装上默认 dependency-group `dev`（含 coverage）与 extra，所以 CI 有 coverage；但 `Makefile:16` `pip install -e "python[dev]"` 用 pip（pip 不读 PEP 735 dependency-groups）装不出 `coverage`，而 `CONTRIBUTING.md:35` 和 README 告诉贡献者跑 `coverage run -m pytest`——`make setup` 之后直接跑 coverage 命令会报 `No module named coverage`（本机 `.venv` 里 coverage 存在是 uv 装的）。
  - `uv.lock` **已与 `pyproject.toml` 同步【实测核对文件内容】**：`name = "agentplay"`、`version = "0.2.2"`，optional dev 三依赖、`[package.dev-dependencies]` coverage `>=7.18.0` 均一致，不要误报 lock 漂移。
  - `Makefile:17` 用裸 `pnpm install`（无 `--frozen-lockfile`，也不走 corepack/`packageManager` 固定 pnpm 版本），`Makefile:25, 30, 42` 同样裸 `pnpm`；对比 README Windows PowerShell 步骤用了 `corepack pnpm install --frozen-lockfile`。`viewer/package.json:53` 虽有 `"packageManager": "pnpm@10.33.0"`，CI 也在 `pnpm/action-setup@v4` 固定 `10.33.0`（`ci.yml:51`），但 Makefile 本地默认路径绕过了它。
  - `viewer/package.json:3` `"version": "0.1.0"` vs Python `0.2.2`（`pyproject.toml:7`、`__init__.py:6` 均为 `0.2.2`）。`viewer` 标了 `"private": true` 不发布 npm，影响低（P2 对齐即可）。
  - `python/pyproject.toml` license 副本 `python/LICENSE`、`python/NOTICE`、`python/THIRD_PARTY_NOTICES.md` 均存在且有测试保证同步（`test_license_copies.py`），这块健康。

- **公共 CI/Makefile 绑定内部整改台账门禁【实测】**：
  - `ci.yml:88-89`（Ubuntu）与 `ci.yml:122-123`（Windows）在每次 push/PR 必跑 `python scripts/context_gate.py check --repo . --final`；`Makefile:34` `make check` 同样执行。
  - 门禁规则 `scripts/context_gate.py:189`：`if final and status not in FINAL_ALLOWED: errors.append(...)`（`FINAL_ALLOWED = {"done", "deferred"}`）。
  - 我在当前 HEAD 直接运行 `python scripts/context_gate.py check --repo . --final`：**exit 1**，报错 `task T14 is still in_progress`、`T15/T16/T17 is still pending`（`LEDGER.md:32-35`）。也就是说按当前磁盘状态推到 GitHub 或发起 PR，所有测试通过后 CI 最后一步必红。
  - 即便本轮 T17 后清零，公开仓库的外部贡献者只要仓库中留有非终态任务、或工作台把新任务写进 `LEDGER.json`，其代码 PR 就会因内部 agent 工作流台账未收官而 CI 失败。这是内部研发工作台门禁泄漏进对外 CI 边界的问题（`docs/`、`AGENTS.md`、`test_context_gate.py` 同属这套内部流程）。

- **可观测性与宽 `except` 核查【实测】**：
  - 产品 `src` 中显式 `except Exception`（含 `except Exception as exc`）AST 统计**仅 11 处**，另有 4 处 `with captured()`（`discover.py` 3 处、`builder.py` 1 处；`captured` 在 `_util.py:37-51` 吞掉除 KeyboardInterrupt/SystemExit 外的一切异常，仅 `logger.debug` 记录）。整体异常治理相当克制，远未到“满屏吞异常掩盖 bug”的程度。
  - 11 处分类：
    - 合理降级/边界兜底（7 处）：`server.py:246`（释放信号量后 `raise` 重抛，不算吞）、`server.py:545, 613`（记录 `logger.exception` 完整堆栈后返回 500 JSON，不泄 traceback 给页面）、`cli.py:249`（后台扫描失败打印 stderr 并保 viewer 存活）、`discover.py:269`（物化解码失败打 `logger.warning` 保其他 store）、`pipeline.py:208`（单会话失败计入 `report.failed/errors` 并 `logger.debug(exc_info=True)`）、`_builder_claude.py:550`（`role` 元数据失败返回 None）。
    - 宽捕获且无日志、可能掩盖内部代码 bug（4 处）：`_builder_rules.py:86`（pricing import 失败静默返回 None 不计价）、`_builder_rules.py:658`（`pr_create_intent` 调 `creation_command_attributes` 失败静默 `attrs = {}`）、`builder.py:201`（`RepoResolver.resolve` 失败静默归为 `outside-repo` bucket，不记 log）、`_builder_rules.py:197`（PR URL 解析失败回退空 url——字段级正则解析属良性，但建议 debug log）。若 `produced.py` 或 `pricing` 接口变更出 bug，这里会静默退化而测试若只测端到端 happy path 不易察觉。
  - 非 verbose 下失败详情不可见：`cmd_build` 只在 `rep.failed and args.verbose` 时打印 `rep.errors[:20]`（`cli.py:230-232`），普通用户看到 `10 failed` 却不知原因（错误字符串已收集在 `report.errors`，默认打前 3–5 条一行摘要成本极低）。
  - `agentplay agents` 信息量偏薄：`cmd_agents`（`cli.py:617-624`）只遍历 `Homes.present()`（只查 `p.is_dir()`）打印 `●/○` 与路径，不显示各 agent 索引到的会话数、跳过文件原因、materialize 解码错误数或缓存位置。`install.md` 也承认 `●` 只代表目录存在。优点是 `build` 的 `skipped_files` 分类与 `skipped` 分类标签在 CLI 汇总里已经比较清晰（`cli.py:154-195, 218-236`），`-v` 开启 DEBUG 日志后能看到 manifest、head detection 失败路径（`source.py:573-577`）和 build 失败堆栈。

---

### 7.2 分级改造清单（每条含证据、根因、最小修复、验收测试、工作量）

工作量约定：S ≈ 0.5–1 人日（含测试），M ≈ 1–3 人日，L ≈ 3 人日以上。

#### P0 — 阻断公开 beta 测试（发布前必修）

**P0-1 打包链路强制含 viewer，并在 CI 验证 wheel/sdist 安装后可用；清理 sdist 内不可运行的测试**
- 证据：`python/pyproject.toml:41-47`（`artifacts` 不含强制存在语义、sdist `include` 混入 `tests` 却缺 `schema/docs/scripts`）；`git ls-files python/src/agentplay/viewer` 为 0；`server.py:78-84, 429-432`；`cli.py:270-275`（缺 viewer 仍开浏览器）；`ci.yml:72-75, 91-93`（只 build bundled 并在 editable 环境跑 `--version`，不构建/安装 wheel）；`test_license_copies.py:11-15`（无 viewer 打包守卫）；`test_context_gate.py:11-17`（sdist 内收集崩溃）；`test_local_tool.py` 等引用 `parents[2]/schema`。
- 根因：把“构建产物存在且已同步”的责任交给发布流程自觉，而包元数据/测试/CI 都没有硬失败门禁；`artifacts` 静默跳过缺失目录，运行期回退让构建缺陷晚在用户浏览器里才暴露。
- 最小修复（零运行时新依赖，构建期也尽量用标准库）：
  1. 在 `pyproject.toml` sdist `include` 中去掉 `"tests"`（公开 sdist 不需要附带依赖仓库外部路径的测试套件；若坚持附带，则需同步打包 `schema/`、`docs/`、`scripts/` 并修相对路径），并给 `test_context_gate.py` 补上与 `test_check_clean.py` 一致的 `is_file()` 模块级 skip。
  2. 在 `ci.yml` 增加 wheel/sdist 打包与安装 smoke job（Ubuntu + Windows 至少 Ubuntu 必跑）：先 `pnpm run build:bundled`，再执行标准构建（上游有 `uv` 可用 `uv build` 或 `python -m build`），随后用干净临时 venv **安装 wheel** 并断言 zip 内含 `agentplay/viewer/index.html`、`THIRD_PARTY_LICENSES.txt` 和 `assets/*.js`，启动 `agentplay view --no-build --no-open --port 0`（或直接用 `server.serve(0)` 起在后台线程）断言 `GET /` 返回 200 且 `text/html`、`GET /assets/...` 返回 200。
  3. 加一个纯标准库脚本/单测供本地或上游 `release.yml` 在打包前断言 `python/src/agentplay/viewer/index.html` 与 `THIRD_PARTY_LICENSES.txt` 存在，缺失时非零退出（从源头杜绝 `pip install .` 静默产出空壳）。`cmd_view` 在缺 viewer 且非 `--no-open` 时可选择不自动打开 404 页，打印醒目命令提示（行为小改需同步对应测试）。
- 验收测试：干净 checkout（临时把 `python/src/agentplay/viewer` 移走模拟）不构建 viewer 时打包前置脚本/检查明确失败；构建 viewer 后 `python -m build`（或 `uv build`）产出的 wheel 用隔离 venv 安装后，`/` 与静态资源 200、`/api/status` 200；sdist 若仍含 tests 则解压后 `pytest` 无收集错误。
- 工作量：M。

**P0-2 收紧增量 freshness：精确 `mtime_ns` + size + 构建规则修订号**
- 证据：`store.py:659-681`（`671` 行 `0.5s` 容差，`675` 行仅比 `builtWith`）；`pipeline.py:74-78, 198-202`；`__init__.py:6`（`0.2.2`）；`store.py:673-675` 注释承诺脱敏修复到达存量 map。实测三组不变场景（+0.3s mtime 追加、同 mtime 截断、代码变版本号不变）均 `unchanged=1`。
- 根因：用粗粒度浮点 mtime 容差代替精确文件版本标识，且把发布版本号当成 builder 代码等价指纹。
- 最小修复：row 写入 `sourceMtimeNs`（`int`）与 `sourceSize`（主文件 size；Claude 另记录子代理文件数/总 size 或用现有家族最大 mtime 的 `mtime_ns`），`is_fresh` 对老行缺 `sourceMtimeNs` 时返回 False 触发一次平滑迁移重建，之后严格相等比较；新增 `MAP_BUILD_REVISION` 常量（builder/parser 规则或脱敏变更时 bump，初始值如 `"0.2.2+1"` 或直接整数 `1`）写入 row 参与比较。
- 验收测试：追加记录并将 mtime 推进 `+0.2s` → 重 build 必须为 `built=1`；保持 mtime 不变改 size → `built=1`；只 bump `MAP_BUILD_REVISION` 不改源 → 存量 map 重建且行内 `MAP_BUILD_REVISION` 更新；未变化 session 连续两次 build 第二次 `unchanged=1`。
- 工作量：S–M（按 1–1.5 人日，标 M 下限/S 上限，表中记 **M-** 或 **S–M**）。

**P0-3 解除公共 CI 与默认 `make check` 对内部整改台账 `--final` 的硬绑定**
- 证据：`scripts/context_gate.py:189`；实测当前 HEAD 运行 `context_gate.py check --repo . --final` 返回 exit 1（T14 in_progress，T15–T17 pending）；`.github/workflows/ci.yml:88-89, 122-123`；`Makefile:34`；`README.md:329` 还特意用括号向用户解释“when all ledger tasks are done”，侧面说明该门禁在正常开发态常红。
- 根因：内部多 agent 审查工作台的无限上下文恢复门禁被塞进了面向所有开源贡献者的 CI 与默认本地质量门禁。
- 最小修复：从 `ci.yml` 两个 job 与 `Makefile check` 中移除 `context_gate.py check --repo . --final`（保留 `context-check` 或独立非阻塞 workflow 供本机使用）；`context_gate.py` 与 `docs/context/` 是删除归档还是保留为非门禁内部文档，可随后续仓库卫生整理决定，但**绝不能让公开 PR 的 CI 结果取决于内部台账任务状态**。同时删掉 `test_context_gate.py` 中依赖根目录布局导致 sdist 崩溃的耦合（见 P0-1）。
- 验收测试：在 `LEDGER.json` 含 `in_progress` 任务的副本仓库上跑 `make check`（或等价 CI 命令序列）不触发台账门禁失败；`ci.yml` grep 不再包含 `context_gate.py check --repo . --final`。
- 工作量：S。

#### P1 — 公开 beta 前强烈建议（可在首轮极小范围内测后立即跟进，最好随 beta 首发）

**P1-1 补齐 CI 矩阵与 Windows/macOS 关键路径覆盖**
- 证据：`ci.yml:16-149`（仅 Ubuntu 全量 + Windows 纯 Python + Ubuntu 3.11 floor）；`pyproject.toml:20-24`（宣称 3.11–3.14）；`discover.py:121-178`（macOS 专属目录逻辑）。
- 最小修复：
  - Python 测试增加 `strategy.matrix.python-version: ["3.11", "3.12", "3.13", "3.14"]`（至少在 Ubuntu 全跑 pytest；主 job 固定一个明确 Python 版本而不是靠 `setup-uv` 隐式默认）。
  - 增加 `macos-latest` Python job（pytest + `agentplay build`/`agents` CLI smoke；预算允许再加 viewer typecheck/vitest）。macOS runner 分钟成本约为 Linux 的 10 倍配额计费，可用路径过滤或仅对 push main/PR 跑 Python 套件控制开销（外部工程配额见第 8 节）。
  - Windows job 增加 pnpm/action-setup（固定 `10.33.0`）+ Node 22 + `pnpm install --frozen-lockfile` + `pnpm run typecheck` + `pnpm test` + `pnpm run test:node-helpers`（覆盖 `sync-bundled-viewer.mjs` 的 Windows 路径行为）；E2E 可先保持 Ubuntu 单平台，GA 前再补 Windows 或 macOS E2E。
- 验收测试：CI 工作流语法有效且 matrix job 全部绿；故意在 macOS 专属路径解析或 Windows 路径分隔符上制造小错能被对应 job 捕获。
- 工作量：M。

**P1-2 收敛 span→map 投影的关键语义漂移（不整体合并两套解析器）**
- 证据：`builder.py:824, 830-863, 895`（`chars` 来自截断后字符串、`llm` 只传 latency 且位置在工具前、`err` 只取 `status_code`）；`claude_code.py:360`（Turn `input.value` 截 2000）；`_builder_outputs.py:463-498, 519`（`outcome` 与 `errClass` 默认 `other`）；`claude_common.py:38-64`（两套 usage 清洗并存）；`_builder_claude.py:310-315, 425-440`；`README.md:159, 253`（宣称/示例 `errClass`/`exitCode`）。实测同 fixture 直读 `completed` / `exit_code` / `promptChars=3000` / `compactions=1`，span 路径 `incomplete` / `other` / `2000` / `0`。
- 根因：span 中间格式在投影到 map 时丢失了分类结果与长度等纯数值元数据，`build_map_from_spans` 又依赖了只在直读路径成立的 `llm` 发射位置与 `textChars` 不变量。
- 最小修复：parser 共享工具构造器在 span attributes 上写 `prompt.chars`（未截断字符数）、`err.class`/`err.exit_code`（或 builder 对 `output.value` 非空时统一跑 `classify_tool_error` 兜底）、`llm.text_chars`、compact 摘要属性；`build_map_from_spans` 读取并映射 compaction 事件；调整 `classify_outcome` 的收尾判定使其不依赖 `llm` 排在工具后（例如用最后一个工作事件的 dur/turn 内是否还有 assistant 文本标记）。无需统一 subagent 多 lane（README 已承诺非 Claude main lane only）。
- 验收测试：构造多组跨形态 fixture 断言 span 构建的 map 满足：非 Claude 失败 Bash `errorsByClass` 出现 `exit_code` 而非全 `other`；有最终 assistant 总结的会话 outcome 不因排序误判为 `incomplete`；>2000 字符 prompt 的 `promptChars` 等于原长度；14 个 `content_hash` 金标若因预期行为改进变化需逐一审查并在 PR 说明（属于行为变更，非纯重构）。
- 工作量：M。

**P1-3 封堵新增 agent 的静默断点，把硬编码接线表驱动化并扩守卫**
- 证据：`CONTRIBUTING.md:43-52` 未提 `materialize_all`/`_cache_dirs`；`discover.py:242-263, 275-287`（硬编码 `if` 和 `_cache_dirs` 默认 `return []`）；`source.py:1469-1493`（每次重建字典 + 漏 parser 静默 debug 返回空 → `no_spans`）；`cli.py:160`（`no_spans` 映射为 `no messages`）；`source.py:580-582`（`different_agent` 只记数不告警）；`parsers/base.py:111-112, 178-179`（宽泛规则顺序优先）；`test_remediation_t11b_structure.py:182` 守卫只比集合不校验 `raw_attr`/walker/parser 分派。
- 最小修复：采用第 5.3 节 4 项方案（声明式 materialize 表 + 模块级 `_PARSER_BY_AGENT` + 扩展守卫断言 `_build_index` 覆盖全部 home 属性、`raw_attr` 合法唯一、`use_cache` 与物化表对齐 + 全 fixture `detect_agent` 交叉嗅探测试 + `no_parser` 独立原因与 CLI 标签）。
- 验收测试：注入式测试——临时在测试里加一个虚拟 `AgentType`/home 字段并故意漏掉 `_PARSER_BY_AGENT` 或 `raw_attr` 配错、故意把新嗅探规则放到 Claude 规则后，新守卫测试全部能捕获失败；`no_parser` 在 CLI 输出中显示专属标签。
- 工作量：M。

**P1-4 materialize 孤儿缓存清理与 OpenCode 增量短路**
- 证据：`_opencode.py:115-157`（每轮全库复制 + 全量会话内存合成）、`177-204`（digest 比较写盘）、`241-250`（无删除路径）；全 materialize 仅 `_trae.py:279-291` 清理非临时孤儿；`source.py:322, 331, 475`（缓存目录被当普通源目录索引，残留会话直接重现）。
- 最小修复：OpenCode 给每个 home 加轻量 stamp（主库+WAL 的 `st_mtime_ns:st_size` 或内容版本摘要）做快速未变短路（若担心 SQLite 页内变化但 mtime/size 不变，可用 stamp 仅跳过 `os.replace` 而非跳过会话清单核对）；每次物化完成后按本次源查询返回的 `session_id` 清单清理该 `home_label` 目录下不再存在的 `*.jsonl` 与对应 `.digest`（只删缓存根目录内的受管文件，仿照 `_trae.py` 的安全清理写法，严禁删用户原始目录）。Kiro/Cursor store/Cursor composer 同步按各自本次产出文件集合清理本 home 缓存孤儿。顺手给单库物化加一个基于锁文件的 advisory lock 消除两进程重复全库复制（可选，P2）。
- 验收测试：先在临时 SQLite DB 建 2 个 session 跑 materialize + build，确认索引 2 个；再从 DB 删除 1 个 session 重跑 materialize + build，断言缓存目录旧 `.jsonl`/`.digest` 被删且下次加载 `LocalSource` 只剩 1 个会话；模拟 DB 未变跑两次确认第二次不重写文件（mtime 不变）。
- 工作量：M（若仅先做孤儿清理不做 OpenCode 短路，工作量 S–M）。

**P1-5 构建索引分批持久化，消除中断后孤儿行壳全量重建与标题丢失**
- 证据：`pipeline.py:225-233`（仅末尾 `save_index`）；`cli.py:728-729`（Ctrl+C 直接 return 130）与 `cli.py:278`（daemon 线程）；`store.py:364-424`（孤儿回收）与 `545-581`（`_scan_maps` 行壳无 `sourceMtime`/`builtWith`/`taskTitles`）、`659-681`（`is_fresh` 因此判 False）。
- 最小修复：`build_all` 循环内每 50 个已写 map 调用一次 `store.save_index()`（末尾仍保留一次并处理 `OSError` 写进 `report.errors`）；`_scan_maps` 或 `summary` 若能从 map `provenance`/其他字段补记录有限信息则补（不强求反推 mtime——分批保存后孤儿窗口已缩小 50 倍以上）。
- 验收测试：构造 120 个会话并在第 60 个 `progress` 回调里模拟中断/抛 `KeyboardInterrupt`（或直接测试内部批次保存钩子），验证前 50 个已写入 map 的 index 行已持久化且含 `sourceMtime`/`builtWith`，下一次 build 这前 50 个判为 unchanged 而非全量重建。
- 工作量：S。

**P1-6 统一字节上限常量与超限原因归类/可定位日志**
- 证据：`discover.py:94, 368-369` vs `_base.py:13` 与 `source.py:1399-1406, 1460-1464`；`pipeline.py:205-212`（`OversizedSessionError` 落入泛化 `Exception` 计 `failed`）；`discover.py:368-369`（`too_large` 无任何日志，用户无法定位是哪个会话超限）；旧 map 保留继续服务。
- 最小修复：单一上限来源（`LocalSource` 预检引用同一 512 MiB 常量，或明确注释 1 GiB 仅是不经 pipeline 直接调 API 的硬保险丝并显式处理异常）；`pipeline.build_all` 在泛化 `except Exception` 前加 `except OversizedSessionError` → `report.skip("too_large")`；`too_large` 分支 `logger.warning("session %s skipped: larger than %d MiB", c.session_id, ...)`（session_id 本地可见，无正文泄露，默认 WARNING 可见；若担心刷屏可用 `_warn_once` 思路按 session_id 限一次）；index 或 stderr 给出可理解的超限数量提示。
- 验收测试：monkeypatch 上限为 1KB 后用 2KB 合成 session 跑 `build_all`，断言计入 `report.skipped`/`skip_reasons["too_large"]` 而非 `failed`，stderr 或 caplog 中出现可定位的 session id，且不抛 traceback。
- 工作量：S。

**P1-7 依赖安装契约对齐（`coverage` 进 `[project.optional-dependencies].dev`）与 Makefile 锁定 pnpm**
- 证据：`pyproject.toml:39`（extra dev 无 coverage）与 `:70-73`（PEP 735 group 有 coverage）；`Makefile:16`（`pip install -e "python[dev]"`）与 `:17`（裸 `pnpm install` 无 `--frozen-lockfile`）；`CONTRIBUTING.md:35`（要求跑 coverage）。
- 最小修复：把 `"coverage[toml]>=7.18.0"` 同时加进 `[project.optional-dependencies].dev`（保留 dependency-group 或只保留 extra 并让 CI `uv sync --extra dev --all-groups` 一致）；Makefile `pnpm install` 改为 `corepack pnpm install --frozen-lockfile`（或 `pnpm install --frozen-lockfile` 并在注释说明 corepack），其余 `pnpm` 命令保持 `pnpm --version` 提示一致。运行 `uv lock` 或核对更新 `uv.lock` 使 extra metadata 同步（本机禁网则提交前由有网环境更新 lock，CI `--frozen` 会校验）。
- 验收测试：干净临时 venv 执行 `pip install -e "python[dev]"` 后 `python -m coverage --version` 成功、`python -m pytest` 成功；CI `uv sync --frozen --extra dev` 不触发 lock 过期错误。
- 工作量：S。

**P1-8 提升 parser/build 故障自助诊断能力，收敛无日志宽 `except`**
- 证据：`cli.py:617-624`（`agents` 只显示目录存在）；`cli.py:230-232`（非 `-v` 隐藏 `report.errors`）；`source.py:1491-1493`（缺 parser 只 debug 日志）；`builder.py:200-202`（repo resolve 异常静默吞）、`_builder_rules.py:658-659`（PR 意图异常静默吞）与 `:86`（pricing import 异常静默吞）。
- 最小修复：
  - `agentplay agents` 在每行追加本次快速索引到的会话数（或提示运行 `agentplay build --dry-run`？为最小改动，直接复用 `local_source` 索引统计每个 agent 的 indexed / `detection_failed` / `no_conversation` 数——注意 `--agents` 过滤与性能：仅输出目录存在状态 + 提示 `agentplay build --limit 20` 的现有输出也可，若想加统计需控制在秒级；最小实现是不改 `agents` 默认速度，增加 `agentplay agents --check` 可选深度检查，输出 indexed 数与 top skip reasons）。
  - `cmd_build` 非 verbose 下若有 `rep.failed` 也打印前 3 条 `report.errors` 一行摘要并提示 `用 -v 查看完整堆栈`。
  - 给上述 3 处无日志 `except Exception` 补 `logger.debug("... failed", exc_info=True)`（不改变降级返回值）。
- 验收测试：构造 2 个故意解析抛异常的合成会话跑非 verbose `cmd_build`，stderr/stdout 含具体异常类型摘要；monkeypatch `creation_command_attributes` 抛 `RuntimeError` 并开 caplog DEBUG，断言捕获日志而不静默。
- 工作量：S–M。

#### P2 — GA 前或后续迭代（不阻塞 beta）

**P2-1 消除 `builder` ↔ `_builder_claude` import 环与 `store` → `builder` 分层反向依赖**
- 证据：`builder.py:37-42`、`_builder_claude.py:470`；`store.py:551, 567, 571`。
- 最小修复：按 3.1 节抽 `_builder_engine.py` 放 `MapBuilder`；把 `summary`/`content_hash`/`canonical_bytes` 放到纯文档模块（`_builder_document` 或新 `_map_codec`），`builder.py` 和 `store.py` 都从它导入（`builder.py` 继续 re-export 保持兼容）。将 `account.py:37` 的 `store._atomic_write` 改为公开的 `atomic_write` 别名或下沉 `_util`（消除跨模块私有符号引用）。
- 验收测试：AST 依赖脚本断言 0 个模块 SCC、`store` 不依赖 `builder`；全量 pytest 通过且 `test_map_contenthash_baseline.py` 14 个金标哈希零变化。
- 工作量：S–M。

**P2-2 `source.py` walker 表驱动与 `_indexers.py` 拆分**
- 证据：`source.py:255-498`（244 行 13 段重复循环）、`585-1327`（13 个 `_index_*`）、`1469-1483`（每次调用重建 `parsers` dict，P1-3 已把 dict 提常量）。
- 最小修复：纯结构移动 + 抽公共 rglob walker 表，保留 CC/ZCode 特例函数；不动 public `LocalSource` 方法签名。
- 验收测试：现有 discovery/stats/contentHash 测试全过；`test_agent_home_tables_...` 扩展守卫持续有效。
- 工作量：M。

**P2-3 存储索引体积与多进程重复构建优化（维持 JSON + 文件锁，不换 SQLite）**
- 证据：`store.py:622-655`（锁内全量读/写/三方合并/全量 deepcopy）与 `:279, 285`（冷加载双深拷贝）；实测 5,000 行（80 taskTitles/行）`index.json` 18.64 MiB、`save_index` 1.06s、冷加载 1.92s；多进程无单飞锁与 `put`/`save_index` 非同一事务（第 6.5 节交叉顺序）。
- 最小修复：去掉冷加载第二次全量 `deepcopy`（记录修复项的快照而非全表快照）；给 `taskTitles` 设每会话合理上限（如前 100 个 Turn 标签或总行数/字节预算，并在文档注明超长会话任务标签截断）；`Store.put` 前若磁盘 row 的 `sourceMtime` 比本次 `row["sourceMtime"]` 更新则跳过覆盖旧 map；跨进程 materialize 锁消除重复物化。
- 验收测试：5,000 行基准下 `save_index`/冷加载耗时明显下降（如冷加载 <1.2s）；模拟新旧两进程乱序写入时旧 `sourceMtime` 不覆盖新行。
- 工作量：M。

**P2-4 TS 大文件按既有注释段拆分与 Python↔TS 派生公式差分样本库**
- 证据：`sessionMapModel.ts:395-671`（树与径向布局）、`:1225-1728`（`recomputeTotals`/`classifyOutcomeEvents`/`deriveLensDoc` 与 Python `aggregate_totals`/`classify_outcome` 跨语言平行实现）；`SidePanels.tsx:1331-1332`（两导出组件 + 17 个内聚卡片）。
- 最小修复：纯移动拆 `treeLayout`/`lensTotals`/`eventDescribe` 到独立 `core` 文件并从 `sessionMapModel.ts` re-export（保持导入兼容）；不做机械大改 `SidePanels.tsx`。用 Python 生成 10–20 组脱敏合成 map 子集的 totals/outcome 期望 JSON 入 `schema/` 或 `viewer/src/core/fixtures/`，Vitest 校验 `recomputeTotals`/`classifyOutcomeEvents` 数值一致。
- 验收测试：`pnpm run typecheck`、Vitest 覆盖率门槛（92/80/90/93）及新差分测试全过。
- 工作量：M（仅差分样本库为 S–M）。

**P2-5 元数据版本一致性清理**
- 证据：`viewer/package.json:3` `"version": "0.1.0"` vs `pyproject.toml:7` `"0.2.2"`；`docs/layout.md:94` 写 `_core/` “Pure compute: `pricing.py`”容易让人以为 `_core` 只有 pricing（`:95-98` 紧接着又列了 ingestion，轻微文档措辞问题）。
- 最小修复：同步 `viewer/package.json` version 到 `0.2.2`（或明确其私有版本策略），保持 `pyproject.toml`、`__init__.py`、`uv.lock` 四处一致由发布检查脚本核对。
- 验收测试：发布版本核对脚本断言四处版本一致。
- 工作量：S。

---

## 8. 外部工程事项清单（本地不可验证或需外部账号/配额）

以下事项**不属于本地代码能自证的范畴**，单独列出供协调者与维护者到上游仓库核实，本审查未联网（严格遵守 `AGENTPLAY_NO_NETWORK=1`）：

1. **上游 `release.yml` 的真实存在性与内容【未验证】**
   - 本地 `docs/RELEASING.md:3-7` 声明 `release.yml` 在 canonical 仓库 `Entelligence-AI/agentplay`，并描述其 `package` job 会先 `build:bundled` 再构建 wheel/sdist、做 smoke test，最后经 `pypi` environment 审批走 Trusted Publishing + attestations 发布（`docs/RELEASING.md:13-15`）。
   - 需在上游仓库联网核实：(a) `.github/workflows/release.yml` 是否真的存在且触发标签为 `v*`；(b) 它的 CI 调用是否引用本 checkout 里带 `context_gate --final` 的内部 workflow 导致 tag release 也卡在台账门禁（P0-3 若上游同样存在会卡住发布）；(c) `package` job 构建 sdist 与 wheel 后是否从 sdist 二次构建 wheel 且 wheel 内确实含 viewer（对应 P0-1）；(d) tag 版本、`pyproject.toml` version、`__init__.py __version__` 一致性检查是否存在。
2. **PyPI 项目归属、Trusted Publishing 与 OIDC 环境**
   - `pyproject.toml:30-33` 项目 URL 指向 `https://github.com/Entelligence-AI/agentplay`（`Entelligence AI`）。需确认 PyPI 上 `agentplay` 包名当前 owner 是否为 Entelligence-AI 组织、是否已配置 GitHub Actions Trusted Publisher（repo、workflow 文件名 `release.yml`、environment 名 `pypi` 必须与 workflow 完全一致），以及 `pypi` GitHub Environment 是否配置了 maintainer required reviewers。若上游改用 fork/镜像发布，OIDC publisher 绑定会直接拒绝。
   - 外部可选账号网络调用：viewer 的 opt-in email 注册（`account.py`）依赖 Entelligence 托管的 Apps Script/Sheet 端点（`docs/signup-endpoint.md`，LEDGER R03 也注明真实外部 Sheet 端点本机无法物理验证）。公开 beta 前应确认该线上端点仍在线、配额足够且隐私政策覆盖。
3. **GitHub Actions runner 矩阵配额与成本**
   - GitHub 免费/团队账号对 macOS runner 有更高计费倍率（macOS 通常 10x Linux 分钟），并发 job 数受套餐限制；公开开源仓库标准 hosted runner 通常免费，但若仓库转入私有或上游限额，新增 `macos-latest` + 4 版本 Python matrix（P1-1）会显著拉长排队。建议 macOS 先只跑 Python pytest（约 2–3 分钟），跑完后再决定是否加 Windows E2E。
   - 若上游有分支保护规则（branch protection rulesets），修改 `ci.yml` job 名称/增删 job 后需要同步更新 GitHub Settings 里的 required status checks，否则新矩阵 job 不参与合并门禁或旧必需检查永久 pending。此配置只在 GitHub 仓库后台，本地不可见。
4. **真实平台行为验证（macOS 本机权限与 APFS）**
   - macOS 对 `~/.claude` 等目录一般无 TCC 特殊弹窗（非桌面/文档目录），但 `~/Library/Application Support` 下某些应用容器在 sandbox/MDM 环境可能受权限限制；POSIX 文件权限位 `0600/0700` 在 Windows 上依赖 ACL 模拟（`os.open(..., 0o600)` 在 NTFS 的实际 ACL 效果与 Unix 不同）。LEDGER R03 已如实将“macOS/Linux 原生行为与 POSIX 权限位”列为 mitigated 而非 closed，本次审查认同这一诚实边界。

---

## 9. 架构优势与不应推倒重做的设计

以下设计经代码核实是**健康且应保留的**，任何上线前整改都不应以重写它们为代价：

1. **零运行时依赖 + 纯标准库 SQLite/JSON 处理**（`pyproject.toml:27` 与 AST import 核查）：使 `uvx agentplay` / `pipx run agentplay` 安装快、兼容 3.11–3.14（本机 Python 3.14 全量 1142 测试通过），符合本地隐私定位。
2. **统一脱敏出口与“索引/map 分离”的隐私架构**：map 文档不存 prompt 文本，session title / task titles 只存本地 `index.json` 并在 server 层仅对通过 `_from_this_machine` 三重检查（loopback peer + Host 本地 + Origin 允许，`server.py:472-495, 498-502`）的本机请求合并（`server.py:163-190`），`--no-titles` 能反向清除已存标题（`pipeline.py:81-137`）。`MapBuilder.add` 统一走 `_clean_event_for_map`（`builder.py:105-137`）兜底 model/stop/trigger/srcUuid/vcs.action。这套模型不应改成“全量脱敏文本存 map”。
3. **map 落盘与增量存储的基础原语可靠**：`maps/<key>.json` 原子写 + `index.lock` 独立锁文件（避免锁在 inode 上随 replace 丢失）+ 锁内字段级三方合并与 `_scan_only` 行壳只补缺（`store.py:612-657`）+ Windows `FILE_SHARE_DELETE` 读（`store.py:60-106`）+ 损坏索引备份后从 `maps/` 重建而非清空（`store.py:443-488`）+ `_KEY_RE` 与 `resolve()` 防目录穿越（`store.py:179-188, 740-746`）。T03/T13 已做高强度多进程压测，重写存储层只会丢失这些来之不易的正确性保证。
4. **DB 物化只读纪律与缓存安全写入**：DB 复制到临时目录后 `mode=ro` 不带 `immutable=1`（保留 WAL 可见性，`_opencode.py:111-128`）、`mkstemp` 唯一临时文件原子替换（`_common.py:138-155`）、`0600/0700` 私有权限（`_common.py:158-189`）、mtime pin 防 look-back 误刷新（`_common.py:246-289`）、`_warn_once` 有界去重（`_common.py:39-53`）。问题只在缺孤儿清理和 OpenCode 缺快速短路，不在原子写机制。
5. **`MapBuilder` 公共内核与 parser 公共骨架抽取方向正确**：tool 分类/路径脱敏/file_ops 已收敛到 `builder.py`/`_builder_rules.py`；`source.py` 的 `_head_and_size` + `_detect_expected_agent` 骨架（`source.py:500-583`）已经把 13 个 indexer 共有的读头/预检/嗅探逻辑收口，`_head_scan.py` 和 `_local_support.py` 分担了大部分代码。剩下的双路径差异应通过“补 span 元数据 + 投影层对齐”收敛，而非把 Claude 特有 lane/compact/hook 强塞进所有 parser。
6. **server 的本地安全边界扎实**：只绑 loopback、DNS rebinding 防护、Sec-Fetch-Site 检查、严格 Origin 白名单、请求体预读防 Windows RST（`server.py:297-339`）、连接数信号量上限 32（`server.py:212-254`）、CSP 脚本哈希（`193-209`）、map key 路径约束和 Claude transcript 根目录白名单（`742-771`）。这些无需推倒。
7. **TS 纯模型层与 UI 分离及测试门禁**：`coreBoundary.test.ts` 强制 `src/core` 无 React/DOM；zod schema 与 Python JSON Schema 有跨语言 differential 用例；viewer 覆盖率门槛高（92/80/90/93）且本次 Python 全量测试实测绿。局部大文件按职责自然演进即可。

---

## 附录 A：本次审查关键命令与实测记录

- 静态分析脚本（均在 `.remediation-work/arch-work/`，`python -I` 执行）：
  - `static_metrics.py` / `deep_deps.py` / `clean_graph.py` / `scc_all.py`：64 个模块 22,724 行；第三方运行时 import 0；含 lazy import 的模块 SCC 仅 `[['_builder_claude', 'builder']]`；TS 非测试 73 文件 0 SCC；`except Exception` 共 11 处；`from X import _foo` 共 124 项（绝大多数同包拆分内部协作）。结果保存于 `static_metrics.json`。
- 隔离运行时实验 `verify_runtime.py`：结果保存于 `runtime_results.json`（增量误判 3 例复现、双路径差异数值对比、20k 事件内存/JSON 体积、2k/5k 索引读写耗时）。实验全部在 `.remediation-work/arch-work/rt-env/` 下完成。
- 全量 Python 测试：
  `PYTHONDONTWRITEBYTECODE=1 AGENTPLAY_NO_NETWORK=1 HOME=<arch-work fake home> python/.venv/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=<arch-work>/pytest-basetemp -q python/tests`
  → **1142 passed, 1 skipped in 186.11s**（跳过项为 Windows symlink 特权限制，与 LEDGER 既有说明一致）。
- 门禁实测：
  `python scripts/context_gate.py check --repo . --final` → **exit 1**（T14 in_progress；T15/T16/T17 pending）。
- 跟踪文件与构建产物核查：
  `git ls-files python/src/agentplay/viewer` → 空（0 个跟踪文件）；`ls .github/workflows` → 仅 `ci.yml`；`python/pyproject.toml`、`__init__.py` 与 `uv.lock` 版本均为 `0.2.2` 且依赖约束匹配。
- 未做项（遵守禁网与工具缺失约束）：未联网核实 PyPI / 上游 `release.yml` / GitHub branch protection；未在本机执行 hatchling wheel 构建（venv 内未安装 `hatchling`/`build`，且禁止安装新依赖），wheel 缺 viewer 的结论依据 hatch `artifacts` glob 语义、`git` 跟踪状态与运行期回退代码交叉推定，建议由协调者在有网或已装构建工具的环境执行一次 P0-1 验收命令最终确认。

## 附录 B：给协调者归档时的卫生提醒

本报告位于 `.remediation-work/`（已 gitignore）。若后续 T16 要把本报告移入 `docs/` 等 git 跟踪目录并提交，请先运行 `python scripts/check_clean.py --strict` 检查：报告中出现的内部任务 ID（如 `T14`/`R1` 样式引用）、Windows 本机绝对路径或示例邮箱样式串可能触发仓库卫生门禁，届时需按门禁提示替换为安全占位符或移入无横线编号格式。
