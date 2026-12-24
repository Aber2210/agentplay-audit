# 整治台账（由 scripts/context_gate.py 生成，请勿手工编辑）

- 更新时间：`2026-12-24T08:28:05+08:00`
- 当前阶段：`T6-handoff`
- 上下文策略文件：`docs/context/STRATEGY.md`
- 最新 checkpoint：`CP-023`

## 上下文策略回顾

- 上次回顾时间：`2026-12-24T08:28:05+08:00`
- 策略结论：初始建立：台账为唯一事实来源，对话仅作缓存；每个节点执行 checkpoint 与门禁检查。
- 压缩纪律：预计上下文压缩前必须先把进行中判断、决策与下一步写入台账并执行 checkpoint；恢复后先 check 再对照 git diff。

## 任务台账

| ID | 优先级 | 状态 | 任务 | 证据 | 验证 / 说明 |
| --- | --- | --- | --- | --- | --- |
| CTX-1 | P0 | done | 建立无限上下文机制、台账与强制门禁 | - AGENTS.md<br>- docs/context/STRATEGY.md<br>- docs/context/LEDGER.json<br>- docs/context/LEDGER.md<br>- scripts/context_gate.py<br>- Makefile check -> context_gate.py check --final<br>- .github/workflows/ci.yml Context ledger gate<br>- docs/layout.md | - python scripts/context_gate.py checkpoint ... -> CP-000 written<br>- python scripts/context_gate.py check --repo . -> PASS |
| PY-1 | P1 | done | 修复头部非对象 JSON 行导致的整轮索引崩溃 | - python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_local_support.py:698-737,798-835,870-891<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/source.py:573-588<br>- python/tests/core/test_head_scan_robustness.py | - pytest tests/core/test_head_scan_robustness.py -> 5 passed<br>- ruff check src tests/core/test_head_scan_robustness.py -> All checks passed |
| PY-2 | P2 | done | 修复未可信导入校验与 Store 非对象 map 崩溃 | - python/src/agentplay/cli.py:453-461,501-550<br>- python/src/agentplay/store.py:559-582<br>- python/tests/test_import_validation.py | - pytest test_import_validation.py + round1/2026-11-12/B2 regressions -> 51 passed<br>- ruff check src tests/test_import_validation.py -> All checks passed |
| PY-3 | P2 | done | 修复 Claude 直接构建路径与规则层的字段类型护栏 | - python/src/agentplay/builder.py:200-202,315-321,949-951,1135-1160<br>- python/src/agentplay/_builder_rules.py:254-264,709-750,1038-1078<br>- python/tests/test_robustness.py | - pytest test_robustness.py + test_builder*.py -> 192 passed, 1 skipped<br>- pytest tests/test_robustness.py -> 48 passed, 1 skipped<br>- ruff check src tests/test_robustness.py -> All checks passed |
| PY-4 | P2 | done | 增强索引字段类型校验与扫描文件竞态容错 | - python/src/agentplay/store.py:506-524,585-587<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/source.py:264-485<br>- python/tests/test_robustness.py | - pytest test_robustness.py + local_source_discovery_stats/detection_noise -> 71 passed, 1 skipped<br>- ruff check src tests/test_robustness.py -> All checks passed |
| PY-5 | P2 | done | 修复 Copilot >5MB、Claude 标题口径、Cursor composer 排序与 Trae URI | - python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_local_support.py:1099-1118<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/source.py:926-985<br>- python/src/agentplay/discover.py:476-513<br>- python/src/agentplay/materialize/_cursor_composer.py:403-420,373<br>- python/src/agentplay/materialize/_trae.py:71-82<br>- python/tests/core/test_local_source_copilot_vscode.py<br>- python/tests/test_materialize_cursor_composer.py<br>- python/tests/test_materialize_trae_path.py<br>- python/tests/test_robustness.py | - pytest copilot_vscode + cursor_composer + trae_path + robustness -> 84 passed, 1 skipped<br>- ruff check src 与相关测试 -> All checks passed |
| PY-6 | P2 | done | 修复 server chunked trailer 无上限并实现受控 CORS/OPTIONS | - python/src/agentplay/server.py:253-254,343-360,362-386,478-494,521-545<br>- python/tests/test_robustness.py | - pytest test_robustness.py -k 'cors or trailer or local_host' -> 4 passed<br>- 此前相关 server/account/协议回归 -> 238 passed, 1 skipped<br>- ruff check src tests/test_robustness.py -> All checks passed |
| PY-7 | P2 | done | 优化 Cursor store / OpenCode 的 SQLite N+1 查询 | - python/src/agentplay/materialize/_cursor_store.py:134-220<br>- python/src/agentplay/materialize/_opencode.py:58-96 | - pytest test_materialize_cursor_store + kiro_opencode + warnings -> 36 passed<br>- ruff check src 与相关测试 -> All checks passed |
| VIEW-1 | P2 | done | 修复地图更新后的播放状态与 FeedCard 越界 | - viewer/src/core/playback.ts:22-31,55-68<br>- viewer/src/explorer/usePlaybackWindow.ts:61-67<br>- viewer/src/explorer/SessionExplorer.tsx:491-496<br>- viewer/src/explorer/SidePanels.tsx:1116-1124<br>- viewer/src/core/playback.test.ts<br>- viewer/src/explorer/usePlaybackWindow.test.tsx | - vitest playback.test.ts + usePlaybackWindow.test.tsx -> 17 passed<br>- vitest SidePanels.test.tsx -> 6 passed |
| VIEW-2 | P2 | done | 修复复盘区快捷键吞掉交互控件 Space/方向键 | - viewer/src/explorer/usePlaybackWindow.ts:103-116<br>- viewer/src/explorer/usePlaybackWindow.test.tsx | - vitest usePlaybackWindow.test.tsx -> 4 passed（含 button Space/Arrow 不触发） |
| VIEW-3 | P2 | done | 优化 viewer 热路径并修复 deriveLensDoc PR seq 不一致 | - viewer/src/explorer/MapPlayerParts.tsx:92-97,113-118<br>- viewer/src/core/sessionLayout.ts:1281-1410,1450-1475<br>- viewer/src/core/sessionMapModel.ts:1226-1315,1350-1366<br>- viewer/src/core/sessionMapModel.test.ts | - vitest sessionLayout/sessionMapModel/sessionScope/MapPlayerParts/SessionExplorer -> 183 passed |
| VIEW-4 | P3 | done | 清理 viewer 小型脏代码与可测试性问题 | - viewer/src/core/sessionScope.ts:135-160<br>- viewer/src/explorer/SessionExplorer.tsx:235-250,358-366,395-405<br>- viewer/src/app/useFileDrop.ts:8-15<br>- viewer/src/App.tsx:1,75-100,142-151<br>- viewer/src/app/sampleMode.tsx:1-2,30<br>- viewer/src/data/demoSource.ts:1-12,34-40<br>- viewer/src/core/eventColors.ts:129-143 | - vitest App/useFileDrop/demoSource/eventColors/sessionScope -> 67 passed<br>- tsc -b --noEmit -> exit 0 |
| PERF-1 | P3 | done | 修复 Python 侧低效点与琐碎冗余 | - python/src/agentplay/store.py:225-235<br>- python/src/agentplay/server.py:61-73,405-445<br>- python/src/agentplay/builder.py:1210-1270<br>- python/src/agentplay/_core/pricing.py:510-528<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/_jsonl_utils.py:186-230,265-320<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_local_support.py:750-790 | - pytest builder/check_clean/parser_robustness/robustness -> 287 passed, 1 skipped<br>- pytest static cache tests -> 2 passed<br>- ruff check src 及相关测试 -> All checks passed<br>- python scripts/benchmark.py --check -> claude 0.295s/3.6s, codex 0.254s/4.502s ok |
| SCRIPT-1 | P3 | done | 修复检查脚本与基准脚本的硬化/数据问题 | - scripts/check_clean.py:100-150<br>- scripts/benchmark.py:140-158<br>- viewer/scripts/screenshots.mjs:48-70<br>- viewer/e2e/smoke.mjs:118-140<br>- python/tests/test_check_clean.py | - pytest tests/test_check_clean.py -> 3 passed<br>- node --check viewer/scripts/screenshots.mjs && node --check viewer/e2e/smoke.mjs -> exit 0<br>- python scripts/benchmark.py --check -> ok<br>- python scripts/check_clean.py --strict -> clean |
| PY-8 | P2 | done | 修复 Store.index 读盘与磁盘戳捕获之间的并发竞态 | - python/src/agentplay/store.py:158-190<br>- python/tests/test_robustness.py<br>- python/tests/test_store_processes.py | - pytest tests/test_store_processes.py 连续 5 次 -> 5/5 passed<br>- pytest test_tpir_2026_11_12 + b2..b7 regressions -> 50 passed<br>- pytest tests/test_robustness.py -k index_stamp -> 1 passed<br>- 全量 pytest -> 1195 passed, 1 skipped |
| DEFER-1 | P3 | done | 大范围重构：删除测试专用模块、合并双解析器、去重 parser helper、拆分巨型文件 | - REF-1: 删除 session_pure.py 与 4 个测试文件<br>- REF-3: _common.make_tool_span + normalize_file_path_arg 去重<br>- REF-4: materialize 门面只导出公开 API，移除 _hook 动态查找<br>- REF-2: claude_common.py 共享清洗/解码内核 + test_module_reachability.py 死模块门禁<br>- REF-5: _builder_shell.py 与 _builder_claude.py 从巨型文件拆出 | - GitHub Actions ci run 51325989384 (REF-1) -> success<br>- GitHub Actions ci run 51328529907 (REF-3) -> success<br>- GitHub Actions ci run 51330169954 (REF-4) -> success<br>- GitHub Actions ci run 51333298004 (REF-2 + REF-5) -> success (ubuntu + windows) |
| REF-1 | P3 | done | 删除测试专用模块 session_pure 及其测试 | - deleted: python/src/agentplay/_core/ingestion/coding_agent/session_pure.py<br>- deleted: python/tests/core/test_codex_cost_events.py<br>- deleted: python/tests/core/test_codex_total_only.py<br>- deleted: python/tests/core/test_null_safe_token_coercion.py<br>- python/tests/core/test_edit_lines.py<br>- python/src/agentplay/_core/ingestion/coding_agent/edit_lines.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/copilot.py<br>- docs/layout.md | - GitHub Actions ci run 51325989384 -> success (ubuntu + windows)<br>- local: ruff check src tests -> All checks passed; coverage 82% >= 77% gate |
| REF-3 | P3 | done | 去重 parser helper（tool span 骨架与文件路径归一化） | - python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/_common.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/antigravity.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/kiro.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/workbuddy.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/zcode.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/trae.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/opencode.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/copilot.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/copilot_vscode.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/_cursor_store_tools.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/cursor_agent_transcript.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/cursor_store.py<br>- python/tests/core/test_cursor_skill_detection.py<br>- python/tests/core/test_tool_taxonomy.py | - GitHub Actions ci run 51328529907 -> success (ubuntu + windows)<br>- local: tests/core -> 582 passed; builder/robustness/parser subset -> 254 passed, 1 skipped; ruff -> All checks passed |
| REF-4 | P3 | done | 清理 materialize 私有再导出与 _hook 动态查找 | - python/src/agentplay/materialize/__init__.py<br>- python/src/agentplay/materialize/_common.py<br>- python/src/agentplay/materialize/_cursor_composer.py<br>- python/src/agentplay/materialize/_cursor_store.py<br>- python/src/agentplay/materialize/_kiro.py<br>- python/src/agentplay/materialize/_opencode.py<br>- python/src/agentplay/materialize/_trae.py<br>- python/src/agentplay/discover.py<br>- python/tests/test_materialize_cursor_composer.py<br>- python/tests/test_materialize_cursor_store.py<br>- python/tests/test_materialize_kiro_opencode.py<br>- python/tests/test_materialize_warnings.py<br>- python/tests/test_launch_regressions.py<br>- python/tests/core/test_round1_regressions.py | - GitHub Actions ci run 51330169954 -> success (ubuntu + windows)<br>- local: materialize/launch/round1 tests -> 109 passed; ruff -> All checks passed |
| REF-2 | P3 | done | 合并 Claude 双解析器：共享解码/清洗内核 + 未引用模块门禁 | - python/src/agentplay/_core/ingestion/coding_agent/claude_common.py<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/parsers/_claude_code_support.py<br>- python/src/agentplay/builder.py<br>- python/tests/test_claude_common.py<br>- python/tests/test_module_reachability.py | - GitHub Actions ci run 51333298004 -> success (ubuntu + windows)<br>- local: claude_common/reachability/builder/parser tests -> 249 passed; ruff -> All checks passed |
| REF-5 | P3 | done | 拆分巨型文件：提取 shell 分析与 Claude 读取器 | - python/src/agentplay/_builder_shell.py (439 lines, extracted from _builder_rules.py)<br>- python/src/agentplay/_builder_claude.py (535 lines, extracted from builder.py)<br>- python/src/agentplay/_builder_rules.py (1620 -> 1206 lines)<br>- python/src/agentplay/builder.py (1506 -> 1000 lines)<br>- docs/layout.md | - GitHub Actions ci run 51333298004 -> success (ubuntu + windows)<br>- local: builder/robustness/parser tests -> 285 passed, 1 skipped; reachability/claude tests -> 145 passed, 1 skipped; ruff -> All checks passed |
| REF-6 | P3 | done | 按职责边界拆分 _builder_rules 输出域并补齐跨源 CORS 真实浏览器 E2E | - python/src/agentplay/_builder_outputs.py (510 lines, output intents/confirmation/outcome/signals from _builder_rules.py)<br>- python/src/agentplay/_builder_rules.py (1206 -> 714 lines)<br>- python/src/agentplay/builder.py<br>- viewer/e2e/smoke.mjs (crossOriginScenario: static viewer origin -> agentplay server origin; GET + preflighted JSON POST)<br>- docs/layout.md | - GitHub Actions ci run 51355376788 -> success (ubuntu 含真实 Chromium E2E 跨源场景，windows 通过)<br>- local: builder/output/robustness/reachability tests -> 206 passed, 1 skipped; node --check viewer/e2e/smoke.mjs -> exit 0; ruff -> All checks passed |
| REF-7 | P3 | done | 按职责边界从 _local_support 拆出 per-agent head 扫描模块 | - python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_head_scan.py (697 lines: per-agent head detection/cwd/branch/session-id/count)<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/_local_support.py (1380 -> 698 lines: index/manifest/slug/subagent bookkeeping)<br>- python/src/agentplay/_core/ingestion/coding_agent/_sources/local/source.py<br>- python/tests/core/test_head_scan_robustness.py<br>- docs/layout.md | - GitHub Actions ci run 51359137997 -> success (ubuntu + windows)<br>- local: head_scan/local_source/parser_robustness/local_tool/reachability tests -> 204 passed; ruff -> All checks passed |
| REF-8 | P3 | done | 按职责边界从 MapBuilder.finish 拆出地图文档聚合辅助 | - python/src/agentplay/_builder_document.py (159 lines: number_events/prune_created_prs/summarize_agents/resolve_prs/aggregate_totals)<br>- python/src/agentplay/builder.py (MapBuilder.finish 降为编排，文件 1000 -> 919 行)<br>- docs/layout.md | - GitHub Actions ci run 51370882751 -> success (ubuntu + windows)<br>- local: builder/stage2/PR outcome/robustness/launch/reachability tests -> 206 passed, 1 skipped; ruff -> All checks passed |

