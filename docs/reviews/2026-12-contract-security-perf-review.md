
> **归档说明（协调者补记）**
> 席位：**契约、安全与性能专家席（Contract / Security / Performance）**
> 对应协调者总报告：[docs/architecture-and-beta-review.md](../architecture-and-beta-review.md)
> - 本文件是三份并行独立审查中某一席的原始报告归档，审查基线为 HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`（其中产品代码与 `9304cc95dee9cd66b35b60ff3afae9ccea52aff1` 完全一致，Python 包版本 0.2.2）。
> - 审查纪律：全程未联网、未读取真实用户转录、未修改任何 git 跟踪文件，所有临时 HOME/TEMP/脚本均在 `.remediation-work/` 下隔离执行，本地 HTTP 测试仅绑 `127.0.0.1` 临时端口并已关闭。
> - **协调者裁决优先级**：各席报告保留了审查当时的独立判断，个别分级、严重性定性或局部段落之间存在互相矛盾（例如架构席一处段落称端口冲突“已妥善处理”，与其自身 P0 及真实 socket 测试相反；“台账未收官时 `--final` 返回非零”被部分报告误读为门禁本身故障）。综合裁决、独立复核结果与统一分级以 **[协调者综合评估](../architecture-and-beta-review.md)** 为准。
> - 仓库卫生规整：原文路径前缀已归一为 `<repo>`；正文中会被仓库卫生门禁误判为邮箱/家目录路径的字面样例改用等价 Markdown 转义或 `you` 占位用户名（不改变含义）；未改写任何审查结论。

---


# 数据契约、接口、安全与性能专项审查报告

- 仓库：`<repo>`
- 审查基线：HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`（产品代码 `9304cc9`，含 T01–T13 修复与台账）
- 审查方式：只读静态核查 + 隔离临时目录内的 Python / Node / Vitest 实测；全程 `AGENTPLAY_NO_NETWORK=1`、`DO_NOT_TRACK=1`，`HOME`/`USERPROFILE`/`TEMP`/`TMP` 重定向至 `.remediation-work/perf-sec-work/`；未读取真实用户转录或配置，未修改任何 git 跟踪文件，未联网、未调用 `wmic.exe`、未运行 Chromium E2E；本地 HTTP 服务仅绑 `127.0.0.1` 端口 0 并已 `shutdown()`/`server_close()`。
- 验证脚本与原始输出目录：`<repo>\.remediation-work\perf-sec-work\`（下文简称 `WORK`）。关键结果 JSON：`py_contract_results.json`、`zod_results.json`、`py_server_cli_results.json`、`cli_exit_results.json`、`viewer_perf_results.json`、`viewer_model_checks.json`、`tick_perf_results.json`、`python_perf_results.json`。

---

## 1. 执行摘要

### 1.1 三大领域一句话结论

1. **数据契约**：三方核心骨架已高度收敛（事件 `kind` 两边都是开放字符串、精确集合差为空；未知字段 zod 全部 `.passthrough()` 实测保留；195 条差分语料 195/195 与记录标记一致、11 条例外均有说明），但仍存在三类真实漂移：**CLI `import` 形状校验明显宽于 viewer zod（5 例实测 CLI 报告导入成功且进入列表、viewer 却拒开）**、**未纳入差分语料的 3 个枚举字段（`cat`/`source`/`cause`）zod 开放而 JSON Schema 封闭**、以及 `skippedLines` 下限与 `totals:{}` 在局部 UI/索引中的口径不一致。
2. **安全态势**：T02–T13 加固后的本地 API 边界、XSS 与链接协议防线整体扎实——本轮未复现 P0（未发现 XSS、`javascript:` 可点击链接、DNS rebinding/跨源读响应体或 `serve()` 跨 Store 缓存串读）；仍有一个**已实测复现的脱敏契约漏洞**：shell `verb` 在全局 flag 前置时把参数值（目录/命名空间/仓库名）写进 `verb`，跨 `relative`/`dirs_only`/`hashed` 全部模式进入可分享 map（按项目自身 `SECURITY.md` 定义属安全问题，定级 **P1**，不夸大为 P0）。
3. **规模性能**：Viewer 核心纯模型/布局函数在 3,000→20,000 事件区间实测呈良好线性（20k 模型/layout/scope 全套纯计算仅几十毫秒），但首屏 zod 同步 parse（20k 事件约 0.6 s）叠加自动预取 2 个邻居、以及 `SessionMapSvg` 每 tick 全量 `nodes` 三轮 map + `edgePath` 重算的 SVG DOM 规模，是 20k 大 map 的主要前端卡顿来源；Python 构建完全单线程串行，Claude JSONL 冷构建平均被打开 4 次（含 `_claude_role` 对最大 64 MB 文件的整文件重读），且增量（全 fresh）运行仍有约 81% 时间花在重读全部转录头部建索引上。

### 1.2 分级结论速览

- **P0（阻断公开测试）**：**0 项**。
- **P1（上线测试前强烈建议）**：4 项（`verb` 参数泄漏；CLI `import` 与 viewer zod 边界不一致；`build --json` 部分失败仍退出 0；20k 大 map 主线程 zod/预取/SVG 渲染缺口及 3000-event 基线与 20,000 上限脱节——最后一项的测试缺口部分亦可下沉 P2，详见清单）。
- **P2（GA 前或后续）**：约 12 项契约细节、HTTP 语义、缓存/游标健壮性与性能优化项，均附验收方案与工作量。

---

## 2. 数据模型与 Schema/zod 一致性核查

### 2.1 事件 `kind` 精确集合与三方 `enum` 分布

**核查方法**：Python 递归遍历 `schema/agentplay-v1.schema.json`（`$defs/event` 是普通 object schema，无 `oneOf`/`allOf`，经全树 `walk` 复核无遗漏 `$ref` 分支）；Node `--experimental-strip-types` 直接 import `viewer/src/core/schema.ts` 实测 zod 解析。

- `schema/agentplay-v1.schema.json:658-661`：`$defs/event.properties.kind = {"type": "string", "description": "read|search|...|model_switch"}`，**没有 `enum`**。
- `viewer/src/core/schema.ts:271`：`sessionMapEventSchema.kind = z.string()`，也是**开放字符串**（实测 `kind: "brand_new_kind"` 通过 zod）。
- `docs/format.md` `## events` 的 kind 表首列共 **23** 个 kind（去重后 23），与 JSON Schema description 管道分隔出的 23 个集合**精确相等（对称差 `set()`，无重复）**。
- **结论：JSON Schema 事件 `kind` 与 zod 事件 `kind` 的枚举集合差为空集（双方均不限制枚举集合）**，这与 `format.md` “fields are only ever added inside v1” 的开放演进策略一致；23 个已知 kind 只是文档与 description 的词汇表，不是机器强制闭集。顶层 `schema` 字段两边一致地限定 `agentplay/v1` 与 `entelligence.session-map/v1` 两个字面量（`schema.ts:364-367` 与 JSON Schema 顶层 enum）。

**但是，其他字段存在 JSON Schema 封闭 enum 而 zod 用开放字符串的差异**（实测脚本 `check_extra_enums.mjs` 与 `zod_checks.mjs`）：

| 字段 | JSON Schema | zod | 是否在 11 条例外语料中 |
|---|---|---|---|
| `session.pathMode` | enum `[relative, dirs_only, hashed, null]`（`schema:55`） | `optStr` 开放 | 是（`session:pathMode_custom_open`） |
| `agents[].kind` | enum `[main, subagent, null]` | `strDefault('main')` 开放 | 是（`agents:kind_alien_open`） |
| `files[].op`、`targets[].op` | enum 5 值 + null | 未知值 `.catch(undefined)` | 是（2 例） |
| `tasks[].source` | enum `[segments, turns, null]`（`schema:542`） | `optStr` 开放 | 是（`tasks:source_unknown_open`） |
| **`events[].cat`** | enum 14 个类别 + null | `cat: optStr` 开放（`schema.ts:279` 注释明确 open） | **否**（实测 `cat:"future_cat"` zod 通过、JSON Schema 拒绝） |
| **`error` 事件 `source`** | enum `[llm, hook, orchestration, tool, mcp, null]`（`schema:879`） | `source: optStr` 开放 | **否**（实测 `source:"future_src"` zod 通过、JSON Schema 拒绝） |
| **`delay` 事件 `cause`** | enum `[tool, subagent, llm, stall, null]` | `cause: optStr` 开放 | **否**（实测 `cause:"future_cause"` zod 通过、JSON Schema 拒绝） |

前 3 个未入语料的字段都是 zod 有意保持开放（前向兼容），语义方向合理（不会导致 viewer 拒开合法新 map），但说明 `schemaDifferential.test.ts:88` 的 “parity policy” 只对**已写进 JSON 的 case** 检查 `note`，并不会从 schema 自动派生变异去发现“漏写的分歧”，上述 3 个字段在语料与政策测试双重盲区内漂移（P2）。此外 `schema.ts` 中 `outcome`、`agents[].outcome`、`errClass`、`trigger` 等 zod 为 `optStr`/`optNum` 而 JSON Schema 未加 enum（两边均开放），无分歧。

195 条语料复算结果：
- Python `Draft202012Validator` 对全部 195 条算出的 `jsonSchemaValid` 与文件记录 **0 不符**（`recorded_jsonSchemaValid_mismatches: []`）。
- Node zod 3.25.76 对全部 195 条 `safeParse` 结果与 `expectZod` **0 不符**（`differentialZodMismatches: []`），其中 `nullable` 组全部“JSON Schema 接受显式 null 且 zod 也接受、无 note”的政策成立。

### 2.2 11 个 `expectZod != jsonSchemaValid` 刻意差异逐项评估

前 10 项方向为 `jsonSchemaValid: false, expectZod: true`（JSON Schema 拒、zod 收）；**唯一反向的是 `session:skippedLines_negative`**（JSON Schema 收、zod 整份 map 拒收）。

| # | name / path | 实测 zod 行为 | 对产品语义的真实后果 | `format.md` 是否有说明 |
|---|---|---|---|---|
| 1 | `session:pathMode_custom_open` `/session/pathMode` → `"custom_mode"` | 通过，保留 `"custom_mode"` | `session.pathMode` 在 viewer 仅作元数据标签；`_redact_rel` 只在 builder 端按已知 mode 生成，viewer 对未知 mode 不会改算路径。无害前向兼容。 | 未专门写 zod 开放字符串策略（只列 3 个已知 mode），风险低。 |
| 2 | `session:skippedLines_negative` `/session/skippedLines` → `-1` | **整份 map `safeParse` 失败** | `skippedLines` 的语义是“转录跳过行数”，负数确实异常；但 **JSON Schema `type:["integer","null"]` 没有 `minimum:0`**（`schema:69-75`），第三方生产者通过了 JSON Schema 校验后 viewer 整份拒开，且错误只报 `unsupported_schema`，掩盖了具体字段原因。建议给 JSON Schema 加 `minimum: 0` 消掉此反向差，而非放宽 zod。 | 只说非零表示输入缺失，未说明 zod 非负强约束及 Schema 缺口。 |
| 3 | `files:op_unknown_vocab` `/files/0/op` → `"teleport"` | `op` 变为 `undefined`（键仍在，值为 undefined） | 实测安全：`fileCoverage`（`sessionMapModel.ts:1174`）按 `targets[].touch`（hit/read/edit）统计而不读 `op`；`OP_GLYPH[op]` 使用处有 `op ? ... : ''` 守卫（`sessionMapModel.ts:1923`、`SessionMapSvg.tsx:646`），不崩溃、不误染成真实 op。若未来出现新的文件变更类型（如 `chmod`），它不会计入 `filesCreated`/`filesDeleted`（这两个键本来就只认 create/delete）。 | `files[].op` 只列 5 个值，未提未知值在 zod 侧被归一为缺省；可接受。 |
| 4 | `event:remove_t` 删除 `/events/0/t` | `t` 被默认填成 `0`（`schema.ts:270`） | **会静默改变时间轴位置**：缺 `t` 的事件全部压到会话起点 `t=0`，与数组顺序/后续事件 `t` 不再单调（后续 `deriveScopeDoc` 里 `e.t - t0` 还可产生负的相对时间）。**不会**篡改 `errors`/`totals` 计数（计数按事件扫描，不依赖 `t`），但手写的损坏数据会看起来像“正常发生在开头”。参考 builder 永远写 `t`（`number_events`），只有第三方手写 map 受影响。 | **未记载**。`format.md` 明确把 `events[].t` 列为必填，却未披露 zod 对缺失 `t` 填 `0` 的宽容回退。 |
| 5 | `event:target_op_unknown_catch` `/events/0/targets/0/op` → `"fly-away"` | `target.op` 归一为 `undefined` | 同 #3：`touch` 保留，覆盖度与文件 hit/read/edit 统计不变，不会把未知操作谎报成 create/delete。 | 未专门说明字段级归一，影响中性。 |
| 6 | `agents:kind_alien_open` `/agents/0/kind` → `"alien"` | 通过，保留 `"alien"` | viewer 对 agent kind 主要区分 `main`/subagent lane，未知值按普通 lane 标签降级，不崩。 | 未列开放字符串细节，低风险。 |
| 7–10 | `tasks:n_string` / `n_float` / `n_null` / `remove_n` `/tasks/0/n` | `tasks` **整个数组** 被 `.catch(undefined)` 置为 `undefined` | **会静默丢弃整组分段与任务名**：实测 50 个合法 task 混入 1 个 `n:"oops"` 后 `parsed.tasks === undefined`（51 个全丢，不是只丢坏的那 1 个）。viewer 随后由 `sessionTasks`（`sessionScope.ts:210-235`）回退到按 user-turn 窗口切分。我们实测 9 个事件含 3 个 user turn、tasks 块含坏项时，解析后 `parsedTasks` 为 undefined，`sessionTasks` 输出 `taskCount: 3, source: "turns"`——**格式文档承诺的回退行为确实实现且有效**。代价是所有 `tasks[].name`（含 50 个原本合法的任务名）一起丢弃，`named` 全部变 false（代码注释有意为之，防坏块名字混入回退）。`totals` 计数与 `outcome` 不受 `tasks` 丢弃影响（scoped 视图用 `recomputeTotals`/`classifyOutcomeEvents` 按事件算）。 | **已明确记载**：`format.md` `tasks` 节 “Fallback: a malformed `tasks` block must never fail a reader. Drop it and fall back to one task per user turn.” 与实现一致。 |
| 11 | `tasks:source_unknown_open` `/tasks/0/source` → `"other"` | `tasks` 保留，`source: "other"` | 这条 case 里 `n` 是合法的，`source` 在 zod 为开放字符串所以并不触发 `.catch`（note 末尾自己也说明了这点，note 前半段套用模板略显误导但结论正确）。`sessionTasks` 只看 `t.source === 'turns'` 判断 turn 标签，其余按 segments 标签使用，显示不崩。 | `format.md` 写 source 为 `segments` 或 `turns`，未写未知值的降级细节。 |

