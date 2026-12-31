# 整治台账（由 scripts/context_gate.py 生成，请勿手工编辑）

- 更新时间：`2026-12-31T11:32:47+08:00`
- 当前阶段：`T14-feature-architecture-review`
- 上下文策略文件：`docs/context/STRATEGY.md`
- 最新 checkpoint：`CP-024`
- 全局下一步：`运行功能地图与架构指标脚本，结合 README/format/schema 核对设计目标达成度，输出 T14 结论并落盘 checkpoint`

## 上下文策略回顾

- 上次回顾时间：`2026-12-31T11:32:47+08:00`
- 策略结论：策略适用：批次按文件内聚编排、每批独立测试并 checkpoint；沙箱开启下全部临时产物放仓库内 .remediation-work/；长批次拆子批控制单轮工具量。
- 压缩纪律：每个节点完成、重要决策落地、开始下一批前或预计上下文压缩前，必须回顾策略并运行 checkpoint + check。

## 任务台账

| ID | 优先级 | 状态 | 任务 | 证据 | 验证 / 说明 / 下一步 |
| --- | --- | --- | --- | --- | --- |
| T01 | P0 | done | 确认上轮完全核查 + 建立并优化无限上下文强制门禁 + Python 3.11 CI 下限 job | - scripts/context_gate.py（新增 init、in_progress/deferred 强制 next_action、checkpoint 记录 git_head、JSON 与 LEDGER.md 渲染同步检查）<br>- AGENTS.md、docs/context/STRATEGY.md 优化重写并落盘强制节点/压缩前 checkpoint 规则<br>- Makefile check 接入 context_gate --final 并恢复 context-check，.github/workflows/ci.yml 双平台接入门禁并新增 python-3-11-floor job，docs/layout.md 同步，.gitignore 忽略 .remediation-work/<br>- python/tests/test_context_gate.py 4 个契约测试 | - pytest tests/test_context_gate.py -> 4 passed (exit 0)<br>- ruff check --config python/pyproject.toml scripts/context_gate.py tests/test_context_gate.py -> All checks passed!<br>- python scripts/check_clean.py --strict -> clean (exit 0)<br>- 覆盖核对脚本：70/70 python/src 与 70/70 viewer 非测试 TS/TSX 全部落入审查域；补做 37 个 .tsx 严格未用扫描（非测试 0 违规）与危险模式扫描（0 命中），确认无遗漏代码盲区 |
| T02 | P0 | done | 脱敏红线收口：trigger/srcUuid/stop、default_model、vcs.action 与统一出口标识护栏 | - python/src/agentplay/_builder_claude.py：compaction.trigger 白名单（auto/manual）、attachment srcUuid 必须 UUID 格式、stop_reason 走封闭枚举<br>- python/src/agentplay/_builder_rules.py：新增 clean_compaction_trigger/clean_stop_reason/clean_uuid_label/clean_vcs_action 与 GH_VALUE_OPTS/GIT_VALUE_OPTS；vcs_action 跳带值选项且 action 严格小写形态；_parse_ts naive 按 UTC 兜底（顺带完成 T1-A4 与 _builder_rules docstring 修正）<br>- python/src/agentplay/_builder_outputs.py：output_intents 共用 cli_positional_args 跳过 -R/--repo 值，修复 gh -R pr merge 漏识别<br>- python/src/agentplay/_util.py：新增 cli_positional_args 纯函数<br>- python/src/agentplay/builder.py：MapBuilder.add 统一调用 _clean_event_for_map 兜底清洗 model/stop/trigger/srcUuid/vcs.action，default_model 经 _safe_label<br>- python/tests/test_remediation_redaction.py：投毒 canary、双 schema/zod 兼容、default_model 与 gh -R 参数测试 | - ruff check 相关 5 个源文件与新测试 -> All checks passed!<br>- pytest test_remediation_redaction.py + test_builder*.py + test_local_tool.py + test_import_validation.py -> 257 passed<br>- python scripts/benchmark.py --check -> claude 0.173s<=3.6s, codex 0.131s<=4.5s ok<br>- python scripts/check_clean.py --strict -> clean |
| T03 | P1 | done | Store 持久化与 Windows 并发一致性簇（锁内三方合并、open/replace 重试、PermissionError 不误判损坏、reindex 失败上抛） | - python/src/agentplay/store.py：引入 _base_snapshot 与 _scan_only，save_index(merge=True) 在跨进程锁内做字段级三方合并（显式写入覆盖/删除本地变更字段，扫描行壳仅补缺绝不覆盖他人提交）<br>- store.py 新增 _read_text（Windows CreateFileW 带 FILE_SHARE_DELETE 共享句柄读取 + _retry_on_permission 退避）用于 index/map/scan 读；_exclusive_index_lock 的 open 移入重试；_atomic_write 的 os.replace 加重试<br>- index 首次加载对 FileNotFoundError 在跨进程写锁内复查（消除 Windows os.replace 瞬态空窗误重建）；真 ValueError 才走损坏备份重建，瞬时 PermissionError 不再误改名 .corrupt<br>- _reconcile_orphans 的 stale/known 按 index 字典键 sid 校验修复错位行返回他人 map（R1-A-03），且不在锁外刷新 _index_stamp/写盘<br>- store.reindex 直接 save_index(merge=False) 失败抛 OSError 不再假成功；pipeline.build_all 捕获 save_index OSError 记入 report.failed/errors 并 warning<br>- python/tests/test_remediation_store_concurrency.py 8 个并发/屏障/故障注入/自然多进程测试 | - 20 轮 16 进程×10 写无注入自然并发压测（共 3200 次写入）全部 pass=True：每轮 index_rows=160/160、corrupt_aside=0、worker_errors=[]、fields_ok=True<br>- 全量 pytest 跑至 1155 passed（仅 1 例因字段级 pop 合并暴露后已修），修复后相关 4 文件套件 164 passed（1 既有 Windows symlink 权限 skip）<br>- ruff check store.py/pipeline.py/新测试 -> All checks passed!；check_clean.py --strict -> clean |
| T04 | P1 | done | CLI/server/account/按需读取边界簇（import 形状/EOFError/surrogate/保存原子性、--since/--port/list/退出码、CSRF/连接异常、account 总超时、图片 uuid 核对、reindex exit 1） | - 修改 python/src/agentplay/{cli,server,account,prompt_images}.py；新增 python/tests/test_remediation_cli_server.py（23 个测试，含最小 totals map schema 校验、截断 gzip 后前序成功项落索引、lone surrogate 无孤儿、EADDRINUSE/EACCES 分支、account 慢滴流总超时、map-doc 缓存只读盘一次、uuid 改写拒绝 404）。 | - python/.venv 内 ruff check src tests 全过；scripts/check_clean.py --strict 输出 clean；全量 pytest 1179 passed, 1 skipped（123.39s）。 |
| T05 | P1 | done | materialize 物化正确性与并发原子写（OpenCode WAL 复制读、Trae stamp 含 -wal、6 处固定 .tmp 统一 mkstemp、composer toolCallId 唯一与流式写、_warned 治理） | - 修改 python/src/agentplay/materialize/{__init__,_common,_opencode,_trae,_kiro,_cursor_store,_cursor_composer}.py<br>- 新增 python/tests/test_remediation_materialize.py（8 项测试：OpenCode 纯 WAL 未 checkpoint 行写入连接未关即可见、Trae 主库 stat 不变仅 WAL 更新触发重解码且后续命中 warm stamp、撕裂写保留旧目标与旧 stamp 且无 .tmp 残留、24 线程并发写同一目标无撕裂无残留、无 id 气泡 SQL key 尾段 toolCallId 唯一为 call-tail-A/B、流式部分消费 close 与 BEGIN 失败回退均连接 open=0、_warned 有界 32 上限与 16 线程并发只告警一次）<br>- 更新 test_materialize_cursor_composer.py 两处内部函数迭代器断言及 call-x 旧碰撞期望 | - cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q -> 1186 passed, 1 skipped in 107.49s<br>- cd python && ./.venv/Scripts/python.exe -m ruff check src tests -> All checks passed!<br>- python scripts/check_clean.py --strict -> clean |
| T06 | P1 | done | 解析器数值/字段类型护栏与确定性（finite_int 防 NaN/Inf、thinkingMetadata、agentId、_branch_metadata type、trae session_end、无 ts 用 _EPOCH、span_id 去 id(tc)、ZCode 模型逐轮、Antigravity 锚点、_parse_ts UTC） | - 修改 python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_head_scan.py 及 parsers/{_common,_claude_code_support,claude_code,_cursor_store_usage,copilot,zcode,workbuddy,trae,opencode,kiro,codex,cursor_store,copilot_vscode,antigravity}.py<br>- 新增 python/tests/test_remediation_parsers.py（约 28 个参数化用例覆盖上述每项缺陷：NaN/Infinity token 端到端、thinkingMetadata/agentId/timestamp 毒值、BytesIO 不调用 splitlines 且 unhashable type 不炸、Trae 经 materialize._trae_synthesize→parse_trae、5 个解析器在 2030/2031 假墙钟下 content_hash 不变且 root 时间戳为 1970-01-01、两子进程 copilot_vscode tool span_id 完全一致且 4 个全唯一、zcode 两轮模型与 root 最后模型、antigravity 单匹配与孤儿锚点字节偏移精确断言） | - cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q -> 1214 passed, 1 skipped in 126.39s<br>- cd python && ./.venv/Scripts/python.exe -m ruff check src tests -> All checks passed!<br>- python scripts/check_clean.py --strict -> clean |
| T07 | P1 | done | 解析/索引结构性正确性（codex # prompt 精确过滤与 pending_calls 跨轮归属、双 home 单侧 manifest 不中断全索引、cap 幽灵 files 过滤、_parse_spans 读前预检、zcode/toolCallId 残余、source 浅拷贝注释） | - 修改 python/src/agentplay/builder.py、_core/pricing.py、_sources/local/source.py 与 parsers/{_common,codex,qoder,zed}.py<br>- 新增 python/tests/test_remediation_parse_structure.py（9 个用例：单侧无 manifest 索引 1 会话、双侧真冲突跳过冲突副本记 warning 且可解析 spans、缓存首次/命中返回值深拷贝防污染与 stat 预检在 read_bytes 前抛 OversizedSessionError、MAX_EVENTS=8 截断后幽灵文件清零且 id 稠密索引一致、codex #/<custom> 开 turn 而精确上下文信封不开、跨轮迟到 output 与 EOF dangling 归发起 turn、qoder/zed 参数化非 str type 下三类工具 span 锚点与 zed json_doc kind 完整） | - cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q -> 1223 passed, 1 skipped in 146.53s<br>- cd python && ./.venv/Scripts/python.exe -m ruff check src tests -> All checks passed!<br>- python scripts/check_clean.py --strict -> clean |
| T08 | P1 | done | Builder 结果与截断性能一致性（classify_outcome 两类错误求和与 incomplete 尾部判断、contentHash 文档公式对齐、_tool_result_ids 线性化、_index_* 公共 sniff 骨架） | - 修改 python/src/agentplay/_builder_outputs.py、_builder_claude.py、_core/ingestion/coding_agent/_sources/local/source.py 与 docs/format.md<br>- 新增 python/tests/test_remediation_outcome_index.py（6 项测试：混合/纯独立错误与 12 事件窗口计数、纯 Edit 收尾单元与 build_claude_code_map 端到端均 incomplete 且带文本收尾/pr_merge 后非 incomplete、import 后按 format.md 独立公式 sha256 复算与 index contentHash 完全一致及文档字样守护、5k×5k 线性性能<2s 与转义 id/decoy/OSError 精确断言、13 个 _index_* 方法对不存在路径/目录零记账返回 None 与对空文件各记 1 次 empty_or_unreadable） | - cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q -> 1229 passed, 1 skipped in 138.39s<br>- cd python && ./.venv/Scripts/python.exe -m ruff check src tests -> All checks passed!<br>- python scripts/check_clean.py --strict -> clean |
| T09 | P1 | done | Viewer 契约与模型层（zod null 归一与过宽收紧、tasks 整体回退、lens outcome、recomputeTotals、seq 映射、verification err、深路径栈、MCP id 撞、categories/feed、skippedLines/truncated 展示、core 纯层边界） | - 修改 viewer/src/core/{schema,sessionScope,sessionMapModel,sessionSignals,eventColors}.ts、sessionLayout.ts、viewer/src/App.tsx、app/sampleMode.tsx、data/account.ts、explorer/{SidePanels,SessionExplorer,TimelineDock,useExplorerScope}.tsx/ts、ui/{command,popover,select} 及 README/layout.md；新增 explorer/urlParams.ts、lib/storageStores.ts、core/palette.ts；删除 components/dataviz/{index.ts,palette.ts,palette.test.ts}<br>- 新增测试：core/remediationModel.test.ts（遍历 JSON Schema 全部 140+ nullable 路径注 null 机械差分全过 + T2C-11 十类负例、6 组 malformed tasks + [1,2,1] 回退无 named 泄漏、7 种 outcome producer 保留 + 同构七规则 + scope/lens 叠加、非下标 seq 引用重映射 srcSeq 对齐、recomputeTotals 与 churnFiles/verification 边界、MCP 特殊字符与重复 file.id、5k/50k 深路径性能与坐标、skippedLines/truncated detailRows）、core/coreBoundary.test.ts（TypeScript AST 扫描 core 非测试文件无 react/nuqs/上层非 type import 与 window/localStorage 标识符）、explorer/remediationUi.test.tsx（feed 桶/动态 cat 点击过滤/legacy feed=tools、ReviewCard 标签与 failed verify、skippedLines/截断 UI）；App.test.tsx 增 2 测试（非 loopback 可关闭警告横幅、URL 变化与 Back 事件驱动 base 更新）；sampleMode.test.ts 增 APP_QUERY_PARSERS 绑定断言 | - cd viewer && ./node_modules/.bin/tsc -b --noEmit -> exit 0<br>- cd viewer && ./node_modules/.bin/vitest run -> 53 passed (53), Tests 521 passed (521)（基线为 50 文件 485 测试，净增 3 文件 36 测试）<br>- python scripts/check_clean.py --strict -> clean |
| T10 | P1 | done | Viewer hooks/组件/性能/资源与样式（query key、batch 缺项错误态、AbortSignal、setScope 函数式不丢参、playback rAF 余量入 ref、deriveScopeDoc 单遍与短路、EventsPanel 索引/窗口化、SessionMapSvg 优化、/api 与下载限长、Tailwind 缺失 token） | - viewer/src/data/hooks.ts, viewer/src/data/parse.ts, viewer/src/data/httpSource.ts, viewer/src/data/demoSource.ts, viewer/src/data/fileSource.ts, viewer/src/data/source.ts, viewer/src/data/remediationData.test.tsx<br>- viewer/src/explorer/useExplorerScope.ts, viewer/src/explorer/usePlaybackWindow.ts, viewer/src/core/playback.ts, viewer/src/core/sessionScope.ts, viewer/src/core/sessionMapModel.ts, viewer/src/core/scopePerf.test.ts<br>- viewer/src/explorer/TimelineEvents.tsx, viewer/src/explorer/SessionMapSvg.tsx, viewer/src/explorer/SessionTimeline.tsx, viewer/src/explorer/SessionExplorer.tsx, viewer/src/components/SidePrimitives.tsx, viewer/src/components/SidePrimitives.test.tsx, viewer/src/explorer/componentPerf.test.tsx, viewer/src/explorer/playbackScopePerf.test.tsx<br>- viewer/tailwind.config.ts, viewer/src/tailwindTokens.test.ts, viewer/src/components/ui/dialog.tsx, viewer/src/components/EmptyState.tsx, viewer/src/app/AccountGate.tsx | - cd viewer && ./node_modules/.bin/tsc -b --noEmit -> exit 0<br>- cd viewer && ./node_modules/.bin/vitest run --coverage -> Test Files 59 passed (59), Tests 554 passed (554); coverage Statements 95.16%, Branches 86.4%, Functions 94.64%, Lines 96.46% (thresholds 92/80/90/93 all pass)<br>- python scripts/check_clean.py --strict -> clean |
| T11 | P2 | done | Python 死代码/死属性生产者与冗余壳清理（死模块与零读取 span 属性、18 个死 noqa F401 再导出、死函数与仅测试包装、残留非启用 noqa/type:ignore、_index_* 与 13 home 名单收敛、public refs 接口） | - python/src/agentplay/_core/ (pricing.py 为仅剩顶层纯计算模块), parsers/skill_names.py, parsers/_common.py, _sources/_jsonl_utils.py, _sources/_base.py, local/source.py, _local_support.py, _head_scan.py<br>- python/src/agentplay/discover.py, _builder_rules.py, server.py, materialize/_common.py, python/pyproject.toml, scripts/check_clean.py<br>- python/tests/test_map_contenthash_baseline.py, test_remediation_deadcode_cleanup.py, test_remediation_t11b_structure.py, test_check_clean.py, tests/core/test_skill_call_attributes.py<br>- docs/layout.md, CONTRIBUTING.md | - cd python && ./.venv/Scripts/python.exe -m ruff check src tests（含 pyproject select 内 RUF100）-> All checks passed!<br>- cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=.remediation-work/tmp/pytest-t11-final-full -q -> 1116 passed, 1 skipped in 158.35s<br>- python/.venv/Scripts/python.exe scripts/benchmark.py --check -> PASS (claude median 0.159s <= 3.600s, codex median 0.166s <= 4.502s)<br>- python scripts/check_clean.py --strict -> clean |
| T12 | P2 | done | 可测试性、E2E 与文档护栏（autouse conftest 隔离、并发测试 barrier 化、symlink 用例拆分、zod/schema 自动差分、Tailwind 类存在性测试、build:bundled 跨平台同步、smoke 可见性与子进程回收、tsconfig 未用检查、README 参数表与文档同步） | - python/tests/conftest.py, python/tests/test_store_processes.py, python/tests/test_robustness.py, python/tests/test_remediation_coverage_paths.py, python/tests/test_schema_differential.py<br>- schema/differential-cases.json, viewer/src/core/schemaDifferential.test.ts, viewer/src/core/sessionWindow.test.ts<br>- viewer/tsconfig.app.json, viewer/tsconfig.node.json, viewer/src/lib/storageStores.ts, viewer/src/lib/storageStores.test.ts, viewer/src/app/theme.ts, viewer/src/app/theme.test.tsx, viewer/src/testUtils.ts, viewer/src/testUtils.test.ts<br>- viewer/scripts/sync-bundled-viewer.mjs, viewer/scripts/sync-bundled-viewer.test.mjs, viewer/e2e/smokeHelpers.mjs, viewer/e2e/smokeHelpers.test.mjs, viewer/e2e/smoke.mjs, viewer/package.json, Makefile, .github/workflows/ci.yml, README.md, viewer/README.md, docs/layout.md, CONTRIBUTING.md | - cd python && ruff check src tests -> All checks passed!（含 RUF100）<br>- cd python && pytest -p no:cacheprovider -> 1138 passed, 1 skipped（仅 symlink 特权 skip）in 160.07s<br>- cd viewer && tsc -b --noEmit -> exit 0；tsc -p tsconfig.app.json --noEmit --incremental false --noUnusedLocals --noUnusedParameters -> exit 0<br>- vitest run --coverage -> Test Files 63 passed (63), Tests 568 passed (568); coverage Statements 95.34% / Branches 86.53% / Functions 94.79% / Lines 96.61% (门槛 92/80/90/93)<br>- pnpm run test:node-helpers (CHROMIUM_PATH + REQUIRE_E2E_BROWSER=1) -> 9/9 passed, 0 skipped<br>- 真实 Chromium E2E：stale bundle preflight exit 1 拒绝；无 bundled 目录下 pnpm run e2e:full 单命令全过；连续 3 次 pnpm smoke.mjs 全过，agentplay-e2e-* 残留目录 0，孤儿 agentplay view 进程 0<br>- python scripts/check_clean.py --strict -> clean |
| T13 | P0 | done | 全量终检、并发压测与双检回归（make check 等价全门禁、coverage 门槛、benchmark、E2E、16 进程并发压测多轮、check_clean、context_gate --final、审查台账同步核实） | - H_CODE3 全量 Python：ruff check src tests 全过（含 RUF100）；coverage run -m pytest 得 1142 passed / 1 skipped（仅 Windows symlink 特权跳过），coverage report RC=0 且 TOTAL 88%（门槛 77%）；ruff、check_clean 与 check_clean --strict 均 clean，运行前后 git status 干净且 HEAD=9304cc95dee9cd66b35b60ff3afae9ccea52aff1。<br>- H_CODE3 压测与性能/兼容/退出码：stress_t13_final.py 在 H_CODE3 跑 16 进程 x 10 轮 x 10 trial 共 1600 次真实并发 put/save 10/10 trial 全过（160 行齐、sessionTitle/sourcePath/sourceMtime/taskTitles/imported 五字段零丢失、map 完好、0 .corrupt-*，见 .remediation-work/t13_stress_summary.json commit=H_CODE3）；benchmark.py --check RC=0（claude 0.168s<=3.600s，codex 0.157s<=4.502s）；ast.parse feature_version=(3,11) 检查 64 个 src 文件 0 失败；CLI reindex --force 子进程注入写 OSError 实测 rc=1、stderr 简洁无 Traceback。<br>- TPIR 回归：_tpir/post-fix-regression/results.json 记录 commit=H_CODE3、16/16 PASS 0 FAIL（R1-A-01 canary 0 泄露与对照保留+双 schema；R1-A-02 严格 t0-t3 两进程屏障 3/3 五字段全同；R1-A-03 get 与 HTTP /api/map-doc 均不泄露；B-03 中位 9.98ms<1s 精确交集；C-04 live CSP connect-src 'self'；CAND 第04项真实 SQLite state.vscdb 2 个无 id 工具气泡得 2 个互异非 call-x toolCallId 且 1:1 配对）。红证据保存在同目录 red-before-fix-R1-A-03.txt 与 pytest-red-before-fix-R1-A-03.txt（未打补丁时 3 failed / Store.get 泄露）。<br>- code-audit 台账：仅用官方 audit.py CLI（scan --rescan、prune、report、verify --strict）同步，未手改 findings.jsonl/status.jsonl；verify --strict --json 为 ok=true/active=0/stale=76/false_positive=23/anomalies=0（存 .remediation-work/audit_verify_final.json），report 自检 PASS（.audit/REPORT.md）；逐 ID 处置映射写入 .audit/post-remediation-sync.json。<br>- Viewer / CI / Makefile / schema 证据按同一哈希树沿用：git diff --quiet 70430fe..H_CODE3 -- viewer/ Makefile .github/ schema/ 返回 0（逐字节未变）；在 70430fe 上用离线 corepack pnpm@10.33.0 与本机 Chromium 实测 tsc typecheck 与 strict noUnused* 全 exit 0、Vitest 63 文件 568 测试全过且覆盖率 95.34/86.53/94.79/96.61 超 92/80/90/93 门槛、test:node-helpers 在 REQUIRE_E2E_BROWSER=1 下 9 过 0 skip、build:bundled（52 license 收集+同步自验）与 pnpm run e2e:full 单命令及连续多次 smoke.mjs 实跑全过（陈旧 bundle preflight exit 1、临时 home 0 残留、非豁免 console/page/network 错误 0）。<br>- 双裁决与报告落盘：_tpir/post-fix-regression/REPORT.md 分开陈述 code-audit 官方门禁 PASS 与 TPIR 16/16 行为回归（DoD 上限 CONDITIONAL_PASS），附跨线对账表、D-004 透明对照、CAND-TRACK2-P1 与 BKL-CLAIMS-01..04/BKL-REVIEW-ONLY 去向；历史 _tpir/round-01/arbitration.md DoD=FAIL 未改。全程仅本地 git commit，从未 git push。 | - python scripts/context_gate.py check --repo . --final -> PASS（T01–T13 全 done，本提交前与提交后各执行一次）<br>- python scripts/check_clean.py --strict 与 python scripts/check_clean.py -> clean<br>- python/.venv/Scripts/python.exe -m pytest tests/test_context_gate.py -p no:cacheprovider -> passed（台账门禁自测绿）<br>- audit.py verify --repo . --strict --json -> exit 0, ok=true, active=0, anomalies=0<br>- git diff --stat 9304cc95dee9cd66b35b60ff3afae9ccea52aff1..HEAD -- python/ viewer/ scripts/ Makefile schema/ .github/ -> 空输出（收官台账提交未改任何产品、测试或脚本代码） |
| T14 | P1 | in_progress | 功能地图与设计目标达成度核实、架构健康核查（分层依赖、循环依赖、模块规模、接口面、文档漂移初查） | 刚完成磁盘恢复核对：HEAD=c2442bbe53edb8509316b3510d2bce8a108f99cc（T01–T13 已全 done 并过 --final），工作区干净。已读 AGENTS.md、STRATEGY.md、layout.md。正在系统盘点 README/design 承诺 vs 实际 CLI/server/schema/解析器/viewer 功能地图，并用脚本分析 Python/TS 模块依赖图、循环引用、超大模块与公共接口面。 | 下一步：运行功能地图与架构指标脚本，结合 README/format/schema 核对设计目标达成度，输出 T14 结论并落盘 checkpoint；说明：刚完成磁盘恢复核对：HEAD=c2442bbe53edb8509316b3510d2bce8a108f99cc（T01–T13 已全 done 并过 --final），工作区干净。已读 AGENTS.md、STRATEGY.md、layout.md。正在系统盘点 README/design 承诺 vs 实际 CLI/server/schema/解析器/viewer 功能地图，并用脚本分析 Python/TS 模块依赖图、循环引用、超大模块与公共接口面。 |
| T15 | P1 | pending | 派 subagent 从产品经理与程序开发专家等视角独立审查项目架构与功能，协调者核实后给出上线测试差距清单 | 待启动。角度覆盖需求拆解、MVP 划定、核心流程、数据模型与接口、性能与安全；要求每个 subagent 给出文件/行号证据、不修改产品代码、不提交 git、临时产物只写仓库内 gitignored 目录、不递归进入 node_modules 或含 junction 的历史快照目录。 | 下一步：并行派遣 PM、架构开发、数据接口与性能安全 subagent，回收报告后由协调者逐条对照源码验证真伪与优先级，区分上线前必修与后续迭代，签名/证书/分发等外部事项单独列节；说明：待启动。角度覆盖需求拆解、MVP 划定、核心流程、数据模型与接口、性能与安全；要求每个 subagent 给出文件/行号证据、不修改产品代码、不提交 git、临时产物只写仓库内 gitignored 目录、不递归进入 node_modules 或含 junction 的历史快照目录。 |
| T16 | P1 | pending | 整理、归档、对齐文档（清理过时模块/参数引用，归档历史评审与过程文档，将核实后的功能地图与上线前评估结论落盘到正式文档） | 待启动。跟踪文档 16 个 md 文件；另有 gitignored 的 _tpir/、.audit/、.workbuddy/ 与 LEDGER 历史引用。归档以移动+索引链接为主，不销毁有证据价值的审查报告；所有正式文档改动须过 check_clean --strict（避免大写字母横线数字工单样式串）与现有文档相关测试。 | 下一步：依据 T14/T15 核实结论修正文档漂移、建立 docs 归档与索引、写功能地图与上线前就绪评估文档并更新 README/layout/AGENTS 互链；说明：待启动。跟踪文档 16 个 md 文件；另有 gitignored 的 _tpir/、.audit/、.workbuddy/ 与 LEDGER 历史引用。归档以移动+索引链接为主，不销毁有证据价值的审查报告；所有正式文档改动须过 check_clean --strict（避免大写字母横线数字工单样式串）与现有文档相关测试。 |
| T17 | P1 | pending | 清理项目产生的无用文件与临时产物，复跑门禁与回归，完成最终台账收官 | 待启动。清理目标：临时复现脚本/压测库/basetemp、测试与 lint 缓存、孤儿临时文件；明确保留 .git、.venv、node_modules、构建产物与 bundled viewer（保证 CLI/viewer 可用）、.codebuddy 等 IDE 数据，以及台账证据引用的关键评审报告（先归档保全再清理大体积临时目录）。严禁 git clean -fdx 一刀切。 | 下一步：在 T16 完成后盘点并安全清理无用文件（不穿透 junction），复跑 ruff、pytest/coverage、vitest、context_gate check --final，提交本地 git commit（不 push）；说明：待启动。清理目标：临时复现脚本/压测库/basetemp、测试与 lint 缓存、孤儿临时文件；明确保留 .git、.venv、node_modules、构建产物与 bundled viewer（保证 CLI/viewer 可用）、.codebuddy 等 IDE 数据，以及台账证据引用的关键评审报告（先归档保全再清理大体积临时目录）。严禁 git clean -fdx 一刀切。 |