## 关键决策

- `D-001` (2026-12-23T18:25:23+08:00) **采用“磁盘台账 + 强制脚本门禁”实现无限上下文；先评估可行性，再按局部可验证缺陷分批修复。** — 当前仓库有既有审计报告但无项目级上下文机制；用户要求每个节点回顾策略并更新台账，必须结构化、可自动校验。
- `D-002` (2026-12-23T18:25:23+08:00) **本批优先修复可局部验证的崩溃、输入校验、跨平台、并发、性能与可访问性缺陷；大范围重构延期并写入台账。** — session_pure 删除、materialize 私有再导出清理、parser helper 合并与巨型文件拆分涉及公共/测试契约且回归面大，不适合与缺陷修复混批。
- `D-003` (2026-12-23T18:25:23+08:00) **保留 ?server= 跨源模式并实现仅限受信 Origin 的 CORS/OPTIONS，而不是删除已文档化的能力。** — 服务端已有 _allowed_origin 与 Host/loopback 校验，补齐预检与响应头即可恢复文档承诺且不扩大信任边界。
- `D-004` (2026-12-23T19:40:00+08:00) **把偶发的 test_store_processes 失败视为真实 Store.index 并发竞态并修复，而非忽略。** — 定位到读盘后再取磁盘戳的 TOCTOU：并发首次写入会被误记为本地空索引的基线戳，导致 save_index 跳过 merge。提前捕获 read_stamp 后 5/5 并发用例与全量 pytest 通过。
- `D-005` (2026-12-23T21:40:00+08:00) **REF-2 采用“共享清洗/解码内核 + 未引用模块门禁”而非把 builder map 流水线整体并入 span parser。** — 两套输出语义不同（map 需要逐请求 llm/子代理/hook/PR 事件，span parser 输出聚合 span）；共享 claude_common 并按 #15 建议加可达性测试，可消除漂移且回归风险可控。本轮全部节点通过 GitHub Actions ubuntu/windows 验证。
- `D-006` (2026-12-23T22:05:00+08:00) **不以 500 行/50 行审计启发式作为项目规则或门禁；R-005 改为按职责边界与变化原因描述的结构重构候选。** — 仓库 ruff/CI/文档无行数限制；高内聚松耦合与封装易变性取决于职责和变化原因而非行数。保留真实结构候选（LocalSource 多职责、_local_support 关注点混杂、_builder_rules 多领域、MapBuilder.finish 编排过长），触发式治理而非硬性拆分。
- `D-007` (2026-12-24T00:10:00+08:00) **收尾验收：R-001/R-002 按已落地机制与 CI 验证关闭，R-005 作为已接受的结构债务按触发条件关闭；不再保留 open 风险。** — 24/24 任务 done，context_gate --final 通过，多轮 GHA ubuntu/windows（含真实浏览器 E2E）全绿；剩余均为流程常驻监控或可选重构触发项，不阻塞交付。