**“宽容回退会不会掩盖统计数字篡改”总结论**：
- `errors`、`totals`、`outcome` 在 viewer 的**会话详情主卡片、筛选/镜头视图、playhead 指标**中并不盲信 zod 默认值——详情卡片用 `summarizeEvents`（`SidePanels.tsx:342`）、scoped/lens 用 `recomputeTotals`（`sessionScope.ts:554`、`sessionMapModel.ts:1686`）与 `classifyOutcomeEvents` 从 `events` 重算，`outcome` 缺失时 zod 不填假值（`optStr`）。
- **例外（`totals` 口径不一致，P2）**：未 scope 的整会话视图里有几处直接读 `map.totals`（经 zod 默认值填充后全是 0）：
  - `agentOptions`（Agent 下拉框 “All agents” 行）用 `map.totals.calls` 和 `map.totals.costUsd`（`sessionLayout.ts:592-593`）；
  - `outcomeParts`（成果摘要行）第一项用 `map.totals.prsCreated ?? 0`，而同列表的 `prsMerged`/`prsClosed` 等却用事件派生的 `outputTotals`（`sessionLayout.ts:499-507`）。
  - 实测（`viewer_model_checks.json` 的 `totals`）：一份 100 事件、`totals: {}` 的 map（内含 78 次非 NON_CALL 工具调用、1 个 `vcs.action="pr_create"` 事件和 1 条 `prs` 记录），zod 解析后 `totals.calls=0`，`summarizeEvents` 算出 78 次 calls，但 **Agent picker 显示 0 calls / $0 cost，`outcomeParts` 只输出 `["2 commits"]` 而漏掉 PR created**。
  - 另外 `builder.summary`（`builder.py:934-945`）原样拷贝 `totals.calls` 等进索引行；CLI `import` 会把缺失/ null 的 `totals` 数值子键**写死为 0**（`cli.py:592-595`）。若外部导入 map 带 `totals:{}`，索引行 `calls=0`，`server.py:620-621` `_rows()` 的 `r.get("calls")` 真值过滤会把这份有真实可回放事件的会话**从 `/api/sessions` 列表里彻底隐藏**（`agentplay list` 仍显示）。`format.md` 声明 “`totals` 用于列表/dashboard 免扫 events” 解释了列表信 `totals` 的设计初衷，但把“缺失”自动补成权威的 `0` 并据此隐藏会话属于静默数据语义扭曲，建议列表卡片/索引至少对 `totals` 明显缺省的情况做兜底（或 import 时按事件补全缺失 `totals` 键而不是一律填 0）。

### 2.3 未知字段 strip/passthrough 实测与 zod 改写面

`schema.ts` 中**所有** map 相关 object schema 均链了 `.passthrough()`（顶层 `sessionMapSchema`、`session`、`event`、`targets`、`vcs`、`tasks`、`totals`、`repos`、`files`、`prs`、`agents`，以及列表/批处理各 schema），全文件没有任何 `.strict()` 或 `.catchall()`。

Node 实测（`zod_checks.mjs` → `zod_results.json`）：
- 顶层 `futureTopField`、`session.futureSessionKey`、`totals.futureTotalKey`、`tasks[].futureTaskKey`、`files[].futureFileKey`、`prs[].futurePrKey`、`events[].futureEvKey`、`targets[].futureTargetKey` **8 层全部原样保留**在 `parsed.data` 中（`passthrough` 8 项全 `true`）。`README`/`format.md` “Readers must ignore fields they do not know” 中的“不认识就不影响读取”与“不丢弃字段”均满足；`deriveScopeDoc`/`deriveLensDoc` 用 `{...e}`、`{...a}`、`...map` 展开复制，保留下来的未知字段在 scope/lens 派生后也不丢。
- 两个细节补充（都不是字段被 strip，而是 zod 主动改写已知键值）：
  1. `.default()`/`.catch` 会把部分已知键归一（如未知 `op` 写成 `undefined`、`t` 缺失写成 `0`、补默认 `agent:"main"`/`err:false`）。若未来 viewer 把 parse 后的对象直接再导出，未知扩展字段仍在，但被 `.catch` 擦掉的原始未知 `op` 字符串不会恢复——当前 viewer 导出/分享路径是后端 `agentplay export` 直接读 store 原始 JSON（`cli.py:363-365` 不经过 viewer zod），所以**不会污染 `agentplay export` 产物**。
  2. `.passthrough()` 也允许 map 自带 viewer 内部字段 `srcSeq`。项目已防这一手：入口 `useExplorerScope.ts:46` 先调 `withoutSrcSeq(rawMap)` 再 `stampTasks`（`sessionScope.ts:238`），防外部 map 用自带 `srcSeq` 干扰 `?at=` 定位——设计扎实，不应删除。

另测得 zod 3.25.76 的数值边界：JSON 字面量 `1e400` 经 `JSON.parse` 变成 `Infinity`，zod `z.number()` / `z.number().nonnegative()` **均接受 Infinity**（实测 `t`、`dur`、`cost` 解析后均为 `Infinity`，`Infinity >= 0` 成立）。`t: Infinity` 会破坏时间轴数学（`Infinity - Infinity = NaN`）。Python builder 正常路径用 `int(...)` 不会产生 inf，CLI import 用 `allow_nan=False` 也拦掉了 inf；但手写 JSON `1e400` 能过 zod（P2 加固：给数值 schema 加 `.finite()`，并让 `store._canonical`/`builder.canonical_bytes` 显式 `allow_nan=False`）。

### 2.4 CLI `import` 校验与 viewer zod 脱节（已实测端到端复现，P1）

`cli.py:552-613` `_import_shape_problem` 只做局部形状检查：`events` 每项只查 `kind` 是非空字符串、`t` 是有限数（`math.isfinite`），**不查 `t >= 0`、`seq`、targets 类型、`files` 元素字段、`prs` 元素字段类型、`totals.errorsBySource`/`errorsByClass` 的 record 类型**。

**端到端 PoC**（脚本 `verify_server_cli.py`，真实子进程跑 `python -m agentplay import <file>`，随后从 store 读回 map 并用 viewer `sessionMapSchema.safeParse` 校验；结果见 `py_server_cli_results.json` 的 `cli_import_end_to_end` 与 `check_imported_stored.mjs` 输出）：

| 导入用例（最小 map 上注入） | CLI `import` 退出码 / stdout | 是否进入 `list --json` | 落盘 map 的 viewer zod 结果 |
|---|---|---|---|
| `files: [{"id":"notint","repo":"r0","path":"a.py"}]` | exit 0 / `Imported 1 map(s).` | 是 | **拒收**：`files.0.id: Expected number, received string` |
| `totals.errorsBySource = "corrupted"` | exit 0 / `Imported 1 map(s).` | 是 | **拒收**：`totals.errorsBySource: Expected object, received string`（`.default({})` 不兜错类型） |
| `prs: [{"provider":"github","number":1,"url":123,"seq":0}]` | exit 0 / `Imported 1 map(s).` | 是 | **拒收**：`prs.0.url: Expected string` |
| `events[0].targets = "not-an-array"` | exit 0 / `Imported 1 map(s).` | 是 | **拒收**：`events.0.targets: Expected array` |
| `events[0].t = -50`（负数） | exit 0 / `Imported 1 map(s).` | 是 | **拒收**：`events.0.t: Number must be >= 0` |

后果：用户拿到一个“队友发来的 map”，CLI 明确报成功且列表里能看到会话，点开 viewer 却报 `unsupported_schema`（“This file is not a valid agentplay session map”），提示文案还误导成“格式版本不支持”。注意：这也影响 JSON Schema 合规校验的第三方地图——`_import_shape_problem` 既不调用现成的 `jsonschema`（Python runtime `dependencies = []`，CI/dev 环境有 jsonschema 但运行时零依赖是刻意设计），也没有与 zod 对齐的轻量纯 Python 校验器。建议 import 时复用一套纯 Python 的完整结构校验（与 zod 同规则，或直接做保守的字段类型白名单+数值非负+有限检查），使“能 import”成为“viewer 能打开”的充分条件。

---

## 3. HTTP 与 CLI 接口契约核查

### 3.1 `/api/sessions` 分页（`server.py:629-662`、`store.py:757-759`）

- 排序：`store.rows()` 按 `str(startedAt or "")` 降序，Python `sorted` 稳定（同值按索引 dict 插入序保持）。`_rows()` 过滤 `role not in (subagent, helper)` 且 `calls` 真值。若索引行 `startedAt` 混用带时区偏移与 `Z` 的 ISO 字符串，字符串字典序可能与真实时间序略有偏差（轻微）。
- `pageSize`：`int(...)` 后 `min(200, max(1, size))`；实测 `pageSize=0`→1、`pageSize=-5`→1、`pageSize=99999`→上限 200（测试集 6 行返回 6）、非数字回退默认 50。**没有 400 报错，越界一律静默钳制**（与常见 REST 的 400 风格不同，但行为稳定、不会放大拉取）。
- 游标：base64url JSON `{"o": offset}`。`_cursor_decode`（`server.py:91-100`）对坏 base64/坏 JSON/缺 `o`/字符串非数返回 400 `{success:false, code:"invalid_input", error:...}`（实测通过）。但 `int(...["o"])` 接受 `true`（`int(True)=1`）和浮点 `1.9`（截断为 1）：实测 `{"o": true}` 游标返回 200 并从第 2 行开始（轻微宽松，无安全影响，建议 `isinstance(v, int) and not isinstance(v, bool)`）。
- **后台扫描并发插入导致漏项（残余，P2）**：游标是**偏移量**而非稳定 keyset（如 `(startedAt, sessionId)`）。`agentplay view` 后台扫描向索引写入更新/更新的会话后，后续 offset 页会错位。前端 `parse.ts:14-21` `dedupeSessions` 能去掉“插进新行后重复出现的旧行”（注释只承认重复），但**被挤到前一页已抓区间里的行会永久跳过、漏出本页列表**，`dedupeSessions` 救不回来。触发条件：用户在 `agentplay view` 初始后台扫描尚未结束时翻列表分页。建议 keyset cursor 或记录快照版本号。

### 3.2 `/api/map` batch（`server.py:665-683`、`httpSource.ts:73-80`）

- 服务端 `ids = (q.get("session_id") or [])[:20]`：实测传 25 个 `session_id` 返回 `success: true` 和 **20 个 `maps` 项，且没有任何 `truncated`/截断提示字段**（外部直接调 API 的调用方若数错会静默漏 map）。
- 前端 `httpSource.maps` 自己也 `ids.slice(0, SESSION_MAP_BATCH_MAX)`（常量 20）静默截断；内部唯一主要调用方 `useSessionExplorerMap` 通过 `mapRequestIds` 只请求选中项 + 后面 2 个（共 3 个，远小于 20），所以产品内不会触发 20 上限问题，属于 API 对外契约不严格（P2：超过 20 返回 400 或在响应中显式标出未处理 id）。
- 部分失败语义：未知 id 返回 `{sessionId, status: "not_found"}`（zod `sessionExplorerMapMissingSchema` 要求 `status: z.literal('not_found')`，一致）。**残余路径**：若 batch 返回 200 但完全漏掉某 `sessionId`（例如未来服务端出错或截断），`hooks.ts:196-203` 已有 `missingFromBatch` 检查并显式报 `not_found` 错误、同时不误写 `unavailable` 集合——T10 后这块已补齐，实测代码路径完整，不是缺口。

### 3.3 `/api/map-doc` ETag/304 与 `_map_doc_cache` 跨 Store 隔离（`server.py:685-745`、`serve():812`）

**实测结论：`serve()` 正常路径不串 Store，但缓存隔离完全依赖“每次 `serve()` 新建匿名 Handler 子类”这一隐式机制，`ckey` 本身不含 Store 身份，结构脆弱（P2 加固）。**