## 关键决策

- `D-001` (2026-12-30T19:22:16+08:00) **无限上下文门禁优化落盘：磁盘 LEDGER.json 为唯一任务状态来源，强制每节点/临近压缩执行 checkpoint + check，并接入 Makefile check 与 CI。** — 用户明确要求设为必须遵从的门禁；相对上一版增加了 init、next_action 强制、git_head 绑定与 LEDGER.md 同步校验，单测 4 项通过。
- `D-002` (2026-12-30T19:22:16+08:00) **批次按文件内聚分组而非纯按优先级跨文件穿插，避免同一文件在多个批次反复修改产生上下文重复加载。** — cli.py、store.py、schema.ts、sessionScope.ts 在多个根因中同时出现；文件内聚分批能显著降低 diff 与上下文消耗，P0/P1 仍在最早涉及批次优先修。
- `D-003` (2026-12-30T19:22:16+08:00) **agentplay/v1 消费端 JSON Schema 不因 producer 清洗而加严枚举（如 compaction.trigger 不加 enum 拒绝旧文件）；清洗只在生产端执行。** — README/format 承诺 v1 向后兼容与第三方 producer 可写；给 schema 加严枚举会导致既有或第三方合法 string 被拒（重蹈 T2C-01 漂移）。
- `D-004` (2026-12-30T19:22:16+08:00) **contentHash 的 provenance 偏差通过更新 docs/format.md 明确同时剔除 session.cliVersion 与顶层 provenance 解决，不改实现公式。** — builder.py 注释说明剔除 provenance 是为了让 import 写入来源信息后不触发内容冲突；若改为文档公式会让同内容重复 import 被误判为 different content（违反 README:209）。
- `D-005` (2026-12-30T19:22:16+08:00) **playback rAF 余量移入 hook 的 ref 累积、仅整数事件步进才 dispatch tick，保留 playbackReducer 纯函数签名与行为不变。** — 若 reducer 在 acc<1 时返回原 state 会丢失小数时间余量；在 hook 层累加余量可同时消除 70%–92.5% 空转 render 且不破坏 reducer 契约。
- `D-006` (2026-12-30T19:22:16+08:00) **import 校验对齐 schema 的必需字段与元素类型，但 totals 缺失子键按 additive 补默认值而非强制 8 键必填；运行时仍保持纯标准库零依赖（不引入 jsonschema 到运行时）。** — jsonschema 已是 dev 依赖，用于 CI 参数化差分测试验证 Python 校验与 schema.json 一致；运行时做精简结构校验即可满足 format.md:229。
- `D-007` (2026-12-30T19:22:16+08:00) **死代码清理以 map 产物 content_hash 不变性和全量测试/覆盖率门禁作为安全网；两套 Claude 解析器整体合并延期。** — _builder_claude 与 parsers/claude_code 输出模型不同（子代理逐请求与 hooks vs span 树），整体合并属高风险架构重写且已有 claude_common 共享内核；删除已证明零消费者写入的 span 属性风险低且可验证。
- `D-008` (2026-12-30T19:22:16+08:00) **文件长度本身不作为重构目标；SidePanels 等组件只做原语共用和职责外依赖消除，不做纯行数机械拆分。** — 符合仓库既有架构原则（高内聚/职责边界而非行数）；减少无行为收益的大规模文件搬移风险。
- `D-009` (2026-12-30T19:22:16+08:00) **每个可验证批次测试通过后允许本地 git commit 但不 push；临时脚本/日志/pytest basetemp 一律放仓库内 .remediation-work/ 以兼容开启的沙箱。** — 本地 commit 给 checkpoint 的 git_head 提供精确恢复锚点；沙箱开启时写仓库外临时目录可能被拒绝。
- `D-010` (2026-12-30T20:09:25+08:00) **vcs.action 采用白名单/形态校验而非黑名单，compaction.trigger 仅 auto/manual，srcUuid 限标准 UUID 格式；contentHash 实现保持不变留待 T08 同步文档。** — 白名单才能挡住无空格 token 形状的泄露字符串（_safe_label 单独无法挡住纯字母数字 token），D-004 已说明 provenance 公式稳定性原因。
- `D-011` (2026-12-30T23:31:10+08:00) **索引三方合并按字段级比对 base 行处理增改删，并用 _scan_only 标记孤儿扫描产生的行壳只补缺不覆盖，reindex 显式 merge=False 在锁内原子替换。** — dict 展开会丢掉 pop 键删除导致 builtWith 无法清除；区分行壳与显式写入同时解决行壳覆盖完整行与漏掉真实 put 两种方向竞态。
- `D-015` (2026-12-30T23:43:48+08:00) **map-doc 服务端缓存同时保留 Cache-Control: no-store 响应头，并提供可选 ETag/304 与有界 32 项服务端缓存；import totals 子键缺失或 null 补 0 以满足 format.md:229 additive 契约，present 非数值仍拒绝** — 既有 test_local_tool.py 断言 no-store 不可破坏；format.md:229 与 JSON Schema 允许 totals 仅作为对象存在，builder.summary 需要 8 个数值键故导入前补齐 0
- `D-016` (2026-12-30T23:44:04+08:00) **map-doc 服务端缓存同时保留 Cache-Control: no-store 响应头，并提供可选 ETag/304 与有界 32 项服务端缓存；import totals 子键缺失或 null 补 0 以满足 format.md:229 additive 契约，present 非数值仍拒绝** — 既有 test_local_tool.py 断言 no-store 不可破坏；format.md:229 与 JSON Schema 允许 totals 仅作为对象存在，builder.summary 需要 8 个数值键故导入前补齐 0
- `D-012` (2026-12-31T02:05:20+08:00) **A7 仅测试便利包装分类处置** — 内部 _core 的 CreatedPR/extract_created_prs/skill_call_name 与私有 _first_workbuddy_prompt 连同连带死函数一并删除并把测试改到活 API；discover.py 非私有 local_title/local_task_titles 采用报告 A7 方案 (b) 保留并注明 Convenience wrapper (not used by agentplay's internal pipeline)，避免外部脚本 import 破坏。
- `D-013` (2026-12-31T02:05:20+08:00) **B1 与 C2 死属性分治口径** — 删除有 CPU/内存成本且无读取者的死生产者链（edit_evidence、session_signals 及计数循环、cost_summary、source 全文件 branch 扫描与 .metadata.json 死属性加载、codex 无人读的 lines_added/lines_removed stamp）；对成本极低且已有测试断言的调试型 span 元数据键（harness.agent_version、session.token_count.*、llm.cost.billed_cents 等）按 B1 方案保留并在注释中统一声明仅调试观测、map builder 不读取，消除 preferred/consumers prefer 等虚假暗示。
- `D-014` (2026-12-31T02:27:59+08:00) **codex 多文件 apply_patch 漏文件问题独立成修复项** — _apply_patch_input 历史上按死正则消费者 file_paths.py 的契约写重复 file_path JSON 键，但真实 builder 用 json.loads 且 codex apply_patch 工具别名是 Edit（不命中 file_ops 的 apply_patch 分支），导致多文件补丁只映射最后一个 file_path。T11-A 保持纯死代码删除的 contentHash 100% 不变不混入行为变更；在 T11-B 单独修改 file_ops 对含非空 patch 键输入按补丁头解析文件并在 diff 核验后更新对应金标与测试。
- `D-017` (2026-12-31T04:23:34+08:00) **code-audit 台账收敛采用真实代码清理消除新检出的 COR003 pass 分支，19 条历史 L1 凭代码/文档契约修复后的证据消失由官方 scan --rescan 标 stale，绝不将真缺陷标 false_positive** — 原 23 条 false_positive 是基线时已人工核实的误报；本次 19 条 L1 在基线时为真缺陷，修复后证据行消失标 stale 语义准确且保留历史记录；新检出的 _new_tmp_file os.close except pass 改为 unlink+raise 后重扫自然失效，比手工标 false_positive 更诚实可复核
- `D-018` (2026-12-31T04:37:13+08:00) **T13 收官采用单一最终代码冻结提交 H_CODE3=9304cc95dee9cd66b35b60ff3afae9ccea52aff1 绑定全部 Python/TPIR/压测/code-audit 门禁，Viewer 门禁凭 git diff --quiet 证明 viewer/、Makefile、CI、schema 与 70430fe 逐字节相同而沿用；两份裁决分开报告，TPIR 同上下文复核形式结论上限 CONDITIONAL_PASS，不申请也不伪造独立 PASS** — 避免跨多个代码提交拼接 Python 门禁证据；Viewer 文件树逐字节相同是确定性的哈希等价而非推测。遵循 TPIR §1.4/§6.5 独立性硬约束与 code-audit 台账诚信规则，所有真缺陷以真实代码/文档修复闭环而非标 false_positive，历史 round-01 DoD=FAIL 永久不改
- `D-019` (2026-12-31T04:37:43+08:00) **T13 收官采用单一最终代码冻结提交 H_CODE3=9304cc95dee9cd66b35b60ff3afae9ccea52aff1 绑定全部 Python/TPIR/压测/code-audit 门禁，Viewer 门禁凭 git diff --quiet 证明 viewer/、Makefile、CI、schema 与 70430fe 逐字节相同而沿用；两份裁决分开报告，TPIR 同上下文复核形式结论上限 CONDITIONAL_PASS，不申请也不伪造独立 PASS** — 避免跨多个代码提交拼接 Python 门禁证据；Viewer 文件树逐字节相同是确定性的哈希等价而非推测。遵循 TPIR §1.4/§6.5 独立性硬约束与 code-audit 台账诚信规则，所有真缺陷以真实代码/文档修复闭环而非标 false_positive，历史 round-01 DoD=FAIL 永久不改

## 风险与待确认

- `R01` [mitigated] 修改 Store 锁与合并逻辑可能引入死锁或降低并发吞吐。 — 缓解：锁顺序固定与锁内三方合并经 T03/T12 barrier 测试、TPIR R1-A-02 t0-t3 两进程严格屏障 3/3 与 H_CODE3 上 16 进程 x 10 轮 x 10 trial（1600 并发保存）压测全部验证零丢行零字段丢零 .corrupt-*；风险已缓解并留有可重跑脚本 stress_t13_final.py。
- `R02` [mitigated] 删除死模块与死属性写入时同步修改专属测试可能降低 coverage 行覆盖率。 — 缓解：死代码删除由 14 个 contentHash 金标保护核心 map 哈希不变并补活路径测试；H_CODE3 实测 coverage TOTAL 88% 远超 77% 门槛且 coverage report RC=0，覆盖率回退风险已实证排除。
- `R03` [mitigated] 环境受限边界无法在本机实测：真实外部 Apps Script/Sheet、macOS/Linux 原生行为、Windows symlink 特权分支与 POSIX 权限位。 — 缓解：本机可测项均已实测：Windows 非 symlink 断言 0 skip 强跑、真实 Chromium E2E 多轮全过零孤儿进程、127.0.0.1 本地端点覆盖网络边界；外部真实 Apps Script/Sheet 与 macOS 原生行为本机不可物理复现，保持由 CI Ubuntu 工作流兜底并如实留 mitigated（不虚报 closed）。
- `R04` [mitigated] 外部环境 PreToolUse hook 3s 超时偶发阻断工具调用。 — 缓解：PreToolUse hook 3s 超时偶发出现，已固化为先单跑轻量 context_gate check 确认状态再重发、不盲目并发重发的纪律；本轮另有 shell 子进程误入 Junction 导致 rglob 遍历缓慢现象，已通过 TaskStop/精确 PID 清理并改 python -I 与非递归顶层读取解决，台账数据零损坏。
- `R05` [mitigated] 清理本地无用文件或移动归档文档时误删 IDE 数据、依赖环境、台账证据引用文件或穿透 Windows Junction。 — 缓解：严禁 git clean -fdx；所有删除脚本不穿透 reparse point/junction；保留 .codebuddy/.workbuddy/.git/依赖与构建产物；先归档关键评审报告再清理临时工作目录；删后跑全量 pytest 与 vitest 验证。

## 验证记录

- 2026-12-30T19:20:38+08:00 `context_gate.py init` → ledger skeleton created
- 2026-12-30T19:22:16+08:00 `覆盖核对脚本（T01 内）` → 70 Python + 70 TS/TSX 源码文件 100% 纳入审查域；37 个未入 code-audit 的 .tsx 已补严格 tsc unused 与危险模式扫描无新增问题
- 2026-12-30T19:22:16+08:00 `pytest tests/test_context_gate.py` → 4 passed
- 2026-12-30T23:43:48+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1179 passed, 1 skipped in 123.39s
- 2026-12-30T23:43:48+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-30T23:43:48+08:00 `python scripts/check_clean.py --strict` → clean
- 2026-12-30T23:44:04+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1179 passed, 1 skipped in 123.39s
- 2026-12-30T23:44:04+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-30T23:44:04+08:00 `python scripts/check_clean.py --strict` → clean
- 2026-12-30T23:53:21+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1186 passed, 1 skipped in 107.49s
- 2026-12-30T23:53:21+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T00:03:21+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1214 passed, 1 skipped in 126.39s
- 2026-12-31T00:03:21+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T00:12:26+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1223 passed, 1 skipped in 146.53s
- 2026-12-31T00:12:26+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T00:25:03+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider -q` → 1229 passed, 1 skipped in 138.39s
- 2026-12-31T00:25:03+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T00:58:42+08:00 `cd viewer && ./node_modules/.bin/vitest run --reporter=dot` → Test Files 53 passed (53), Tests 521 passed (521), Duration 76.35s
- 2026-12-31T00:58:42+08:00 `cd viewer && ./node_modules/.bin/tsc -b --noEmit` → exit 0
- 2026-12-31T00:58:42+08:00 `python scripts/check_clean.py --strict` → clean（git add 后运行）
- 2026-12-31T01:41:41+08:00 `cd viewer && ./node_modules/.bin/tsc -b --noEmit && ./node_modules/.bin/vitest run --coverage` → PASS: tsc 0 errors; 59 files / 554 tests passed; coverage 95.16/86.4/94.64/96.46 above thresholds 92/80/90/93
- 2026-12-31T01:41:41+08:00 `python scripts/check_clean.py --strict` → clean
- 2026-12-31T02:05:20+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest tests/test_map_contenthash_baseline.py -q -p no:cacheprovider` → 2 passed（14 个 contentHash 金标跨两个不同临时目录构建 100% 一致）
- 2026-12-31T02:27:59+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T02:27:59+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=.remediation-work/tmp/pytest-t11a-full2 -q` → 1104 passed, 1 skipped in 215.27s
- 2026-12-31T02:27:59+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest tests/test_map_contenthash_baseline.py -q` → 2 passed：14/14 map contentHash 与清理前完全一致
- 2026-12-31T02:27:59+08:00 `python/.venv/Scripts/python.exe scripts/benchmark.py --check` → PASS: claude median 0.176s <= 3.600s, codex median 0.136s <= 4.502s
- 2026-12-31T02:34:59+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T02:34:59+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=.remediation-work/tmp/pytest-t11b1-full -q` → 1110 passed, 1 skipped in 180.23s
- 2026-12-31T02:34:59+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest tests/test_map_contenthash_baseline.py -q` → 2 passed：14/14 map contentHash 不变
- 2026-12-31T02:40:56+08:00 `全量 pytest（更新金标前同一产品代码状态）` → 1109 passed, 1 failed (唯一失败为旧 synthetic:codex 金标值) -> 更新后 tests/test_map_contenthash_baseline.py + test_remediation_deadcode_cleanup.py 6 passed
- 2026-12-31T02:40:56+08:00 `cd python && ./.venv/Scripts/python.exe -m ruff check src tests` → All checks passed!
- 2026-12-31T02:55:55+08:00 `T11 全量 pytest` → 1116 passed, 1 skipped in 158.35s（基线 1229 中删除的均为被删死模块/死函数的专属测试，新增活契约与基线测试同步落地）
- 2026-12-31T02:55:55+08:00 `ruff check src tests（含 RUF100）+ benchmark --check + check_clean.py --strict` → All checks passed! / benchmark PASS / clean
- 2026-12-31T03:11:57+08:00 `cd python && ./.venv/Scripts/python.exe -m pytest -p no:cacheprovider --basetemp=.remediation-work/tmp/pytest-t12-conftest-full -q` → 1136 passed, 1 skipped in 226.55s（autouse conftest 隔离下全量通过）
- 2026-12-31T03:11:57+08:00 `20 轮连续 test_store_processes.py 压测` → 20/20 轮 PASS（每轮 6 passed，零 flake）
- 2026-12-31T03:11:57+08:00 `coverage run --branch（target: _codex_usage, _builder_claude）` → _codex_usage.py 行 100% / 分支 100%；_builder_claude.py 425-455 行区间行覆盖 91.67%（目标 ≥90%），445-454 分支全中
- 2026-12-31T03:11:57+08:00 `pytest tests/test_robustness.py` → 非 symlink 越界断言不再 skip，仅 symlink 专属用例在无特权 Windows skip
- 2026-12-31T03:45:47+08:00 `T12 全量 Python pytest` → 1138 passed, 1 skipped
- 2026-12-31T03:45:47+08:00 `T12 全量 Vitest + coverage` → 63 files / 568 tests passed; coverage 95.34/86.53/94.79/96.61
- 2026-12-31T03:45:47+08:00 `真实 Chromium E2E 与 helper node:test` → 3 连续 smoke 全过 + 单命令 e2e:full 干净状态全过 + stale 拒绝 + 9/9 helper 测试通过
- 2026-12-31T04:37:13+08:00 `cd python && coverage run -m pytest -q -p no:cacheprovider && coverage report` → H_CODE3 (9304cc9): 1142 passed, 1 skipped; coverage report RC=0, TOTAL 88% (threshold 77%)
- 2026-12-31T04:37:13+08:00 `cd python && ruff check src tests && cd .. && python scripts/check_clean.py --strict && python scripts/check_clean.py` → All checks passed! / clean / clean on H_CODE3
- 2026-12-31T04:37:13+08:00 `python/.venv/Scripts/python.exe scripts/benchmark.py --check` → RC=0: claude median 0.168s<=3.600s, codex median 0.157s<=4.502s
- 2026-12-31T04:37:13+08:00 `python/.venv/Scripts/python.exe .remediation-work/stress_t13_final.py` → ALL 10 TRIALS PASSED: 1600 concurrent puts/saves, 0 lost rows/fields/maps, 0 corrupt files (commit=H_CODE3)
- 2026-12-31T04:37:13+08:00 `python/.venv/Scripts/python.exe .remediation-work/tpir_postfix_regression.py` → SUMMARY: 16/16 PASS, 0 FAIL (results.json commit=9304cc95dee9cd66b35b60ff3afae9ccea52aff1)
- 2026-12-31T04:37:13+08:00 `python audit.py verify --repo . --strict --json (official code-audit CLI)` → RC=0: ok=true, active=0, stale=76, false_positive=23, anomalies=0; audit.py report self-check PASS
- 2026-12-31T04:37:13+08:00 `git diff --quiet 70430fe..H_CODE3 -- viewer/ Makefile .github/ schema/` → exit 0 (byte-identical Viewer/CI/Makefile/schema tree to verified 70430fe)
- 2026-12-31T04:37:43+08:00 `cd python && coverage run -m pytest -q -p no:cacheprovider && coverage report` → H_CODE3 (9304cc9): 1142 passed, 1 skipped; coverage report RC=0, TOTAL 88% (threshold 77%)
- 2026-12-31T04:37:43+08:00 `cd python && ruff check src tests && cd .. && python scripts/check_clean.py --strict && python scripts/check_clean.py` → All checks passed! / clean / clean on H_CODE3
- 2026-12-31T04:37:43+08:00 `python/.venv/Scripts/python.exe scripts/benchmark.py --check` → RC=0: claude median 0.168s<=3.600s, codex median 0.157s<=4.502s
- 2026-12-31T04:37:43+08:00 `python/.venv/Scripts/python.exe .remediation-work/stress_t13_final.py` → ALL 10 TRIALS PASSED: 1600 concurrent puts/saves, 0 lost rows/fields/maps, 0 corrupt files (commit=H_CODE3)
- 2026-12-31T04:37:43+08:00 `python/.venv/Scripts/python.exe .remediation-work/tpir_postfix_regression.py` → SUMMARY: 16/16 PASS, 0 FAIL (results.json commit=9304cc95dee9cd66b35b60ff3afae9ccea52aff1)
- 2026-12-31T04:37:43+08:00 `python audit.py verify --repo . --strict --json (official code-audit CLI)` → RC=0: ok=true, active=0, stale=76, false_positive=23, anomalies=0; audit.py report self-check PASS
- 2026-12-31T04:37:43+08:00 `git diff --quiet 70430fe..H_CODE3 -- viewer/ Makefile .github/ schema/` → exit 0 (byte-identical Viewer/CI/Makefile/schema tree to verified 70430fe)

## Checkpoint 历史

### CP-000 · 2026-12-30T19:20:38+08:00 · initial ledger

- 阶段：`init` · git `03bba67e2466`
- 上下文策略回顾：初始策略已建立，采用磁盘 JSON 为唯一事实来源与脚本门禁校验。

### CP-001 · 2026-12-30T19:22:17+08:00 · T01 完成：无限上下文门禁优化落盘、完全核查确认与整治批次可行性优化

- 阶段：`T02-redaction` · git `03bba67e2466`
- 上下文策略回顾：优化策略生效：文件内聚 13 批次、P0/P1 优先、所有临时文件限仓库内 .remediation-work 以适配沙箱；非终态强制 next_action，checkpoint 绑定 git_head，LEDGER.md 同步由脚本生成。

### CP-002 · 2026-12-30T19:22:43+08:00 · 修正风险 ID 命名避免触发 check_clean 工单规则

- 阶段：`T02-redaction` · git `03bba67e2466`
- 上下文策略回顾：策略补充强化：风险 ID 也统一用无横线短码（R01..），避免任何大写字母段加两位以上数字的横线格式，与 STRATEGY 中卫生门禁规则一致。

### CP-003 · 2026-12-30T19:23:10+08:00 · T02 开工：脱敏护栏收口

- 阶段：`T02-redaction` · git `19b5bd72392e`
- 上下文策略回顾：策略仍适用：T01 已提交基线 commit 19b5bd7 且门禁 CP-002 PASS；T02 按文件内聚修改 builder 脱敏路径，保持 schema 只增兼容不收紧。

### CP-004 · 2026-12-30T20:09:25+08:00 · T02 完成并进入 T03：脱敏护栏收口与存储并发簇开工

- 阶段：`T03-store-concurrency` · git `19b5bd72392e`
- 上下文策略回顾：策略仍然有效：按文件内聚批次推进，T02 测试 257 过且 benchmark 未退化；checkpoint 绑定 commit 并立即本地提交保持工作树干净。T03 锁顺序维持 self._lock -> _PROCESS_INDEX_LOCK -> _exclusive_index_lock，避免死锁。

### CP-005 · 2026-12-30T23:31:10+08:00 · T03 完成：持久化并发一致性簇修复并通过 20 轮自然压测；进入 T04

- 阶段：`T04-cli-server-boundaries` · git `5e6166141ace`
- 上下文策略回顾：策略有效且验证产出超预期的根因洞察（字段级三方合并需支持 pop 键删除、区分扫描行壳与显式写入、Windows rename 瞬态空窗锁内复查）。每节点 checkpoint+本地提交落盘防宿主休眠丢上下文。

### CP-006 · 2026-12-30T23:44:05+08:00 · T04 CLI/server/account/按需读取边界簇完成，进入 T05 materialize

- 阶段：`T05-materialize-wal-atomic` · git `5ae5f400a7ca`
- 上下文策略回顾：上下文策略有效：每批次独立提交锚点 + checkpoint 落盘，单批改动集中在同一子系统便于测试隔离。T04 全量 1179 passed 无回归。后续 T05-T08 继续保持单簇修复-定向测试-全量或相关套件验证-checkpoint-commit 节奏；遇到 Windows 文件锁/套接字平台差异优先用确定性 fake 注入验证分支逻辑，不依赖偶发 OS 行为。

### CP-007 · 2026-12-30T23:53:21+08:00 · T05 materialize WAL 与原子写簇完成（1186 passed），进入 T06 解析器护栏与确定性

- 阶段：`T06-parser-guards-determinism` · git `31491b587d58`
- 上下文策略回顾：T05 通过先 grep 测试 monkeypatch 挂钩点（如各模块 _write_bytes_private、shutil.copy2、_trae_read_blob）再动手重构，避免了重构破坏测试 seam，全量 1186 passed 一次通过。该策略固化为后续 T06-T11 标准前置步骤：改函数签名/内部结构前必先查测试直接调用与 monkeypatch 位置；钉住已确认缺陷的旧断言（如 call-x）明确记录并在测试中改为新契约。

### CP-008 · 2026-12-31T00:03:21+08:00 · T06 解析器数值/字段护栏与确定性完成（1214 passed），进入 T07 结构性正确性

- 阶段：`T07-parse-index-structure` · git `5cb8b898e0e3`
- 上下文策略回顾：T06 在写测试前先用探针脚本对 7 个解析器验证最小 fixture 输出，测试首轮即 760 passed；唯一失败因 patch_t06.py 漏写 antigravity.py 条目，已用 Edit 单独补齐并全量 1214 passed。教训固化：补丁脚本执行后核对 apply_file 打印的文件列表是否与台账清单完全相等，避免漏文件；复杂修复优先用 Edit 直接改已读源码段，批量同构替换再用脚本。

### CP-009 · 2026-12-31T00:12:27+08:00 · T07 解析/索引结构正确性完成（1223 passed），进入 T08 outcome/hash/索引骨架

- 阶段：`T08-outcome-hash-index` · git `981f21f157c2`
- 上下文策略回顾：T07 用探针先行确认 MapBuilder/LocalSource/codex 最小 fixture 输出，首次测试仅 zed role='tool' 单消息发 1 个工具 span 的计数期望写多，1 分钟内修正；全量 1223 passed。补丁脚本结尾加 expected 文件名集合断言有效保证了 7/7 文件全部落盘。后续 T08 保持先核对既有测试断言与 monkeypatch 点再改内部结构。

### CP-010 · 2026-12-31T00:25:04+08:00 · T08 outcome/contentHash/_tool_result_ids/索引公共骨架完成（1229 passed），进入 T09 Viewer 契约与模型层

- 阶段：`T09-viewer-contract-model` · git `a1f9ce461556`
- 上下文策略回顾：T08 教训与防线固化：1) 批量切片替换方法体时必须保留签名/docstring 切片头（曾因 src[:a]+body 吞掉 _index_opencode_file 的 def 头，被表驱动 14 方法存在性测试立刻抓到，并在补丁脚本加入 ast 解析 LocalSource 方法集合断言防再犯）；2) 函数返回内部可变字典活引用时测试须先取不可变标量快照；3) 跨批次语义交互（T08 incomplete 与 T02 pr_merge 用例）由每批全量 pytest 及时捕获并收敛到 format.md 精确语义。至此 Python 核心 P0/P1 与主要 P2/P3（T01-T08）全部落盘，切换 Viewer 时注意 Windows GBK 输出（vitest 设 CI/UTF8）与 pnpm 离线缓存（不安装新外网依赖，用现有 node_modules）。