## 风险与待确认

- `R-001` [closed] 长任务上下文漂移或压缩丢失判断。 — 缓解：已由磁盘台账 + 强制 checkpoint + context_gate check --final（Makefile/CI）缓解；CP-000..CP-022 全部落盘，收尾验收时无 pending/in_progress、任务全终态。残余属于按策略执行的流程纪律。
- `R-002` [closed] 修改解析/索引核心路径可能引入回归。 — 缓解：每批缺陷均补回归测试并运行 ruff + 目标测试 + 全量 pytest/vitest/tsc/benchmark/check_clean；最终交付由 GitHub Actions ubuntu/windows 全绿验证（含跨源 E2E）。
- `R-003` [closed] 跨源 CORS 的浏览器行为未在本机 E2E 中直接验证。 — 缓解：已在 viewer/e2e/smoke.mjs 增加真实 Chromium 跨源场景（静态 viewer 源 -> agentplay server 源，覆盖 GET 与 JSON POST 的 OPTIONS 预检/ACAO），由 GitHub Actions ubuntu E2E 执行并通过（run 51355376788）。
- `R-004` [closed] 既有 test_store_processes 并发保存测试在组合运行中出现过一次偶发失败，随后单测 3/3 通过。 — 缓解：已定位并修复 Store.index 读盘/取戳 TOCTOU（PY-8）；5 次并发压测 + 全量 pytest 通过。
- `R-005` [closed] 已接受的结构性技术债（不按行数判定）：LocalSource 仍混合 per-agent 索引、索引组装与 span 解析分发，后续新增 agent 或改动索引协议时会放大改动面。 — 缓解：作为触发式后续重构候选关闭：仅在修改 LocalSource 索引或新增 agent 格式时按职责边界拆分，不作为当前发布门禁；REF-5/6/7/8 已拆出 shell/Claude/输出/head 扫描/文档聚合边界。