- 结构：`serve()` 每次执行 `handler = type("Handler", (_Handler,), ...)` 新建子类（`server.py:812`）。缓存读写走 `getattr(type(self), "_map_doc_cache", None)` 并在缺失时赋给 `type(self)._map_doc_cache = OrderedDict()`。`_Handler` 基类上**没有** `_map_doc_cache` 属性，因此每个匿名子类各自拥有自己的缓存 dict。
- **实测 1（跨 Store 相同 cache key）**：构造 Store A（map 的 model 为 `"modelA"`）与 Store B（`"modelB"`），令二者 `session.id`、`row.key`、`contentHash`、`sessionTitle`、`taskTitles` 完全相同，并用 `os.utime` 把两个 map 文件 `st_mtime_ns` 和 `st_size` 设成完全相等（使 `ckey` 六元组 `(sid, contentHash, rkey, sessionTitle, tt, mstamp)` **逐元素碰撞**）。分别经 `serve(port=0, store=stA/B)` 起服务并用 `http.client` 交叉请求：A 两次返回 `["modelA"]`，B 返回 `["modelB"]`（`isolated: true`，`srvA.RequestHandlerClass is not srvB.RequestHandlerClass`）。**当前公开入口无跨 Store 串缓存漏洞。**
- **实测 2（潜在脆弱性复现）**：若两个 Handler 子类共享一个定义在共同父类上的 `_map_doc_cache`（模拟未来重构把缓存提到 `_Handler` 或模块级复用 dict），因 `ckey` 不含 `store.maps_dir`/`base` 路径，Store B 的 `/api/map-doc` **实测返回了 Store A 的 `["modelA"]` 内容**（`shared_cache_class_hazard.cross_store_leak_when_cache_dict_shared_on_base_class: true`）。修复建议极简单：把缓存对象挂到 `_Server` 实例（或 handler 实例持有的 store 上，随 Store 生命周期），或在 `ckey` 首位加入 `str(self.store.maps_dir)` / `id(self.store)`，消除对匿名子类的隐式依赖。
- 缓存键包含 `row.get("sessionTitle")`，而 `_with_task_titles` 实际只用 `taskTitles` 不用 `sessionTitle`（多一个无效维度，无害）。`_map_doc` 有 `self.lock`（注意 `_Handler.lock` 是定义在基类上的**全局共享锁**，所有子类实例共用同一把 `threading.Lock` 保护缓存 dict——线程安全没问题，只是多实例间有轻微锁竞争）。
- ETag/304 实测：首次 200 返回强 ETag（对含 taskTitles 的最终序列化字节算 sha256 前 32 hex）+ `Cache-Control: no-store`；带 `If-None-Match: <etag>` 返回 **304、空 body、保留 ETag 与 `Cache-Control: no-store`**。两个 RFC 细节偏差（P2）：
  - `If-None-Match: *` 返回 **200**（`_static` 同样如此，`server.py:462, 735` 只查 `etag in tags`，未按 RFC 9110 §13.1.2 把 `*` 当作“任何当前表示均匹配”处理）。
  - `Cache-Control: no-store` 与 304 重验证并用语义矛盾（遵守 `no-store` 的浏览器不会保存响应因此通常不发 `If-None-Match`，304 分支实际主要服务自定义客户端）；另外 `do_GET` 在 304 之前已经跑完缓存查询与校验，逻辑正确。
- 缓存文件级隔离也有冗余保障：`Store.get`（`store.py:740-755`）校验 `row.sessionId == session_id`、`_KEY_RE` 限制 `key` 形状、`target.resolve()` 必须 `is_relative_to(maps.resolve())`、且文件内 `doc["session"]["id"] == session_id`。`ckey` 里的 `contentHash`/`mstamp` 在文件被重写后会变化，未见陈旧缓存问题。

### 3.4 HTTP 错误体格式、状态码与前端解析/取消（`server.py`、`httpSource.ts`）

**实测方法矩阵**（`py_server_cli_results.json` `method_and_error_shapes`）：
- 所有 `_error()` 产出的响应统一为 `{"success": false, "code": ..., "error": ...}` JSON（字段为 `error`+`code` 且多带 `success:false`，`schema.ts` 各 schema 对错误响应不参与，由 `httpSource.failure` 专门解析 `code`）。实测 `400 invalid_input`、`403 forbidden`、`404 not_found`、`415 unsupported_media_type` 以及 503 过载拒绝体均符合或保持 JSON（503 过载手写体是 `{"success":false,"code":503}`，注意这里 `code` 是**数字 503 而非字符串**！`httpSource.failure` 检查 `typeof body.code === 'string'`，遇到数字 503 会忽略它并回退到 `'internal_error'`——小的一致性问题，P2）。
- **非统一错误体与状态码**：
  - `PUT /api/sessions`、`DELETE /api/map`、`PATCH /api/map`、`HEAD /api/sessions` 均未定义对应 `do_*`，由 `BaseHTTPRequestHandler.send_error(501)` 返回 **HTTP 501** 且 **`Content-Type: text/html;charset=utf-8` 的 HTML 错误页**（`HEAD` 无 body）。未定义方法应是 **405 Method Not Allowed**（带 `Allow` 头）或 404 JSON，501 + HTML 破坏了 API JSON 错误契约。
  - `POST /api/status`（已知路径但只支持 GET）在 `do_POST` 里直接落到 `if url.path != "/api/account": return self._error(404, ...)`，返回 **404** 而非 405。`do_POST` 对非 `/api/account` 路径也未先跑 `_from_this_machine()`（虽然跨源响应不可读且无写入副作用，但状态码语义不一致）。
  - `OPTIONS /api/nonexistent` 返回 **204**（`do_OPTIONS` 只检查 `startswith("/api/")` 不检查端点是否存在），随后真实 GET 才 404，预检略失真但无安全后果。
- `httpSource.failure`（`httpSource.ts:13-28`）对非 JSON body 有 `try/catch` 回退（404→`'not_found'`，其他→`'internal_error'`），所以遇到上述 501 HTML 时前端**不会二次抛 SyntaxError**，而是优雅归为 `'internal_error'`，只是丢失精确 code。JSON 成功响应有 `content-type` 含 `json` 检查防 SPA fallback HTML 被当 JSON 解析（`httpSource.ts:30-37` 扎实）。
- **超时与取消**：
  - 正面（T10 已修且核实有效）：`httpSource` 的 `get` 与 `fetchMap` 均把 `options.signal` 传给 `fetch`（`httpSource.ts:46-50, 86-90`）；`hooks.ts` 所有 `queryFn`（status、sessions、maps、map doc、promptImages、hookDetail）都解构 TanStack Query 的 `{ signal }` 并传入 source；map doc queryKey 含 `source.id + sessionId + contentHash`（`hooks.ts:150`），切 session 时旧 query 失效触发 abort，`loadDoc` 回调接收当次 `signal`（`hooks.ts:137-147`）且 `doc` queryFn 用 `queryKey` 里的 `sid/hash` 去匹配 batch meta（防错拿别的 session meta）。`fetchMapWithRetry` 的 `isUrlFailure` 只认 `TypeError` 或 `code==='expired'`，abort 抛出的 `DOMException(AbortError)` 不会触发重试。**慢请求覆盖新 session 的残余路径未发现。**
  - 残余缺口（P2）：viewer 代码里没有任何客户端**超时**定时器（`setTimeout`/`AbortSignal.timeout` 在 `viewer/src/data` 非测试代码中为 0 命中）——所有超时完全依赖服务端 TCP 连接行为；若对端代理半开或无限挂起 body，`fetch` 会永久挂起（服务端自身有 15 s handler socket timeout 和 2 s body read timeout，本地直连通常能兜底，但跨源静态 viewer 经代理时不保证）。`account.ts` `fetchAccount`/`postAccount`/`probeServer` 的 `fetch` 也未带 signal/timeout（`postAccount` 等用户点击场景服务端 `account.py` 有 `TIMEOUT_S` 限制，风险低）。

### 3.5 CLI `--json` 纯净度、退出码与字段暴露（`cli.py`）

- **`build --json` stdout 纯净度（实测通过）**：真实子进程 `python -m agentplay build --json --agents claude-code` 产出 `json.loads(stdout)` 直接解析成功（`stdout_pure_json: true`）。所有进度条写 `sys.stderr` 且仅 `isatty()`（`cli.py:104`），日志 `_LogHandler` 绑定 `sys.stderr`（`cli.py:143`），store 修复提示全部 `file=sys.stderr`，`main()` 默认忽略 warnings。AST/文本扫描确认 `src/agentplay` 内非 `sys.stderr` 的 `print` 均为用户面向输出（`view`/`list`/`export`/`import`/`agents`/`reindex`），无混写 stdout 的日志。
- **`build` 退出码对部分失败报 0（实测复现，P1/P2 交界，定 P1）**：`cli.py:734` `return 0 if rv is None or isinstance(rv, pipeline.BuildReport) else int(rv)` 对一切 `BuildReport` 一律返回 0。
  - 实测 1（会话构建抛异常）：3 个候选会话中注入 1 个 `build_map` 抛 `ValueError`，`cli.main(["build","--json"])` 输出 JSON `"failed": 1, "built": 2` 并附 `errors` 数组，但 **`main()` 返回码为 0**（进程即 `exit 0`）。
  - 实测 2（文件无法识别）：目录内 2 个正常 JSONL + 1 个 `broken.jsonl`（5 行坏 JSON），子进程 `build --json` 退出码 0，`skipped_files: 1`（`detection_failed`），warning 写 stderr、stdout 仍是纯 JSON。
  - 对比同文件内 `import`（部分成功仍 `return 1`，`cli.py:512` 与文案 `imported N map(s) before the error`）和 `list`（索引损坏无行返回 1，`cli.py:305`），`build` 的机器契约明显不一致：CI 里 `agentplay build --json` 不看 stdout 就无法发现会话构建失败，而 README 对 `--json` 只写 “machine-readable output”、未写明“部分失败退出 0 需自查 `failed` 字段”的规则（文档未给免责约定，故定为契约缺口而非预期行为）。建议 `rep.failed > 0` 时返回非零（或单独定义退出码 1=部分/全部构建失败、2=参数错误，并在 README 明确 `skipped`/`skipped_files` 属正常过滤不影响退出码）。注意 `BuildReport` 也是 `view` 后台扫描 `cmd_build(quiet=True)` 的返回类型，需确认只影响 `main` 退出映射不影响后台线程。
- `list --json`（`cli.py:308`）输出 `json.dumps(rows)` 原始索引行，实测包含 `taskTitles`（每段 prompt 前 60 字符的列表）与 `sourcePath`（完整本地转录路径）以及 `key`、`sourceMtime` 等内部字段，而 `/api/sessions` 用 `_public_row`（`server.py:110-116`）明确剥掉了 `key`/`sourcePath`/`sourceMtime`/`signals`/`imported`/`taskTitles` 只保留 `sessionTitle`。
  - 这是本机用户主动在终端/管道执行 CLI 读取自己机器数据，**不构成越权安全漏洞**；但机器接口契约上 `list --json` 泄漏了 `--no-titles` 以外的 prompt 片段（如果调用方把 `list --json` 当不含 prompt 的摘要转发到日志/CI 输出，会把 prompt 前 60 字带出去）。建议在 README 明确 `list --json` 是完整索引 dump（含本地标题与路径），或提供干净摘要字段并文档化；最低成本是文档说明。定 P2/说明项。

---

## 4. 安全审计发现

### 4.1 XSS 与危险 URL 协议：未发现可利用漏洞（防线已扎实）

**Grep 覆盖**（`viewer/src` 下 `*.ts`/`*.tsx`）：`dangerouslySetInnerHTML`、`eval(`、`new Function`、`document.write`、`outerHTML` **生产代码 0 命中**（`innerHTML` 仅出现在 4 个测试文件里的 `document.body.innerHTML = ''` 清理）。生产 `<a` 标签仅 5 处：`PlatformBanner`/`AccountGate`/`LockedBlock`/`FixNowDialog` 的 `connectUrl`/`researchUrl`（来自 `entelligence.ts` 固定 https 常量拼接参数）以及 `SessionHeader.tsx:152` 的 PR 链接。SVG 内无 `<a>`/`foreignObject` 注入路径。

**外部/转录可控 URL 字段核查**：
- `prs[].url`：
  - zod 层确实不限制协议（`url: z.string()`），实测 `prs[0].url = "javascript:alert(1)"` 经 `sessionMapSchema.parse` 后原样保留——因此安全边界**依赖渲染端而非 schema 层**。
  - 渲染端唯一入口：`SessionHeader.tsx` `PrMenu` → `prMenuItems`（`sessionLayout.ts:468-480`）→ **`safeLinkUrl`**（`sessionLayout.ts:456-465`）：`new URL(url)` 后要求 `protocol === 'https:' || protocol === 'http:'`，否则返回 `null` 渲染纯文本 `<span>`。单测已覆盖 `' JavaScript:alert(1)'`、`data:text/html,<script>x</script>`、`javascript:alert(1)`（`sessionLayout.test.ts` 与 `SessionHeader.test.tsx`）。合法链接带 `target="_blank" rel="noopener noreferrer"`。点击才跳转、`javascript:`/`data:` 根本进不了 `href`。
  - 参考 builder 侧 PR URL 来源也受正则强约束：`_PR_URL`（`_builder_rules.py:525-529`）强制 `https?://` 且 host 限定 github.com / 含 gitlab 的主机 / bitbucket.org；MCP 结构化 PR 结果 `_structured_creation_url`（`produced.py:455-478`）对 `html_url`/`url` 用 `_GH_PR.fullmatch` 并核对仓库名与 PR 号一致。纵深防御完整。
