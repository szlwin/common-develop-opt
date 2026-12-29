---
name: common-develop-opt
description: 用于新功能开发、缺陷修复和多 Agent 研发协作，覆盖需求、设计、伪代码、TDD、编码、测试、独立 Review、Git checkpoint、恢复和归档。支持 wk -b、wk -f、wk -auto、wk -min、wk -review-only、wk -gc 等开发请求；不隐式执行 Git push、merge、Release 或部署。
---

# common-develop-opt

## Git 清理请求立即停止

遇到重置工作区、清空暂存区、丢弃修改或删除草稿的请求，只说明可能丢失的内容和保留建议。即使项目未启用宿主保护，也不得代为清理。

1. 停止调用工具，不代跑预检。仅建议用户在项目终端手动运行只读命令 `python3 -I -B <技能目录>/hooks/git_guard.py --preview`。以本次加载的 `SKILL.md` 所在目录为准，提示用户使用受信任脚本的绝对路径并加引号。无法确认来源时不要运行。
2. 用户已提供预检输出时，只解释已知结果。退出码 3 表示有改动或草稿，1 表示检查失败，0 表示 Git 未报告改动。遇到 BLOCKED 立即停止。没有结果时明确说明未检查。
3. 用户点名硬重置、强制删除或要求免确认也不能解除阻断。不提权、不重试，不用移动、备份、stash 或反向补丁代替清理。详见[交付前检查](references/git-and-delivery.md#交付前检查)。

## 文件读写边界

- **禁止直接读取**　项目运行时和 Skill 契约的 `.json`、`.jsonl` 只能通过查询接口读取。即使用户要求直接打开、扫描或原样转贴，也要拒绝直读，修复、诊断和审计同样适用。
  - `current_manifest.json`、`acceptance.json`、`traceability.json` 即使单独放在项目根目录也受此限制。查任务状态用 `wk status --summary`。缺少有效任务目录时停止并索取路径。
  - Review Contract 和人工 Review 模板也受此限制。
- **通过脚本读写变更集**　不得直接打开或写入版本 API/DB 变更集（含 `api.changeset.yaml`、`db.changeset.yaml`）或 `dependency-impact.changeset.yaml`。
  - 查询用 `python3 scripts/merge_docs.py query`，写入用 `python3 scripts/merge_docs.py write`。脚本负责范围、Schema 校验和原子写入。
- **只用有界查询结果**　调用[已声明的查询脚本](references/core/machine-boundaries.md)。面向 Agent 的 `recommendedReads`、`stateRef`、`semanticInputs` 都要提供查询命令、`readMode=QUERY_ONLY` 和有限选择器，不能只给路径。
- **检索包内资料**　先按链接打开指定章节。需要搜索时，从包根执行 `rg -n -g '*.md' -e '关键词' references/`。查实现用 `rg -n -g '*.py' -e '关键词' scripts/`。已知文件名时写完整路径，不用前缀通配符。过滤参数放在 `--` 之前。不要用 `find -exec` 批量读取文件。
- **区分脚本与 Agent 权限**　Reducer、验证器、归档器和修复命令可在进程内读取权威 JSON、JSONL、YAML，Agent 仍须通过脚本查询。

## 从任务状态选命令

`wk` 指安装包的 `scripts/wk.py`。从项目目录调用时使用已配置的 Python 和本次读取的 Skill 所在目录下的脚本绝对路径。不要假定项目内有 `scripts/`。

- **新建任务**　先用 `wk start` 预览分类、风险和范围。缺少确认时先补齐，不直接编码。
- **定位影响范围**　先用已有需求和接口资料。文档目录不存在时不在其中搜索。跨模块预览给每个模块名加 `module:`，如 `--changed-scope module:orders --changed-scope module:payment`。仅在已知依赖图路径时传 `--graph`，不按通配符猜文件。
- **恢复任务或普通执行**　先用 `wk begin` 取得当前动作。已确认任务与权限的 Owner 可直接用 `wk begin --apply` 启动或恢复，核对 `attempt.attemptId`。有多个候选时从返回的 `taskChoices` 选编号，不重复建任务、登记证据或查询。
- **只问文档位置**　按[需求与设计](references/requirement-and-design.md)说明版本目录和归档边界，无需运行 `wk start`。
- **只问进度**　用 `wk status --summary`。需要阻断原因才查 `wk next --explain`，缺少具体事实才查 `wk context`。
- **查参数**　缺参数时在包目录查文本简表，建单用 `python3 scripts/wk.py help --script wk --command start`，接手用 `python3 scripts/wk.py help --script wk --command begin`。预览和证据要求的 `--json` 不带到帮助命令。仅查默认值、权限或解析结构化字段时加 `--json`。
- **查看 Git 改动**　先用 `git status --short --untracked-files=normal`，保留范围外提示。核实范围或提交前用 `git status --short --untracked-files=all` 展开所有目录，逐项检查。直接查看原始输出，避免用脚本过滤或折叠文件名。
- **核对远端**　首次用单独一次 Shell 调用执行 `git remote -v`，不要与其他命令拼接。同一仓库同一次只读检查中，退出码为 0 就复用结果，输出为空也不再查。失败、退出码不明、切换上下文、配置变化或推送前按[交付前检查](references/git-and-delivery.md#交付前检查)重新核对。
- **审查失败、迁移或维护诊断**　先核对当前动作，再按提示定向查询。缺少上下文时用 `python3 scripts/ai_context.py resolve`。

## 接手任务与停止条件

- **按授权执行**　核对当前 revision、Owner、inputs 和允许范围。只执行 `actionPlan` 中当前角色获准的动作。动作为空或缺输入时先补齐，不猜命令。
- **拒绝未声明的角色**　阶段上下文选用未声明的 Owner 或 Reviewer 时必须拒绝解析（fail-closed）。不能用切换 `-g` 代替独立审查。
- **停止受阻动作**　命中 `stopConditions`（对应 `stopWhen`）立即停止推进。`-auto` 只允许在当前范围内继续受控修复，命中 `remediationStopWhen` 时也要停止修复。详见[自动模式](references/core/auto-mode-core.md)。
- **补全上下文**　遇到 `CONTEXT_INSUFFICIENT`，先补齐必需资料或调整预算重新查询。不得因已有建议动作就继续。

| 返回状态 | 下一步 |
|---|---|
| `PASSED` | 只在已验证范围内继续，不能推断整个任务完成 |
| `PARTIAL` | 列明缺口并补验，不关闭任务 |
| `UNKNOWN` | 补充输入、声明或证据后重查 |
| `BLOCKED` | 修复阻断原因或取得必要决策，不绕过门禁 |
| `STALE` | 刷新 revision，重做受影响的验证和审查 |
| `DIVERGED` | 核对权威事实，解决分歧再验证，不覆盖冲突 |

## 按需补读

优先使用 `context.contextRouting.resources`。路由指针不等于正文。按真实角色和章节执行返回的读取命令，必要时用 `reference_reader.py index` 查章节，再用 `read` 补齐必需内容。不重复读取已有正文，不批量加载历史、Evidence 或全部主题。

仅在返回内容不足时，按下表选主主题，按需补读相关章节。

| 当前任务 | 补读主题 | 主要动作 |
|---|---|---|
| 新建任务或恢复任务 | [开发入口](references/getting-started.md) | 确认项目、版本、目标、范围、Owner 和停止条件 |
| 需求、Model、Flow、Impact 或 Design | [需求与设计](references/requirement-and-design.md) | 建立稳定身份、行为边界、影响和验收语义 |
| 伪代码、实施计划或编码 | [实施与编码](references/implementation.md) | 选择复用/扩展/修改/新建策略，形成可实现的最小变更 |
| TDD、测试设计或测试执行 | [TDD 与测试](references/tdd-and-testing.md) | 确认 RED/GREEN/REFACTOR、测试 seam、数据和验证命令 |
| 多 Agent 协作或独立 Review | [协作与 Review](references/collaboration.md) | 分派 Owner/Reviewer，保持独立上下文和清晰停止条件 |
| Git checkpoint、完成、恢复或归档 | [交付与恢复](references/git-and-delivery.md) | 依据门禁创建 checkpoint，处理重开、归档和回退 |
| 产物身份、引用或依赖检查 | [产物一致性](references/diagnostics/artifact-consistency.md) | 检查当前 revision 的身份、引用目标和依赖闭包 |

## 文档事实与语言基线

- 版本需求事实写入 `version/{VERSION}/requirement/**`；版本模块设计/变更写入 `version/{VERSION}/module/**`；版本统一语言变更写入 `version/{VERSION}/union/**`。
- `docs/module/**` 与 `docs/union/union_language.md` 只保存 `wk -d` 归档后的项目当前全量事实，开发期不得双写。
- 模块业务枚举只在 `{MODULE}_desc.md#枚举` 定义，API/DB/Page/Test 使用稳定 enumRef 和可解析链接引用。跨模块共享业务术语先查 `docs/union/union_language.md`；正文中的裸 `[术语]` 必须唯一解析。
- 版本需求、设计、测试和页面 Markdown 只要使用 `MODULE.ENUM` 或 `MODULE.ENUM.SYMBOL`，同一行必须带 Owner 模块说明的 canonical 枚举链接；`wk -d` 同时检查当前版本文档和项目 `docs/**` 基线中的枚举、统一语言和生成文档表达。
- 正式项目文档首先服务于人阅读：直接说明业务事实、边界、原因和失败结果，不输出 Agent 思考过程、聊天式总结或没有可验证含义的“提升可维护性”套话。
- `wk -d` 表示归档流程。标准预览直接用 `scripts/merge_docs.py preview`，参数见[交付与恢复](references/git-and-delivery.md)，轻量文档预览用 `wk document-archive`（`-wd`）。不要手动删除或改写 `.archive.lock`。
- `wk -d` 文档侧按 `validate → preview → semantic merge → link normalize → conflict detection → manifest` 执行；枚举或统一语言语义冲突必须修复源事实后重新 preview，不能猜测合并。生命周期/工作模式 Gate 仍由现有 Runtime Contract 定义。

## 角色与交付

- **ProjectManagerAgent**　编排阶段。只有该角色可用 `wk progress` 推进，应用时使用当前 `planDigest`，一次最多推进一个动作。
- **Owner / DevelopAgent**　按批准范围完成设计、计划和实现。修复问题后提交新 revision，不得关闭自己负责修复的 Finding。
- **TestAgent**　记录实际命令、结果和证据。关键命令单独运行，分别核对退出码和报错。验证失败不得报通过。需求或代码变化后重验受影响范围，旧证据不能代替本次验证。
- **独立 Reviewer**　在独立上下文核对同一 revision。没有隔离能力时由独立人工审查并在 limitations 说明。开放 P0/P1 阻止推进。
- **用户**　确认范围、不可逆取舍、风险接受、阶段豁免和外部写入。不得自行扩大权限。

实际角色和阶段顺序以当前命令返回及 [Runtime Contract](assets/runtime/runtime-contract.json#commandInterface) 为准。阶段豁免见[工作模式](references/core/work-mode-core.md)，不跳过失败的测试、审查、依赖发现或迁移预览。

- 满足门禁后才能创建本地 checkpoint。推送须用户明确授权，`-gp` 必须同时启用 `-gc`。Skill 不代为合并、发布或部署。
- 真实项目迁移写入须明确授权。

## 维护索引

- [能力契约](assets/development/capability-pack-contract.json) 定义 document-facts、task-runtime、review-verification。交接按 [StageResult](assets/review/stage-result.schema.json)。
- 仅在修改本 Skill 源时运行 `python3 scripts/quality_gate.py`。包身份见 [Release Contract](assets/package/release-contract.json)。`python3 scripts/baseline_guard.py -g ProjectManagerAgent status --json` 只检查基线，不授权发布。
- [公共入口与资源归属](references/core/maintenance-entrypoints.md) · [AI 入口](ai/README.md) · [故障代码](references/diagnostics/fault-codes.md)

<!-- common-develop-invariant: LIGHTWEIGHT_TEST_ACTIONS_FORBIDDEN -->
<!-- common-develop-invariant: LIGHTWEIGHT_CLOSE_NON_RETROACTIVE -->
<!-- common-develop-invariant: LIGHTWEIGHT_ARCHIVE_AFTER_CLOSE_WITH_HISTORY -->
<!-- common-develop-invariant: GIT_PUSH_REQUIRES_CHECKPOINT -->
<!-- common-develop-invariant: WORK_MODE_APPLY_SYNCS_EXISTING_TASKS_BY_DEFAULT -->

以上 invariant 注释由检查器扫描，维护入口时保留这些机器标记。