### CP-011 · 2026-12-31T00:58:42+08:00 · T09 Viewer 契约与模型层完成（tsc 0、53 文件 521 测试全过），进入 T10 Viewer hooks/性能/样式

- 阶段：`T10-viewer-hooks-perf-style` · git `264109059ce5`
- 上下文策略回顾：T09 规模较大，拆成 A(schema/tasks/urlParams)/B(model)/C(组件/存储/palette/App) 三个可独立验证的子步并跑全量 vitest，效果良好；期间两次多文件/跨步写盘失误（patch 内先改内存 s 未写回就被后续 apply 重读覆盖、select 相邻行假设）均通过『失败即中止在写入前』或原子聚合机制避免半成品落盘，并在当轮内立即修复。新增测试夹具经验固化：vitest jsdom 下 Node fs 不接收 jsdom URL 实例（用纯字符串路径），nuqs 默认 50ms URL 节流需在点击后 act 内等待并在 afterEach 清定时器后再重置 URL（离散按钮过滤器可在产品侧 withOptions throttleMs:0 兼顾即时 UX）。后续 T10 直接沿用原子内存聚合 + AST 结构断言 + 子集先行验证。

### CP-012 · 2026-12-31T01:41:42+08:00 · T10 done: viewer data/hooks abort & cache identity, scope/playback perf, windowing & memo, Tailwind tokens gate