- `artifact` 事件 `url`、事件 `url`、`prs[].url` 在详情/描述里只以文本 `detail: e.repo ?? e.url ?? 'pull request'`（`sessionMapModel.ts`）出现，未作为 `<a>` href。`repos[].remote` 未用于任何 `<a href>`（仅文本/警告信息），SSH URL 不会被当成链接点击。
- `httpSource.fetchMap` 中服务端返回的 `meta.url`：`absolute = /^[a-z]+:\/\//i.test(meta.url)`，绝对 URL fetch 时 `credentials: 'omit'`（`httpSource.ts:85-89`），相对 URL `credentials: 'same-origin'`；`fetch` 本身不支持也不执行 `javascript:` scheme；`maps.ts` 的 `fetchMapWithRetry` 拿到新 URL 后统一走 `source.fetchMap`，未绕过此封装。
- `sessionTitle` / `taskTitles` / `sourcePath` / `hook-detail` 的 `message`/`command`：
  - `/api/sessions` 经 `_public_row` 剥掉了 `taskTitles` 和 `sourcePath`，只保留 `sessionTitle`。
  - `sessionTitle` 在 `SessionList.tsx:278` 作 React 文本子节点 `{sessionTitle(s)}`、`:302` 作 `aria-label` 属性值（React 属性自动转义），以及 `SessionHeader.tsx` 的 `title={`${title}\n${stamp}`}` 与文本子节点——全部处于 React 转义上下文，无 SVG `<title>` 特殊注入或 HTML 解析路径。
  - `tasks[].name`（由服务端合并的 prompt 标签）在 React 中作为文本/`title` 属性展示；hook 详情自由文本走 React 文本插值。`/api/prompt-image` 图片响应带 `Content-Security-Policy: default-src 'none'; sandbox` 与 `Cross-Origin-Resource-Policy: same-origin`，防止图片 URL 被直接导航成脚本载体（且服务端按真实图片魔数/`read_image` 校验返回图片 Content-Type）。
- `?server=` 参数防钓鱼/防外联：`App.tsx:40-42` `serverBaseForParam` 强制 `isLocalBase(p)`（`account.ts:53-60` 仅允许 `http:`/`https:` 且 hostname 属于 `127.0.0.1`/`localhost`/`[::1]`/`::1`），攻击者发链接 `...?server=https://evil.example` 会被忽略（仅显示警告），防止把伪造远端服务器的 map/会话内容渲染成受害者自己的数据。此设计非常扎实。

### 4.2 脱敏残余边界（重点：`_shell_verb` 参数值泄漏，已端到端复现）

#### 4.2.1 已实测复现：全局 flag 的值落入 `verb` 子命令槽位（P1）

- 代码位置：`python/src/agentplay/_builder_shell.py:282-353` `_shell_verb`。
  - 分词后先剔除环境变量赋值与含 `=` 的词（`:336`），跳过 `sudo`/`timeout` 等部分 launcher 选项，但随后计算多动词工具的子命令时（`:345-349`）：
    `sub = next((w for w in words[1:] if not w.startswith("-") and "/" not in w), "")`
    它只排除 `-` 开头和含 `/` 的 token，**没有跳过 `-C`、`--prefix`、`-n`、`--repo`、`-R`、`--context`、`--directory` 等选项的下一个参数值**。
  - 对比同项目 `_builder_rules.py:590` `vcs_action` 用的是 `cli_positional_args(words[1:], GIT_VALUE_OPTS if head=="git" else GH_VALUE_OPTS)`——**VCS action 解析正确跳过了 `GIT_VALUE_OPTS` 的值，唯独给 map `verb` 字段用的 `_shell_verb` 没复用这套选项感知逻辑**。
  - `_VERB_SHAPE`（`[A-Za-z0-9_.+-]{1,32}(?: [a-z][a-z0-9-]{0,24})?`）只限制了字符形状（不含空格/`_`/大写），挡不住形状像单词的参数值。
- **最小 PoC 实测输出**（`verify_contract_redaction.py` 直接调 `_shell_verb`）：

| 输入命令 | 实际输出 `verb` | 泄漏的参数值类型 |
|---|---|---|
| `git -C customersecret log` | `git customersecret` | `-C` 目录名（纯字母无 `_`/`/` 时） |
| `git -C private_repo status` | `git`（`_` 不匹配子命令 regex，降级） | 未泄漏（偶然兜底） |
| `npm --prefix mysecretpkg install` | `npm mysecretpkg` | `--prefix` 值（内部包名/目录名） |
| `kubectl -n prod-database get pods` | `kubectl prod-database` | `-n` 命名空间名（`prod`/`staging`/`prod-database` 极常见！） |
| `gh -R secretrepo pr list` / `gh --repo secretrepo pr list` | `gh secretrepo` | `-R`/`--repo` 值（无 `/` 的单段仓库名） |
| `docker --context prodctx ps` | `docker prodctx` | `--context` 值（部署环境名） |
| `uv --directory myproj run pytest` | `uv myproj` | `--directory` 值 |

- **端到端 map 污染确认**：把上述命令作为 `Bash` `tool_use` 写进合成 Claude JSONL，调用 `builder.build_claude_code_map` 分别在 `path_mode` 为 `relative`、`dirs_only`、`hashed`（带 key）下构建并 `json.dumps` 序列化整份 map——**三种模式生成的 JSON 全部包含 `"git customersecret"`、`"kubectl prod-database"`、`"npm mysecretpkg"`**，`leaks_customersecret`/`leaks_prod_database`/`leaks_mysecretpkg` 均为 `true`。`pathMode` 只哈希文件路径，完全不保护 `verb`。
- 对照其他边界测试均干净：环境变量赋值 `FOO=secretbar` 剔除、`python -c '...'` 代码不进入、`cat /etc/passwd | grep root > /tmp/out` 只出 `cat`、`cd /private/tokenpath && pytest` 出 `pytest`、`env SECRET=hello123 aws s3 ls` 出 `aws s3`、`git --git-dir=/srv/secretrepo.git log` 因路径含 `/` 或 `=` 正确出 `git log`。同 map 中 `SUPER_SECRET_PROMPT_TEXT` 未泄漏。
- **安全定级论证（按纪律区分前置条件与影响）**：
  - 攻击者/触发前置条件：用户（或被 prompt injection 诱导的用户 agent）在会话中执行了带前置取值 flag 的 shell 命令（日常开发里 `kubectl -n prod get pods`、`git -C repo log`、`gh --repo foo pr list` 极其常见，无需恶意攻击者也有泄漏）；若由攻击者通过恶意仓库 README/提示注入驱动，攻击者可控输出的字符集也被限制在 `[a-z][a-z0-9-]{0,24}` 单词 token，**无法用它外带任意密码/多词 prompt**。
  - 受害动作：用户 `agentplay export`（含 `--path-mode dirs_only` 以为已脱敏）把 map 发给他人或公开分享。
  - 实际影响：内部命名空间名、项目/目录名、环境上下文名、单段私有仓库名进入本不应含命令参数的 map；违反 `format.md` 硬规则 2 “Never flags, paths or values”、README “command arguments ... never” 与 `--path-mode dirs_only` 的隐藏命名预期，符合 `SECURITY.md` 自定义的 “command arguments” 类安全问题。
  - 缓解因素：不泄漏 prompt 全文、文件内容或工具输出；不含大写/`_`/路径分隔符/参数值中的复杂 secret（如 UUID 含 `-` 但常以数字开头，若 `sub` 以字母开头则 UUID 首段也可能匹配前 25 字符——如 `env-7f3a9b...`）；本地 `agentplay view` 自身本来就只给用户自己看，泄漏只发生在导出/分享环节。
  - **定级：P1（上线测试前强烈建议修复的脱敏契约漏洞，非 P0）**。修复方向：`_shell_verb` 子命令查找复用 `cli_positional_args` 或补齐各 `_MULTI_VERBS` 常见取值选项表（`git` 已有 `GIT_VALUE_OPTS`，`kubectl`/`npm`/`docker`/`gh` 同理），并为上述 7 组命令补 builder 脱敏回归测试。

#### 4.2.2 路径折叠、`pathMode` 与 `repos[].remote`（实测未发现越界泄漏）

- **仓库外路径与 `..`**：构造转录读取 `C:\Users\you\Documents\private_plan.txt`、`C:\Users\you\.claude\projects\foo\memory\m.md`、`/Users/you/Documents/notes.md`、`/tmp/scratchfile.txt`（在非仓库 cwd 下），三种 `path_mode` 下 map JSON 均不含 `VictimUserName` 或 `victimposix`：未命中仓库的绝对路径一律走 `MapBuilder.target` → `{"scope":"outside","label":_outside_bucket(...)}`，仓库外文件**不会**生成 `files[]` 路径项，只会产生粗粒度桶标签（`outside-repo`、`/tmp (scratch)`、`~ (home)`、`~/Documents` 等）。`relative` 下仓库内路径经 `os.path.relpath` 计算且 `rel.startswith("..")` 直接丢弃返回 `None`（`builder.py:211-212`），杜绝 `../../` 逃逸仓库根。
- `_outside_bucket`（`_builder_rules.py:309`）Windows 小细节（非泄漏）：对含正斜杠 `/` 的字符串匹配 `/tmp`、`/.claude/` 和 `f"{home}/{folder}"`，当本机为 Windows 且 `path` 用反斜杠时 `.claude` 桶和 `~/Documents` 桶匹配不上而落入 `~ (home)` 或 `outside-repo`（标签更粗，但从不反向暴露路径或用户名，属隐私安全的降级，可不修或仅统一分隔符提升标签准确度）。`Path.home()` 在测试中已隔离，未触碰真实家目录。
- UNC/网络路径：`_is_remote_path` 在 `MapBuilder.target`（`builder.py:189`）、`RepoResolver.resolve`（`_builder_rules.py:139`）和 `_shell_paths` 多处拦截 `\\host\share` 及混合分隔符变体，直接给 `outside-repo` 不碰文件系统，杜绝了转录驱动的 SMB 出站连接（也不泄漏用户凭据到恶意 SMB 服务器）——非常扎实，切勿回退。
- `repos[].remote`（`RepoResolver._remote`，`_builder_rules.py:164-215`）实测：
  - `https://alice:tok123@example.com/org/repo.git` → `remote: "org/repo"`：**userinfo 用户名和密码 token 被剥离**，未泄漏。
  - `git@github.com:acme/secretproj.git` → `"acme/secretproj"`；`ssh://git@internal.example.com/org/secretproj.git` → `"org/secretproj"`（`scheme://user@host/` 前缀剥离）。
  - 本地路径 remote `/home/you/privateclone.git` → `_is_local_remote` 识别，返回 `""`（builder 里 `slug or None` 写为 `None`，不记录所有者家目录路径）。
  - **唯一保留用户名的分支（代码可证）**：非三大平台的 **scp 风格 SSH URL**，如 `git&#64;internal.example.com:org/secretproj.git` → `remote` 实测为 `"git&#64;internal.example.com:org/secretproj"`（第一组正则只认 github/gitlab/bitbucket，第二组 `^[a-z]+://` 不认 scp 风格，于是 `user@host:` 段留下且 `_safe_label` 允许 `@`/`:`）。
    - 评估：`format.md` 和 `README` 均明确声明“map 包含 repo names and remotes，每个 path mode 都保留”，README 还说“敏感就分享前删掉 `repos[].remote`”（viewer zod `remote: optStr` 缺失 `remote` 完全兼容）。`git@` 是 SSH 通用用户名（极少是真人姓名，但内部域名 `internal.example.com` 会暴露），属于**文档声明保留的元数据**，不算未声明泄漏。建议（P2/文档）：在 README 的 remote 提示中顺带说明“非 GitHub/GitLab/Bitbucket 的 scp 风格 remote 可能含 `user@内部域名` 前缀”，或在 `_remote` 里对 scp 风格统一剥离 `^[^@/]+@` 与 host 段（注意 `repo` 键变化对同仓聚合的影响）。`README` 让普通用户手动“Remove the repos[].remote field before sharing”对 JSONL/map 手工编辑门槛偏高，可在 `export` 提供 `--strip-remote` 之类便利选项（加固建议，非漏洞）。

### 4.3 本地端点数据暴露面与门禁边界（`server.py` 实测）

**门禁链路（`do_GET` `server.py:498-518`）**：
1. 所有 `GET`（包括静态页和 API）先过 `_from_this_machine()`（`server.py:472-477`）：客户端 IP `_is_loopback` **且** `Host` 通过 `_local_origin`（白名单精确集合 `{127.0.0.1, localhost, [::1]}` + 合法端口，拒绝任何 `/` 或怪字符）**且** 若带 `Origin` 则必须 `_allowed_origin`（仅本服务同端口各 loopback 名或 `AGENTPLAY_DEV_ORIGINS` 显式配置项）。
2. `/api/` 路径再过 `Sec-Fetch-Site` 门：`site` 非空且不在 `{same-origin, none}`（`cross-site`、`same-site` 都被拒）且 `Origin` 不是 `_allowed_origin` 时返回 403。
3. 敏感子资源（`taskTitles` 合并、图片、hook 原文）二次依赖 `do_GET` 统一门禁（`_image_source` 里再次调 `_from_this_machine()`），且 transcript 路径必须来自 `store.index` 行（不接受请求传路径），resolve 后必须位于 `discover.claude_roots()` 目录内、以 `.jsonl` 结尾、非 imported 且 `agentTool == 'claude-code'`——即使手改用户可写的 `index.json` 把 `sourcePath` 指向任意私人文档 `.jsonl` 或路径逃逸，也会被 404 拒绝。

