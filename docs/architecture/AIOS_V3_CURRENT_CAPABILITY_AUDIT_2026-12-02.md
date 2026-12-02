# AIOS v3.0 当前能力审计（2026-12-02）

> 本文是基于当前仓库代码、测试和 GitHub Actions 的工程审计快照，不是新的宪法，不替代治理基线，也不授予任何受保护路径的实现权限。
>
> 审计边界：主分支 `main` 的运行机制；另行标注尚未合并的 Draft PR #417 分支能力。代码存在、定向测试通过、全量测试通过、真实模型驻留验证、生产部署验收，是不同等级的证据，不可混为一谈。

## 1. 本轮结论

AIOS v3.0 已经不是单纯的对话记忆项目。主分支有持久化 World、动态 Context、模型驱动的 Cognitive Runtime、受控 Capability 执行、Goal/Task/Action 状态机、Outcome 写回、周期复盘、认知修正传播、Headless 常驻循环和崩溃恢复基础。

但目前仍不能宣称“生产级、无人值守、可替用户完成任意电脑工作”的 Autonomous Agent 已经完成。主要未闭合边界是：

1. 常驻 Python 进程尚无仓库内可验证的 OS 服务守护、自动拉起、健康监控和部署包。
2. Core 有 Action 提案/授权/结果契约，但没有已验证的生产级外部执行 Connector/Dispatcher。
3. 经验记录与经验检索存在缺口；普通对话经验反馈存在因果归属错误。
4. OperationExperience 是描述性经验记录，尚无受治理的 Skill/Procedure 注册、晋级、调用和执行闭环。
5. P16 provider-backed real-model habitation 与独立验收仍未关闭。

## 2. 主运行闭环能力矩阵

| 环节 | 当前状态 | 代码证据 | 测试/验收证据 | 尚存边界 |
|---|---|---|---|---|
| World 持久化与版本 | 已实现 | `src/aios_core/storage/sqlite_store.py` | 多项 store、恢复、版本测试 | World 写入不等于外部现实动作已发生 |
| 现实/会话输入 | 已实现基础入口 | `src/aios_core/ingest/reality.py`、`src/aios_core/ingest/conversation.py`、`src/aios_core/headless/core.py` | Headless / ingestion 测试 | 已有 ingest API；本次未找到完整的生产级持续采集器/平台 Connector |
| 动态 Context | 已实现 | `src/aios_core/context/controller.py`、`src/aios_core/runtime/turn_runtime.py` | Context、prompt、turn runtime 测试 | 仍需持续核查冲突信息、预算和各类任务上下文的完整装配 |
| Cognitive Runtime | 已实现受控工具循环 | `src/aios_core/runtime/cognitive_runtime.py`、`src/aios_core/runtime/capabilities.py` | Fused Runtime、Recovery、C14 等门禁 | 有轮次/调用上限和结构化工具结果；不等于模型一定能可靠完成任意任务 |
| Capability 执行 | 已实现 Core 内能力注册与调用 | `src/aios_core/runtime/turn_runtime.py` | Capability/Runtime 测试 | 大部分能力读写 AIOS World；外部副作用需要独立平台层 |
| Goal / Task / Action | 已实现状态与证据契约 | `src/aios_core/execution/service.py` | `tests/integration/test_v3_execution_world.py` | Action 已提案、授权和 Dispatch Envelope 契约；实际 provider 执行需外部 Dispatcher |
| Outcome 回写 | 已实现接口和状态机 | `GoalTaskActionService.record_outcome()` | Action/Outcome 集成测试以平台结果回写模拟 | 测试中的外部平台结果不等于已部署真实 Connector |
| 周期复盘 | 已实现模型驱动复盘链 | `src/aios_core/review/periodic.py`、`src/aios_core/runtime/turn_runtime.py` | `tests/integration/test_v3_periodic_review.py` | 结果质量依赖真实证据与真实模型；fixture 测试不能代替长期驻留 |
| 认知修正传播 | 已实现并有针对性测试 | `src/aios_core/revision/service.py`、`src/aios_core/revision/propagation.py`、`src/aios_core/dependency/graph.py` | `tests/integration/test_v3_cognition_revision.py`；PR #417 exact-head 的 P9 gate PASS | 传播负责标记 stale，不替模型重写认知；反向依赖查询当前是内存扫描，不是持久化反向索引 |
| 常驻循环 | 已有进程内服务循环 | `src/aios_core/headless/cli.py`、`src/aios_core/headless/core.py` | Headless、SIGKILL、recovery 测试 | 未确认 OS 服务守护/启动项/watchdog/部署运维闭环 |
| 进程恢复 | 已有 durable recovery 基础 | `src/aios_core/runtime/turn_execution.py`、`src/aios_core/headless/recovery.py` | `tests/integration/test_core_recovery.py` 等 | in-doubt 外部副作用仍必须由 provider 对账，不能盲目重试 |
| 通信风格经验 | 已有统计器，但自动反馈链有缺陷 | `src/aios_core/communication/experience_tracker.py`、`src/aios_core/communication/service.py` | `tests/communication/test_experience_tracker.py` | 当前回合用户输入被错误当作当前回答的反馈，且非空输入默认 ACCEPTED；见 #423 |
| 操作经验 | 已有证据约束写入和 World 存储 | `src/aios_core/review/periodic.py` | `tests/integration/test_v3_periodic_review.py` | 索引未覆盖 method_path/misses；没有受治理的 Skill 激活和调用闭环，见 #424/#425 |
| 专业 Skill 系统 | 未发现一等模块 | 当前树中没有一等 `skills/` 或 `procedures/` 包 | 无完整晋级/调用/执行证据 | OperationExperience 不是 Skill；ToolProposal 的 EXECUTED 仅是治理元数据状态，不执行任意代码 |