- 阶段：`T11-python-deadcode-shells` · git `7473ea02d11a`
- 上下文策略回顾：策略回顾：无限上下文门禁运行正常（CP-011 -> CP-012，T01-T10 全部 done 落盘，不依赖对话记忆）。本节点验证了两条策略纪律的价值：(1) 小步补丁+AST/计数断言——patch_t10d.py 因字符串重复导致 Edit 未生效但脚本已执行，立即用 grep 核对落盘结果并在测试文件中直接补正，未盲目假设；(2) 把隐性运行时失败转成确定性门禁测试——tailwindTokens.test.ts 不仅验证了已知 3 类 token 修复，还额外抓出 LockedBlock 的 bg-ds-surface-white/92 因 Tailwind 默认 opacity 色阶缺 92 被静默丢弃，已通过 tailwind.config extend.opacity 根治。nuqs URL 节流导致 click 后 location.search 延迟落盘的经验已固化在测试 afterEach 90ms 异步排空中。下一步进入 Python 侧 T11 死代码/死属性清理：先读报告精确清单+建立 contentHash 基线再删，避免误删影响导出契约或 contentHash 的字段，每小步跑 ruff（在 python/ 目录内）与全量 pytest（--basetemp 指向仓库内 .remediation-work）。

### CP-013 · 2026-12-31T02:05:20+08:00 · T11 baseline: golden map contentHash guard before dead producer removal