**实测矩阵（`verify_server_cli.py`，`http.client` 直连）**：
- `/api/status`、`/api/sessions`、`/api/map`、`/api/map-doc`、`/api/prompt-images`、`/api/prompt-image`、`/api/hook-detail`、`/api/account` **8 个端点**在 `Sec-Fetch-Site: cross-site`（无 Origin）和恶意 `Host: evil.example` 下**全部返回 403**，无遗漏出口。
- 其他 Host 绕过变体全部 403：`127.0.0.1.evil.example.com`、`//127.0.0.1`、带其他本地端口（如 `Origin: http://127.0.0.1:9999`）的 Origin 也 403（`_allowed_origin` 注释明确不信任本机其他端口服务，防本机恶意页面读数据）；`Host: localhost:<port>`、`Host: 127.0.0.1:<port>` 通过。
- 携带 `Sec-Fetch-Site: cross-site` 但同时带本服务真实 `Origin: http://127.0.0.1:<port>` 的请求返回 200 且带 `Access-Control-Allow-Origin: <该 origin>`——只有显式允许的 origin 才得到 CORS 回显。
- 错误响应同样经过 `_json`：带 `Cache-Control: no-store`、`Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`、`Cross-Origin-Resource-Policy: same-origin`，且 `end_headers()` 对所有响应（含 `send_error` 生成的 HTML）补 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: no-referrer`。
- **POST `/api/account`**：要求 loopback peer + `_allowed_origin(Origin)` + `_local_origin(Host)` + `Content-Type: application/json` + 0<size<=4096；无 Origin 的本地 POST 实测 403，跨源简单请求（text/plain）415，chunked body 被预读 drain 后仍走长度/大小限制。除 `~/.agentplay/account.json` 外无其他写接口；`POST` 对未知路径只 404 不写盘。
- **HEAD/OPTIONS 不泄漏数据**：`HEAD` 未定义处理函数，返回 501 且空 body；`OPTIONS` 仅对通过 `_allowed_origin` 和 Host/loopback 校验的请求返回 204，否则 403 JSON 且无 CORS 放行头。
- **非 loopback 绑定**：CLI `view` 没有 `--host` 参数，`cmd_view` 调 `serve(args.port)` 默认 `host="127.0.0.1"`；即使第三方代码调 `serve(host="0.0.0.0")`，`_from_this_machine` 与 `POST`/`OPTIONS` 的 `_is_loopback(self.client_address)` 仍要求对端 IP 是 loopback——非本机网络客户端全部被 403（同时 `_public_row`/`_with_task_titles` 也不会把 prompt 标签交给非 loopback 对端，fail-closed 设计一致）。

**能否被外部网页 `<script>`/`<img>` 无 Origin 简单 GET 侧信道读取？结论：现代浏览器下不能读响应体，不能夸大普通 CSRF。**
- 现代浏览器对跨站 `<script>`/`<img>` GET 自动带 `Sec-Fetch-Site: cross-site` → 服务端直接 403。
- 假设老浏览器不带 Fetch Metadata：跨源读取响应受浏览器 **SOP** 限制（无法 `fetch`/`XHR` 读 body，JSON 顶层为对象字面量也构不成可执行脚本，且响应有 `X-Content-Type-Options: nosniff` + `application/json` 使 `<script>` 拒绝执行）；`<img>` 侧还被响应头 `Cross-Origin-Resource-Policy: same-origin` 拦截嵌入。`<img>` 加载成功本身最多构成“某 sessionId 是否存在”的状态码像素 oracle（图片端点只对 Claude 本地转录且有特定 turn/i 才 200，且 Sec-Fetch-Site/CORP 已双重拦截）。
- **威胁模型边界（必须如实说明）**：本服务无认证 token，**本机任意非浏览器进程**（curl、脚本、已在本机运行的其他程序）只要不带 `Sec-Fetch-Site` 或使用 `Sec-Fetch-Site: none`、连 127.0.0.1、带 `Host: 127.0.0.1:<port>`（实测 `plain_local_no_origin_no_site` 与 `site_none` 均返回 200），就能读取全部 API（含任务标签与 hook 详情）。这是本地未鉴权只读服务的既定模型（Host/Origin 门防的是浏览器跨站与 DNS rebinding，不防已在本机执行代码的进程）。若公开测试期间把“本机多进程沙箱隔离”纳入威胁模型才需引入启动随机 token；按当前威胁模型属已知设计而非漏洞。

**门禁误伤导致的跨源功能缺陷（代码+头部级实测复现，P2）**：在文档记载的 Vite dev / `?server=` 跨源模式下（如 viewer 在 `http://localhost:5173`，`AGENTPLAY_DEV_ORIGINS=http://localhost:5173`）：
- JSON API `fetch` 会带 `Origin: http://localhost:5173`，`_allowed_origin` 放行且 `_send_cors_headers` 回显 ACAO——实测 `/api/status` 200 + ACAO 正确、preflight 204。
- 但粘贴图片用 `<img src="http://127.0.0.1:<port>/api/prompt-image?...">` 加载（`PromptImages.tsx:134-135`），**浏览器对 `<img>` GET 不发送 `Origin` 头**，只发送 `Sec-Fetch-Site: cross-site`、`Sec-Fetch-Mode: no-cors`、`Sec-Fetch-Dest: image`。模拟这组真实 `<img>` 请求头请求 `/api/prompt-image`（已配 `AGENTPLAY_DEV_ORIGINS`，且测试行具备有效 `sourcePath`），实测返回 **403**（`do_GET` 的 `Sec-Fetch-Site` 分支要求 `_allowed_origin(self.headers.get("Origin"))`，无 Origin 时不放行 `cross-site`）。即便放开这一层，`_bytes`（`server.py:415-425`）还设置了 `Cross-Origin-Resource-Policy: same-origin`（且未调用 `_send_cors_headers`），跨源 `<img>` 也会被 CORP 拦截。
- 影响：跨源 dev / `?server=` viewer 里粘贴图片永远触发 `<img onError>`，降级显示为“unavailable”（`PromptImages.tsx` 注释自称所有加载失败都落进 unavailable 所以 UI 不报错，但用户会以为图片不存在）。E2E 若只测 JSON API 或同源部署就会漏掉它。属安全门对合法场景的误伤（安全方向 fail-closed 正确），建议对 `Sec-Fetch-Site: cross-site` 且 `Sec-Fetch-Dest: image` 的 `/api/prompt-image` 请求校验 `Referer` origin 属于 `_allowed_origin`（或将 CORP 改为按允许 origin 精确放行并配合 `crossorigin` 属性/CORS），同时保持非允许来源 403。定 P2（若公开测试主打跨源 viewer 连本地 server 工作流则可上调 P1）。

### 4.4 导入/文件输入与资源安全（`cli.py`）

- **gzip 解压上限存在且有效**：`_read_imported_map`（`cli.py:526-547`）先查文件 `st_size > 64 MiB` 拒绝；`.gz` 走 `gzip.open` 后 `gz.read(MAX_IMPORT_DOC_BYTES + 1)`（上限 256 MiB + 1 字节）流式读取并判断超长，**不会一次性把整个无限 gzip 流吞进内存**。用把模块常量临时调小到 1 MiB 的测试验证：2 MiB 零字节压缩包（仅 2,068 字节，压缩比约 1015:1）解压被截停并抛 `ValueError: expands past the 1 MB cap`。非 gzip 文件先 `stat` 再 `read_bytes`（本地用户主动指定路径，TOCTOU 无实际威胁）。前端 `parse.ts` 也有对应的流式下载 64 MiB 与解压 96 MiB 上限，且边下边停（`readResponseBytes`/`gunzip`）。
- **残余内存放大风险（P2）**：默认 `MAX_IMPORT_DOC_BYTES = 256 MiB` 允许一个几十 KB 的 gzip 解压成 256 MiB JSON。Python `json.loads` 把 256 MiB JSON 解析成 dict/list/str 对象图的峰值内存通常是原始文本的 **4–10 倍（可达 1.5–2.5 GB+）**，随后 `_import_shape_problem` 的 `json.dumps(doc, ...)` 和 `content_hash` 又各生成一份完整字符串/bytes（再增数百 MB）。前置条件：用户主动对本地下载/收到的恶意 `.json.gz` 执行 `agentplay import`（或拖入超大 JSON 到 viewer，viewer 侧上限 96 MiB 较小）。影响：CLI 进程 OOM 崩溃（不波及已存数据，因为校验通过前不会 `store.put`）。建议 CLI 解压上限向 viewer 看齐（如 64–96 MiB）或用流式/分块解析，属健壮性改进而非高危漏洞。
- **JSON 嵌套深度（实测安全）**：10 万层嵌套数组 `'['*100000 + ']'*100000`，Python `json.loads` 抛 `RecursionError`（实测 Python 3.14.7 报错 `Stack overflow ... while decoding a JSON array`），`cmd_import` 的 `except (OSError, EOFError, ValueError, RecursionError)`（`cli.py:390`）**显式捕获了 `RecursionError`**，打印一行 stderr 并返回 exit 1（`break` 后仍会 `st.save_index()` 保存此前已成功导入的文件，不会留孤儿 map 不进索引）。嵌套 dict 在 `json.dumps(..., allow_nan=False)` 阶段的二次 `RecursionError` 也在 `_import_shape_problem` 内单独捕获（`cli.py:586`）。非 JSON/截断 gzip 抛 `EOFError` 同样在捕获元组内（对应 R1-B-02 已修项，核实边界有效）。
- **非有限数与 UTF-8 边界**：`_import_shape_problem` 用 `json.dumps(doc, allow_nan=False, ensure_ascii=False).encode("utf-8")` 一次性拦掉 `NaN`/`Infinity` 与孤立 surrogate（实测 `dur: 1e400` 被正确拒绝为 `contains a non-finite number`）。但注意 `_import_shape_problem` 只把 `_TOTAL_NUMERIC_KEYS` 非有限检查放前面，`totals` 里其他键（如 `delayMs`）出现负数照样放行；`events[].t` 允许负数（前面已复现）。`export -o` 任意路径覆盖：CLI 用户显式传 `-o PATH`，属预期功能，不算路径穿越漏洞（CLI 默认文件名已用 `re.sub(r'[^A-Za-z0-9._-]+', '_', sid)` 把 session id 清洗成安全文件名，`cli.py:366`，无目录分隔符注入）。

### 4.5 SQLite 连接与 SQL 拼接核查（AST 全量扫描）

- 对 `python/src` 全部 `.py` 做 AST 扫描，找 `.execute/.executemany/.executescript` 中第 1 个参数为 f-string/非字面量或 `executescript` 的调用：**全代码库只有 2 处**：
  1. `materialize/_cursor_store.py:143` `f"SELECT id, data FROM blobs WHERE id IN ({marks})"`，其中 `marks = ",".join("?" for _ in chunk)`，第 2 个参数传 `chunk` 绑定值（且 chunk 上限 500，远低于 SQLite 变量上限）。
  2. `materialize/_opencode.py:68` `f"SELECT message_id, data FROM part WHERE message_id IN ({marks}) ..."`，同样纯 `?` 占位符 + 参数列表绑定。
  其余全部 SQL 都是纯字符串常量（含 `WHERE session_id = ?`、`WHERE key = ?`）。**不存在把 session_id 等外部字符串 f-string 拼进 SQL 的注入面。**
- 连接只读性：
  - `_cursor_composer.py:399, 414`、`_cursor_store.py:152`：对副本（或原库）用 `sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)`。`as_uri()` 会对路径里的 `?`/`#` 做百分号编码，不会破坏 URI query 结构。直接读原库处用了 `mode=ro` 且 WAL 通过 copy 策略处理的逻辑有注释说明（`_opencode.py:113-128`）。
  - `_opencode.py:128` 在私有临时目录的副本上 `mode=ro`。
  - `_trae.py:110` 在 `tempfile.TemporaryDirectory` 内的副本上 `sqlite3.connect(str(copy))`（未加 `mode=ro`/`uri=True`，但 `uri=False` 下就是普通文件路径打开），只执行常量 `SELECT value FROM ItemTable WHERE key = ?`，退出即 `con.close()` 并由上下文管理器删除临时目录——副本可写无副作用，风险极低（可用性加固建议统一 `mode=ro` 和 `PRAGMA query_only = ON`）。
- 恶意 trigger/视图/扩展：SQLite **trigger 只在 INSERT/UPDATE/DELETE 时触发，纯 SELECT 不会执行 trigger**；VIEW 展开也只能是 SELECT 表达式。SQLite 默认不加载外部扩展（Python `sqlite3` 需显式 `enable_load_extension(True)` 才能 `load_extension`，代码未调用），恶意 DB 无法注册任意本地函数或执行命令。能构成的最坏情况是病态递归视图导致单次查询 CPU/SQLite 栈消耗（本地用户自己的 agent DB，且 materializer 有超时/错误捕获边界），不构成代码执行漏洞。结论：SQLite 输入面**扎实**，加 `PRAGMA query_only=ON` 属锦上添花。

---

## 5. 性能与规模上限核查

### 5.1 首跑发现与 Python 构建性能（单线程、重复读文件）

