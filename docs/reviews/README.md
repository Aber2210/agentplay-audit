# 审查报告归档索引（reviews）

本目录归档对项目架构、产品与契约/安全/性能的独立审查报告。阅读顺序建议：

1. **先读协调者综合评估（裁决基准）**：[../architecture-and-beta-review.md](../architecture-and-beta-review.md)
   - 包含功能地图是否达到设计目标、架构是否坍塌或溢出的定量结论、三个审查视角的交叉去重与独立复现对账、MVP 三档建议、核心流程断点、统一分级（公测阻断 / 上线测试前建议 / 后续迭代）的上线距离清单，以及**单独成章的外部事项**（代码签名/公证、PyPI 发布、隐私合规、域名与安全渠道、供应链配置等）。
   - 当本目录某份原始报告与综合评估的分级或个别段落结论不一致时，**以综合评估为准**（原始报告保持原文留痕，便于审计回溯）。

2. **三份并行 subagent 原始报告归档**（审查基线 HEAD `e8e1426`，其中产品代码与冻结提交 `9304cc95dee9cd66b35b60ff3afae9ccea52aff1` 完全一致）：

   | 归档文件 | 审查视角 | 重点覆盖 |
   |---|---|---|
   | [2026-12-product-manager-review.md](2026-12-product-manager-review.md) | 资深开发者工具产品经理 | 需求拆解、MVP 划定、核心用户流程 A/B/C、分享与深链闭环、用户宣传与实现差距、上线测试分级 backlog、外部发布/合规事项 |
   | [2026-12-architecture-review.md](2026-12-architecture-review.md) | 资深 Python/TS 架构与开发专家 | 分层依赖、模块循环与私有符号跨用、Claude 双路径 builder、巨型模块职责、新增 agent 扩展断点、增量指纹与缓存生命周期、索引规模与打包/CI |
   | [2026-12-contract-security-perf-review.md](2026-12-contract-security-perf-review.md) | 数据契约、接口、安全与性能专家 | JSON Schema / zod / `format.md` 三方一致性、11 个差分例外、CLI/HTTP 契约、XSS 与脱敏边界、本地服务门禁、SQL 参数化、3000→20000 事件缩放与冷/热构建开销 |

## 与仓库其它审查/上下文资料的关系

- **前序代码整治与双检（T01–T13）**：整改任务证据、验证命令与 checkpoint 记录在 [../context/LEDGER.md](../context/LEDGER.md)（机器可读源为同目录 `LEDGER.json`），上下文恢复规则见 [../../AGENTS.md](../../AGENTS.md) 与 [../context/STRATEGY.md](../context/STRATEGY.md)。
- **本机阶段一/二审查台账与证据目录**（`.audit/`、`_tpir/`）：均为 `.gitignore` 忽略的本地审查证据目录，不是任务状态来源，也不会随 git 提交分发。本次 subagent 原始脚本与大量临时沙箱目录位于 `.remediation-work/`（gitignored），其中的正式报告内容已全部归档到本目录（tracked），因此临时工作目录可以在清理阶段安全删除而不丢失审查结论。
- 本目录所有文件均通过仓库 `scripts/check_clean.py --strict` 隐私与工单样式检查。