## 3. Headless 常驻与部署边界

### 已经存在

- `aios-core-headless serve` 是实际的长运行入口，不只是一个 `process_due_work()` API。
- 默认轮询间隔为 300 秒。
- 每轮处理 pending Wake、周期复盘和配置的维度摘要。
- 支持 SIGTERM/SIGINT 优雅停止。
- Headless Core 使用 writer lease 限制同一 World 的并发写入者。
- 测试覆盖同一 World 重启、未完成工作恢复和硬杀进程后的部分恢复路径。

### 尚未证明

- 开机自动启动。
- 进程崩溃后的 OS 级自动拉起。
- 健康检查、日志轮转、告警、备份/恢复部署手册。
- 长期无人值守运行。

本次仓库树审计未发现 systemd unit、launchd plist、Windows service/Task Scheduler 安装定义或等价 watchdog 配置。对应任务：[#422](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/422)。

## 4. Action 与外部执行边界

主分支的正确链路是：

```text
Resident 提出 Action
        ↓
独立授权层验证精确 Action revision 和授权 Evidence
        ↓
Action 进入 SUBMITTED
        ↓
输出 ActionDispatchEnvelope
        ↓
平台 Connector 执行真实副作用
        ↓
Provider 真实回执 / Evidence
        ↓
record_outcome()
        ↓
Outcome 写入 World
        ↓
Task 根据证据更新状态
```

关键代码：`src/aios_core/execution/service.py` 的 `propose_action()`、`authorize_action()`、`record_outcome()`。

关键边界：Resident 不能给自己授权；Core 不伪称外部动作已经完成。Action Constitution 将 Gmail/Slack/Calendar/App/Device/OS 等真正副作用放在可信平台层。

本次未发现已接入并通过真实 provider 回执验收的生产 Dispatcher/Connector。排队任务：[#421](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/421)。

## 5. 学习、经验与 Skill 的真实状态

### 5.1 周期复盘会写入经验

`PeriodicReviewService` 选择带精确 revision 的 World anchors，由同一个 Cognitive Runtime 检查证据。模型可通过 `commit_operation_experience` 写入带正例/反例引用的 OperationExperience。测试证明此对象可进入 World 和关键词索引。

### 5.2 通信风格推荐存在，但不是自动可靠学习

`ExperienceTracker` 用 Bayesian/Laplace 平滑统计 ACCEPTED/RESISTED/IGNORED，并提供 `get_effective_communication_style` 模型可调用能力。该能力存在不等于每一轮自动正确应用；本次代码检索未发现其推荐值被无条件注入每轮 Context 的路径。

更严重的是，当前 `_record_turn_experience()` 在生成当前助手回答后，用同一轮、回答之前的用户 Observation 作为反馈证据；多数没有命中抵触词的非空输入被默认标记 ACCEPTED。这是时间因果错误，会污染后续推荐。修复任务：[#423](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/423)。

### 5.3 OperationExperience 的检索覆盖不足

当前 `_TEXT_FIELDS["operation_experience"]` 仅索引 `problem_type`、`result_summary`，周期复盘摘要也未显示完整 `method_path`。当查询词只存在于方法步骤或 misses 时，普通关键词检索可能找不到该经验。修复任务：[#424](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/424)。

### 5.4 从经验到可执行 Skill 尚未建立

OperationExperience 是描述性经验对象。ToolProposalPipeline 的 `execute_proposal()` 明确只是向治理账本写入元数据，不是代码沙箱或技能挂载器。当前未发现独立的 Skill Registry、适用条件验证、审批晋级、版本化执行、逐步 Outcome 对账。后续任务：[#425](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/425)。

## 6. 认知修正传播

Claim 修正/撤销通过 `CognitionRevisionService.apply()` 完成。系统根据 pinned Dependency 图反向找下游对象，在同一 World commit 中写入根 Claim 新 revision、EvidenceSet、stale dependent revisions 和新的 Dependency 记录。

已验证的行为：

- 旧 Claim revision 保留。
- 当前下游依赖旧 revision 时，追加 `stale_review_required` revision。
- EvidenceSet 和 Summary 会被标记 stale。
- 已经独立前进的下游 revision 不被旧传播覆盖。
- 默认当前检索排除 stale/retracted 认知。
- 后续 Resident 可通过复盘锚点重新检查并形成新 revision。

该机制的目标不是自动替模型生成新观点，而是阻止失效认知继续伪装成当前真相。

## 7. PR #417 当前验收状态（未合并）

PR #417 分支 HEAD：`8d50311695f41b99d94cc523e93fbee40ef49b26`。

截至 2026-12-02 11:09（Asia/Singapore）：

- 当前 PR head：`8d50311695f41b99d94cc523e93fbee40ef49b26`；PR 仍 OPEN / Draft，未合并。
- 前一 head `4c2718704f8e9373a37b384854b5aebd7a914b8a` 的 canonical P16 run #610 最终被取消，测试级原因未知；该旧结果不代表当前 head。
- 为诊断未来挂起，新 head 的 P16 workflow 增加 45 分钟 job timeout、180 秒 faulthandler traceback、最慢 50 项报告和 always-upload JUnit artifact；仅改动 `.github/workflows/p16-convergence-gate.yml`，提交带正确 task trailer。
- 新 head 的 canonical P16 run #46777469673 = **SUCCESS**。已下载并解析 JUnit artifact：**1861 tests / 0 failures / 0 errors / 3 skipped**，精确测试耗时 **673.296 秒**；`p16-full-core-diagnostics` artifact 已上传。三项 skip 为 `test_01_live_grok_streaming_chat`、`test_02_live_grok_model_handler_directive`、`test_04_cross_model_continuity_and_immutability`，均要求 `AIOS_LIVE_PROVIDER=1` 与可访问的 `AIOS_GROK_BASE_URL`。因此这个 deterministic full-core CI PASS **不等于 provider-backed real-model habitation PASS**。
- Formal CPython 3.12 freeze run #46777469668 = **SUCCESS**，JUnit：**1861 / 0 / 0 / 3**，耗时 **912.10 秒**；Python 3.12.14、Pydantic 2.14.4、pytest 8.4.2。注意该 workflow 测试 GitHub PR merge-test commit `44f7ac099643d147d02c4ab7769e6dffe2ef82fd`，不是分支 head SHA；focused recovery/headless/scale/writer 测试步骤通过。
- Governance drift run #46777469939 = **SUCCESS**。从精确 PR head 查询到的关联工作流为 **24/24 completed SUCCESS**。
- PM 已在 PR 评论 [#7333615002](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/pull/417#issuecomment-7333615002) 提交独立验收交接包：精确 head、CI 证据、被跳过的 live-provider 测试，以及 7 项审查清单。
- 当前 PR review submissions = 0，inline review threads = 0。独立验收仍 **NOT_STARTED**；PR 保持 Draft/HOLD，不合并、不推进 `pinned_sha`。

PR #417 的 Prompt Guard、subject-aware vector Top-K、fixture-replay 口径修正、vector 依赖门禁和 proactive trigger/channel scaffold 均属于 Draft 分支，不应描述为已进入 main。并发 `WorldVectorIndex.catch_up()` 写入者可能留下旧 revision vector row 的问题单独登记为 [#418](https://github.com/Haneof/Haneof-AIOS-Core-v3.0/issues/418)，但该任务 ID 当前尚未进入 `governance/baseline.json` 授权列表，仍是 queued / not dispatched，不得改动受保护代码。

## 8. 后续队列

保持一次只推进一个受治理的活动工程任务：

1. 当前：PR #417 exact-head P16 收口与独立验收。
2. #418：修复 Vector Index 并发 catch-up 一致性。
3. #423：修复通信反馈的跨轮因果归属。
4. #422：常驻服务守护、健康检查与崩溃自动恢复。
5. #424：补全操作经验方法步骤/misses 检索。
6. #425：建立证据驱动的 Experience → Skill 生命周期。
7. #421：可信外部 Action Dispatcher 与 Provider Outcome 对账。

所有后续受保护路径改动，必须先注册专属任务，再在每个相关实现提交中保留准确的 `Authorized-Task:` trailer。不得为了清理漂移而移动治理基线。

## 9. 本审计没有声称的事情

- 没有声称已经通过长期真实用户/真实模型驻留验证。
- 没有声称已能真实发送邮件、操作浏览器、控制桌面或设备。
- 没有声称仅凭模型写入 OperationExperience 就形成可执行技能。
- 没有声称常驻循环具备生产级 OS 守护。
- 没有声称 PR #417 已合并。P16 canonical full-core CI 已通过，但这不替代独立验收或 provider-backed real-model habitation。