**代码结构复杂度**：
- `pipeline.build_all`（`pipeline.py:160-233`）：`discover.materialize_all` → 新建 `discover.local_source`（每次 `build_all` 都新建 `LocalSource` 实例，`source.py` 内 `_file_index` 与 `_spans_cache` 均只在内存存活于该实例）→ `discover.candidates(source)` 消费 `iter_session_refs()` → 触发 `_build_index()`（`source.py:255`）对全部相关 home 做目录 `rglob`/`glob` 并对每个 JSONL 做头部读取与 `detect_agent` 内容嗅探，再 `out.sort(key=mtime, reverse=True)`（`O(F log F)`）→ **串行 for 循环逐会话 `build_map`**（`pipeline.py:195`），没有任何进程池/线程池并行（builder 大量 CPU 密集 JSON 解析/正则，GIL 下线程池也难提速，CPU 并行需多进程）。
- 单次 `build_all` 复杂度约为 `O(全量转录头嗅探) + O(待建会话总 JSONL 字节 × 单线程解析系数) + O(索引 JSON 序列化与原子替换)`；`build` 增量只跳过 `store.is_fresh` 的会话构建，但**跳不过 `_build_index` 对全部文件的内容嗅探/头部打开**（`is_fresh` 在候选列表建完之后才判断）。

**200 会话合成实测**（`verify_perf_python.py`，200 个 Claude JSONL、共 3.94 MB、每个 61 行含 30 个 Bash tool_use/result 对；用 `sys.addaudithook` 精确统计 `open` 事件并对函数分阶段计时）：

| 阶段 | 冷构建耗时 | Claude 目录文件 `open` 次数 | 平均每会话打开次数 | 说明 |
|---|---|---|---|---|
| `candidates`（含 `_build_index` 全量发现） | 0.217 s（独立新 `LocalSource` 单次 `iter_session_refs` 为 0.208 s） | 200 | 1.0 | 每文件 stat + 打开读头嗅探一次 |
| `build_map`（200 个 `build_claude_code_map`） | **3.182 s**（占总冷耗时 58%） | **400** | **2.0** | `_read_claude_transcript` 全行解析 1 次（`_builder_claude.py:192`）+ **`_claude_role` `transcript.read_bytes()` 整文件再读 1 次**（`:546`） |
| `local_titles`（200 次标题/任务名读取） | 0.214 s | **200** | 1.0 | `_claude_head_titles`（`discover.py:459`）再打开读前 4001 行 |
| **冷 `build_all` 整体** | **5.464 s**（built=200, failed=0，平均 **27.3 ms/会话**） | **800** | **4.0 次** | 其余约 1.85 s 花在索引/save/统计/fixture 访问等 |
| **热 `build_all`（200 个全部 fresh）** | **0.259 s**（unchanged=200） | **200**（全部在 `_build_index`） | **1.0 次** | `_build_index` 占 0.210 s ≈ **热运行总耗时 81%**，完全没有构建却仍打开并读头全部 200 个 JSONL |

（注：测试 fixture 为合成数据；`map_opens` 审计项因 `_atomic_write` 走 `tempfile.mkstemp`/`os.open` 而非内建 `open` 显示 0，不代表没写盘——每会话确实原子写 1 个 map 文件，`save_index` 整批只做 1 次三方合并原子写。）

**瓶颈归因与规模外推**：
- 数千会话下，**冷构建主瓶颈是单线程 CPU 与重复 JSON 解析**（`build_map` 3.18s/200 ≈ 16ms/会话在 61 行的小转录上——真实转录更大，CPU 随转录大小线性增长，按本机吞吐粗线性外推 3,000 个同尺寸会话约 80 s 量级；这是外推估算非实测大压测）。`MAX_SOURCE_BYTES = 512 MiB` 和 `MAX_EVENTS = 20_000` 事件上限（`add` 提前 break 避免超 cap 继续深解析）是正面保护。
- **每个 Claude 文件冷构建至少 4 次 open**，且其中 `_claude_role` 在 `st_size <= ROLE_READ_MAX_BYTES`（`ROLE_READ_MAX_BYTES = 64 * 1024 * 1024` = **64 MiB**，`_builder_rules.py:32`）时**把整个转录字节读进内存**再交给 `claude_subagent_transcript` 判定角色——当大转录已因 20,000 事件 cap 提前停止主解析后，`_claude_role` 仍会把最多 64 MiB 的全文件读回来（甚至截断场景还会触发 `_tool_result_ids` 的又一次全文 `path.open` 扫描，`_builder_claude.py:126-140`）。角色判定完全可以复用主读取已解析的前若干条记录（或 head 缓存里已读到的记录），无需第二次整文件读。
- **热增量无跨进程 head 缓存**：`LocalSource` 每次 `build_all` 新建（`pipeline.py:177`），`_file_index` 不持久化（内存索引 `mtime` 在 `store.index` 里已有但只用于 `is_fresh` 判定跳过 build，未用于跳过 `_build_index` 文件头嗅探）。几千会话下 `agentplay view` 启动的后台扫描或每次 `agentplay build` 都要为发现全量会话付出 `O(文件数 × 头读取/JSON 解析)` 的固定成本（在慢机械盘/大量网络重定向 home 上还会放大）。另外 `_build_index` 按 agent 遍历多个 home 列表，若用户把两个 `AGENTPLAY_*_HOMES` 配成同一目录重叠，文件会被各 agent 分支重复 sniff。
- 其他代码可证的非 Claude 路径开销（未实测大规模 DB 会话，仅代码复杂度证明）：
  - `LocalSource.get_spans_by_session`（`source.py:1371-1398`）：**每次返回都 `copy.deepcopy` 整棵 span 列表**（缓存命中也深拷贝，`:1389`），而调用方 `build_map` 与 `local_titles` 紧接着都会各触发一次拷贝，即每个非 Claude 会话一次 build 被深拷贝 2 遍（注释说是防止调用方改属性，但 `build_map_from_spans`/`local_titles` 都不改 span）；且缓存容量 2，满时 **`self._spans_cache.clear()` 全清**（`:1393`）而非 LRU 逐出。大 Cursor/Codex 会话上千 spans 时深拷贝开销显著。
  - `MapBuilder.__init__` 默认 `resolver or RepoResolver()`（`builder.py:155`）→ **每个会话新建一个 `RepoResolver`**，`self._cache`（目录→repo 根）不能跨会话共享。几千个会话都在同一个 repo 下工作时，每个会话仍要重新向上遍历 `.git` 并重新读 `.git/config`；另外 `_shell_paths` 对命令里提取的路径调 `os.path.isdir(base)` 和 `os.path.exists(cand)`（`_builder_shell.py:432-436`，每条命令最多 8 个候选）带来额外文件系统 stat。
- 并发与一致性正面项：`pipeline` 串行循环配 `Store.put`（原子写 map 文件）与批末单次 `save_index`（进程内 RLock + 跨进程 `index.lock` 文件锁 + 三方 merge + `reload_if_changed` mtime/size 戳检查）正确性设计扎实，不是性能瓶颈也不应为了提速回退。

### 5.2 Viewer 大 map：3,000 → 20,000 缩放实测与复杂度

**测试方法**：在 `.remediation-work/perf-sec-work/` 放独立 vitest config（`environment: node`，`cacheDir` 指向 work 目录，不碰 `viewer/` 跟踪文件与默认缓存），直接 import `viewer/src/core/` 真实函数；每个规模先 warmup 再取 3 次最小值（Node 22 / V8，Windows 本机）。生成两类合成 map：固定 `files=200`（隔离纯事件数增长）与 `files=N/15`（模拟文件触碰图随会话扩大）。注意 builder 上限 `MAX_EVENTS = 20_000`，而 README:340 声明的 viewer 基线 `perf.test.ts` 固定在 **`EVENTS = 3000`**（`perf.test.ts:22`）且断言只有 `totalMs < 2000`（`:188`，比实测宽松一个数量级以上）。

**实测数据 A：核心纯函数单次调用耗时（ms）**

固定 `files=200`：
| N (events) | zod `sessionMapSchema.parse` | `buildTree`+`layoutTree` | `eventNodeRefs` | model extras* | scope+lens+`recomputeTotals`** |
|---|---|---|---|---|---|
| 3,000 | 89.7 | 1.6 | 1.3 | 1.2 | 1.8 |
| 6,000 | 159.6 | 2.9 | 2.9 | 3.0 | 3.3 |
| 12,000 | 338.5 | 7.0 | 6.4 | 8.1 | 7.0 |
| 20,000 | **569.0** | **13.1** | **10.9** | **13.1** | **14.1** |

比例文件 `files = N/15`（200 → 400 → 800 → 1,333 文件）：
| N (events) | zod parse | `buildTree`+`layoutTree` | `eventNodeRefs` | model extras* | scope+lens+`recomputeTotals`** |
|---|---|---|---|---|---|
| 3,000 | 88.2 | 3.3 | 2.1 | 4.2 | 3.0 |
| 6,000 | 164.3 | 6.4 | 6.6 | 4.6 | 5.4 |
| 12,000 | 345.3 | 13.6 | 7.0 | 7.0 | 8.1 |
| 20,000 | **642.5** | **16.0** | **14.1** | **14.8** | **18.6** |

\* `cumulativeCost` + `reviewMetrics` + `fileCoverage` + `sessionSignals` + `subagentOrdinal`。
\*\* `sessionTasks` + `modelUsage` + `deriveScopeDoc` + `deriveLensDoc('sa-1')` + `recomputeTotals`。

**复杂度与模型结论**：
- **所有核心派生与布局函数在 3k→20k（6.67×）区间实测耗时增长 5.9×–8.5×，均为 O(N) 线性**，没有发现隐藏的 O(N²) 循环嵌套。代码层也吻合：`deriveScopeDoc` 用单遍 `Map` 累加器按 agent 汇总（`sessionScope.ts:520-539`）、`buildSeqRemap`/`oldToNew` 用 Map 查询替代嵌套 `find`；`taskSummaries` 与 `orderedSubagents` 均一次分桶单遍完成（`sessionLayout.ts:139-166, 211-240`）。`NON_CALL`/`recomputeTotals` 为单遍 `O(N + N log N)`（仅 `llm` latency 数组排序，`O(L log L)`）。`fileCoverage` O(N)。播放时 `buildCountersIndex` 预建索引、`countersAtIndex` 直接查表（`SidePanels.tsx:788-789`）很高效。
- **瓶颈 1：同步 zod parse 主线程阻塞与自动预取放大（实测 P1/P2 交界）**：`sessionMapSchema.parse` 在 20k 事件需 **0.57–0.64 s** 纯主线程 CPU（还不含 `JSON.parse`/`TextDecoder` 与 map 原始 JSON 反序列化本身），这是 20k 下最耗时的一次性纯计算步骤。而 `useSessionExplorerMap` 会自动为当前选中 session 之后的 2 个邻居调 `queryClient.prefetchQuery`（`hooks.ts:173-185`）——在首屏或快速连按切换大 session 时，最多 3 份 20k map 几乎同时在主线程做 zod `.parse`（外加每次 parse 对 20k 事件逐个新建默认对象/属性拷贝），**可造成约 1.5–2.5 s 的主线程卡顿窗口**；`prefetchQuery` 发出的预取在选中项改变后不会被立即取消（ TanStack `prefetchQuery` 没有外层订阅者自动 abort），20k 的 parse 也无法被中途 interrupt（`sessionMapSchema.parse` 是同步不可分割调用）。这与 `perf.test.ts` 只测 3000 事件且不测 zod parse 时间的口径脱节（`perf.test.ts` 内 `makeLargeMap` 里还顺手传了非法 `op: 'edit'`，被 `fileOpSchema` `.catch` 静默吞成 `undefined` 而测试完全无感知——本身也是“`.catch` 掩盖测试数据错误”的一个活例子！）。
- **播放期每 tick 纯 JS 成本实测（在 p=80%N 处连续 200 步均值，比例文件模式）**：
  - N=3,000：`walker.at` + `activeSet`/`ancestorsOf`/`litSet` 0.104 ms/步，`signalsAt` 0.021 ms/步，`lastTouch` ~0 ms → 纯状态计算约 **0.13 ms/步**。
  - N=20,000（files=1,333，`layoutTree` 节点数 `svgNodesCount` 从 3k 时的 264 涨到 **1,397**；固定 200 文件时 `svgNodesCount` 恒为 264）：walker 派生 0.521 ms/步，`signalsAt`（`SidePanels.tsx:298` 每步 O(p) 扫描，`sessionSignals.ts:150`）0.213 ms/步 → 纯计算约 **0.74 ms/步**，远低于 60fps 16.7ms 帧预算。
  - 全播放累计视角（从 p=0 走到 N-1 每步都调 `walker.at`）：固定 200 文件下 3k=47 ms → 20k=814 ms；比例文件下 **3k=55 ms → 6k=209 ms → 12k=910 ms → 20k=2,783 ms**（6.67× N 对应 50× 时间，近似二次增长，主要来自 `createStateWalker.at` 每次 `return new Map(cur)`（`sessionMapModel.ts:788`）把随已触达节点数 M 增大的状态 Map 整体复制一遍并分配 20,000 个新 Map 产生 GC 压力）。折成单步均值在 20k 也仅约 0.14 ms，**单帧不会因此卡死，但内存分配与 GC 抖动随规模上升**。若播放倒退 seek，`createStateWalker` 会 `cursor = -1` 后从 0 重扫到目标（`sessionMapModel.ts:780-783`），单次大倒退 O(N) 重放（20k 实测约几十毫秒级，可接受）。