## 验证记录

- 2026-12-23T18:15:00+08:00 `python pytest -q -p no:cacheprovider` → 1171 passed, 1 skipped（基线，整治前）
- 2026-12-23T18:15:00+08:00 `cd viewer && ./node_modules/.bin/vitest run` → 50 files / 483 tests passed（基线，整治前）
- 2026-12-23T18:15:00+08:00 `python -m ruff check src tests && tsc -b --noEmit` → ruff clean；tsc exit 0
- 2026-12-23T19:21:05+08:00 `cd viewer && ./node_modules/.bin/vitest run && ./node_modules/.bin/tsc -b --noEmit` → 50 test files / 485 tests passed；tsc exit 0
- 2026-12-23T19:42:00+08:00 `cd python && pytest -q -p no:cacheprovider && ruff check src tests` → 1195 passed, 1 skipped；ruff All checks passed
- 2026-12-23T19:42:00+08:00 `python scripts/benchmark.py --check && python scripts/check_clean.py --strict` → benchmark gate ok（claude 0.295s <= 3.600s，codex 0.254s <= 4.502s）；check_clean clean
- 2026-12-23T20:25:00+08:00 `gh run view 51324328744 (batch 1 commit 32d22cf)` → GitHub Actions ci success：lint + test + build (ubuntu)、lint + test (windows) 均通过
- 2026-12-23T20:50:00+08:00 `gh run view 51325989384 (REF-1 commit c53792a)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-23T21:10:00+08:00 `gh run view 51328529907 (REF-3 commit a1fc4fe)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-23T21:32:00+08:00 `gh run view 51330169954 (REF-4 commit 4ad7abb)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-23T21:40:00+08:00 `gh run view 51333298004 (REF-2 + REF-5 commit 45c438f)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-23T22:50:00+08:00 `gh run view 51355376788 (REF-6 commit 4d7ef23)` → GitHub Actions ci success：ubuntu（含真实 Chromium 跨源 CORS E2E）+ windows 均通过
- 2026-12-23T23:15:00+08:00 `gh run view 51359137997 (REF-7 commit e06af76)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-23T23:45:00+08:00 `gh run view 51370882751 (REF-8 commit 254b9f8)` → GitHub Actions ci success：ubuntu + windows 均通过
- 2026-12-24T00:10:00+08:00 `gh run view 51371722375 + 本轮全部代码/台账提交的 GitHub Actions 运行` → ubuntu + windows 均 success（含真实 Chromium 跨源 CORS E2E）；收尾台账由本轮提交 CI 再次验证

## Checkpoint 历史

### CP-000 · 2026-12-23T18:27:06+08:00 · 建立无限上下文机制与台账门禁

- 阶段：`T0-context-mechanism`
- 上下文策略回顾：首个节点：磁盘台账+脚本门禁已落盘；后续每个任务批次完成即检查点，按可行性分批推进并延期高风险大重构。

### CP-001 · 2026-12-23T18:27:43+08:00 · 机制建成并接入 make check/CI；开始缺陷修复

- 阶段：`T1-python-robustness`
- 上下文策略回顾：上下文策略通过：台账+门禁已落盘并接入 make check/CI。下一节点 PY-1 局部修复头部 JSON 崩溃，改动范围可控，保持逐批测试。

### CP-002 · 2026-12-23T18:29:32+08:00 · PY-1 头部非对象 JSON 崩溃修复并测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：距离上次 checkpoint 仅一个任务，策略仍适用；台账准确记录证据与测试，下一步 PY-2 导入校验/Store 非对象 map。

### CP-003 · 2026-12-23T18:31:29+08:00 · PY-2 导入校验与 Store 非对象 map 修复并测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：当前策略仍适用；新增测试覆盖导入错误与部分成功保存，下一步 PY-3 Claude builder 字段类型护栏。

### CP-004 · 2026-12-23T18:35:21+08:00 · PY-3 Claude builder 字段类型护栏修复并测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：策略仍适用：改动集中在 builder/规则层，新增模糊类型测试通过；下一步 PY-4 索引字段类型与扫描文件竞态。

### CP-005 · 2026-12-23T18:39:52+08:00 · PY-4 索引字段类型与文件竞态修复，测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：策略仍适用；记录了一个待复核的既有并发测试偶发失败（R-004 待记录），继续 PY-5 四个独立局部缺陷。

### CP-006 · 2026-12-23T18:44:40+08:00 · PY-5 四个跨平台/健壮性缺陷修复并测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：策略仍适用；PY-5 测试 84 passed。下一节点 PY-6 服务端 trailer 上限与受控 CORS/OPTIONS，涉及网络协议需补 handler 单测。

### CP-007 · 2026-12-23T18:50:17+08:00 · PY-6 server trailer 上限与受控 CORS/OPTIONS 修复并测试通过

- 阶段：`T1-python-robustness`
- 上下文策略回顾：策略仍适用；协议测试覆盖 204/403/GET/POST 含 CORS，下一节点 PY-7 SQLite N+1 批量化，风险较低但需保持顺序测试。

### CP-008 · 2026-12-23T18:56:06+08:00 · PY-7 SQLite N+1 批量化完成并测试通过

- 阶段：`T2-viewer`
- 上下文策略回顾：Python 侧 PY-1..PY-7 完成；策略仍适用。接下来进入 View 批次，先做 VIEW-1 playback/FeedCard 状态修复。

### CP-009 · 2026-12-23T19:01:22+08:00 · VIEW-1/VIEW-2 播放状态同步与键盘可访问性修复

- 阶段：`T2-viewer`
- 上下文策略回顾：策略仍适用；viewer 播放/面板单测通过，下一步 VIEW-3 热路径单遍化与 deriveLensDoc PR seq，需补前后端无关的纯函数测试。

### CP-010 · 2026-12-23T19:05:19+08:00 · VIEW-3 viewer 热路径与 PR seq 修复并测试通过

- 阶段：`T2-viewer`
- 上下文策略回顾：策略仍适用；核心模型/布局/Explorer 183 测试通过。下一步 VIEW-4 小型脏代码清理与可测性，随后脚本与 Python 性能收尾。

### CP-011 · 2026-12-23T19:10:50+08:00 · VIEW-4 viewer 小型脏代码清理并测试/类型检查通过

- 阶段：`T3-scripts-perf`
- 上下文策略回顾：Viewer 批次 VIEW-1..4 完成且 tsc/目标测试通过；策略仍适用。下一步 SCRIPT-1/PERF-1，然后全量测试与文档收尾。

### CP-012 · 2026-12-23T19:18:24+08:00 · SCRIPT-1/PERF-1 脚本硬化与 Python 低效点优化完成

- 阶段：`T4-validation`
- 上下文策略回顾：策略仍适用；所有计划内实现任务均已完成，进入全量验证与收尾阶段。需要确认 R-004 并发测试、全量 pytest/vitest/coverage、make check 门禁。

### CP-013 · 2026-12-23T19:33:47+08:00 · 全部节点完成并通过全量验证，台账收口

- 阶段：`T4-validation`
- 上下文策略回顾：全量 Python 1195 passed、Viewer 485 passed、ruff/tsc/benchmark/check_clean 全绿；补齐 PY-8 并发竞态与 R-004 关闭。策略继续有效：后续如进入大重构批次，先读台账 DEFER-1/D-002 再创建新任务并重新评估。

### CP-014 · 2026-12-23T19:34:57+08:00 · 最终门禁收口：脚本 lint 与 clean guard 通过

- 阶段：`T4-validation`
- 上下文策略回顾：收尾复验完成：Python 1195 passed/1 skipped、Viewer 485 passed、ruff/tsc/benchmark/check_clean 通过，context_gate 脚本 lint 通过且 check --final PASS；无需修改范围，DEFER-1 留待独立重构批次。

### CP-015 · 2026-12-23T20:08:21+08:00 · REF-1 删除测试专用 session_pure 模块（GHA 通过）并推进 REF-3 parser helper 去重

- 阶段：`T5-refactor`
- 上下文策略回顾：策略仍适用：逐项拆分 DEFER-1，每项推送后以 GitHub Actions 结果为准再更新台账与 checkpoint；REF-1 已由 CI 51325989384 验证通过，REF-3 本地定向测试通过待下一轮 CI 验证。

### CP-016 · 2026-12-23T20:16:56+08:00 · REF-3 parser helper 去重（GHA 通过）并推进 REF-4 materialize 清理

- 阶段：`T5-refactor`
- 上下文策略回顾：策略仍适用：REF-3 已由 CI 51328529907 验证通过；REF-4 已移除 materialize 门面的私有再导出与 _hook 动态查找，测试改为直连子模块并本地通过 109 项，待下一轮 GitHub Actions 验证。

### CP-017 · 2026-12-23T20:33:03+08:00 · REF-4 materialize 清理通过 GHA；推进 REF-2 共享 Claude 内核与 REF-5 巨型文件拆分

- 阶段：`T5-refactor`
- 上下文策略回顾：策略仍适用：REF-4 由 CI 51330169954 验证通过。REF-2 采用共享清洗/解码内核加未引用模块门禁（完整 pipeline 合并会丢失 builder 特性，见 ledger 说明）；REF-5 已完成 shell 分析与 Claude 读取器提取。待本轮 GitHub Actions 验证后更新 REF-2/REF-5/DEFER-1。

### CP-018 · 2026-12-23T20:37:42+08:00 · DEFER-1 全部子项完成：REF-1..REF-5 均由 GitHub Actions 验证通过

- 阶段：`T5-refactor`
- 上下文策略回顾：收尾回顾：DEFER-1 五项子任务均已完成并在 GHA ubuntu/windows 验证；台账无 pending/in_progress，剩余大文件度量债务记录为 R-005 open。后续若继续治理可按 R-005 拆分 source.py/_local_support.py/_builder_rules.py，不影响当前功能与门禁。

### CP-019 · 2026-12-23T22:17:34+08:00 · 台账修正：R-005 不以行数判定，改为按职责边界的结构重构候选

- 阶段：`T5-refactor`
- 上下文策略回顾：策略回顾：用户指出 500 行拆分为审计启发式而非项目规定。已核实仓库 ruff/CI 无行数门禁；R-005 重写为结构候选（LocalSource 多职责、_local_support 混杂、_builder_rules 多领域、MapBuilder.finish 编排），并记录 D-006。下一步推进 R-003 真实浏览器跨源 CORS E2E 验证与 R-005 结构候选。

### CP-020 · 2026-12-23T22:29:00+08:00 · REF-6 输出域拆分 + 跨源 CORS 真实浏览器 E2E 通过 GHA，关闭 R-003

- 阶段：`T5-refactor`
- 上下文策略回顾：策略仍适用：R-005 已按结构职责重写并推进 _builder_rules 输出域拆分（REF-6）；R-003 通过真实 Chromium 跨源 E2E 验证并由 CI 51355376788 关闭。剩余 open 为 R-001/R-002 流程监控项与 R-005 结构候选（LocalSource/_local_support/MapBuilder.finish）。

### CP-021 · 2026-12-23T22:45:53+08:00 · REF-7 拆出 _head_scan 通过 GHA；R-005 仅余 LocalSource 与 MapBuilder.finish

- 阶段：`T5-refactor`
- 上下文策略回顾：验收回顾：先评估剩余台账——任务 22/22 done、R-001/R-002 为流程监控项、R-003 已由真实跨源 E2E 关闭；本轮推进 R-005 结构候选中边界最清晰的 head 扫描拆分（REF-7），由 CI 51359137997 验证 ubuntu/windows 通过。剩余 R-005 候选（LocalSource per-agent 索引/解析分发、MapBuilder.finish 编排）风险更高，保持触发式治理。

### CP-022 · 2026-12-23T23:40:11+08:00 · REF-8 拆出 _builder_document 通过 GHA；R-005 仅余 LocalSource 索引/解析分发

- 阶段：`T5-refactor`
- 上下文策略回顾：继续推进 R-005：MapBuilder.finish 的纯聚合/组装辅助已按职责拆入 _builder_document（REF-8），GHA 51370882751 验证通过。剩余仅 LocalSource 的 per-agent 索引与解析分发候选，耦合与回归面最大，保持触发式治理。

### CP-023 · 2026-12-24T08:28:05+08:00 · 收尾验收：关闭 R-001/R-002/R-005，台账 0 open 风险、24/24 任务 done

- 阶段：`T6-handoff`
- 上下文策略回顾：收尾评估完成：任务 24/24 done；R-001 由台账+checkpoint 门禁缓解关闭，R-002 由回归测试+全量 CI 全绿关闭，R-005 作为已接受结构债务（LocalSource 索引/解析分发为触发式后续候选）关闭。context_gate check --final 通过，等待本轮提交 GHA 最终验证。