- 阶段：`T11-python-deadcode-shells` · git `06b54e07f610`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：CP-011->CP-012 完成 T10 并提交 06b54e0（viewer 全量 554 tests + 覆盖率 95.16/86.4/94.64/96.46）。T11 前置盘点未凭摘要记忆行事，而是用 AST+字面量核查全量发现清单（T1 A/B/C 15、T2A 25、T2B 17、T2C 34、TPIR 14），找出了 T01-T10 未覆盖的 T2B-13、T2A-19、T2A-22(token_usage_record 0 测试)、T2A-25、T2C-28、T2C-34、T1-B3 和 T1-A4 去重尾巴，已重新派入 T11/T12，确保最后无孤儿。同时用正向可达性 AST 分析器精确算出删除后的连带死函数/常量闭包（消除 iterimport 再导出与函数内局部 import 干扰），避免只删表层留下孤儿私有 helper。技术教训重申：bash 双引号内绝不放反引号，Python 辅助脚本一律 Write 成文件后用 python -I 运行。

### CP-014 · 2026-12-31T02:27:59+08:00 · T11-A done: dead modules/producers/imports/symbols removed, contentHash baseline 100% intact

- 阶段：`T11-python-deadcode-shells` · git `0ade2a1edcf7`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：T11-A 严格执行了“先基线后删除、纯删除不混行为变更”的门禁策略——14 个 map contentHash 在删除约 6 个死模块和全部 edit_evidence/session_signals/cost_summary/skill 计数生产者后 100% 不变，是最高强度的无回归证明。方法论收获：(1) AST 正向可达性 + 行区间删定义/导入辅助器（每次写入前 ast.parse 自检 + 目标计数断言）远胜手工字符串匹配；(2) 中途断言失败时立即 git checkout 回到干净提交点重跑，避免半补丁状态叠加；(3) 端到端全量 pytest 发现并定位了唯一一处工具名过滤断言差异和 B1 早已预言的多文件 apply_patch 真实契约错位，并按纯性原则把行为修复独立到 T11-B。上下文预算健康：当前 T11 进度、决策（D-012~D-014）与下一步已全量写入 LEDGER.json（CP-014），即使压缩也能直接从磁盘恢复。下一步 T11-B 仍坚持分小步、每步跑 ruff + 相关 pytest + 全量 pytest 后本地 commit。