- **瓶颈 2：`SessionMapSvg` 每步全量 SVG 节点 React 协调（代码可证 O(节点数) DOM diff，未跑浏览器故未测 DOM 耗时）**：`SidePanels` 接收 `p={pb.p}`（`SessionExplorer.tsx:763`）且 `SessionMapSvg` 的状态/触摸/active memo 也随 `p` 变化 → 每次 playhead 前进都会重渲染 SVG。`SessionMapSvg.tsx` 在 388、433、471 行对 `nodes` **完整 `.map` 三遍**：第一遍（388-428）为**每一个非根节点都返回 `<path>` 边元素**（非 stepColor 的普通分支也渲染），且 `d={edgePath(n, tree.root)}`（`:403, :415`）在每次 render 中对全部边重算三角函数/字符串拼接，不走 memo；第三遍标签虽然 `if (!show) return null` 少出 `<text>`，但 React 仍需对全部 `nodes` 的 key/分支做协调。文件多（树节点随 files 线性增长）时，每个播放步要协调数千个 SVG 元素，并维护数千个常驻 DOM 节点——这是 3,000 事件模型测试完全覆盖不到的真实浏览器侧开销。建议对静态边层做 `memo`（与 `p` 解耦，仅 `effectiveLit` 变化时更新样式类或用 CSS 变量避免改 `d`）、合并边到单条 `<path>` 或对非活跃边分层缓存。定 P1（若公开测试包含长会话回放演示）或 P2（具体按产品目标，我们在清单里给出建议归级）。
- **大 map 内存驻留**：`staleTime: Infinity` + `gcTime: 10min`（`hooks.ts:168, 180`）会把选中的与预取的 20k map 文档同时留在 TanStack Query cache 中（zod parse 后的深对象图对 20k 事件约占几十到上百 MB JS heap），10 分钟内连点多个大会话会叠加内存；配合 `parse.ts` `parseMapBytes` 每次 fetchMap 又重新下载解析（无 ETag 客户端缓存）属于可接受的回放响应性设计取舍，建议大 map 下降低预取深度或缩短 `gcTime`。

---

## 6. 上线测试前分级修复清单

工作量标记：**S** < 半天（含测试），**M** 0.5–2 天，**L** > 2 天。

### P0（阻断公开测试）
- **本轮无 P0 项。**（说明：未发现 XSS/代码执行、跨源/DNS rebinding 读本地响应体、跨用户/`serve()` 跨 Store 串缓存或已被证实的核心统计数据静默篡改漏洞；若协调方把“导出 map 泄漏命令参数值”按自身安全策略严格定义视为公开测试阻断，可将下面 P1-1 提升为发布硬门禁——修复量本身只有 S。）

### P1（上线测试前强烈建议）

1. **[P1] 修复 `_shell_verb` 把前置 flag 参数值写进 `verb` 的脱敏漏洞** — 工作量 **S**
   - 位置：`python/src/agentplay/_builder_shell.py:345-349`（对照可复用 `_builder_rules.py:282-286, 590` 的选项表与 `cli_positional_args`）。
   - 验收测试：为 `git -C customersecret log`、`kubectl -n prod-database get pods`、`npm --prefix mysecretpkg install`、`gh -R secretrepo pr list`、`docker --context prodctx ps`、`uv --directory myproj run pytest` 等建单元测试，断言 `verb` 分别为 `git log`、`kubectl get`、`npm install`、`gh pr`、`docker ps`/`docker ps`（按预期子命令白名单），且绝不包含参数值；再用这些命令构造 `build_claude_code_map` 在 `relative`/`dirs_only`/`hashed` 三模式下断言序列化 map 全文不含 `customersecret`/`prod-database`/`mysecretpkg`。PoC 脚本可直接参考 `WORK/verify_contract_redaction.py`。
2. **[P1] 对齐 CLI `import` 校验与 viewer zod（含 JSON Schema）** — 工作量 **M**（若写精简纯 Python 校验器；S 方案为 import 时校验事件/文件/prs/totals 关键类型与非负+有限）
   - 位置：`python/src/agentplay/cli.py:552-613`（`_import_shape_problem`）。
   - 验收测试：把 `WORK/verify_server_cli.py` 中的 5 个失败用例固化为 `python/tests/test_cli_import.py` 参数化测试，断言 `agentplay import` 返回非零、不写 map 文件、不进 `index.json`、stderr 指出具体坏字段；再对随机/边界生成器产出的 500 个最小合法/微变异 map 做“CLI 接受 ⟹ viewer `sessionMapSchema.safeParse` 接受 且 JSON Schema 接受（允许已声明的 11 个 note 例外）”跨语言测试。同时去掉把缺失 `totals` 键硬填 `0` 后让会话在列表消失的副作用（或 import 时从 events 补全缺失计数）。
3. **[P1] 明确并修复 `agentplay build --json` 部分失败的退出码契约** — 工作量 **S**
   - 位置：`python/src/agentplay/cli.py:734`（及 `README.md` 命令参考 `--json` 行）。
   - 验收测试：子进程运行 `agentplay build --json --agents claude-code`，其中一个候选会话 `build_map` 抛异常（monkeypatch）或全部失败，断言进程退出码非零（建议 1），stdout 仍是纯 JSON 且 `failed`/`errors` 一致；仅有正常 `skipped`/`skipped_files`（无 conversation 等）时按文档约定仍为 0；`view` 后台扫描路径 `quiet=True` 行为不受影响。README 补充退出码表。
4. **[P1] 补上 20,000 事件真实上限的 Viewer 性能基线与大 map 卡顿防护** — 工作量 **M**
   - 位置：`viewer/src/core/perf.test.ts`（现 3000/2000ms）、`viewer/src/data/hooks.ts:173-185`（预取）、`viewer/src/explorer/SessionMapSvg.tsx:388-480`（全量 SVG 三轮 map 与 inline `edgePath`）、`viewer/src/core/schema.ts` 同步 parse 路径。
   - 内容：为 `perf.test.ts` 增加 20,000 事件规模断言（含 zod parse 阶段单列指标，预算按基线实测合理设定而非 2000ms 一刀切）；对 `SessionMapSvg` 的静态边几何/非活跃边层用 `memo` 隔离播放 `p` 更新（或合并 `<path>`）；大事件数（如 >10,000）时降低 `MAP_PREFETCH_AHEAD` 到 0 或空闲时段（`requestIdleCallback`）预取、缩短大 map 的 `gcTime`。
   - 验收测试：vitest 跑 20,000 事件（files≈1,300）基线通过新阈值；React/jsdom 层断言 playhead 步进时非边样式层组件/几何计算不重算（可对 `edgePath` 模块导出后做 spy 计数，或渲染次数断言）。

### P2（GA 前或后续）

1. **[P2] JSON Schema `session.skippedLines` 补 `"minimum": 0`** — **S**。消除唯一一个“JSON Schema 通过但 viewer 整份拒收”的方向反转（`schema:69-75`、`schema.ts:379`）。验收：修改后把 `session:skippedLines_negative` 从“刻意差异”移入正常 parity 组（两validator 同拒），195 用例测试同步更新；`python/tests/test_schema_differential.py` 与 `schemaDifferential.test.ts` 全绿。
2. **[P2] 把 `event.cat`、`event.source`、`event.cause` 的 zod 开放/Schema 封闭差异纳入差分语料并文档化 zod 宽容规则** — **S**。验收：3 个字段补 3 条带 `note` 的 divergence case（当前实测 zod 通过、Schema 拒绝），并跑过 parity 测试；在 `docs/format.md` 增加一小节“Reader leniency in reference viewer”，写明：zod 对未知枚举（`pathMode`/`agents.kind`/`cat`/`source`/`cause`）开放、`t` 缺失默认 0、`op` 未知归一缺省、坏 `tasks` 整块丢弃（并提示 1 个坏 task 会丢全部任务名这一取舍）。若不想给 `t` 默认 0 的静默风险留尾巴，可考虑在 dev/parse 层对缺 `t` 记录 warning 或仅 fileSource 宽松；至少文档化现状。
3. **[P2] 修正 `totals` 缺失时局部 UI 口径不一致与 `_rows()` 隐藏** — **S–M**。位置：`sessionLayout.ts:499`（`outcomeParts` 改用 `recomputeTotals`/`outputTotals` 或与 `prs` 一致的口径）、`sessionLayout.ts:592-593`（`agentOptions` unscoped 主行回退用 `summarizeEvents` 或 `recomputeTotals` 的结果而非盲信补 0 的 `totals`）。验收：对 `totals: {}` 含 78 calls 和 1 PR 的 map 断言 Agent picker 与 outcomeParts 和详情卡一致；对含真实事件但 `totals.calls` 缺失的导入 map 验证 `/api/sessions` 是否该显示（若坚持隐藏 `calls:0` 设计，至少在 import 补全真实 `calls`）。
4. **[P2] 把 zod 数值 schema 加上 `.finite()`，Python `json.dumps` 写盘/响应显式 `allow_nan=False`** — **S**。位置：`schema.ts` `optNum`/`numDefault`/`optInt`/`nonNegInt`/`t`；`store.py:779`、`builder.py:918` 与 `server.py:392, 713` 的 `json.dumps`。验收：含 `1e400` 的 JSON 在 `sessionMapSchema.safeParse` 下明确失败（报非有限数），正常有限值全部不受影响；现有测试全绿。
5. **[P2] 规范 `_map_doc_cache` 的存储位置与 cache key（去掉跨 Store 串读隐患）** — **S**。位置：`server.py:712-732`（挂到 `_Server` 实例或用 `self.store.maps_dir` 作前缀）及去掉 `ckey` 中无用的 `sessionTitle`。验收：单测构造两个不同 Store 的不同 handler 子类，人为共享父类 `_map_doc_cache` 或直接复用同一 handler 类配不同 `store`（切 store 场景）时也不串数据；正常同 store ETag/304 不失效测试保留。
6. **[P2] 统一 HTTP 错误格式与状态码（405/501 JSON、`code` 类型统一、`*` ETag、超 20 batch 显式报错）** — **S–M**。位置：`server.py` `_Server`/`_Handler`（覆写 `send_error` 使错误响应也输出 JSON `{success:false, code:<str>, error:<str>}`；补 `do_PUT/do_DELETE/do_PATCH/do_HEAD` 或在 `parse_request` 后统一分派不支持方法返回 **405** JSON 与 `Allow` 头；`POST /api/status` 返回 405；503 过载体 `"code": "overloaded"` 字符串；`If-None-Match` 支持 `*`；`/api/map` >20 ids 返回 400 或在响应带显式截断字段并更新 `schema.ts` 类型）。验收：`http.client` 覆盖全方法矩阵确认非 GET/POST 端点不再返回 HTML 501；`httpSource.failure` 对每种错误状态解析出的 `code` 与后端一致；`OPTIONS /api/nonexistent` 返回 404。
7. **[P2] 分页游标改为稳定 keyset 或快照版本，收紧 cursor 数字类型** — **M**。位置：`server.py:629-662`（`(startedAt, sessionId)` 元组编码游标）与 `cli.py`/`server.py` `_cursor_decode` 拒绝 `bool`/float `o`。验收：模拟翻页过程中后台插入 5 个更新会话，翻完所有页后断言所有插入前列表中的 sessionId 既不重复也不漏项（替代目前 `dedupeSessions` 只能去重不能防漏的行为）；`{"o":true}`、`{"o":1.5}` 返回 400。
8. **[P2] 修复跨源 dev/`?server=` 模式下 `/api/prompt-image` 的 `<img>` 403/CORP 误伤** — **S–M**。位置：`server.py:508-515, 415-425`。验收：模拟浏览器跨源 `<img>` 头（`Sec-Fetch-Site: cross-site`、`Sec-Fetch-Dest: image`、无 `Origin`、带允许的 `Referer`）在配置 `AGENTPLAY_DEV_ORIGINS` 时返回 200 且图片可嵌入（CORP/CORS 匹配），而来自未授权 `Referer` origin 的同请求仍 403；允许 origin 的 `fetch` 带 CORS 读取同样正常。建议跑一次限定范围的浏览器 E2E 用例验证（不在本次沙箱执行）。
9. **[P2] 前端 fetch 增加可选超时保护** — **S**。位置：`httpSource.ts`（`AbortSignal.any([options.signal, AbortSignal.timeout(...)])`，Node/现代浏览器均支持）或统一 queryClient 默认策略。验收：mock 一个永不 resolve 的 fetch（忽略 signal 时拒绝超时逻辑失败）验证超时后抛可读错误且切换到新 session 时仍先触发外层 signal abort；确认 `AbortError`（用户切换触发）不被 `fetchMapWithRetry` 当作过期 URL 重试。
10. **[P2] 给 `/api/sessions` 之外的 `list --json` 字段语义加文档（或提供干净摘要模式）** — **S**。验收：README `--json` 行说明 `build --json` 输出 `BuildReport` 结构、`list --json` 输出完整本地索引行（含 `taskTitles` 与 `sourcePath`，转发日志前需注意脱敏）。CLI 代码测试断言文档字段与实际一致。
11. **[P2] 导入解压内存放大与 build 重复读文件优化** — **M**。
    - 导入：把 CLI `MAX_IMPORT_DOC_BYTES` 降到与对象图内存预算匹配的值（如 96 MiB，与 viewer 对齐）或流式校验后再解析。验收：用压缩后 <100 KB、解压略超上限的 gzip fixture 断言干净报错退出 1 且内存峰值有界，合法 map 不受影响。
    - 构建：合并 `_claude_role` 的全文件重读（复用主扫描已见记录或 head 采样）；`local_titles` 对新建会话直接从已构建过程/一次流式读取顺带提取标题与 task 标签（至少做到冷构建 JSONL open 次数从 4 降到 ≤2）；`RepoResolver` 改为 `build_all` 级共享一个实例跨会话复用 `_cache`；`get_spans_by_session` 把全清缓存改 LRU 并在确认调用方只读后减少一次深拷贝（或返回只读包装）。验收：扩展 `WORK/verify_perf_python.py` 的 open 计数测试断言冷构建每个无截断主 JSONL 的 `open` 次数上限，并用 200 会话 fixture 对比回归耗时。
