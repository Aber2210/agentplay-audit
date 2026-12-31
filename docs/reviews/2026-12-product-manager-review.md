
> **归档说明（协调者补记）**
> 席位：**产品与 MVP 审查席（Product Manager）**
> 对应协调者总报告：[docs/architecture-and-beta-review.md](../architecture-and-beta-review.md)
> - 本文件是三份并行独立审查中某一席的原始报告归档，审查基线为 HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`（其中产品代码与 `9304cc95dee9cd66b35b60ff3afae9ccea52aff1` 完全一致，Python 包版本 0.2.2）。
> - 审查纪律：全程未联网、未读取真实用户转录、未修改任何 git 跟踪文件，所有临时 HOME/TEMP/脚本均在 `.remediation-work/` 下隔离执行，本地 HTTP 测试仅绑 `127.0.0.1` 临时端口并已关闭。
> - **协调者裁决优先级**：各席报告保留了审查当时的独立判断，个别分级、严重性定性或局部段落之间存在互相矛盾（例如架构席一处段落称端口冲突“已妥善处理”，与其自身 P0 及真实 socket 测试相反；“台账未收官时 `--final` 返回非零”被部分报告误读为门禁本身故障）。综合裁决、独立复核结果与统一分级以 **[协调者综合评估](../architecture-and-beta-review.md)** 为准。
> - 仓库卫生规整：原文路径前缀已归一为 `<repo>`；正文中会被仓库卫生门禁误判为邮箱/家目录路径的字面样例改用等价 Markdown 转义或 `you` 占位用户名（不改变含义）；未改写任何审查结论。

---


# 产品经理视角审查报告

- 审查对象：`<repo>`，当前 HEAD `e8e14262359e907e969ddeecfc028ca050d20bc8`。
- 代码基线核对：已执行 `git --no-pager diff --stat 9304cc9..HEAD -- python/src viewer/src python/pyproject.toml`，输出为空；`9304cc9..HEAD` 只有两个 `docs(context)` 提交（`c2442bb`、`e8e1426`）。因此下述产品代码结论确实对应冻结基线 `9304cc9`（版本 `0.2.2`，`python/pyproject.toml:7,16`）。
- 证据纪律：全程未联网，未读取真实用户家目录的 agent 转录或配置；所有验证脚本、假 HOME、`TEMP/TMP`、pytest `--basetemp` 均放在 `.remediation-work/pm-work/`。未修改任何 git 跟踪文件（每次验证后 `git status --short` 均为空）。本报告中的“本地 server 验证”仅绑 `127.0.0.1` 临时端口，均已 `shutdown()`/`server_close()` 并验证端口不再监听。
- 标注约定：**[事实]** = 已由代码阅读或隔离复现证实；**[策略]** = 产品取舍建议；**[外部]** = 本 checkout 内无法闭环验证的外部事项；**[待验证]** = 需联网、目标平台或真实多版本语料进一步确认，不当作已实锤缺陷。
- 与 T01–T13 的关系：已阅读 `docs/context/LEDGER.json` 的 T01–T13 done 摘要，避免重报其已闭环的 import 原子性/形状、CSRF、索引并发锁、UNSET 数值护栏、死代码删除、zod null 等历史项。下文问题均针对当前产品闭环与新发现的跨层缺口；特别区分“纯函数单测通过”与“接入 pipeline/viewer 后仍不成立”。

---

## 1. 执行摘要

### 1.1 一句话结论

**agentplay 的本地脱敏、格式契约、存储保护和 viewer 纯模型已相当扎实，但当前 HEAD 不宜按“12 品牌同等可用”的宣传直接开放 public beta：它存在当前 checkout CI 必失败与缺失 `release.yml` 的发布阻断、Windows 同端口双绑定/占用回退失效的实测阻断，以及非 Claude 共用的 span→map 桥接层丢失错误分类与请求错误、误判 outcome、把“未知用量”渲染成 0 的系统性数据正确性问题。**

### 1.2 上线就绪总体评级

| 维度 | 评级 | 结论摘要 |
|---|---|---|
| 本地隐私与安全边界 | B+（扎实，少量披露需补齐） | 零运行时依赖、服务端只绑 `127.0.0.1`、CSP/CSRF/DNS-rebinding 防护、map 不含正文/参数均有代码与测试支撑；但 README 对分享后仍保留的 PR URL、web host 等清单不完整，`dirs_only` 可猜解风险在分享指引中未同步提示。 |
| Claude Code 核心回放 | A-（MVP 旗舰） | 专用 JSONL builder 覆盖子代理 lane、逐请求 token、hook、compaction、stop reason、图片/hook 详情按需读取；主要短板是 URL 到具体 moment 不稳定、键盘焦点与 compaction/retry 跳转不顺。 |
| 其余 12 个 `agentTool` 的数据可信度 | C-（不能整体作为正式支持承诺） | 除 Kiro 子执行合入等局部例外，通用桥只把 main Turn 和直属工具 span 转为 map；工具失败无 `errClass`/`exitCode`、Turn 级 `errorDetails` 丢失、正常收尾被误判 `incomplete`；Trae 甚至把无结果的 planItem 立即标为 `done` 且文件列表为空。 |
| “Every view is a URL / 分享”闭环 | C | scope、筛选、tab、axis 等确入 URL；但 `at` 深链消费后立即删除，普通点击 error/seek 不写 moment URL，链接 session 不在已加载前 50 条时静默打开第一条会话；拖入文件只存内存，刷新后可能静默换成本地另一条会话。 |
| 首次运行与跨平台发布 | C- | `--port` 冲突时打印 URL 与 `webbrowser.open` 的逻辑在正常回退时一致；但 Windows 实测两个 agentplay server 可绑同一端口，普通非 reuse 占用却抛 `PermissionError(10013)` 不回退。当前 HEAD `context_gate --final` 实测失败，CI 又强制执行该门禁；无 macOS CI。 |
| 需求拆解与 MVP 聚焦 | C（横向过宽、纵向桥接不足） | 13 个 `agentTool`（12 个品牌名）接入拉大了表面积，但共同瓶颈在 `build_map_from_spans`；6 个新 agent 的 6 个文件 fixture 全部是小型合成数据，真实转录样本回归比例为 0/6（人工“验证过真实安装”的注释存在，但不能复现）。 |

**建议决策：**
1. 先把项目定位收敛为“**Claude Code 全保真回放 + Codex/Cursor 有限但明确的 beta 支持 + 若干明确标 experimental 的解析器**”，暂停继续新增 agent。
2. 公开发布前必须先关闭本报告 P0-1、P0-2；Trae 若以当前默认形态出现在正式支持面，则 P0-3 也未关闭。邮箱订阅若保持默认开启，外部退订与隐私政策闸门（外部 E-5）也是公开测试阻断项；若默认关闭订阅卡，本地回放 beta 可先不受它阻断。
3. 完成跨 agent 桥接 P1（错误分类/UNSET/Turn error、outcome、未知用量显示）后，再开放更大范围公测。此前更合适的形态是**邀请制 alpha/beta（限定 Claude Code + Codex、Linux/macOS 先行）**。

---

## 2. 功能地图逐项核对表

下表“承诺”以 `README.md` 为主，辅以 `viewer/README.md` 与 `docs/format.md`。

| 承诺（出处） | 代码现状与亲自核实的证据 | 结论 | 差距说明 |
|---|---|---|---|
| 一条命令 `uvx agentplay` / `pipx run` 找到会话、构建脱敏 map、打开本地 viewer（`README.md:5-9,98-108`） | `cli.py:258-287` 先 `serve(args.port)`，后台 daemon 线程 `_background_scan` 再 `cmd_build`；结束后打印 `Scan done: ... Reload to see them.`（`cli.py:241-255`）。viewer 端 `useSessionExplorerStatus` `staleTime=3min`、`useSessionExplorerSessions` `staleTime=60s`，均无轮询/自动失效（`viewer/src/data/hooks.ts:22-29,72`）；空列表固定显示 `No session maps yet` 且只给 Open map file 按钮（`SessionExplorer.tsx:263-275`，`App.tsx:223`）。 | 部分达成 | README:103-105 的“先 Found/Built，再 Viewer”顺序与实际 serve-first 相反。全新用户首次打开时常见先弹订阅卡、随后停在空态，扫描完成也不自动出现地图，必须手动刷新（终端虽提示 Reload，浏览器内无提示）。 |
| 支持 12 品牌名 / 13 `agentTool`（`README.md:3,123-137`；`discover.py:55-90`） | `_AGENT_HOME_FIELDS` 与 `AGENTS` 确为 13 个标签（Copilot 拆 `copilot` 与 `copilot-vscode`），默认路径解析在 `discover.py:200-216`。除 Claude Code 外，本地 map 构建走 `discover.py:374-385` 的 spans 桥。 | 部分达成 | “能被 parser 解析”与“map 提供同等排障价值”混在了一起。支持表未披露多个 agent 的子代理文件被跳过、合成时间戳、错误分类缺失或 Trae 仅有 planItems 等实质差异（详见后述各行）。 |
| Claude Code 最高保真：JSONL 直读、子代理、逐请求 token、hooks、compactions、stop reason、latency（`README.md:125`） | `discover.py:370-373` 对 Claude 直调 `builder.build_claude_code_map`，读主文件及 `<session>/subagents/agent-*.jsonl`（`builder.py:11-13`）；hook/compaction 在 `_builder_claude.py` 生成。 | 达成（旗舰链路） | 这是当前最闭环的路径，应作为 beta 主展示。注意不要为了“统一架构”在 beta 前把它强改回 span 桥。 |
| 除 Claude 外全部 “main lane only”，其含义是“自己的工具调用都在，只是子代理工作没分到独立 lane”（`README.md:139`） | 通用 builder 把所有 tool event 固定写成 `agent="main"`（`builder.py:888-895`），并声明子代理 traffic 不在 span tree（`builder.py:790-794`）。但 Cursor 和 WorkBuddy 的 `subagents/` 文件在索引时直接作为 `subagent_component` 跳过（`source.py:971-975,1161-1165`，WorkBuddy 注释明确“without subagent folding” `source.py:107`）；Copilot CLI 主动丢弃 `subagent.*` 事件（`copilot.py:395,721`）；Kiro 是例外，子执行合入主 Turn（`kiro.py:26-30`）；ZCode 的子 rollout 被当成独立 session 索引（`source.py:1220-1225`）。 | 部分达成（定义失真） | 对 Cursor/WorkBuddy/Copilot CLI，子代理内部工具调用并未“在 main lane 上”，而是缺失或只剩主 agent 的 launch 调用。实测 ZCode 放入主文件和 `model-io-sess_subagent_child1.jsonl` 后，产出了两个 `role: null` 的顶层会话，两个都进入 viewer 列表（脚本 `verify_titles_zcode.py` 输出 `ZCODE_ROLLOUTS`），既非子代理 lane 也不是干净的“只主会话”。 |
| 径向 map 包含 repos/dirs/files、shell verbs、tools、MCP server/tools、skills、subagents、web hosts、error classes、models、outputs（`README.md:11,112`） | `buildTree` 添加 repo/dir/file、outside bucket、MCP server/tool、skill、web host、error source/class、model、output、非 main agent（`viewer/src/core/sessionMapModel.ts:395-510`）。`NodeType` 没有 generic tool 或 shell verb 类型（`sessionMapModel.ts:8-25`）；`buildTree` 对非文件、非 MCP/skill/web 的普通 shell/tool 事件不建节点。 | 部分达成 | 文件、MCP、skill、web、错误、模型、输出、Claude 子代理节点都在；但“shell verbs / 普通 tools 节点”并不在径向树上，它们主要出现在 timeline chip、事件标题和 Activity。README:11 截图说明中的“every ... tool”同样过满。Copilot CLI 又丢弃 `skill.invoked`（`copilot.py:722`），所以 skills 节点并非跨 agent 通用。 |
| Timeline 倍速 1x/4x/16x、拖动、step/wall-clock 切换（`README.md:113`） | `SPEEDS=[1,4,16]`（`viewer/src/core/playback.ts:8`），rAF 按速度推进（`usePlaybackWindow.ts:75-100`）；`axis` URL 参数支持 `steps`/`time`（`viewer/src/explorer/SessionTimeline.tsx` 中 `useTimelineAxis`）。 | 达成（但部分时间非真实） | 控件本身落地；问题在数据：Cursor 轻量 transcript 无时间戳、按间隔合成（`cursor_agent_transcript.py:14-21,254`），Zed 旧记录按 `created_at`–`updated_at` 均匀铺开（`zed.py:28-33`），而 map/viewer 不显示“近似时间”提示。wall-clock 轴与时长指标在这些会话上会被误读为真实间隔。 |
| Timeline lanes 展示 prompts/errors/delays/outputs/edits/exploration/MCP/skills/tools/model/cost/tokens/subagents/context size，并标记 compactions（`README.md:113`） | 实际 `LaneKey` 只有 5 种：`tasks`、`events`、`ctx`、`main`、`subs`（`viewer/src/core/sessionScope.ts:627-635`）。README 列出的前 12 项对应 `CategoryChips` 的高亮类别，画在共享 Events 条和主图上，不是各自独立 lane（`TimelineEvents.tsx:41-48`）。Context lane 默认关闭（`useEventCategories.ts:28`），compaction 竖线只画在 Context lane（`timelineDraw.ts:226,265`），同时 compaction 被归入默认不选的 delay 类别（`sessionLayout.ts` 中 `CATEGORY_TEST` 与 `DEFAULT_CATEGORIES=['prompt','error']`）。 | 部分达成 | “12 条 lanes”名不副实，实际是 5 条 lane + 12 类 chip。compaction 能被标记，但默认不可见，且没有面向用户的直接跳转入口（见流程 B）。非 Claude 通用 builder 根本不产生 `kind: "compaction"`（见 `builder.py:817-905`），所以非 Claude 的 compactions 恒为 0。 |
| 键盘 Space、方向键、Shift×10、`E/X/D/O/R`（`README.md:114`） | `replayKeyAction` 完整实现（`playback.ts:113-144`），处理函数挂在 replay 容器上（`SessionExplorer.tsx:732-734`），但容器 `tabIndex={-1}` 且挂载时不自动 focus；当事件目标在 `button`、`a[href]`、tab 等交互元素上时直接忽略（`usePlaybackWindow.ts:125-141`）。 | 部分达成 | 用户点击一条 error 行（它是 button）或 chip 后焦点留在 button 上，再按 `X/R/E` 常被拦截规则跳过；打开页面后直接按 Space 也可能滚动页面而不是播放。E2E smoke 覆盖了键盘 happy path，但没有覆盖“点击错误行后再按快捷键”的真实焦点状态。 |
| Scopes：task、model、单个子代理 agent lens，整个 explorer 重定域（`README.md:115`） | `SCOPE_PARAMS` 含 `task/model/sub/ss`（`urlParams.ts:10-19`），`deriveScopeDoc`/lens 重算 map/totals/events 并保留 `srcSeq`。 | 达成（受数据范围限制） | Claude Code 的子代理 lens 真正可用；其余 12 个 `agentTool` 的 `agents` 通常只有 main，agent lens 下拉没有子代理可选。对无 model 的 Kiro 等，`model=""` 的 llm 事件不会形成有效 model scope（`sessionScope.ts` `modelUsage` 跳过空 model）。 |
| Tasks：按 prompt 切分；标签在本地 index、加载时注入、绝不写入 map（`README.md:116`；`docs/format.md:130-142`） | `builder.py:712-717` 默认生成 `source="turns"`、`name=None`；本地 server 仅在本机 loopback 校验通过后用 `row.taskTitles` 填 `firstTurn` 对应的空 name（`server.py:163-190,698-715`）；`export` 用原始 `store.get`（`cli.py:354-358`）。 | 达成（但 segmenter 是未接线结构） | 隐私承诺成立。所谓 `source="segments"` 只在接受外部调用者传 `tasks` 参数时出现；生产 `discover.build_map`（`discover.py:377-385`）没有传 `tasks`，`b.task_specs` 本地永远为空。本地 viewer 实际全是“每 prompt 一段”，`tasks` 的分段器与丰富 task 元数据能力并没有产品接线（仅单测直接传参覆盖）。 |
| 缺 `index.json` 标签时的降级体验 | `tasks[].name` 仍为 `null`，`sessionScope.ts:81` 回退为 `Prompt n`；`sessionTitle` 为空时 `SessionList.tsx:41` 回退为 `<Agent> session in <repo>`（`SessionList.tsx:41` 起）。`store.reindex` 若旧 index 行仍可读会保留 `INDEX_ONLY_FIELDS`（`store.py:200-203` 及 `reindex` 内保留循环），但 JSON 损坏无法读出旧行时标签丢失；之后默认 `agentplay build` 会对非 imported 会话走 `_sync_titles` 补回（`pipeline.py:81-137,198-202`）。 | 部分达成 | 不会崩，回退文本可读；但用户不知道“Prompt 1”是因为本地隐私标签不可用，也不知道下次对本地 transcript 跑 build 能恢复。`import` 进来的 map 因 `imported` 被永久视为 fresh，不会自动补标签（`store.py:665`），只能在 import 时用 `--title` 给一个会话级标题。 |
| Errors tab 按类分组、按同一失败命令最长连跑排序、点击 seek（`README.md:117` 前半） | `SIDEBAR_TABS` 含 `errors`，`errorCount>0` 时显示（`sessionLayout.ts` `sidebarTabs`），`groupErrorEntries` 分组排序，点击 `onSelectError` 调用 seek 或跨 scope 跳转（`MapPlayerParts.tsx` 中 `onSelectError` 与 `errorClickAction`）。非 Claude 缺 `errClass` 时 viewer 有兜底：`errorGroupOf` 回退按 `cat` 显示 `Shell failed` 等。 | 部分达成（Claude 较好，其余降级） | 界面与交互存在，但非 Claude 上游 bridge 只给 `err=True/False`，导致事件详情里只能显示泛化的 `failed`、无 `exitCode`；`totals.errorsByClass` 全落进 `other`。Copilot VS Code 的请求级错误甚至完全进不了 map（见下）。 |
| 会话 header 上的 error、PR、subagent 徽章同样缩窄 timeline（`README.md:117` 后半） | 当前 `SessionHeader` 只有 outcome pill、`PrMenu` 和 Task/Agent/Model 过滤控件（`SessionHeader.tsx:56-100`）。error/subagent/compaction 徽章在**会话列表行** `SessionRowBadges` 里，只是 Badge，不是点击缩窄按钮（`SessionList.tsx:313-350`）；header 的 PR popover 项是外链到 PR URL（`SessionHeader.tsx:151-164`），并附“Trace review comments...”外链（`:174-184`），不缩窄 timeline。 | 未达成 | 这段 README 与现 UI 明显漂移，应直接改文档或补功能；按公开测试口碑优先改文档、避免再加一套徽章过滤。 |
| Every view is a URL；链接到某一刻可重开（`README.md:119`；`viewer/README.md:12-14`） | 已入 URL 的有 `session/win/sq/task/model/sub/ss/stab/panel/feed/ev/ctx/axis/demo/sample` 等。但 `useSeekParam` 消费 `?at=` 后立即 `setAt(null)`（`SessionExplorer.tsx:509-525`）；普通点击错误行 `act.kind==='seek'` 只调 `onSeek` 不写 URL。`speed`、`subsOn`（`TimelineDock.tsx:150`）、pinned、sidebar list/session 模式、Review sample 的高亮路径不在 URL。更关键的是 `useExplorerSessions` 只取已加载页（每页 50，`hooks.ts:32`），找不到 URL 的 `session` 就回退 `sessions[0]`（`SessionExplorer.tsx:139-150`；`sampleMode.tsx:47-53` 注释也承认此行为），且不改 URL。 | 部分达成 | 链接到“视图筛选”大体成立；链接到“某一刻”没有正常 UI 生成路径。对有超过 50 个会话的用户，指向第 75 个会话的深链会在首次加载时静默显示最新会话，URL 却仍是目标 session id。 |
| 无遥测、无更新检查、会话数据不出本机；viewer 无远程字体/脚本，外链只带固定 tag（`README.md:147`） | `pyproject.toml:27` `dependencies=[]`；全 `python/src` 只有 `account.py` 使用 `urllib.request`（已用 Grep 核实）。字体来自本地 npm `@fontsource-variable/*`（`viewer/package.json:24-25`），server CSP 限制 `default-src 'self'`、`connect-src 'self'`（`server.py:193-209`）。所有 Entelligence URL 由 `viewer/src/core/entelligence.ts` 集中生成且带 `rel="noopener noreferrer"`。 | 达成 | 这是核心资产。外链点击本身会把访问者 IP/UA 带给目标站点，这是普通超链接常识；viewer 代码不预取、不带 session 参数。注意 `uvx`/`pipx` 首次安装包本身会从 PyPI 下载，这是安装器网络而非 session 上传。 |
| 唯一网络调用是邮箱注册/断开；发送字段、随机 installId、不自动重试、DNT/`AGENTPLAY_NO_NETWORK=1` 关闭（`README.md:149`） | `account.py:161-170,182-227,230-260` 与 README 描述一致；默认 `DEFAULT_SIGNUP_URL` 指向 Google Apps Script（`:43-46`），卡片默认 `enabled=True` 除非设环境变量。UI 明确告知断连请求可能不到达（`AccountGate.tsx:170-175`）。 | 代码侧达成；服务端闭环未达成 | 客户端如实披露了“只发一次，可能还在列表上”；但文档给出的服务端脚本把 `disconnect` 也只是 appendRow，并未删除 `signup` 行（见外部事项 E-5）。此外没有隐私政策链接。 |
| map 绝不包含 prompt/assistant/reasoning 文本、tool 输入输出/文件内容、命令参数、子代理 prompt/description；user 只留 chars/images/urls（`README.md:151-157`） | builder 的 `tool_event` 只保留分类后的 kind/tool/verb/targets/outBytes/errClass 等（`builder.py:255-320`），错误文本只在内存中过 `classify_tool_error` 后丢弃；契约测试 `test_builder_never_leaks_free_text` 与 schema 测试在套件内通过。非 Claude 通用桥 user 的 `images` 固定写 `0`（`builder.py:822-827`）。 | 达成（正文脱敏） | 隐私红线可靠；注意“非 Claude 图片计数”恒 0 是信息丢失而非泄漏。 |
| “A map does contain”列表（`README.md:159`） | `docs/format.md:41` 列得更全：repo 名/remote、MCP/tool/skill、subagentType、model、web host、hook 名、PR/ticket 号与 URL；事件还有 `artifact`、commit sha、ticket `id` 等（`docs/format.md:180-185`）。 | 部分达成（披露清单不完整） | README 的列表漏掉了 PR/ticket URL 与编号、web host（可能是内网域名）、hook 名、subagentType、commit sha 等敏感元数据。用户按 README 判断是否可公开分享时会低估暴露面。 |
| `--path-mode relative/dirs_only/hashed`；hashed 无 key 回退 dirs_only；repo 名/remote 保留（`README.md:161-169`；`docs/format.md:36-39`） | `MapBuilder._redact_rel` 与回退逻辑一致；CLI 对无 key `hashed` 打 stderr 提示（`cli.py:198-201`）；`session.pathMode` 记录有效模式；`store.is_fresh` 将 `pathMode` 纳入新鲜度判断（`store.py:679-680`）。 | 部分达成（分享工作流摩擦大） | viewer 不显示 `pathMode` 提示，`dirs_only` 的 `•xxxxxx` 和 hashed 路径在树上与普通路径无异。按 README 在本地跑 `agentplay build --path-mode dirs_only` 会把默认 store 里的 map 覆盖成脱敏命名，作者自己的本地 viewer 也失去文件名（下次换 mode 又全量重建）。`export` 没有 `--path-mode` 参数（`cli.py:674-677`），只提示“Rebuild with `--path-mode dirs_only`”（`cli.py:371`）。 |
| 推荐公开分享前用 `--path-mode dirs_only`（`README.md:175`） | `docs/format.md:38` 明确警告：`dirs_only` 是未加盐、6 位短 SHA，已知目录下常见文件名（`README.md`、`package.json`）可通过候选字典猜回；`README.md:175` 和 export hint 未提示这一点，也未提示 repo/remote/PR URL 仍保留。 | 部分达成（有误导性建议） | 把 `dirs_only` 作为“post publicly”的主要建议不够安全，应优先建议“专用临时目录生成导出副本”并在 UI/导出提示中说明残余元数据与可猜解性。 |
| `--no-titles` 每次运行生效、关闭时清已有标签、重开重读恢复（`README.md:171`） | `pipeline._sync_titles`（`pipeline.py:81-137`）对 unchanged 行双向同步 `None`/标题；重建行直接按 `titles` 参数生成（`pipeline.py:217`）。 | 达成 | 设计细致且有测试，属优势资产。代价是空标题会话每次都要重读头部，代码注释已说明。 |
| 粘贴图片与失败 hook 详情只在本机按需读取；非标准 Claude home 需配 `AGENTPLAY_CLAUDE_HOMES` 否则 404（`README.md:171`） | `server.py:742-771` 拒绝 imported/非 Claude，且要求 `sourcePath` 落在 `discover.claude_roots()` 内（即当前环境变量或默认 home）；`prompt_images.py` 与 `hook_detail.py` 按行读取、核对 uuid/turn、不落盘。UI 端 `HookDetail`/`PromptImages` 有兜底文案（`HookDetail.tsx:21-27`、`PromptImages.tsx:92-93`）。 | 功能达成，降级说明部分误导 | 在本机因未设 `AGENTPLAY_CLAUDE_HOMES`、或 transcript 已删除（410）、或在本人机器上直接拖入 export 文件时，UI 都只说“Details/Images stay on the machine that recorded the session”。用户明明就在录制机器前，却被文案误导为“在另一台机器上”，也没有指引去设置 home 环境变量。 |
| Decoded caches 写 `~/.agentplay/cache/`，0600/0700，删除后可重建（`README.md:173`） | `materialize/_common.py` 使用 `mkstemp` + `0o600` 写文件、`0o700` 建目录并原子替换；SQLite 先复制 DB 及 WAL/SHM 到临时目录再 `mode=ro` 打开，避免漏未 checkpoint 数据。 | 达成 | 全量文本缓存是有意设计且已如实披露。缺一个一键查看缓存体积/清理缓存的 CLI，只能手动删目录（P2）。 |
| Known limitations（Cursor 无 token/cost、Write create/modify 启发式、cost 估算、20k cap/512MB skip、标题丢失、Windows 较少测试、不依赖 hosted 版）（`README.md:358-365`） | 20k cap 与 512MB skip 分别见 `_builder_rules.py:31`、`discover.py:92-94,368`；cost 表估算与截断/跳过标签已在 UI 部分实现；hosted 版不阻塞本地回放属实。 | 部分达成 | “Cursor 无 token/cost figures”在 viewer 中并未一致表达：会话列表行 `SessionList.tsx:280-283` 用 `fmtUsd(s.costUsd)` 显示 `$0.00`，TaskDetail 的 Tokens 显示 `0`（`SidePanels.tsx:578-579`），Signal 卡显示 tokens `0`、cost `$0.00`（`SidePanels.tsx` `SignalsCard`），只有部分 Summary 行的 Cost 用了 `costLabel` 显示 `cost n/a`（`:623`）。Kiro token 行更与代码直接冲突（见 MVP 表）。 |

---

## 3. 需求拆解问题清单

本节从产品结构而非单个 bug 角度看需求拆解。每条均给出分级、证据、影响、建议、工作量与验收标准；与第 7 章 backlog 重复处用 ID 互相引用。

### R-01（P1，策略基于事实）：横向铺 13 个 `agentTool` 挤压了共同的 span→map 语义闭环
- **证据**：[事实] 12 个非 Claude `agentTool` 的会话全部汇入 `builder.build_map_from_spans`（`builder.py:776-914`），而 Claude Code 绕过它直读 JSONL（`discover.py:370-373`）。span 桥只识别根、直接子 Turn 和 Turn 的直属子 span（`builder.py:807,865`），把每个 Turn 压成 1 个 `user` + 1 个（或 ZCode 多个）turn-start `llm` + main tool 事件。与此同时，仅 12 个非 Claude parser 主文件合计就已达 5,937 行（例如 `codex.py` 870、`copilot.py` 845、`copilot_vscode.py` 498、`zcode.py` 453、`kiro.py` 448、`opencode.py` 434、`antigravity.py` 402；不含私有 helper 和 `claude_code.py` 523），`source.py` 又是 1,400+ 行的大型索引器。
- **影响**：parser 层各自“测过了 span”，但 map 层并没有获得统一的错误、请求失败、compaction、token 有无、时间可信度和子代理语义。用户看到 13 个 logo，真正高保真只有 1 个。
- **建议**：beta 前冻结新 parser；只做一个薄的“map-oriented bridge”收口（结构化状态码/错误码/时间依据/capability 标志/turn 文本长度），不重写各 parser，也不改 Claude 专用路径。
- **工作量**：M（核心桥接）到 L（若同时补各 parser 的 compaction/hook 事件）。**验收**：13 个 `agentTool` 各至少一组“parser → `pipeline.build_all` → map → schema 校验”的端到端用例，断言错误数、errClass、outcome、capability 标志，而非只断言 span 属性。

### R-02（P1，事实）：`--path-mode` 三种模式在 producer 完整，在“本地查看—脱敏导出—对方阅读”链路上断裂
- **证据**：producer 哈希实现与模式回退正确；但 `export` 无 `--path-mode`（`cli.py:674-677`），`build --path-mode` 直接覆盖同一 `AGENTPLAY_HOME`（`store.py:679`），viewer 无 `pathMode` 提示，`dirs_only` 字典可猜风险只在 `docs/format.md:38` 披露。
- **影响**：用户为公开分享执行 `build --path-mode dirs_only` 后，自己的主 viewer 也变成满屏 `•a1b2c3`；同事打开哈希 map 时没有任何解释，以为文件树本身损坏或解析失败。
- **建议**：新增 `agentplay export <id> --path-mode ...` 临时生成独立导出副本（不改本地 store）；viewer 顶部在 `pathMode !== 'relative'` 时显示固定横幅，写明 repo 名/remote/PR URL 仍保留及 `dirs_only` 短哈希可被猜测。
- **工作量**：M。**验收**：原 store 为 `relative` 时执行 `export --path-mode dirs_only` 后，store 内 map 的 `pathMode` 和文件名完全不变，导出文件可拖入 viewer 且出现 `pathMode` 横幅；pytest/vitest 覆盖。

### R-03（P1，事实）：hook 详情与粘贴图片的“按需读取”安全闭环成立，但缺“为什么取不到”的可解释状态
- **证据**：server 把 imported、非 Claude、路径不在当前 `claude_roots()` 内、文件不存在等多种情况分别映射为 404 或 410（`server.py:755-770`、`prompt_images.py:49-60`）；`httpSource.ts:13-28` 把错误码塞进 `SessionExplorerError`，但 `HookDetail.tsx:21-27` 与 `PromptImages.tsx:92-93` 都没有读取 error code，只统一显示“留在录制机器上”。
- **影响**：录制机器上自定义 Claude home 忘记带环境变量启动、或原转录已被清理时，用户得到的提示是错的，也不知道设置 `AGENTPLAY_CLAUDE_HOMES` 能解决。
- **建议**：server 对根目录白名单不匹配返回独立固定 code（如 `outside_configured_home`），对 410 返回 `transcript_gone`（已有）；组件按 code 分别提示“本机未启用该 Claude home 路径（需设环境变量重启）”“原转录已删除”“这是导入/外部文件，原文详情不包含在 map 中”。
- **工作量**：S–M。**验收**：组件测试分别模拟三种 code/无 source 方法，渲染三条不同且不含路径的文案；custom home 配好环境变量后本地 200 能显示详情。

### R-04（P1，事实）：错误分类 `errClass`、`no_result` 与 retry 检测跨 agent 不一致，且错误详情层丢字段
- **证据与实测**：
  1. 通用 builder 对工具只写 `ev["err"] = status_code == "ERROR"`（`builder.py:895`），从不写 `errClass`/`exitCode`；`classify_tool_error` 仅 Claude JSONL 路径调用。合成 Codex 两个失败 `pytest` 后成功一次，实测 map 的 `errorsByClass={"other":2}`、两条失败事件的 `errClass`/`exitCode` 均为 `null`（但 retry 链接确实建立了：`retryOf` 分别指向前次）。
  2. parser 用 `status_code="UNSET"` 表示无结果的调用（如 `test_copilot_vscode_parser.py` `test_a_tool_call_with_no_result_is_unset_not_an_error`），通用桥把 UNSET 变成 `err:false`；而 `docs/format.md:72` 规定无结果调用 `err:true, errClass:"no_result"`。
  3. Copilot VS Code parser 把 `errorDetails` 标到 Turn span `status_code="ERROR"` 并写 `error.code`（`copilot_vscode.py:203,221`，单测 `:237` 只验证 span）；通用桥处理 Turn 时完全不看 `status_code`/`error.code`（`builder.py:817-864`）。隔离实测 `quotaExceeded` 请求生成的 map 为 `errorsTotal: 0, errEvents: []`。
  4. retry key 只含粗粒度 `verb`（`builder.py:521-549`），而 `_shell_verb` 对 `gh pr view 1` 只生成 `gh pr`、对 `npm run build`/`npm run lint` 都只生成 `npm run`（`_builder_shell.py:348`；隔离实测输出 `['gh pr', 'npm run', 'npm run', 'git checkout', 'git checkout']`）。同一 agent 8 个调用内执行不同 script 或不同 branch，只要前一个失败、后一个同类命令执行，也会被标成 `retryOf`；测试甚至明确固定“前失败、后成功也记 retry”（`python/tests/test_builder.py:474`）。
- **影响**：“哪个命令失败了、为什么失败、它是不是同一失败的第 N 次重试”这一 README 首屏核心问题，在非 Claude agent 上答案不可靠。
- **建议**：map 事件增加结构化错误映射（`error.code`→`rate_limit`/`usage_limit`/`auth` 等闭集；Turn 失败发 `source:"llm"` 的 error 事件）；builder 在内存中用 `classify_tool_error(output.value)` 得 `errClass` 和 `exitCode` 后丢弃文本；retry 等价判断在内存中用规范化完整命令的临时指纹比较（指纹绝不写入 map，map 仍只存 `retryOf` 序号），既保留脱敏又消除 `npm run` 参数碰撞；对已完成会话的 UNSET 工具按 `no_result` 处理（仍进行中的活跃会话可保持未知并在 UI 标 `no result yet`）。
- **工作量**：M。**验收**：12 个非 Claude `agentTool` 的共享参数化契约测试全部通过：失败命令有非 `other` 的合理 `errClass`（无法判断才 `other`）、有 exit code 时保留、Copilot `quotaExceeded` 出现在 `errorsBySource.llm` 且 map 不含错误消息文本、`npm run build` 失败后 `npm run lint` 不算同命令重试。

### R-05（P1，事实 + 策略）：outcome 七级分类跨 agent 误算，且 UI 只有色块没有规则解释
- **证据与实测**：
  - `classify_outcome` 第 6 条依赖尾部 `llm.textChars > 0` 或 `last_agent_text`（`_builder_outputs.py:478-498`）；通用桥从不设置 `textChars` 或 `b.last_agent_text`（`builder.py:830-864`）。实测一个 Turn span 明明带 `output.value="Done, updated config..."`，但最后一个事件是 Edit 时，map outcome 为 `incomplete`，事件序列为 `[('user',0),('llm',0),('edit',2000)]`。
  - 规则优先级上，`pr_created` 在一切尾部错误之前（`_builder_outputs.py:458-459`），`verified` 在最后 12 事件错误计数（`:475-477`）之前（`:465-471`）。实测 PR 事件后再追加 5 个连续工具失败，outcome 仍为 `pr_created`。
  - UI `OutcomePill` 只是无 tooltip、无链接的 Badge（`SessionHeader.tsx:93-101`）。
- **影响**：非 Claude 用户看到大量 `Incomplete` 或绿色 `PR opened`/`Verified`，却不知道这是基于最后 12 个事件的局部启发式，甚至不知道它掩盖了后续失败；七级标签因此难以作为排障入口。
- **建议**：bridge 只把 assistant 回复的**长度/非空布尔**喂给 outcome 计算（不落文本）；重新评估优先级或把字段定位改名为“end signal / outcome hint”，至少提供 tooltip 列出命中规则与证据事件 seq（可点击跳转）。对 `session.truncated` 或 `skippedLines>0` 的 map 在 outcome 旁加“partial data”说明（目前截断提示只在 Details 的 OutcomeLine，且只有存在输出或 truncated 时才出现）。
- **工作量**：M。**验收**：完成回复在 Edit 后的 Turn 不被判 `incomplete`；PR/verify 后出现 >=2 个尾部错误时不显示无修饰绿色成功；七种 outcome 都有 tooltip 说明触发条件且能跳到证据事件。

### R-06（P1，事实）：把“未采集到的遥测”建成 0 值 llm 事件，导致 UI 把未知显示为实测零
- **证据**：通用桥对每个 Turn 都调 `b.llm_event`，缺 token 时四个桶全填 0（`builder.py:830-863`），`llm_event` 又生成 `model:""`、`in/cw/cr/out=0` 的事件（`builder.py` `llm_event` 内）。`aggregate_totals`/`_signal_totals` 给 `costUsd=0.0`、`tokens=0`，无 latency 时也写 `llmLatencyP50/P95=0`（`_builder_outputs.py:533-534`）；viewer `sessionSignals.ts:215` 用 `??` 优先取 totals 的 0，于是显示 `0.0s / 0.0s` 而不是代码原本准备的 `n/a`。`costLabel(0)` 虽返回 `cost n/a`（`sessionLayout.ts`），但列表行（`SessionList.tsx:282`）、TaskDetail（`SidePanels.tsx:578`）、Models/Signals 卡大量直接用 `fmtUsd` 显示 `$0.00`。
- **影响**：Cursor、Kiro、Antigravity、Zed、WorkBuddy、Qoder 的用户看到 `Tokens 0`、部分位置 `$0.00`、`context now 0 / peak 0`、`0.0s` latency，容易误判为 agent 真的零消耗或上下文为空。
- **建议**：在 map 增加 additive 的 capability 元数据（例如 `session.capabilities: {tokens, cost, latency, model, compactions}`，不破坏 `agentplay/v1` 只增不改契约），无数据的维度在 viewer 一律显示 `n/a` 或说明原因；Kiro 可将已有的 `total_credits` 作为显式“credits”指标展示，或暂不展示。
- **工作量**：M。**验收**：对上述无 token agent 的生成 map 在 viewer 全页面搜索断言不出现 `Tokens 0`、`$0.00`、`0.0s / 0.0s` 作为遥测值，统一显示 `n/a`；Claude/Codex 正常显示数值。

### R-07（P1/P2，事实）：任务结构、`segment` 元数据与 prompt 标签只有半截闭环
- **证据**：`task_specs` 只在 `build_claude_code_map(path, tasks=...)` 或 `build_map_from_spans(..., tasks=...)` 被外部传参时生效（`test_builder_stage2.py` 直接传 `tasks` 测 `segments`），本地 `pipeline`/`discover` 从不传；`tasks[].name` 在 map 里恒为 `None`（除外部 `segments`），本地标签完全靠 `firstTurn` 位置对齐 `index.json` 的 `taskTitles`（`server.py:178-190`）。`_claude_head_titles` 只扫前 4001 行（`discover.py:469`），长会话后段用户 prompt 的 task label 不会生成（map 若 >4001 行后才出现的 turn 会缺 label）。
- **影响**：文档里的“segments 任务分段器”在当前 CLI 不可达；长会话后段任务退化成 `Prompt n` 且无任何原因提示；分享时标签又不能随 map 走。
- **建议**：beta 文档明确本地任务=用户 prompt 分段，删掉“缓存 segmenter”暗示；任务标签缺失时在 Prompt/Task 下拉旁加一次性说明（“Prompt labels are local-only and unavailable for this copy”），不要为 beta 引入把 prompt 写回 map 的方案。
- **工作量**：S。**验收**：`tasks.source==='turns'` 且无标签时 UI 出现可关闭说明；`README` 与 `format.md` 明确 segmenter 非当前 CLI 内置功能。

### R-08（P1，事实）：解析器产生的有用非文本信号被 bridge 丢弃，形成“有数据结构、无用户价值”的孤岛
- **证据**：以下属性在 `python/src` 中 grep 只有 producer、没有任何消费者：
  - Kiro `session.kiro.total_credits`（`kiro.py:40-41` 注释直说“nothing consumes it yet”，字段在 `:295`）；
  - WorkBuddy `session.workbuddy.ai_title`（`workbuddy.py:243`），`discover.local_titles` 只读 Turn `input.value`（`discover.py:517-527`），已有测试还明确断言 fixture 的标题是 `"修改地图"` 而非 `aiTitle="标题"`（`test_fixtures.py:67-79`）；
  - Copilot VS Code `error.code`（`copilot_vscode.py:221`）；
  - Cursor 的 `session.timestamps_observed=False`（`cursor_agent_transcript.py:254`、`cursor_store.py:421`）。
  另有 Qoder sidecar 的 `title`：README:137 说“`-session.json` sidecars give title/cwd”，但 `_head_scan.py` 的 `_cwd_from_qoder_sidecar` 只取 `working_dir/cwd`，索引器只用 sidecar 存在性辅助识别；隔离运行带 `title="Sidecar native title"` 的 sidecar 后，`sessionTitle` 实测为第一条 prompt `'refactor the parser'`。
- **影响**：作者以为 parser 已经支持了 credits、原生标题、请求错误码、合成时间标记，实际用户一个也看不到或看到相反结果。
- **建议**：beta 前只接通低成本且高价值的四项（`error.code`、时间可信标记、Qoder/WorkBuddy 原生标题到本地 index 标题、Kiro credits 若决定展示）；接不通的从能力宣传和冗余生产注释中移除，避免维护幻觉。
- **工作量**：S–M。**验收**：上述每个保留属性都有从 span 到 index/map/UI 的断言测试；不再保留“写了但无读者”的非文本状态属性。

### R-09（P1，事实）：URL 状态覆盖了“筛选视图”，却没有覆盖“分享定位”，且数据源是易失内存
- **证据**：见第 2 节 URL 行，以及流程 B 的差异表。`fileSource` 数据只存于模块闭包 `new Map`（`fileSource.ts:39`）和 React `showFiles` state（`App.tsx:85`）。
- **影响**：`agentplay export` + 拖入 viewer 或发 URL 都不能可靠复现原作者眼前的位置；打开文件后刷新甚至会在本地 store 非空时静默换到本地第一条会话。
- **建议**：优先实现 P1-4（深链精确取数、找不到明确报错、`Copy link to this moment` 按钮）；拖入文件刷新后明确提示“Opened files live only in this tab—re-open the file”，不要把 `?session=` 留着却展示别的会话。
- **工作量**：M。**验收**：第 2 节所有 URL 反例均有自动化测试，深链 session 不在第一页、刷新 dropped-file URL、跨 scope moment 链接三类场景全部行为确定。

### R-10（P2 收敛 / P1 文案诚实，事实 + 策略）：Review / Fix now / Sample 在本地开源版能走通的是“受控演示”，CTA 落地存在预期落差
- **代码事实**：
  - 右侧主 tab 永远包含 `Review`（`SidePanels.tsx:73-79`），本地 Review 指标反而藏在左侧 Insights tab 底部的 `ReviewCard`（`SidePanels.tsx:306`）。
  - 右侧 Review 的 `ReviewLoopBlock` 是 hosted 能力预览：默认毛玻璃遮住虚构评论，`See sample` 会把整个 viewer 切到合成 demo session（`ReviewLoopBlock.tsx:48-89`、`App.tsx:123-141`），样本评论、文件、因果路径来自 `reviewSample.ts`（头部明确“invented”）。
  - `Fix now` 打开 `FixNowDialog`：4 种 delivery 单选按钮只是本地 React state，弹窗底部明确“Nothing is written from here”（`FixNowDialog.tsx:68-103`），主按钮 `Connect your PRs` 跳到 `connectUrl('fix-dialog')`。
  - `connectUrl` 所有类型都拼到 `https://entelligence.ai/?src=agentplay-viewer&from=...` 首页（`entelligence.ts:34-36`）；源码注释直说“**There is no waitlist to send anyone to yet, so every call to action lands in the same place**”（`entelligence.ts:31-33`）。
- **判断**：它没有违反 README 隐私承诺（不自动请求、不带 session 数据），也写了 `LockedBlock` 与虚构声明，代码注释很诚实；但对普通开源用户，“Fix now + 可点 delivery 选项 + Connect your PRs”的交互暗示了一个配置或接入动作，最终却落在通用营销首页，且选项不被保存也不随链接传递。
- **建议**：beta 前收敛而不是扩写它：把 hosted 预览从常驻顶栏 `PlatformBanner` 和每个会话的 Review tab 中弱化（例如仅在空态/Details 底部保留一个可关闭卡片）；把 `Connect your PRs` 文案改成与真实落地页一致的 `Learn about Entelligence for teams` 或 `Join the hosted waitlist`（后者前提是官网真有对应页面）；不要给本地用户可选 delivery radio 造成“已配置”错觉。
- **工作量**：S。**验收**：所有外链文案与实际落地动作一致（由 release checklist 人工开页确认），选择任何 delivery 后文案仍明确不会写入/注册任何本地配置。

### R-11（P0/P1 治理，事实）：内部“无限上下文台账门禁”侵入公开贡献链路
- **证据**：
  - 根目录 `AGENTS.md:1-27` 全中文强制要求每次里程碑修改 `docs/context/LEDGER.json`、`STRATEGY.md` 并运行 `context_gate.py checkpoint`（该命令会写 tracked 文件），且交付前要求**所有任务 done/deferred**。
  - `Makefile:32-34` 的 `make check` 与 `.github/workflows/ci.yml:88-89,122-123` 都执行 `context_gate.py check --repo . --final`。
  - 我们在当前 HEAD 用只读命令实测 `python -I scripts/context_gate.py check --repo . --final`，返回码 **1**，报错：`task T14 is still in_progress`、`T15/T16/T17 is still pending`。
  - `CONTRIBUTING.md:1-76` 完全没提 `context_gate` 或 LEDGER 维护义务，反而告诉贡献者跑 `make check`（`:21,66`）。
- **影响**：当前 HEAD 在 CI 的两个平台上必红，与代码质量无关；外部贡献者提交普通 bugfix PR 会撞上维护者内部未完成任务门禁，或者按其 coding agent 读到的 `AGENTS.md` 指令把内部台账文件改脏带进 PR。`docs/layout.md:19,28` 把这套机制当作项目正式布局展示，用户入口容易混淆。
- **建议**：将内部任务完成状态门禁从公开 CI 与 `make check` 中移出（或仅保留 JSON 格式一致性检查，不检查内部任务状态）；`AGENTS.md` 改成面向外部贡献者的英文规则，或明确限定“仅 Entelligence 内部维护者会话适用”；`docs/context/` 移到内部说明或明确标 maintainer-internal，清理 `docs/layout.md` 的用户导览语气。
- **工作量**：S–M。**验收**：在存在任意 `pending/in_progress` 内部任务的干净 clone 上，外部测试 PR 跑 `make check` 与 CI 不因此被卡；`CONTRIBUTING.md` 与实际 CI 步骤一一对应。

---

## 4. MVP 重新划定方案（面向 public beta）

### 4.1 测试与 fixture 覆盖事实基础

- **文件 fixture 数量与真实性**：`python/tests/fixtures/` 下只有 6 个 agent 各有 **1 个**文件：antigravity、qoder、trae、workbuddy、zcode（各 517–1,642 字节的 JSONL）和 zed（640 字节 JSON）。`test_fixtures.py:1-7` 明确写明 **“Each file is synthesized: real key names... fabricated text”**，`test_new_agent_parsers.py:1-7` 也声明 synthetic fixtures。**因此已提交文件 fixture 中真实转录占比为 0/6（0%）。**
- **其他 agent 的测试形态**：Claude/Codex/Cursor/OpenCode/Kiro/Copilot 主要靠测试函数内联构造 JSON/JSONL 或合成 SQLite 库。测试数量多且全面覆盖了边界条件（本次全量 pytest 在 Python 3.14.7 venv 实测 **1142 passed, 1 skipped**，耗时 162.96s；viewer 相关 12 个测试文件 **164 passed**），但绝大多数是单元形状测试，而非真实版本语料回放。
- **人工真实样本线索不能替代回归语料**：部分 docstring 写了人工核对（Antigravity “verified against Antigravity 1.1.14” `antigravity.py:10`；WorkBuddy “verified against real local transcripts” `workbuddy.py:9`；ZCode “Verified against every rollout on a real install”），但仓库里没有可复跑的多版本真实脱敏 fixture，也没有记录被测 agent 版本的 manifest。这与 `CONTRIBUTING.md:41` 自己规定的“Get real transcripts... commit them as fixtures”流程未对齐。
- **集成测试断层**：典型如 `test_copilot_vscode_parser.py` 只断言 Turn span `status_code == "ERROR"`，全 pytest 通过，但 map 里 `errors=0`。因此不能拿“1142 tests passed”证明 13 个 `agentTool` 的用户级能力都已闭环。

### 4.2 13 个 `agentTool` 分档总表

下表 parser LOC 为 `wc -l` 实测（不含共享 helper）；DB agent 另列 materialize LOC。分档是**产品对外承诺档位**，代码可继续允许通过 `--agents` 运行 experimental 项。

| `agentTool` | Parser LOC（+ materialize） | 测试/fixture 证据 | 关键保真与缺口（均已核实） | beta 分档 |
|---|---:|---|---|---|
| `claude-code` | `claude_code.py` 523；但本地 map 主走 `_builder_claude.py` 553 | 覆盖最多，子代理/脱敏/golden hash/hook/image 测试齐；文件 fixture 目录未单列它，内联测试充足 | 子代理 lane、逐请求 token/cost、compaction、hook、图片/详情按需读取均落地 | **正式支持（旗舰，全保真）** |
| `codex` | `codex.py` 870 + `_codex_usage.py` 210 | parser/归档/导入/usage 内联测试充分；无 committed 真实文件 fixture | main lane only；turn 聚合 token（README 如实写 per turn）；通用桥的 errClass/outcome/无 compaction 问题须先修或明确标注 | **正式支持（主会话 lane，明确不含子代理内部过程）** |
| `cursor` | `cursor_store.py` 511 + `cursor_agent_transcript.py` 255 + `_cursor_store_*` 364（另有 materialize `_cursor_store.py` 421 + `_cursor_composer.py` 641） | materialize cursor store/composer 测试约 1,359 行，store usage/parser 测试多；全合成数据 | 三种存储面差异大：轻量 transcript 无 token、时间合成、子文件被跳过；IDE composer 与 token/cost 缺失已部分披露 | **正式支持但收窄承诺（beta 级“主会话文件/工具回放”）**：明确无 token/cost、无子代理内部 lane、部分 transcript 时间近似；前提是跨桥 P1 修复。若团队不愿承诺 Cursor 三格式差异，则降为 experimental 第一梯队 |
| `opencode` | `opencode.py` 434 + `materialize/_opencode.py` 252 | `test_materialize_kiro_opencode.py` 484 行等，合成 SQLite/NDJSON | SQLite WAL 复制读、per-turn token 较完整；main lane only、无真实 fixture | **Experimental（最接近转正的第一梯队）** |
| `copilot` | `copilot.py` 845 | 测试引用相对少（本审查 AST 粗查仅少量直接引用，另有 source 测试）；无文件 fixture | parser 主动丢弃 `subagent.*`、`skill.*`、`hook.*`、`permission.*`（`copilot.py:395,718-725`）；main lane tokens | **Experimental**：披露 skill/hook/subagent 事件不进 map |
| `copilot-vscode` | `copilot_vscode.py` 498 | 344 行 parser 测试，但全合成且只测 span | `errorDetails` 在 span→map 丢失（实测）；token “where recorded”；JSONL patch 回放逻辑有测试 | **Experimental（修好 Turn error bridge 后优先转正候选）** |
| `kiro` | `kiro.py` 448 + `materialize/_kiro.py` 220 | parser 测试引用少，物化与 opencode 合测；无文件 fixture | README 写 Tokens “per turn, where recorded”，但 parser 文档说明只记 credit、token 恒 0、model 也为空（`kiro.py:32-43`），credits 无人消费；子执行合入 main | **Experimental**：立即把 README Tokens 改为 `not recorded (credits only)`，UI token/context/latency 显示 n/a；credits 指标可后补 |
| `zcode` | `zcode.py` 453 | 1 个 1,642B 合成 fixture + 内联测试；docstring 称核对过真实安装 rollout | per-request token 桥已特判（`builder.py:837-854`）；`request.messages` 是 tail window；`slim` 回退；子 rollout 以 `role:null` 混进顶层会话列表 | **Experimental**：先修子 rollout 顶层孤儿行问题再扩大宣传 |
| `antigravity` | `antigravity.py` 402 | 仅 1 个 545B 合成 fixture；docstring 核对过 1.1.14 | planner tool_calls 与 execution step 无共享 id，靠同族位置配对（`antigravity.py:27-31`）；无 token/model/cwd（模型只偶尔可从设置步骤恢复但未做）；无子 lane | **Experimental** |
| `zed` | `zed.py` 328 | 仅 1 个 640B 合成 JSON fixture | 支持 `conversations/` 和 `threads/`，但 legacy 消息无时间戳、按首尾均匀铺开（`zed.py:28-33`）；模型名有，token 无；doc title/summary 不用于会话标题 | **Experimental**：wall-clock/stall delay 标注近似时间 |
| `workbuddy` | `workbuddy.py` 372 | 1 个 804B 合成 fixture + 标题测试；docstring 称核对过真实本地转录 | 真实记录多只有 credit-usage，token 常 0（`workbuddy.py:190`）；`subagents/` 文件跳过；`ai_title` 提取后未被本地标题采用 | **Experimental** |
| `qoder` | `qoder.py` 268 | 仅 1 个 517B 合成 fixture | 接受“Observed/community shapes”（`qoder.py:11-16`），无 token；sidecar `title` 不进标题；缺 timestamp 时 step 为 0、duration 塌缩为 0（`qoder.py:85-91`，隔离实测确认） | **Experimental** |
| `trae` | `trae.py` 253 + `materialize/_trae.py` 362 | 仅 1 个 806B 合成 fixture | SQLCipher 主库不可读（README 已说）；可读 `state.vscdb` 只含 `planItems` 无执行结果；materializer 只取 `toolName` 和 `thought` 当 args，强制 `status:"done"`（`_trae.py:219-220`）；parser 立即闭合 OK。实测 fixture map：`calls=3, errors=0, files=[], fileTouches=0, verifyCount=0` | **收敛宣传（移出 headline Supported；若保留功能仅作显式 preview）** |

### 4.3 三档落地方案

**第一档：正式支持（写进首页首屏“Supported in public beta”）**
1. **Claude Code**：全保真承诺不变。
2. **Codex**：承诺主 agent 的文件/工具/验证/PR/token per turn 回放；明确不含子代理独立 lane。转正前置：P0 端口（若宣称 Windows）与 P1-1/P1-2/P1-3 桥接修复。
3. **Cursor（收窄正式支持）**：仅承诺“可读取的本地主会话文件/工具/MCP 回放”，表格显著写 `Tokens: not recorded`、`Cost: not recorded`、`Subagent detail: main agent only / child transcripts omitted`；wall-clock 时间若来自无时间戳格式必须显示“approximate timing”。若 beta 前补不完跨桥 P1，宁可把 Cursor 放到 experimental 第一梯队，也不要硬上正式档。

**第二档：Experimental 标注（在 README 第二张表 + viewer 列表/session header 固定 `Experimental` 徽章及能力提示）**
- `opencode`、`copilot-vscode`、`copilot`、`kiro`、`zcode`、`antigravity`、`zed`、`workbuddy`、`qoder`。
- 最低共同要求：不能做“全功能假绿”——token/compaction/latency 无数据一律 `n/a`，`experimental` 只是“接口形状会变”而不是“已知错误可以当事实显示”。因此 P1 的通用错误分类/outcome 修复、ZCode 子 rollout 顶层行治理、Kiro 表格纠偏，即使 experimental 也应在公测前完成或明确在卡片上写明限制。
- 晋级规则：每个拟转正 agent 至少 2 个不同版本的真实脱敏 fixture（含失败工具调用）+ parser→map 端到端契约测试 + 连续 4 周公开 beta 无未修复 P1 数据正确性问题。

**第三档：收敛宣传（不列入 beta Supported 主表，避免继续拉新造成信任损耗）**
- **Trae**：从 README 首段品牌列表、PyPI 短描述和 Supported 主表移除。代码不必立刻删，可保留为 opt-in preview（只有显式 `--agents trae` 时构建，并在 map 写入 additive `session.dataScope: "plan_only"` 或 viewer 对 `trae` 固定显示醒目横幅：“来自 workspace memento 的计划项，不代表已执行；无工具结果、错误与文件目标”）。如果来不及加 `dataScope` 与 UI 提示，beta 默认全量扫描也应跳过 `trae` 并在 README 标 `preview (opt-in only)`。
- 不建议继续把 `agentplay` 在 PyPI 描述里写成整齐的一句 12 品牌并列；改为“Deep replay for Claude Code; main-session replay for Codex and Cursor; experimental parsers for more local coding agents.”

### 4.4 平台 MVP

- **Linux（Ubuntu 等 x64）**：目前测试与 CI 最完整，作为公测基线平台。
- **macOS**：大量开发者目标平台，解析路径也按 macOS 默认目录编写，但 `.github/workflows/ci.yml` **完全没有 macOS job**。开放 macOS 正式支持前至少加 macOS pytest + viewer build + Chromium smoke；否则 README 标 macOS experimental。
- **Windows**：parser pytest 已在 CI 跑，本地 venv Python 3.14.7 全量 pytest 通过；但 Windows 有本报告 P0-1 端口实测阻断、CI 不跑 viewer build/E2E。修好 P0-1 并加 Windows 浏览器/真实 socket 测试前，Windows 应标 **beta（有限）**，不要在 install.md 暗示所有占用场景都已验证。
- **Python 版本**：pyproject 声明 3.11–3.14 classifiers（`python/pyproject.toml:21-24`），CI 只有显式 3.11 floor job 加 Ubuntu 默认 Python，无完整矩阵。公测可保留 3.11+，但在 CI 补齐 3.11/3.12/3.13/3.14 前不要把所有小版本都暗示为同等验证（本次本地全量测试恰好跑在 3.14.7 上并通过，CI 仍需固化）。

### 4.5 建议收敛或降级宣传的非核心功能（而不是继续加功能）

1. **Hosted Review / Fix now**：不再作为常驻顶部 banner 三入口之一和每个会话右侧一级 Review tab；保留一个可折叠“Hosted team preview”卡片与可核对的官网链接，删掉本地可点却不生效的 delivery 配置暗示。
2. **`segments` task segmenter 与复杂 task 元数据叙事**：本地只承诺按 prompt 切分；其余作为外部 producer 格式扩展保留，不当本工具功能宣传。
3. **七级 outcome 作为“结果好坏评分”的印象**：在 UI 标为 `Outcome signal` 并附判定依据，避免被当成成功/失败定论；在 P1 修复跨桥误算前不放在营销截图主卖点。
4. **“Every view is a URL”绝对化口号**：在 P1-4 修好前改为“Filters, scopes and timeline axis are URL-backed”，不承诺任意播放位置与拖入文件视图都能靠链接复原。
5. **跨 agent 统一的 compaction/子代理/错误分类宣传**：明确标成 Claude Code 深度能力或按 agent capability 显示，不再用一句话让 13 个 agent 平摊。

---

## 5. 核心用户流程端到端走查（纸面 + 代码追踪）

### 5.1 流程 A：新用户首次运行

**实际代码路径（裸 `agentplay` / `uvx agentplay`）：**

1. `cli.main` 无子命令时重解析为 `["view", ...]`（`cli.py:724-725`）。`--version`、参数合法性、OSError 单行报错均已覆盖。
2. `cmd_view` 立即 `serve(args.port)`（`cli.py:265`）。若请求端口真正抛 `errno.EADDRINUSE` 且 `port != 0`，`server.py:813-820` 回退绑端口 0；随后 `port=httpd.server_address[1]`，stderr 打 `Port ... is busy; using ...`，stdout 打 `Viewer → http://127.0.0.1:<实际port>/` 并 flush，`webbrowser.open(url)` 用的也是同一个 `url`（`cli.py:266-280`）。**在正常 Linux/macOS EADDRINUSE 回退路径上，绑定、stderr、stdout URL、浏览器 URL 四者一致。** `--port 0` 时不打 busy 提示但打印实际随机端口，正确。
3. **Windows 例外（P0-1，已实测）**：
   - `_Server` 继承 `ThreadingHTTPServer`，没有覆盖 `allow_reuse_address`（Python 标准库 `HTTPServer` 为 `1`），在 Windows 上会设置 `SO_REUSEADDR`。
   - 用 `.remediation-work/pm-work/verify_ports_outcomes.py` 在真实 socket 上实测：先 `h1 = serve(0)` 得到端口 `55212`，再 `h2 = serve(55212)` **也成功绑定到 `55212`（`p1 == p2`）**，不会进入 busy 回退！若两个实例各自有不同 `Store`，访问者连到哪一个取决于操作系统调度，第二个 CLI 打印的“自己的 viewer”可能打开成第一个实例的会话库。
   - 若端口先由一个不设 `SO_REUSEADDR` 的普通 socket 监听（模拟其他桌面应用占用），三个候选端口上 `server.serve(cand)` **全部抛 `errno=13, WinError=10013 (PermissionError)`**，因为 `server.py:818` 只认 `errno.EADDRINUSE`，不回退，最终 `cli.main:730-733` 打印 `agentplay: ...` 退出码 1。
   - 补充验证：在 Windows 上设 `SO_REUSEADDR=0` 或 `SO_EXCLUSIVEADDRUSE=1` 后，同样占用场景返回标准 `WinError=10048`（`WSAEADDRINUSE`），可正确命中回退。
   - 现有测试为什么没抓到：`test_remediation_cli_server.py:126` 用 `FakeServer` monkeypatch `_Server` 人为抛 `EADDRINUSE`，并断言 `EACCES` 不回退；`test_cli_output.py` 也 monkeypatch `server.serve`。全链路没有一个在 Windows 真 socket 占用测试。
4. 打开浏览器前 0.3 秒用非 daemon Timer 调 `webbrowser.open`（`cli.py:280`）。若 SSH/无 GUI/WSL 无 opener，`webbrowser.open` 返回 False 被忽略，界面只打印本地 `127.0.0.1` URL。对 SSH 远程机器，`127.0.0.1` 是远端回环，用户笔记本直接点打不开；`README`/`install.md` 均未给 `ssh -L` 指引。`--no-open` 存在且有文档，但 install.md 默认命令没提示无 GUI 场景使用。
5. 首次 store 为空时，server 先返回 `/api/status` `{available:false, mapCount:0}`；`probeServer` 只看 `'available' in body`（`httpSource.ts:137`），仍判为 server 模式。若订阅开启且首次未回答，弹 `WelcomeGate` 模态卡（标题因 count=0 显示 `Welcome to agentplay`，`AccountGate.tsx:68-69`）。关掉后若后台扫描尚未写完，显示 `No session maps yet`；后台扫描结束后浏览器不会自动刷新。终端只打 `Scan done: ... Reload to see them.`。
6. **大目录/DB 扫描耗时与输出**：
   - `pipeline.py:176` 在应用 `--since` 和 `--limit`（`:178-180`）之前先执行 `discover.materialize_all(homes, agents)`。因此即使用户只 `--limit 10`，首次仍要检查/解码所有 OpenCode/Kiro/Cursor/Trae 数据库（物化内部按 cache 新旧跳过部分写入，但仍需遍历/读库判断）。数据库 copy+decode 是首次大头（`cli.py:261-264` 注释也承认）。
   - 增量判断用 `mtime` 容差 0.5 秒（`store.py:671`）：若一次构建后 0.5 秒内转录继续追加，紧接着重跑可能被当成 unchanged（`[事实]` 代码条件如此；日常手动运行影响较小，P2）。
   - 非 Claude 会话每次重建会两次调用 `source.get_spans_by_session`：`pipeline.py:204` 的 `discover.build_map` 一次，`pipeline.py:217` 的 `local_titles` 再一次；而 `source.py:1389,1395` 每次命中缓存也做整棵 span 树 `copy.deepcopy`。大转录会多付一次全量深拷贝（`[事实]`；具体秒数未在超大真实目录基准测试，标 **待验证**）。
   - 现有 `scripts/benchmark.py:4-10,29-35` 只测内存里 600-turn 的 `parse_claude_code` 与 `parse_codex`，不测 `pipeline.build_all` 目录遍历、物化、二次 deepcopy、写盘。因此“9.4s 412 sessions”只是 README 标明的 illustrative 数字，没有冷/暖大目录 benchmark 支撑。
   - 非 TTY（管道、agent 子进程）下 `_progress` 不显示（`cli.py:109-119` 设计合理），只在最后或后台扫描完打汇总；失败详情只有加 `-v` 才打印前 20 条（`cli.py:230-232`）。`build` 即使有 `rep.failed > 0` 也返回退出码 0（`cli.main:734` 对 BuildReport 返回 0），适合尽力构建，但 install.md 未提醒 agent 不能只看退出码判断零失败。

### 5.2 流程 B：排查失败/返工 → 分享 → 同事查看

#### 原作者侧的排障链路断点

1. **找 errors**：点击会话行 `Open` 后左栏才有 `Errors` tab（`sidebarTabs` 按 errorCount 显示）；点击错误行可 seek，跨当前 task scope 时会调 `setAt(seq)` 重定域后 seek（这部分逻辑较完整）。但非 Claude 的 `errClass` 多为缺失、exitCode 缺失、请求错误可能为 0（R-04），排序按“连续同组失败 run”在全是 coarse category 时区分度下降。
2. **看 retry**：
   - `R` 可跳到下一个 `retryOf != null` 事件（`playback.ts:119`）。
   - 但 `retryOf` 指向的原失败在详情里只是纯文本 `attempt 2 · after #N`（`viewer/src/core/sessionSignals.ts:315-316`），没有像 hook `triggered by` 那样的 `seek` 按钮（对比 `:284-290`）；没有 Retry chip，也没有 Retry 列表。用户跳到第 N 次重试后无法一键回到第一次失败看现场。
   - 当前 task/model scope 若把原失败事件排除，`deriveScopeDoc` 会把 `retryOf` 置空（`sessionScope.ts:506`），这是为了避免悬空引用，但也使用户看不到“这次其实是某个 scope 外失败的第 2 次尝试”。需要“跳回原失败（临时清除 scope）”动作。
3. **定位某次 edit 前读了什么**：
   - 数据上，file targets 和 read/edit touch 已足够离线计算；`reviewMetrics` 也算了 `blindEdits`、`churnFiles`、`reReadPct`（`sessionMapModel.ts` `reviewMetrics`）。
   - UI 上只有 Insights → Review 卡里的汇总数字 `Edits to files never read first`（`SidePanels.tsx:1282`），**行不可点击、没有文件列表、没有 seek**。Event 卡只显示当前事件本身和通用字段，不显示“在本次 edit 前读过哪些相关文件”。用户只能手动在 Activity/时间线上往前翻。
4. **跳转到上下文 compaction**：
   - `JumpKind` 纯模型其实定义了 `'compaction'`（`sessionMapModel.ts`），但没有任何 UI 控件或快捷键调用它。
   - `D` 只跳 `e.kind === 'delay'`（同文件 `JUMP_TEST.delay`），不跳 compaction；compaction 被塞进 delay category chip（默认未选），Context lane 默认关闭。`SignalsCard` 中 `Compactions · peak context` 是纯文本计数，SessionList 的 compaction badge 也是非交互徽章（`SessionList.tsx:343`）。结果：数据里有 compaction，用户却要手动打开 Context 开关并肉眼找竖线。

#### 分享后信息差（实测代码追踪）

假设原作者在 Claude Code 本机会话看到一条失败 hook 与一次带图片的用户 turn：

| 信息维度 | 原作者本机 viewer | 同事 `agentplay import map.json.gz`（无 `--title`）后通过 server 看 | 同事把 map 直接拖入 viewer（`fileSource`） | 原作者加 `--title` 后 import |
|---|---|---|---|---|
| 会话标题 | Claude `ai-title`/summary 或首条 prompt（`discover.py:477-488`），可在列表搜索匹配（`server.py:647`） | `sessionTitle=None` → 显示 `<Agent> session in <repo>`（`SessionList.tsx:41-43`）；搜索匹配不到原标题 | 同左（`parse.ts:207-211` 只查 map 中不存在的 `session.title`） | 显示 `--title` 文本，搜索可命中该 title |
| 任务分段边界 | 按 user prompt，`tasks` 在 map 内 | 分段边界保留（相同 startSeq/task 编号） | 同左 | 同左 |
| 任务名称 | server 合并 `index.json` 的 `taskTitles`（prompt 前 60 字） | 无 `taskTitles`，`name` 仍为 null → viewer 显示 `Prompt 1`、`Prompt 2`（`sessionScope.ts:81`），**静默无说明** | 同左 | 仍只有 `Prompt n`；`--title` 只管会话标题，不管任务标签 |
| Hook 失败 message/command | 本机有 `srcUuid` 时 HTTP 200 返回文本（上限 4000 字，`hook_detail.py`） | `httpSource` 会请求，server 因 `row.imported` 直接 404（`server.py:757`），UI 显示 `Details stay on the machine that recorded the session.`（文案符合同事视角） | `fileSource` 根本没实现 `hookDetail` 方法，`useHookDetail` 不启用，显示同一兜底文案 | 同无 `--title` |
| 粘贴图片 | 本机返回图片元数据与缩略图/lightbox | server 404，显示 `N image(s) attached. Images stay on the machine...` | `fileSource` 无 `promptImages` 方法，`canServe=false`，直接显示同一文案 | 同无 `--title` |
| 文件路径与 repo 名 | 按原作者构建时的 `pathMode` | 原样保留 map 中的路径/repo/remote（若原作者用 relative，同事照样看到真实文件名；export 不会自动脱敏二次处理） | 同左 | 同左 |
| 外链 PR URL | map 内 PR URL 可点 | 保留，可点 | 保留，可点 | 保留 |
| 分享 `?session=...&at=...` 链接 | `at` 初次定位后被移除；普通 seek 不写 `at` | 若同一会话已在同事 store 中且在前 50 条，可用 `at` 初始定位；否则可能落到别的会话 | 拖入动作把 `session` 设为文件 id（`App.tsx:111-116`），但刷新后内存文件消失，若 server 非空则静默显示本地第一条会话 | 同左 |

**结论**：`import` 的数据保护与冲突处理（内容 hash 比较、防覆盖 imported、`provenance` 排除 hash）做得很严谨，但“分享语义”没有闭环：导出提示只说“不含 prompt/output 文本、含 repo 和 N 条路径”，**没有告诉导出者任务标签、会话标题、图片、hook 详情也不会随文件走**；接收端也没有一条横幅说明“你正在看一份分享副本，所以缺少本地 prompt 标签/图片/hook 原文”。这些缺失大多有文字兜底（图片/hook），但标题和任务名是静默退化，路径模式和刷新换会话还可能误导。

### 5.3 流程 C：安装与文档指引体验

1. **`install.md`（写给编码 agent）整体可执行性较好，但有三处摩擦**：
   - 优点：明确三种运行方式优先级、先 `agentplay agents`（并正确解释 ● 只代表目录存在，`install.md:44`）、再 `build` 再 `view --no-build`，避开了裸 `view` 的后台空态问题；要求使用打印出来的实际端口（`:54`）再查 `/api/status`，端口回退指引在正常 OS 回退时准确；强调不改 agent 设置、不上传数据。
   - 问题 1（DONE WHEN 死循环风险）：`install.md:9,50,62` 把 `mapCount > 0` 设为硬 DONE WHEN，并写“EXECUTE NOW... until the DONE WHEN condition holds”。但 server `/api/status` 的 `mapCount` 只统计 `role` 非 subagent/helper **且 `calls` 非零**的 map（`server.py:620-627`）。如果用户目录里有转录但全部被 skip、或只有纯对话零工具会话，`agentplay build` 可以成功且 `found>0`，status 却永远 `mapCount=0`；指引只让 agent 反复回去问用户 home 路径，没有“尝试 2 次仍 0 就停止并报告 build skip 汇总”的终止条件。
   - 问题 2（Windows/端口说明受 P0-1 影响）：`:54` 写“If port 7317 is busy, it picks a free port and says so”，在 Windows 两种实测场景下不成立。
   - 问题 3（无 GUI/SSH）：`:54` 写后台启动 `agentplay view --no-build` 并“opens my browser”，未给 `--no-open`、SSH 端口转发、后台日志落盘与进程回收方式。编码 agent 在远程容器里后台运行若 stdout 管道满或父进程退出处理不当，容易留孤儿进程。`pipx run` 缓存旧版也未像 uv 的 `@latest` 那样说明。

2. **README Windows 步骤（`README.md:74-90`）与 `build:bundled` 的关系**：
   - 现有 PowerShell 步骤手动执行 `uv venv`、`uv pip install -e "python[dev]" jsonschema`、`corepack pnpm install --frozen-lockfile`、`corepack pnpm run build`、PowerShell `Remove-Item`/`Copy-Item` 到 `python/src/agentplay/viewer`。
   - **它没有功能性地“坏掉”**：`viewer/package.json:10` 的 `build` 已包含 `tsc -b && vite build` 和 `collect_viewer_licenses.mjs`，随后 PowerShell 复制目录也能把 viewer 放进包里。
   - **但存在维护漂移**：
     * 仓库已经提供跨平台官方同步命令 `pnpm run build:bundled`（`package.json:11`、`Makefile:42`、`viewer/README.md:29`），内部用 Node `fs.cpSync` + 逐文件字节一致性校验（`viewer/scripts/sync-bundled-viewer.mjs:70-80`），README 却仍手写一套平行 PowerShell 删除/复制流程，不走字节 parity 校验。
     * `README.md:90` 强调“用 `corepack pnpm` 避免依赖全局 pnpm”，但 `Makefile:17` 的 `make setup` 又直接调用裸 `pnpm install`（且不带 `--frozen-lockfile`），在 Windows Git Bash 下若全局 pnpm 是 8 会失败或改 lockfile。
     * 更严重的是公开贡献门禁漂移（见 R-11）：照 README/CONTRIBUTING 在干净 fork 跑 `make check` 或 CI，会被无关的内部 T14–T17 未完成状态卡红。这比 pnpm 小漂移更容易让新贡献者在第一小时流失。

3. **`AGENTS.md` / `docs/layout.md` 作为用户/贡献者入口的混淆**：
   - `README` 用户主流程没有直接链到 `AGENTS.md`，这点尚可；但 `README:329` 把 `make check` 描述为常规检查，未提其中绑定了个人/内部上下文台账。
   - `docs/layout.md:19` 把 `AGENTS.md` 标为 “mandatory infinite-context gate rules”，`README:293-294` 又把 `docs/layout.md` 作为完整项目地图推荐给用户。普通用户看到全中文的“无限上下文门禁、必须 checkpoint、台账 HEAD 核对”会误以为使用 agentplay 或开发 viewer 必须先遵从一套特殊的 agent 工作流。
   - `AGENTS.md` 语言、内容、强制写盘频率与面向全球开源贡献者的 `CONTRIBUTING.md`（全英文、传统 PR 流程）完全两套体系。公测开源仓库应把内部实验治理与公共贡献契约分离。

---

## 6. 距离上线测试的距离：分级 Backlog

> 工作量口径：**S** ≤ 1–2 人日；**M** ≈ 3–5 人日；**L** ≈ 1–2 周以上（含测试/跨平台验证）。标注 [事实] 的部分已验证，[策略] 为分级取舍。

### 6.1 P0 — 阻断公开测试（不修不应开放给外部用户）

#### P0-1：Windows 真实端口冲突下回退失效、双 agentplay 实例同端口共存
- **类型/工作量**：代码，[事实]，**M**。
- **用户场景**：Windows 用户重复运行 `uvx agentplay`、或本机另一个服务占用 7317 时，要么启动直接报 WinError 10013 退出，要么第二个实例和第一个实例绑同一端口，浏览器看到另一份 store 的会话；打印 URL 与实际访问到的服务可能不一致。
- **修复建议**：`_Server` 在 Windows 禁用 `allow_reuse_address`（`allow_reuse_address = False`）并在 `server_bind` 前设置 `SO_EXCLUSIVEADDRUSE`（本审查已在 Windows 验证这两种设置对非 reuse 占用与双独占占用均返回 `10048`）；保留 POSIX 的 TIME_WAIT 行为或单独评估。`serve` 捕获真正的 `EADDRINUSE`/`10048` 后回退端口 0，端口 0 自身失败不吞。
- **验收标准**：在 Windows 和 Linux CI 使用**真实未 mock 的 socket**：(1) 第一个 `serve` 实例占端口 P，第二个 `serve(P)` 必然拿到 `P2 != P`，向 P2 请求 `/api/status` 返回第二个 store 的数据；(2) 普通无 reuse socket 占 P 时第二个实例回退成功；(3) 真权限拒绝（如 POSIX 非特权端口或模拟 ACL）不误吞；(4) `cmd_view` 的 stdout URL、stderr 提示和 mock 拦截到的 `webbrowser.open` 参数完全一致；(5) 测试结束全部 `shutdown`/`server_close`，无残留监听端口。

#### P0-2：当前 checkout 发布/CI 门禁必失败，发布工作流与干净构建产物不可复现
- **类型/工作量**：发布工程 + 仓库治理，[事实]，**M**（外加外部确认见 E-1/E-2）。
- **用户场景**：外部贡献者 PR 全挂；维护者从当前 checkout 打 tag/手动构建 wheel，可能发出不含 viewer 的包或走不通发布流程。
- **证据**：
  - `context_gate.py check --repo . --final` 当前实测 exit 1（T14–T17），而 CI 两个平台强制运行（`ci.yml:89,123`）。
  - 本 checkout `.github/workflows/` 只有 `ci.yml`，没有 `release.yml`；`docs/RELEASING.md:3-7` 承认镜像无此文件，但 `:12-15` 的步骤仍写推 tag 即触发它。
  - `python/src/agentplay/viewer/` 被 `.gitignore:15` 忽略且未被 git 跟踪（`git ls-files` 为 0）。`pyproject.toml:41-47` 只在目录已存在时把 `src/agentplay/viewer/**` 作为 artifacts 收进 wheel/sdist。若干净 checkout 未先跑 viewer build 就直接 hatchling 构建，打出的 wheel 没有 UI；运行时 `viewer_root()` 返回 None，`cmd_view` 只打一行警告继续提供 API（`cli.py:270-272`）。
- **修复建议**：从公开 CI/`make check` 移除内部任务完成状态门禁；在 canonical 仓库补齐并审查 `release.yml`（或在文档中明确给出唯一的受支持构建发布脚本）；把“先 `build:bundled`、再构建 wheel/sdist”固化为单一不可绕过的构建入口，并在打包后检查 wheel 内 `agentplay/viewer/index.html` 与 `THIRD_PARTY_LICENSES.txt` 存在；统一版本号与 tag 校验（0.2.2 → 对外 beta 版本，如 `0.3.0b1` 或明确 Beta classifier）。
- **验收标准**：在全新 `git clone`（或 `git archive` 解包目录，不带现有 `python/src/agentplay/viewer`）执行正式打包入口，生成的 wheel 和 sdist 均包含完整 viewer 与 license 文件；安装 wheel 到隔离 venv 后 `agentplay view --no-build --port 0 --no-open` 返回 200 HTML；仓库任意内部任务状态不阻塞公开 CI；canonical `release.yml` 在 GitHub 上演练通过（外部确认）。

#### P0-3：默认产品形态不得把“计划项”伪装成“已成功执行的工具”，也不得让支持分档失真
- **类型/工作量**：产品范围与数据语义门禁，事实依据 + 策略分级，**S–M**（选“快速收敛”方案约 S；选完整 preview 标记约 M）。
- **用户场景**：Trae 用户按 README 的 12 品牌承诺打开 map，看到若干工具显示完成、`errors=0`、没有失败，但文件列表为空；这恰恰违背了工具“See what your coding agent actually did”的核心承诺。
- **修复建议（两选一，优先 A）**：
  - **A（推荐，S）**：beta 默认全量扫描和 README/PyPI 正式支持表排除 Trae，仅允许显式 `--agents trae` 运行并在 README 标明 plan-only preview；README 首段改为分层表述，Kiro token 行立即改为 not recorded。
  - **B（保留默认可见，M）**：map 增加 `session.dataScope`/`capabilities` 并在 viewer 固定显示“仅计划项、未确认执行”横幅；同时这类 span 不再伪装 `err:false` 的完成调用（可在 map 用专用非调用统计或 `errClass` 明确 unknown/planned，schema additive 扩展需同步 zod/schema）。
- **验收标准**：任何默认入口构建的 Trae map 都不会让普通用户误读为“已执行且无错误”；自动化测试断言默认 `build_all()` 不再产生未标记的 Trae `err:false` 执行型 map（若选 A，则默认候选不含 `trae`；若选 B，则 map 和 UI 都有 `plan_only` 标记与提示）。README Supported 表与 viewer agent 标签分档一致。

#### P0-E（条件性外部阻断，详见外部 E-5）：若公开 beta 默认开启邮箱订阅卡，订阅/退订闭环与隐私政策必须先达标
- **触发条件**：`account.py:43-46` 默认 URL 非空且用户未设 `DO_NOT_TRACK`/`AGENTPLAY_NO_NETWORK`，则 `public_state().enabled=True`（`account.py:169`），首屏弹订阅 modal。若团队在公测构建中默认把订阅端点关闭（`enabled=False` 或空 `DEFAULT_SIGNUP_URL`），本地回放公测可先不被本项卡住，本项转为开启订阅前的 GA/P1 外部闸门。
- **工作量**：M（服务端 + 法务文案，非本地解析代码）。

### 6.2 P1 — 公开测试前应完成（影响口碑、核心闭环或数据正确性）

| ID（工作量） | 影响用户场景与证据 | 修复建议 | 可测试验收标准 |
|---|---|---|---|
| **P1-1 非 Claude 错误桥收口**（M） | 所有 12 个非 Claude agent 的 Errors/详情/outcome。`builder.py:895` 丢 `errClass`/`exitCode`；UNSET 变 false；Copilot Turn `errorDetails` 实测 `errorsTotal=0`（`builder.py:817-864`）。 | 工具失败在内存中用 `classify_tool_error` 提取闭集 `errClass`/`exitCode` 后丢文本；Turn `status_code=ERROR`/`error.code` 映射为 `source:llm` 的 `kind:error`；明确 UNSET 对已完成会话的 `no_result` 语义。 | 12 个 `agentTool` 参数化 bridge 契约测试覆盖 exit_code、timeout/not_found、quota/rate limit、UNSET；Copilot `quotaExceeded` map 计数为 llm 错误且不含 message 文本；所有 map 过 JSON Schema。 |
| **P1-2 outcome 与时间可信度修复**（M） | 正常完成回复的非 Claude 会话被判 `incomplete`；PR/verify 后大量失败仍绿；合成时间无提示。证据 `builder.py:830-864`、`_builder_outputs.py:458-498`、实测输出。 | bridge 传回复字符数/非空布尔；调整或解释尾部错误优先级；map 增 additive `timeBasis`（`recorded`/`interpolated`/`synthetic`），wall-clock 轴与 delay/stall 指标显示近似提示；Qoder 无时间戳时不把 duration 显示成真实 0 秒（标 unknown duration 或用 header hint 区间）。 | 最终 Edit 后 Turn 有回复长度时不判 `incomplete`；PR/verify 后尾部 >=2 错误不显示无修饰成功；Cursor 合成时间戳 map 在 wall 轴旁出现“Approximate timing”测试。 |
| **P1-3 未知遥测与 0 分离**（M） | Cursor/Kiro 等显示 `$0.00`、`Tokens 0`、latency `0.0s`，与 README limitation 冲突。证据 `SidePanels.tsx:579,623`、`SessionList.tsx:282`、`sessionSignals.ts:215`、`_builder_outputs.py:533`。 | 增 `session.capabilities` 或 `tokensRecorded/costRecorded/latencyRecorded` 布尔；UI 所有位置统一通过“未知显示 n/a”的 helper；Kiro README 改 not recorded，若展示 credit 用单独标签。 | 无 token agent 的组件测试全树文本不含误导性 `$0.00`、`0 tokens`（可写 Tokens `n/a`）或 `0.0s / 0.0s`；Claude/Codex 数值正常。 |
| **P1-4 URL 深链与 moment 分享**（M） | >50 会话时第 75 个链接打开最新会话；拖入文件刷新静默换会话；普通 seek 无 moment URL。证据 `hooks.ts:32`、`SessionExplorer.tsx:136-150,509-525`、`fileSource.ts:39`。 | server 支持按精确 session id 查询（或 viewer 单独拉取 URL 指定 session，不受 50 条分页/时间筛选限制）；找不到显示明确 Not available 页，不改 URL 去显示别的会话；提供“Copy link to this moment”按钮写入 `session` + 全图 seq 的 `at` 并保留/规范化该参数（或复制后立即把地址栏 replace 成含 `at` 的链接）；拖入文件 URL 加 `src=files` 标记，刷新提示重选文件而非回退本地会话。 | Vitest/Playwright：第 75 个会话深链打开目标 id；不存在 id 不渲染 sessions[0]；点击错误后复制链接到新页面 playhead 精确等于原 seq；拖入文件 URL 刷新显示“re-open file”提示而非别的会话。 |
| **P1-5 首跑后台扫描自动更新与无 GUI/SSH 指引**（M） | 裸 `uvx agentplay` 首次打开停在 `No session maps yet` 要手动 Reload；headless 环境 URL 不可达无提示。证据 `cli.py:241-255,276-280`、`hooks.ts:27,72`、`SessionExplorer.tsx:270-275`。 | 增加 `/api/build-status`（扫描状态、found/built/skipped/failed/seconds）并在 viewer 扫描期间轮询或 scan 结束时自动 invalidate status/sessions queries；空态显示实时进度与扫描失败提示；README 示例输出与 serve-first 对齐；`webbrowser.open` 返回 False 或非桌面环境给终端提示 SSH 转发命令与 `--no-open`，README/install.md 补 SSH/WSL 小节。 | E2E：空 store + 合成 Claude home 直接跑 `agentplay view`（不带 `--no-build`），不手动 reload 在限定时间内自动显示 map；模拟扫描异常时 UI 出现扫描失败而非永远“No maps yet”；无 GUI 环境终端输出可操作的转发/URL 说明。 |
| **P1-6 调试闭环三处最后一公里**（M） | retry 不能跳回原失败；compaction 无 UI 跳转；`blindEdits` 只是不可点数字；点击按钮后快捷键失效。证据 `sessionSignals.ts:316`、`sessionMapModel.ts` `JUMP_TEST` 未接线 compaction、`SidePanels.tsx:1282`、`usePlaybackWindow.ts:128-133`。 | `retryOf` 详情行加 `seek`（在 scope 内直接跳，不在则提供“Clear scope and jump to original attempt”）；接线 `jump('compaction')` 到快捷键（如 `C`）/可点击 compaction 计数或 chip；`ReviewCard` 的 blind edits、churn、verification 可点开对应事件列表并 seek；字母快捷键在非文本输入区域可用，Space 保留 button 默认激活但提供 region focus 管理和明确快捷键提示。 | 组件测试：点击 error 行后按 X/R 能继续跳转；点击 retry 行能跳到原失败 seq；点击 compaction 按钮 seek 到 compaction 且能查看 `preTokens→postTokens`；点击 blind edits 数字出现具体 edit 列表。 |
| **P1-7 分享脱敏副本与残余元数据披露**（M） | `build --path-mode dirs_only` 污染本地 store；`dirs_only` 可猜未提示；export 不说标题/标签/图片/hook 缺失；隐私清单漏 PR URL/web host。证据 `cli.py:354-376,674-677`、`store.py:679`、`README.md:159,175`。 | `export <id>` 增 `--path-mode` 直接输出转换副本、不改本地 store；viewer 非 relative 模式横幅；README/export stdout 明确列出未包含的本地信息和仍包含的 PR/ticket/web host/repo remote/hook/MCP/skill 元数据，并提示 `dirs_only` 短哈希可猜，公开分享优先 `hashed` + key（同时知悉同 key 可关联）或审慎使用。 | pytest 断言 `export --path-mode` 前后本地 store map 字节/hash 与 `pathMode` 不变；stdout 文案与 viewer 横幅测试覆盖残余元数据与本地缺失项说明。 |
| **P1-8 子代理真实范围与 ZCode 孤儿会话治理**（S–M） | Cursor/WorkBuddy 子文件跳过、Copilot 丢 subagent 事件，README 却说“main agent 工具都在只是没分 lane”；ZCode 子 rollout 成顶层普通会话。证据 `source.py:971,1161,1220`、实测 `ZCODE_ROLLOUTS`。 | MVP 快速方案：把 ZCode `sess_subagent_` 文件按 `subagent_component` 排除出顶层默认列表并在 skip 统计披露（与 Cursor 一致），或标 `role:"subagent"` 并关联 parent（不进入顶层列表）；README:139 重写各 agent 子代理真实去向表。 | 合成含主 + `sess_subagent_` rollout 的目录跑 `build_all`，顶层 viewer rows 只剩主会话（或子会话有正确 `role=subagent` 与 `parentSessionId`）；`README` 子代理列逐 agent 有测试核对。 |
| **P1-9 Cursor composer home override 与本地 extras 文案分流**（S–M） | 设 `AGENTPLAY_CURSOR_HOMES` 后仍读默认 IDE `state.vscdb`（`discover.py:257-258`、`_cursor_composer.py` `default_state_db_path`），违背 `README:141`“every location can be overridden”；custom Claude home 未设 env 时 UI 误导文案（R-03）。 | 增 `AGENTPLAY_CURSOR_STATE_DB`（支持逗号分隔多个 `state.vscdb`）或明确 cursor home 指向 IDE `User` 目录时的解析规则；设置显式 override 时不要无条件追加默认全局 DB；hook/image API 返回区分 `outside_configured_home`/`transcript_gone`/`not_in_source` 的 code 并让 UI 分流提示。 | 隔离测试设置自定义 cursor state DB 路径并 monkeypatch 禁止访问真实默认路径，断言只解码自定义库；三种 hook/image 缺失原因 UI 文案各不相同且含正确恢复动作。 |
| **P1-10 真实 fixture、端到端测试、平台 CI 与非遥测反馈通道**（L；拆 CI 部分约 M） | 6/6 文件 fixture 为合成，无多版本真实语料；macOS CI 为 0，Windows 无 viewer/E2E；跨 parser→map 错误无测试；多版本兼容性只能靠用户手工反馈。证据 `.github/workflows/ci.yml:16-149`、`test_fixtures.py:5`、`README.md:338-344`。 | 见下方 6.4 专节。 | 见 6.4 验收清单。 |
| **P1-11 公开贡献门禁与文档漂移清理**（M） | `make check`/CI 被内部 T14–T17 卡死，`AGENTS.md` 与 `CONTRIBUTING` 冲突；README lanes/badges/header/Kiro/Qoder/Trae/URL 漂移（R-11 与各表行）。 | 内部任务完成状态移出公共 CI；`AGENTS.md` 改标准外部 agent/贡献者规则或标内部专用；README Windows 统一用 `corepack pnpm run build:bundled`（或 Windows CI 验证的短步骤），`Makefile setup` 改 `corepack pnpm install --frozen-lockfile`；逐项修正第 2 节标为“未达成/名不副实”的 README 文案。 | 含未完成内部任务的测试分支上公共 CI 绿；README Windows PowerShell 步骤在无全局 pnpm 的 Windows CI 干净环境一次通过并生成 byte-sync bundle；发布 checklist 加文档承诺核对项。 |

### 6.3 P2 — GA 前或下一轮迭代（可进 backlog）

| ID（工作量） | 场景与建议 | 验收标准 |
|---|---|---|
| **P2-1 本地 store 多 pathMode 并存或二次确认**（S–M） | 即使 P1-7 已让 export 不污染 store，用户仍可能手动 `build --path-mode dirs_only` 改掉本地 viewer 文件树。CLI 检测到已有大量不同 pathMode 的 unchanged map 将批量重写时打印预估影响；或本地 store key 纳入 pathMode。 | 切换 mode 前有明确提示或不同 mode map 互不惊扰；增量测试覆盖。 |
| **P2-2 查看器内手动刷新/可选 watch 新会话**（M） | viewer 只在启动时后台扫描一次，长开页面期间新 agent 会话不会自动入库（终端也没提示这个边界）。提供顶栏“Refresh index”按钮调用本地只触发后台 build 的受保护 POST 或提示运行 CLI，或 opt-in `--watch` 定时增量扫描。 | 长开 viewer 点击刷新后新写入的合成会话无需 F5 即出现；POST 同样过 Origin/CSRF 防护且不读取请求指定任意路径。 |
| **P2-3 Retry/delay 上下文跳转增强**（S–M） | `delay.ref`（`sessionSignals.ts:299`）与 `error.retry` 也只是文本；scope 排除目标时提示可一键清除 scope 并 seek。 | 有 ref/retryOf 的行均可跳转，跨 scope 时弹明确提示而非静默无反应。 |
| **P2-4 显式可选的“本地标注旁车文件”分享**（M） | 同事确实需要任务标签时，在保持 map 脱敏前提下提供显式选择的伴随文件（如 `*.local-notes.json`，内含 session/task 标题与警示“含 prompt 片段，勿公开”），viewer 同时拖入两个文件时本地合并显示；绝不默认打包。 | 默认 export 不产生 notes 文件；只有显式 flag 才生成，CLI 大字提示其含 prompt 文本；viewer 只按相同 session.id 合并并在分享导出时排除 notes。 |
| **P2-5 缓存与本地状态管理 CLI**（S） | `~/.agentplay/cache` 存全文、maps/index/account 长期累积；增加 `agentplay cache status` / `cache clear --agent ...` 与卸载清理说明。 | 删除缓存后下次 build 可重建；清理 cache 不删除 maps/index/account；权限仍为私有。 |
| **P2-6 新鲜度 0.5s mtime 容差与二次 deepcopy 优化**（M） | `store.py:671` 0.5 秒内的追加可能漏重建；`source.py:1389` 二次全量 deepcopy。改为记录精确 size/mtime_ns 或尾部偏移 hash；pipeline 复用同一次 spans 结果提取标题而不再次 deepcopy。 | 构建后 0.1 秒追加 transcript 再增量 build 必定重建；非 Claude 单会话 build 全流程 spy `get_spans_by_session` 深拷贝次数降为至多一次或零。 |
| **P2-7 `agents` 输出解释与 build 非零失败退出语义文档**（S） | `agentplay agents` 的 ● 在 CLI 输出本身无图例；`build` 部分失败退出码仍为 0 也未写入命令参考。 | `agents` 末尾或行内标“directory found, run build for sessions”；`--json`/`--help` 说明 failed>0 时退出码策略（或提供 `--strict` 让 CI/agent 非零退出）。 |

### 6.4 测试盲区与“零遥测下收集真实兼容性反馈”方案（P1-10 细化）

**当前 CI/测试盲区（[事实]）**
- `README.md:338-344` 对测试数量的描述基本属实（本次实测 Python 1142 passed/1 skipped；README 写 over 1,100、约 570 viewer tests），但 `README:344` 的 CI 总结与 `ci.yml` 一致：Ubuntu 全门禁，Windows 仅 ruff+pytest+hygiene+内部 context gate，**无 macOS、Windows 无 viewer build/vitest/Chromium E2E**。
- E2E `viewer/e2e/smoke.mjs:6-18` 明确只把**合成 demo map** import 到临时 `AGENTPLAY_HOME` 后用 `agentplay view --no-build` 跑 viewer；它测不到真实 parser、物化、后台首次扫描、端口冲突、自定义 home 或非标准 `index.json` 标签缺失。
- 性能门禁 `scripts/benchmark.py:4-5,29-35` 只测 Claude/Codex 两个 parser 的内存解析；viewer `componentPerf.test.tsx:46-47` 有 20k 事件/5k 文件的窗口化测试（这是好资产），但大目录冷启动发现+DB 解码+构建 pipeline 无基准测试。

**必须补的测试门禁（验收清单）**
1. CI 增加 `macos-latest` job：pytest + viewer typecheck/vitest + `build:bundled` + Chromium smoke（若成本受限，至少跑真实 Chromium smoke 一次/PR）。
2. Windows job 增加：viewer 依赖安装、`build:bundled`、vitest、Playwright Chromium smoke、P0-1 真 socket 端口冲突测试，以及带空格和非 ASCII 路径的 `AGENTPLAY_HOME`/Claude home E2E。
3. 每个正式支持 agent 至少 2 个已标注版本号的**真实脱敏** fixture（文件 manifest 写 `agentVersion`、`sourceShape`、`synthetic: false`，测试断言 manifest 与 fixture 对应且通过脱敏扫描），覆盖正常 turn、工具失败+重试、最后 edit 后正常总结；experimental agent 至少 1 个真实 fixture，否则在 UI 标 `unverified across versions`。
4. 增加公共测试函数 `parse → LocalSource/pipeline.build_all → schema.validate → viewer parseMapJson` 跨语言 golden 测试；不允许只测 parser span 属性就宣称支持 map 指标。
5. 增加 2,000 个合成 session 文件 + 混合 DB store 的冷/暖 `pipeline.build_all` benchmark（记录 P50/P95 与峰值 RSS），以及 20,000 事件真实浏览器布局/回放交互耗时（不只 jsdom 时间）。

**如何收集真实多版本兼容性反馈而不违反零遥测承诺（[策略]）**
1. **绝不引入后台遥测、崩溃自动上传或隐藏 beacon。** 新增纯本地命令 `agentplay diagnose`（或 `agentplay build --diagnostic-json PATH`），生成一个**可预览、无路径/无仓库名/无 session id/无 prompt 长度与内容/无工具或 MCP 自定义名**的诊断 JSON：
   - agentplay 版本、Python 版本、OS 主版本；
   - `agentTool`（用户显式选定的单个 agent，避免整库信息）、parser/format 探测结果分类；
   - 计数桶：`found/built/skipped/failed`、按固定枚举 skip reason 的计数、`skippedLines` 汇总、`truncated` 数量、schema 校验失败计数、错误异常**类名闭集**（不含 exception message，因为异常字符串常带文件路径）；
   - 可选 schema 版本/JSON key 路径白名单统计（例如顶层缺失的预期字段名，字段名是固定闭集）。
2. CLI 输出与 viewer 的“Copy diagnostics”按钮都遵守：**先弹窗完整预览将复制的 JSON，再由用户主动点击复制/保存**。viewer 只写 clipboard 或本地下载，不发网络请求；诊断数据只有用户自己粘贴进 GitHub issue 才会离开机器。README 隐私节写明这条路径，仍满足“无自动遥测”。
3. GitHub 上建结构化 **Parser compatibility issue form**（字段：agent 名称/版本、OS、agentplay 版本、期望 vs 实际、脱敏后最小片段、是否愿意提交 PR）与 Discussion 分类；提供文档教用户离线脱敏转录片段（先去工作目录私有文件，再检查 git config/secrets）并用 `scripts/check_clean.py` 类似规则做预检。
4. 公测期维护一张公开 **Agent version compatibility matrix**（`tested version`、`last verified date`、`fixture kind: real/synthetic`），把版本漂移从“感觉 parser 坏了”变成可追踪数据。

---

## 7. 外部事项清单（独立章节，与代码改造分开）

> 本节事项大多需要在 GitHub 设置、PyPI 账号、Google Cloud/Apps Script、DNS/官网或法务后台完成。因审查纪律禁止联网，涉及线上状态均明确标 **[待外部验证]**，不当作已完成或已实锤故障。

| 编号与事项 | 现状证据（代码/文档事实）与待验证点 | 责任方 | 公测前是否必需 |
|---|---|---|---|
| **E-1 PyPI 包名 `agentplay` 归属、trusted publishing 与 attestations** | `pyproject.toml:6,7` 声明包名 `agentplay`、版本 `0.2.2`，`README` 和 `install.md` 全部引导用户直接 `uvx agentplay` / `pipx run agentplay`。本 checkout 无 `release.yml`（`docs/RELEASING.md:3-7`），文档 `:15` 声称 canonical 仓库有 trusted publishing + attestations 流程。**[待外部验证]**：(a) PyPI 上 `agentplay` 是否已由 Entelligence 控制、当前已发布版本是多少；(b) PyPI project publisher 是否已绑定 canonical repo、workflow 文件名与 environment `pypi`；(c) attestations 权限（`id-token: write`、`attestations: write`）与 provenance 在 PyPI 页面可见；(d) 0.2.2 是否已含完整 viewer。**若名字被第三方占用，用户照 README 敲 `uvx agentplay` 会安装他人代码，是严重供应链阻断。** | Python 包维护者 / DevOps | **公测前绝对必需**（且必须先于在 README 置顶 `uvx agentplay` 之日完成）。 |
| **E-2 Canonical `release.yml` 与 tag 发布链路** | 本地 git remote 为 `https://github.com/Aber2210/agentplay-audit.git`（审查镜像），README/pyproject/SECURITY 指向 `https://github.com/Entelligence-AI/agentplay`；本地 `.github/workflows/` 只有 `ci.yml`，`docs/RELEASING.md` 顶部 note 承认。**[待外部验证]** canonical 仓库是否真的有 `release.yml`、是否触发 `ci.yml` 同一套测试、是否对 `github.event_name == 'tag'` 也受当前 context gate 卡死。 | Release/DevOps 维护者 | **公测前必需**（至少在 canonical 仓库用预发布 tag 跑一次 dry-run，并用下载到的 wheel 在干净机器跑通）。 |
| **E-3 GitHub 仓库公开可见性、License 文件、分支/tag 保护与 Issues** | 本地根目录和 `python/` 下 `LICENSE`（Apache-2.0）、`NOTICE`、`THIRD_PARTY_NOTICES.md`、`CODE_OF_CONDUCT.md` 均存在；`pyproject.toml:10-11` license 配置正确，`tests/test_license_copies.py` 在套件内通过。**[待外部验证]** canonical `Entelligence-AI/agentplay` 当前是否 public、GitHub License 检测是否识别 Apache-2.0、默认分支是否已同步到准备发布 commit、是否启用 tag protection（防未授权 `v*` 触发发布）、Issues 是否开启（`pyproject.toml:31` 链接依赖 Issues）。 | 开源仓库管理员 | **公测前必需**。LICENSE 在本地已齐全，不属于缺口；要核查的是远端公开与保护设置。 |
| **E-4 Windows/macOS 代码签名与公证** | 当前发布物按文档是纯 Python wheel + sdist（`pyproject.toml` 使用 hatchling，`dependencies=[]`），通过 uvx/pipx/pip 安装，不是 PyInstaller exe、MSI 或 macOS `.app`。入口 `agentplay.exe` 由安装器在本地生成。**结论**：对纯 Python wheel 公测**不需要** Apple notarization 或 Windows EV 代码签名；不要把“出桌面壳/原生二进制”的范围悄悄塞进本轮 beta。**[待外部验证]** 若官网另有下载 exe/App 的链接，则需另立签名公证门槛。 | Release 工程 | **纯 PyPI 公测：非必需**；若发布原生安装包/桌面壳则升级为 P0 外部项。 |
| **E-5 邮件订阅/退订、Google Apps Script 滥用防护、隐私政策与 GDPR/CAN-SPAM** | **代码与文档可证实的问题**：(1) `account.py:43-46` 硬编码一个真实格式的 Apps Script URL，默认开启卡片（除非 DNT/NO_NETWORK）。(2) `docs/signup-endpoint.md:28-42` 给出的 `doPost` 对 `signup` 和 `disconnect` **都是 `sheet.appendRow`**，第 77-78 行只写“disconnect row is a deletion request: remove that email's signup rows when you see one”——即删除完全依赖人工盯表，没有自动删除、没有处理 SLA。(3) 脚本无身份验证、无 shared secret、无频率限制、无 double opt-in 确认 token，任何拿到公开源码 URL 的人都能批量提交任意邮箱订阅或伪造 disconnect 行（脚本虽有邮箱格式正则和防 CSV formula 注入，但不防垃圾订阅与冒充他人退订）。(4) `AccountGate.tsx:111-123` 只解释发送哪些字段，**没有隐私政策链接**；全仓库 md/py/ts/tsx grep `privacy policy`/`unsubscribe`/`GDPR`/`CAN-SPAM` 均无结果。(5) `account.py:245-259` 断连只发一次、失败本地也标 skipped，UI 如实提示可能删不掉；但如果服务端删行后没有持久 suppression/抑制记录，后续 CSV 导入或误操作可能把已退订邮箱重新发信。**[待外部验证]** 线上 `DEFAULT_SIGNUP_URL` 部署的实际脚本是否比文档版本新（例如线上已自动删除）、是否已有未链接的隐私政策页、邮件发送系统是什么。**风险**：未经确认的他人邮箱被加入营销名单（同意证据缺失）、退订不可依赖、Google Sheet 被垃圾行淹没。 | 增长/运营负责人 + 服务端脚本维护者 + 法务/隐私负责人 | **若 beta 默认开启订阅卡：P0 外部阻断**（至少要服务端真正自动处理 disconnect 并在限定 SLA 内生效、有效频率/滥用防护与 suppression、首屏/邮件可访问的隐私政策链接、营销邮件内含一键退订链接与实体通信地址并符合 CAN-SPAM 10 个工作日要求、GDPR 合法依据与保留期限）。**若公测默认关闭订阅卡：可与本地回放解耦，后移到启用订阅前完成。** |
| **E-6 官网/Entelligence 外链落地页、域名与 HTTPS 证书** | `entelligence.ts:16-35` 只有两类外部落地：`https://entelligence.ai/research/self-improving-coding-agents` 和统一首页 `https://entelligence.ai/?src=...`；所有 viewer 链接均 `https` 且 `noopener noreferrer`。源码注释承认 CTA 暂无专门 waitlist（`:31-33`）。注册 endpoint 也是 `https://script.google.com/...`（信任域在 `account.py:51-56`）。**[待外部验证]** 两个 URL 当前是否返回 200、证书链/HSTS 是否有效、`?src=agentplay-viewer&from=...` 参数是否被官网接受并正确路由到团队版/试用申请而非无关首页、白皮书页是否存在且与 viewer 内“Connect your PRs”承诺一致、官网是否有隐私政策 URL 可给 E-5 使用。 | Web/官网团队 + DevRel | **公测前必需完成链接可用性核对**（人工开页或外部 CI link check 即可，工作量 S）；CTA 文案与落地动作不匹配需同步修文案或落地页。 |
| **E-7 安全响应渠道：`SECURITY.md` 联系方式是否有效占位** | `SECURITY.md:11-19` 主渠道是 GitHub **Security → Report a vulnerability**（private vulnerability reporting，PVR），备用邮箱是 `[info@entelligence.ai](mailto:info@entelligence.ai)`，承诺 3 个工作日确认、30 天目标修复。`SECURITY.md:17` 的 `info@` **不是** `example.com`、`.invalid` 或明显乱填的占位地址，使用真实企业域名；但它是通用 info 邮箱而非专用 `security@`，且 GitHub PVR 必须在公开仓库设置里手动启用。**[待外部验证]**：(a) canonical public repo 的 Private Vulnerability Reporting 开关已打开、安全 advisories 页面可访问；(b) `info@entelligence.ai` 邮箱存在、能收外部邮件、有安全工单路由且 3 工作日确认承诺有人值守。 | 安全负责人 / 运维 | **公测前必需确认可用**（本地代码无需改，确认 mailbox 和开关即可；建议长期加专用 `security&#64;entelligence.ai` 别名，非阻断）。 |
| **E-8 发信域名 SPF/DKIM/DMARC 与邮件模板合规（承接 E-5）** | 本地代码只把 email 写入 Google Sheet，不直接发营销邮件；未来由 Entelligence 发信系统或人工发送。文档没有任何邮件模板或发信域认证配置。**[待外部验证]** 实际发信域名的 SPF/DKIM/DMARC、List-Unsubscribe 头、一键退订页可达性、退订后全局 suppression 同步。 | 运营 / 邮件基础设施负责人 | **默认开启订阅且实际发送营销邮件前必需**；只收集邮箱但一封邮件不发时，仍须满足 E-5 的告知与删除承诺。 |

---

## 8. 不应在上线前推翻重做的优势资产

以下能力已经过代码核对和测试验证，建议**保留并复用**，不要为了让 beta 看起来“有大改动”而重写：

1. **零运行时依赖 + 极小的网络面**：`pyproject.toml:27` `dependencies=[]`；全包只有 `account.py` import `urllib.request`（有测试守护）。保留 stdlib 路线对 `uvx` 冷启动和 Windows 安装成功率非常关键。
2. **map 脱敏红线与双语言格式契约**：`docs/format.md` 的 redaction contract、JSON Schema、viewer zod schema 以及跨语言 differential cases（`schema/differential-cases.json`、`schemaDifferential.test.ts`）是一套难得的硬约束。`content_hash` 排除 `cliVersion` 和 `provenance`（`builder.py:925-931`）保证跨机器重导入哈希稳定。修 bridge 时**继续往这个格式 additive 增加可选字段**即可，无需做 `v2`。
3. **Claude Code 专用 JSONL builder（`_builder_claude.py`）**：它已经拿到了逐请求 usage、hook、compaction、subagent sidechain 合并去重等高价值信号。不要为了消除“两套读取逻辑”而在 beta 前把它塞回通用 span 桥；长期是否统一可进 GA 后架构迭代。
4. **Store 的原子写、跨进程锁与防数据丢失护栏**：
   - Windows 下 `_read_text` 用带 `FILE_SHARE_DELETE` 的 `CreateFileW` 读取以配合原子 replace（`store.py:60-106`），索引写有进程内 RLock + 跨进程文件锁 + 三方合并（T03 已闭环）。
   - `get()` 对 index 中的 `key` 做正则和 `maps/` 目录内 resolve 检查（`store.py` `get`），防 symlink/路径逃逸。
   - `reindex` 在 `maps/` 为空而旧索引非空时拒绝清空（`store.py` `ReindexRefused`）；损坏索引保留备份；`import` 对同 hash/异 hash、孤儿 map、`--force` 的处理非常周密，`build` 绝不覆盖 imported map（`pipeline.py:218-224`）。这些都不应重写。
5. **本地 HTTP server 的安全设计**：虽然 socket bind 的端口冲突有 P0 缺陷，但 server 应用层安全很扎实：默认绑 `127.0.0.1`（`server.py:810`）、`_from_this_machine` 同时校验 peer loopback、Host 本地与 Origin（`:472-481`），挡 DNS rebinding；API 校验 `Sec-Fetch-Site`（`:508-515`）；静态页 CSP 按 inline script sha256 生成且 `connect-src 'self'`（`:193-209`）；图片响应带 `sandbox`/`nosniff`；连接数上限与慢 body 超时防资源耗尽；`_map_doc` 缓存键包含 contentHash/mtime/taskTitles 且响应 `no-store`。
6. **Viewer 纯 core 层与 scope/lens 模型**：`viewer/src/core/` 不依赖 React（有 `coreBoundary.test.ts` 守护），`sessionScope.ts` 对 task 非法 block 整体回退、`srcSeq` 保留、`retryOf/ref` 映射、totals 重算都有单测；`ReviewLoopBlock` 和 `useSeekParam` 对跨 scope 的 seq 引用已采用 `srcSeqOf`（`ReviewLoopBlock.tsx:60-67`）。修 URL moment 时直接复用 `srcSeqOf`，不要另造一套坐标系。
7. **数据源的插件边界 `SessionMapSource` 与客户端防爆护栏**：`httpSource`、`demoSource`、`fileSource` 通过统一接口注入，拖入 map 在 tab 内本地解析不上传；`parse.ts:25-28` 有 64MB 压缩输入、96MB 解压上限，`readResponseBytes` 边下边限长，`gunzip` 边解压边限长，gzip 用浏览器 `DecompressionStream`。P1 的标题/标签/缺失提示都可以在这个接口之上加，不需要换状态管理框架。
8. **本地增量与 `--no-titles` 隐私开关设计**：`pipeline._sync_titles` 双向同步清/补标签，`Store.is_fresh` 把 `builtWith` 与 `pathMode` 纳入判断，确保脱敏修复和版本升级会触发重建（`store.py:675-680`）。这套增量骨架是对的，只需修 P2 的 0.5s 容差和重复 deepcopy。
9. **跨平台 viewer 打包同步与字节一致性预检**：`viewer/scripts/sync-bundled-viewer.mjs` 用纯 Node API 同步 `dist` → Python package 并逐文件比对字节；`viewer/e2e/smoke.mjs` preflight 拒绝跑陈旧 bundle。README Windows 手动 Copy 和手动 release 步骤应该收敛到这个现成资产上。
10. **测试隔离与全量测试基础**：`python/tests/conftest.py:36-53` autouse fixture 把每个测试的 HOME/USERPROFILE/AGENTPLAY_HOME 指向独立 `tmp_path` 并设 `AGENTPLAY_NO_NETWORK=1`，确保测试不碰开发者真实会话；viewer 有 20k 事件窗口化性能测试与 smoke 进程回收测试。这套测试基建能支撑 P0/P1 快速补回归测试，而不必另建测试框架。

---

## 9. 附：本次实际运行的验证命令与关键输出摘要

所有自定义脚本均保存在 `<repo>/.remediation-work/pm-work/`（gitignored），可通过下列命令复跑：

1. **基线与工作区核对**
   - `git --no-pager rev-parse HEAD` → `e8e14262359e907e969ddeecfc028ca050d20bc8`
   - `git --no-pager diff --stat 9304cc9..HEAD -- python/src viewer/src python/pyproject.toml` → 无输出（产品代码与冻结提交完全一致）
   - 多次 `git --no-pager status --short` → 均为空，无跟踪文件修改。

2. **全量 Python 测试（隔离 HOME/TEMP，无 bytecode/cacheprovider）**
   - 命令（在 `python/` 下）：`./.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --basetemp=<repo>/.remediation-work/pm-work/pytest-base`
   - 结果：`1142 passed, 1 skipped in 162.96s`（venv Python `3.14.7`）。

3. **Viewer 相关 Vitest 子集**
   - 命令（在 `viewer/` 下）：`./node_modules/.bin/vitest run src/data src/explorer/SessionExplorerStates.test.tsx src/explorer/HookDetail.test.tsx src/explorer/PromptImages.test.tsx src/core/sessionScope.test.ts src/core/sessionSignals.test.ts`
   - 结果：`12` 个测试文件、`164 passed`。

4. **当前内部最终门禁（只读 check，不执行 checkpoint）**
   - 命令：`python -I scripts/context_gate.py check --repo . --final`（`PYTHONDONTWRITEBYTECODE=1`）
   - 结果：`rc=1`，`final gate: task T14 is still in_progress`、T15/T16/T17 `is still pending`。

5. **跨 parser 合成数据与 outcome（`verify_product.py`、`verify_ports_outcomes.py`、`verify_copilot_and_outcome.py`）**
   - `GENERIC_ERRORS`：通用 builder 两条失败 Bash/pytest 工具事件 `errClass:null, exitCode:null`，`errorsByClass:{"other":2}`，`retries:2`。
   - `KIRO_MAP`：`tokens:0, costUsd:0.0, models:[], llm:[{model:"", in:0, cw:0, cr:0, out:0, ...}]`。
   - `TRAE_MAP`：`calls:3, errors:0, files:[], fileTouches:0, verifyCount:0`。
   - `QODER_NO_TS`：无时间戳记录全部 `t=0`，`durationMs:0`（`startedAt` 使用 `started_at_hint`）。
   - `GENERIC_FINAL_EDIT_OUTCOME`：Turn 有 `output.value` 正常回复但末个工具为 Edit 时，`outcome = incomplete`。
   - `COPILOT_ERR_DETAILS_MAP`：Turn span `status_code="ERROR"` 且带 `error.code=quotaExceeded`，生成 map `errorsTotal:0, errEvents:[]`。
   - `PR_THEN_ERRORS_OUTCOME`：PR create 后追加 5 个尾部失败事件，`outcome = pr_created, tailErrors = 5`。
   - `_shell_verb` 实测：`['gh pr', 'npm run', 'npm run', 'git checkout', 'git checkout']`（对应 `gh pr view 1`、`npm run build`、`npm run lint`、`git checkout main`、`git checkout dev`）。

6. **Windows 真 socket 端口占用验证（仅 `127.0.0.1`，临时端口，测试后关闭）**
   - 两个 `server.serve`：`h1` 绑随机端口 `55212` 后，`h2 = serve(55212)` 返回同端口（`SECOND_AGENTPLAY_SERVER_BOUND 55212 55212 True`）。
   - 普通 socket 先监听固定端口 `17319/27431/38453`：`serve` 均抛 `errno=13, WinError=10013`（`PermissionError`），未回退。
   - 修复方向验证：第二 socket 设置 `SO_EXCLUSIVEADDRUSE=1` 或 `SO_REUSEADDR=0` 后，对上述占用均得到 `errno=10048`；两个独占 socket 也返回 `10048`。
   - 清理确认：`h1/h2.server_close()` 后检查端口 `connect_ex` 返回非 0（无监听残留）；无后台测试子进程遗留。

7. **ZCode 子 rollout 与 Qoder sidecar 标题（`verify_titles_zcode.py`，隔离 temp HOME）**
   - `ZCODE_ROLLOUTS`：主 rollout + `model-io-sess_subagent_child1.jsonl` → `found:2, built:2`，两个 id 的 `role` 都是 `null`，两个都进入 viewer rows。
   - `QODER_SIDECAR_TITLE`：sidecar 写 `title="Sidecar native title"`，index 的 `sessionTitle` 实际为 `'refactor the parser'`。

**仍未验证、需上线前在外部环境补做的项目**：
- PyPI `agentplay` 名字当前归属、已发布 wheel 是否含 viewer、trusted publishing/attestations 实际配置（禁止联网，未查 PyPI）。
- canonical GitHub 仓库公开状态、远端 `release.yml` 实际文件与运行结果、GitHub PVR 开关、`info@entelligence.ai` 实际收信与处理 SLA。
- Google Apps Script **线上当前部署版本**是否比 `docs/signup-endpoint.md` 示例脚本增加了自动删除逻辑；即使线上已修，`docs/signup-endpoint.md` 作为公开运维手册仍需要同步成真实脚本。
- `https://entelligence.ai/` 与研究文章页的真实 HTTP 状态、证书链和落地页内容（未发任何网络请求）。
- 各 agent **真实多版本大规模转录**在公测用户机器上的解析成功率与超大目录冷/暖扫描秒数（仓库无真实语料基准；本文所有此类判断均基于合成复现与代码路径，不冒充真实全量统计）。