### CP-015 · 2026-12-31T02:35:00+08:00 · T11-B1 done: branch/metadata dead chain removed, single-pass local_titles, low-memory subagent merge

- 阶段：`T11-python-deadcode-shells` · git `2d473861bc77`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：T11-B1 延续纯清理零 map 变化原则，14/14 contentHash 金标与全量 1110 测试均绿。T2A-19 测试编写中再次体会到“参考实现逐字节对照（got == legacy）比手写零散计数断言更可靠”——手写 count 断言因排序首文件不同误判而失败，参考实现断言一次通过并证明了同文件内重复行保留语义的精确性。patch 模板字符串一律用 r''' 防止 b"\n" 被预解析换行（已在 T11-B1 提前规避）。下一步 T11-B2 处理唯一的 map 行为修复（codex 多文件补丁漏文件），会先用精确 JSON diff 审查新增文件确实只是被漏掉的 src/a.py 再更新金标，保持审阅透明可回溯。

### CP-016 · 2026-12-31T02:40:56+08:00 · T11 fix: multi-file apply_patch maps all header files with correct ops

- 阶段：`T11-python-deadcode-shells` · git `2810e63ecd70`
- 上下文策略回顾：策略回顾：多文件 apply_patch 修复严格按“行为修复独立于死代码删除”执行——先精确 diff 审查每个 map 字段变化（files/targets/totals 全部可解释，无意外副作用），再改单条金标，随后全量 pytest 证明其余 1109 项零回归。这个分离策略避免了把行为修复偷偷混进“contentHash 不变”声明，保证了 D-007 安全网的可信度。剩余 T11 工作已全部写入 next_action（T2A-25、B2/RUF100、T2B-13），即使上下文压缩也能无缝从磁盘恢复继续。

### CP-017 · 2026-12-31T02:55:55+08:00 · T11 done: Python dead code/producers/homes/noqa cleanup + RUF100 guard complete; start T12

- 阶段：`T12-testability-e2e-docs-guards` · git `daf51745441a`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：T11 全部子批完成并本地提交（2d47386、2810e63、daf5174 以及即将提交的 T11-B2b 收官批），门禁 CP-017 同步落盘。关键经验已验证：(1) 先建 14 个 map contentHash 金标再删死属性生产者，使 T11-A/B1 的 contentHash 100% 不变成为可机器验证的强证据，唯一的行为修复（多文件 apply_patch）单独提交并人工审阅字段级 diff；(2) 遇到 PreToolUse hook 3s 超时先跑门禁命令确认再重试，不做盲目重发；(3) Bash 双引号内绝不内联含反引号或反斜杠的 Python，统一 Write 成脚本文件后 python -I 运行（且注意 read_text 后要 .splitlines() 再按行迭代）；(4) RUF100 加入 pyproject select 后立刻多抓出 1 处多行 lambda 收尾行多余 noqa，永久护栏生效。下一步 T12 跨 Python 测试隔离/并发/E2E/TS schema 差分多个领域，仍按主题小批提交、每批全量验证；跨上下文压缩时直接从本 LEDGER T12 notes 清单逐项推进即可无遗漏完成。

### CP-018 · 2026-12-31T03:11:57+08:00 · T12 Python testability guards: autouse isolation conftest, barrier & reconcile concurrency tests, symlink split, native/truncation coverage

- 阶段：`T12-testability-e2e-docs-guards` · git `a3fd2997eca8`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：T12-a/b/c/d 完成，CP-018 落盘。本阶段验证了几条重要工程纪律：(1) 全局 autouse 隔离 fixture 采用先跑全量 1136 测试实证而非假设，结果一次全绿；(2) T2B-16 新测试初跑时 s_orphan 未出现，没有贸然改产品代码，而是分阶段打印 reader._index / 磁盘 index.json / _scan_maps 返回值定位到测试夹具自身是缺少 totals 的极简 doc 导致 builder.summary 抛 KeyError 被 _scan_maps 按契约跳过（skipped+1）——实证排障避免了对健康代码的误改；(3) 覆盖率断言基于先实测 classify_outcome 规则（trailing_errors>=2 才 unresolved_errors）再写精确非污染对照断言，杜绝 `or True` 弱断言；20 轮后台并发压测与前台独立文件编写并行推进节省墙钟时间且严格不触碰后台正在加载的文件。下一步 T12 剩余项已全部列在 notes (e)-(k)，从磁盘可直接恢复逐项实施。

### CP-019 · 2026-12-31T03:45:48+08:00 · T12 done: testability/E2E/docs guards complete; start T13 final gates, stress and ledger sync

- 阶段：`T13-final-verification-stress-ledger` · git `cb6dc6cb84f6`
- 上下文策略回顾：策略回顾（无限上下文门禁强制节点回顾）：T12 完成并落盘 CP-019，done=12 / in_progress=1 (T13)。本阶段核心经验：(1) 真正的跨层验证必须实跑而不能只静态推断——真实 Chromium E2E 先抓出了我们自己可见性 helper 里 el.textContent 让可见父元素替 aria-hidden 模糊子元素背书的漏洞，修成 TreeWalker 可见文本节点采集后才真正拦住了模糊预览误判；此后离线 Chromium node:test 还验证了 JSX 插值拆开的文本节点需用无分隔拼接再折叠空白（不能用空格 join）。(2) pnpm 不在 PATH 不等于不可用——找到 corepack 离线缓存 pnpm@10.33.0（与 packageManager 精确同版）并用 node <pnpm.cjs> 执行，完整跑通了真实 pnpm scripts、license 收集与 build:bundled，没有触碰网络也没有伪造产物。(3) 本机 wmic.exe 被沙箱黑名单策略拦截的提示不影响 Chromium 启动和场景执行；不触碰该黑名单程序。(4) 所有测试时序问题先实证——发现现有 sleep/waitFor 均已包 act，故只做真正消除 11 份重复 Date.now() 轮询的共享单调时钟 helper 收敛，不动必要的 debounce 窗口等待，全量 568 测试一次全绿。下一步 T13 按 notes 清单完成全门禁、coverage、16 进程压测、审查台账同步核实与 --final 门禁。

### CP-020 · 2026-12-31T04:05:40+08:00 · T13 mid-node review: full gates green on 70430fe; R1-A-03 residual Store.get leak found via TPIR plan regression

- 阶段：`T13-final-verification-stress-ledger` · git `70430fe02b82`
- 上下文策略回顾：策略回顾：磁盘 LEDGER.json/LEDGER.md 与 CP-001..CP-019 完整保留跨压缩事实；本轮恢复后先用 context_gate check 与 git status 核实磁盘真实状态（HEAD=70430fe，工作区干净），未凭记忆假设 H_CODE2 已产生。验证策略证明有效：TPIR 原字面回归比仅靠现有 pytest 更能暴露残余路径（最小 doc 缺 totals 时 _scan_maps 跳过 summary 使旧去重副作用失效）。不修改 _tpir/round-01 历史 FAIL；同一修复者回归 independence 记 context=asserted/execution=shared，形式 DoD 上限 CONDITIONAL_PASS，两份裁决分开报告不合成 PASS。

### CP-021 · 2026-12-31T04:23:35+08:00 · T13 mid-node review: H_CODE2 all gates + TPIR 16/16 green; fixing last new COR003 pass finding before H_CODE3 freeze

- 阶段：`T13-final-verification-stress-ledger` · git `62974e273675`
- 上下文策略回顾：策略回顾：继续以磁盘 LEDGER/CP 与 git HEAD 为唯一事实源。R1-A-03 教训已转化为通用纪律——不能用副作用巧合（_scan_maps 成功重建触发去重 pop）代替读取点归属校验；同理 audit.py verify exit 0 也不能只看汇总（本次新检出 COR003~2 已逐条查看源码与上下文，选择真实消除静默 pass 而非直接标 false_positive）。H_CODE2 因新增 _common 卫生修复将被 H_CODE3 取代，所有 Python/TPIR/压测门禁在 H_CODE3 上完整重跑绑定；Viewer 目录自 70430fe 起零改动（git diff 证明），Viewer 门禁证据按哈希沿用。round-01 保持只读不改。

### CP-022 · 2026-12-31T04:37:14+08:00 · T13 done and final closure: all 13 tasks done, H_CODE3 all gates + TPIR 16/16 green, code-audit verify strict active=0

- 阶段：`T13-complete-all-tasks-done` · git `9304cc95dee9`
- 上下文策略回顾：最终策略回顾：T01–T13 全部完成，无限上下文机制（context_gate.py + LEDGER.json + LEDGER.md 脚本渲染 + STRATEGY.md + CI/Makefile 接入）从 T01 到收官全程运转正常，历经多次上下文压缩无事实丢失。本阶段坚持对话只是缓存、状态以磁盘 LEDGER 与 git HEAD 为准：每次恢复先跑 context_gate check 与 git rev-parse/status 核实；每个节点/压缩前均更新台账、写 strategy_review、执行 checkpoint + check + check_clean --strict + 本地 commit（绝不 push）。最终代码冻结在 H_CODE3，收官提交仅含 LEDGER.json 与脚本生成的 LEDGER.md，确保测试代码在冻结点之后零漂移。诚实保留独立性与环境边界（不合成双检 PASS、不虚报外部 macOS/Sheet 实测、不将真缺陷标 false_positive、不改历史 round-01 FAIL）。

### CP-023 · 2026-12-31T04:37:43+08:00 · T13 done and final closure: all 13 tasks done, H_CODE3 all gates + TPIR 16/16 green, code-audit verify strict active=0

- 阶段：`T13-complete-all-tasks-done` · git `9304cc95dee9`
- 上下文策略回顾：最终策略回顾：T01–T13 全部完成，无限上下文机制（context_gate.py + LEDGER.json + LEDGER.md 脚本渲染 + STRATEGY.md + CI/Makefile 接入）从 T01 到收官全程运转正常，历经多次上下文压缩无事实丢失。本阶段坚持对话只是缓存、状态以磁盘 LEDGER 与 git HEAD 为准：每次恢复先跑 context_gate check 与 git rev-parse/status 核实；每个节点/压缩前均更新台账、写 strategy_review、执行 checkpoint + check + check_clean --strict + 本地 commit（绝不 push）。最终代码冻结在 H_CODE3，收官提交仅含 LEDGER.json 与脚本生成的 LEDGER.md，确保测试代码在冻结点之后零漂移。诚实保留独立性与环境边界（不合成双检 PASS、不虚报外部 macOS/Sheet 实测、不将真缺陷标 false_positive、不改历史 round-01 FAIL）。

### CP-024 · 2026-12-31T11:32:47+08:00 · Open T14-T17: feature/architecture audit, subagent PM/dev review, doc alignment, artifact cleanup

- 阶段：`T14-feature-architecture-review` · git `c2442bbe53ed`
- 上下文策略回顾：策略回顾：T01–T13 已在上一阶段全部 done 并本地提交。新用户指令开启新阶段，继续沿用磁盘 LEDGER 为唯一事实源，扩展 T14–T17 而不改写 T01–T13 历史证据。新增环境经验：体积/文件扫描脚本禁止无限制递归含大量小文件的 node_modules/.venv 与含 junction 的 round-01/work，统计脚本立即 flush 输出且跳过 reparse point；LEDGER 与正式文档禁止出现 check_clean 白名单外的大写字母横线两位以上数字串。沙箱保持开启、零联网、零 git push。