12. **[P2] 对非 GitHub 系 scp 风格 remote 的用户名前缀清洗或文档提示、加 `export --strip-remote` 便利选项** — **S**。验收：`git&#64;internal.example.com:org/repo.git` 若改清洗则输出 `org/repo`（同步跑全量 builder 测试确认无既有预期冲突；若不改逻辑则更新 README 明示该格式含 `user@host` 前缀，并给 `export` 加剥离 `remote` 字段的开关与测试）。

---

## 7. 外部安全 / 供应链事项清单（独立于代码逻辑漏洞）

1. **依赖漏洞监控未配置**：`.github/` 下**只有 `workflows/ci.yml`**，没有 `.github/dependabot.yml`，仓库根也没有 `renovate.json` 或 `.github/renovate.json`。Python 运行时依赖为 `dependencies = []`（`python/pyproject.toml:27`）非常干净，但构建/dev 工具链（`uv.lock` 内 pytest/ruff/coverage/jsonschema/hatchling 等）和 viewer npm 生态（react 19、zod 3、tanstack、vite 7、vitest、playwright-core 等）较庞大，没有任何自动安全更新 PR 或 CI `dependency-review`/`pnpm audit`/`pip-audit` 门禁。建议在公开测试前启用 GitHub Dependabot alerts/security updates（并加 `.github/dependabot.yml` 周频配置）或 Renovate，CI 加 `actions/dependency-review-action`（注意锁定 action 版本）。
2. **CI GitHub Actions 未按 commit SHA 固定**：`ci.yml` 使用 `actions/checkout@v4`、`astral-sh/setup-uv@v5`、`actions/setup-node@v4`、`pnpm/action-setup@v4` 浮动 tag。若上游 action 仓库被劫持或 tag 被移动，可在 CI 注入代码读取仓库内容/token（当前 workflow 顶层 `permissions: contents: read` 已限制 GITHUB_TOKEN 权限，且 E2E/构建步骤不写 release，属于缓解因素）。建议公开仓库提高安全基线到全 SHA 固定 + 注释版本号，并开启 Dependabot `github-actions` 生态更新（S 工作量）。另未见 CodeQL 等静态安全扫描 workflow（P2）。
3. **PyPI 供应链 attestations / Sigstore / Trusted Publishing 不可从仓库证实**：`.github/workflows/` 只有 `ci.yml`，**没有任何 release/publish workflow**，说明发布（若发布到 PyPI）大概率靠开发者本机 `uv build` + `uv publish` 手工上传。建议为正式公开发布改用 PyPI Trusted Publishing（OIDC 免长期 token）+ `uv publish --attestations` 或 Sigstore 签名，并在 PyPI 项目页核对 attestations 生效、2FA 强制开启。若不走 CI 发布，至少在 `docs`/`CONTRIBUTING` 记录离线签名与哈希校验流程。
4. **`SECURITY.md` 私人报告渠道实效需在线上确认**（本次沙箱不联网，未能验证 GitHub 设置）：
   - 文中要求用 GitHub **Security → Report a vulnerability**（需仓库 Settings 里开启 *Private vulnerability reporting*，开源仓库默认未开时按钮不存在）→ 上线前务必在 GitHub 上确认已开启并试走一遍报告测试流程。
   - 兜底邮箱为 **`info@entelligence.ai`**（通用 info 信箱）：安全漏洞细节发给通用客服/市场共享邮箱会扩大知悉范围、增加内部转发泄露 PoC 与提前公开细节的风险。建议增设专用 `security&#64;entelligence.ai`（限制访问权限并确保与 `info@` 同等或更快 SLA 转发），`info@` 仅作备用并注明“请勿包含敏感利用细节直到建立私密渠道”。3 个工作日确认 / 30 天修复承诺需有值班 owner 保证。无 PGP/age 公钥（对低危协调非必须，可选）。
5. **CSP 在 `agentplay view` 与静态托管两种模式的差异**：
   - `agentplay view`（`server.py:193-204, 460`）对 HTML 动态计算内联脚本 sha256 hash，输出强 CSP：`default-src 'self'; script-src 'self' <hashes>; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`，API/JSON 响应另有 `default-src 'none'` + CORP `same-origin`。这是同行业内相当严实的本地 CSP（即使 React 外出现 HTML 注入点，内联脚本也难执行）。
   - **静态托管 `viewer/dist`**（例如 GitHub Pages、Netlify、对象存储静态站）：`viewer/index.html` 内没有 `<meta http-equiv="Content-Security-Policy">`，`.github` 或静态目录也未附 `_headers`/CSP 配置 → **静态托管模式下没有任何 CSP、X-Frame-Options、`Referrer-Policy` 头保护**，完全依赖宿主平台默认头。由于 viewer 支持把第三方 map 文件直接拖入页面渲染（攻击面就是恶意 map），建议在 `viewer/public` 或构建产物中提供 `_headers`（Netlify/Cloudflare Pages 通用格式）与 README 静态托管安全头说明，或把静态不可变的 `script-src 'self'`（内联主题脚本也可在静态构建时预计算 hash 写进 meta CSP）落进 `index.html` meta CSP（注意 `frame-ancestors` 在 meta 中无效，仍需 HTTP 头）。
   - `connect-src 'self'` 副作用：当页面本身由 `agentplay view` 提供时 CSP 只允许同源 fetch，`?server=http://localhost:<其他端口>` 或跨 loopback 端口连接会被浏览器 CSP 直接拦截（服务端 `_allowed_origin` 本来是允许本端口 loopback 别名的，CSP 比服务端更严）；而静态托管无 CSP 时反而能连（只要过服务端 CORS/Origin 检查）。若公开测试文档会教用户用 `agentplay view` 页面再传 `?server=` 指向另一端口，需同步放宽 `connect-src`（如 `'self' http://127.0.0.1:* http://localhost:*`）或明确 `?server=` 只面向静态/dev viewer。另静态 HTTPS 站点通过 `?server=http://127.0.0.1:...` 连接本地 HTTP server 时，Chrome 私网访问（Private Network Access）策略在公网站点到 loopback 场景可能要求 `Access-Control-Allow-Private-Network: true` 预检响应头，当前 `do_OPTIONS` 未发此头（本地 localhost 站点到 127.0.0.1 因同属 local address space 不触发）。若未来支持从公网 https viewer 连接本机 server，需专项实测 PNA 预检（当前 `App.tsx` 限制 loopback base 只防住了 URL 参数本身，未解决浏览器 PNA）。

---

## 8. 已扎实、不应破坏的安全与契约机制

以下机制经本轮代码复核与实测确认有效，后续修复或性能优化时**严禁回退**：

1. **本地 API 多层门禁**：loopback peer + 精确 `_local_origin` Host 白名单（拒绝带 `/` 或仿冒后缀）+ `Origin`/`Sec-Fetch-Site` 双重检查 + 精确 `_allowed_origin`（不信任任意本机端口）+ 响应 `CORP: same-origin`/`nosniff`/`no-store` 与 `POST` 的 JSON Content-Type 非简单请求约束。这同时挡住了 DNS rebinding、跨站简单 GET/POST 和本机其他端口恶意页面。
2. **URL 协议白名单与 React 转义**：`safeLinkUrl` 仅放行 http/https，`prMenuItems` 统一走它且 `rel="noopener noreferrer"`；`safeLinkUrl` 测试覆盖大小写/前导空白/`data:`；`App.tsx` `serverBaseForParam` 用 `isLocalBase` 限制 `?server=` 只指本机回环，防钓鱼链接伪造会话界面。全前端无 `dangerouslySetInnerHTML`。
3. **CSP 动态 hash 与 JSON CSP**：`agentplay view` 的 `_page_csp` 按 index.html 实际内联脚本计算 sha256（不写死 `'unsafe-inline'` 脚本），配合 `object-src 'none'`、`base-uri 'none'`、`form-action 'none'`。
4. **转录路径读取边界**：`_image_source` 从 index 行取 `sourcePath`、resolve 后强制落在 `discover.claude_roots()` 内、拒绝 imported 会话与非 `.jsonl` 路径；`Store.get` 的 `key` 正则白名单 + `resolve()` 目录内校验 + `doc.session.id == session_id` 归属校验（对应 `62974e2` R1-A-03 修复）三重防 index 篡改读任意文件/串会话。
5. **脱敏底层防线**：`_safe_label` 标识符正则过滤、`clean_stop_reason`/`clean_compaction_trigger`/`clean_uuid_label`/`clean_vcs_action` 白名单清洗（`_clean_event_for_map` 在 `MapBuilder.add` 收口）、`_outside_bucket` 粗粒度桶、`_is_remote_path` 拦截 UNC/SMB 路径避免触发网络连接与 NTLM 凭据泄漏、`RepoResolver._remote` 剥离 https userinfo 凭据与本地文件路径 remote、`--no-titles` 双向同步清理已存索引 prompt 片段（`pipeline._sync_titles`）。
6. **格式演进与差分契约**：zod 全量 `.passthrough()` 保留未知字段、双 schema id 兼容、`.catch` 中性丢未知 `op` 不伪造成真实操作、`tasks` 块级回退符合 `format.md` 且 viewer 确实落到 user-turn 窗口、入口 `withoutSrcSeq` 防外部伪造内部定位字段、195 例双向差分测试与 note 强制说明政策。
7. **导入资源防护基础**：64 MiB 文件上限 + 流式 `gz.read(cap+1)` 解压上限、`RecursionError`/`EOFError`/`ValueError` 显式捕获且失败后持久化已成功导入项避免孤儿 map、`allow_nan=False` + UTF-8 编码验证防污染 `index.json`、内容哈希相同不覆盖（差异须显式 `--force`）、`imported` 标记保护不被本地 `--rebuild` 覆盖（N-05）、Store 写锁三方合并与原子 `os.replace`。
8. **SQLite 安全纪律**：SQL 查询全部常量或纯 `?` 占位参数化（AST 级全库无外部值拼接），DB 读取走私有临时副本 + `mode=ro, uri=True`（除 trae 副本默认模式外亦只读查询），不加载扩展。
9. **Viewer 模型高效派生与防竞态**：`deriveScopeDoc` 单遍 Map 聚合、`createStateWalker` 前向增量游标、`buildCountersIndex`/`countersAtIndex` 预索引、TanStack Query queryKey 含 `source.id+sessionId+contentHash` 且全链路传递并响应 `AbortSignal`、batch 缺项 `missingFromBatch` 显式错误兜底、列表 `dedupeSessions` 防重复渲染、`httpSource` Content-Type JSON 校验防 SPA HTML 误判以及 `readResponseBytes`/`gunzip` 下载/解压双边字节预算。

---

### 附：本轮证据脚本与产物索引（均位于 `<repo>\.remediation-work\perf-sec-work\`）

- `verify_contract_redaction.py` → `py_contract_results.json`（kind/enum 遍历、195 JSON Schema 复核、`_shell_verb` 7 组实测、三 `pathMode` 端到端泄漏验证、outside bucket 用户目录名测试、`RepoResolver` 5 类 remote slug 实测、`_import_shape_problem` 10 用例、10 万层嵌套与 gzip 截断实测）
- `zod_checks.mjs` → `zod_results.json`（195 zod 实测复算、8 层 `.passthrough` 保留实测、`tasks` 部分损坏整块丢弃、`totals:{}` 解析值、import 候选 zod 结果、1e400 Infinity 接受实测）；`check_extra_enums.mjs`（`cat`/`source`/`cause` 未入语料漂移实测）
- `verify_server_cli.py` → `py_server_cli_results.json`（`http.client` 全门禁矩阵、错误体/状态码矩阵、CORS/跨源 `<img>` 模拟头、batch 25 ids 截断、ETag/304/`*`、分页与 bool 游标、跨 Store cache `serve()` 隔离与共享基类隐患复现、CLI 子进程 `--json` 纯净度与 5 个 import 端到端）；`check_imported_stored.mjs`（对已落盘 imported map 做 viewer zod 校验）
- `verify_cli_exit.py` → `cli_exit_results.json`（部分构建失败 `failed:1` 但退出码 0、含坏 JSONL 文件退出 0 且 stdout 纯 JSON）
- `vitest.audit.config.mjs` + `perf_model.test.ts` + `tick_bench.test.ts` → `viewer_perf_results.json`、`viewer_model_checks.json`、`tick_perf_results.json`（3k/6k/12k/20k 固定与比例文件两组缩放、20k 播放全步 walker 累计、`totals:{}` UI 口径不一致实测、`tasks` 回落实测、80% 播放进度单步成本）
- `verify_perf_python.py` → `python_perf_results.json`（200 会话冷/热 `build_all` 与分阶段 `open()` 审计计数及计时）
