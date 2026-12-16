# 第四阶段验证记录

2026 年 12 月 16 日 · [T10–T11 执行计划](../docs/skill-execution-plan.zh-CN.md#第四阶段识别项目和变更范围) · 分支 `codex/phase4-discovery`

从 `main` 的 `fa23c1a` 开始。本地验证的代码为 `661adea2c37ecf05979d23412e8fdb7b21f28076`。Codex 实施和运行测试，独立子代理 `refund_owner` 先列业务预期，`phase4_review` 初审，`phase4_recheck` 复核修复结果。

## T10　订单、支付和前端分别怎么测

在仓库根目录可以直接重现这次查询。

```bash
python3 skills/common-develop-opt/scripts/wk.py env --discover \
  --project-root skills/common-develop-opt/tests/fixtures/partial_refund --json
```

| 执行目录 | 建议构建 | 建议测试 | 依据 |
|---|---|---|---|
| `orders` | `mvn package` | `mvn test` | [父 POM](../skills/common-develop-opt/tests/fixtures/partial_refund/pom.xml) 声明模块，[订单 POM](../skills/common-develop-opt/tests/fixtures/partial_refund/orders/pom.xml) 确认项目 |
| `payments` | `mvn package` | `mvn test` | 同一父 POM 和[支付 POM](../skills/common-develop-opt/tests/fixtures/partial_refund/payments/pom.xml) |
| `web` | `pnpm run build` | `pnpm run test:unit` | [前端配置](../skills/common-develop-opt/tests/fixtures/partial_refund/web/package.json) 中的包管理器和两个脚本 |

Maven 命令按生命周期推断。前端使用 Vue 和 TypeScript，脚本名称取自项目。完整样例返回 `PARTIAL`，因为两份 SQL 文件未命中当前识别规则。工具保留六条建议，在 `unknowns` 中列出两个文件，不提供连接数据库的命令。

[其他测试样例](../skills/common-develop-opt/tests/test_project_discovery.py)覆盖 Gradle 的 Kotlin 和 Groovy 模块、React、pytest、Go，以及 MySQL 和 PostgreSQL 的 SQL 特征。例如，`AUTO_INCREMENT` 和 `BIGSERIAL` 可以提示方言，不能证明有独立测试库。建议交给维护者核对，自动验证仍以任务声明为准。

**复核时修正了四类问题。** 同一目录同时有 `test` 和 `test:unit` 时，项目明确选择其中一个即可。无效执行目录会报冲突。即使没有脚本，也要核对包管理器与锁文件是否相符。遇到 Gradle 条件或嵌套声明时，不推荐无法确定是否启用的模块。最后一项又补测了两种跨行写法。

扫描跳过隐藏目录、常见依赖目录、构建输出和链接。上限为 20000 个目录条目和 512 个候选文件，读取声明正文的上限为每份 512 KiB。自定义能力名、动态脚本、实际工具版本和依赖是否已经安装，需由项目维护者另行核实。

## T11　部分退款会影响哪里

[样例需求](../skills/common-develop-opt/tests/fixtures/partial_refund/requirement.md)规定，实付 100 元，先退 30 元，再退 70 元，同一退款单只能入账一次。[独立预期](phase4-refund-expectations.zh-CN.md)先保存在 `095e422`，之后才建立[样例依赖](../skills/common-develop-opt/tests/refund_fixture.py)并运行工具。

**命中 8 项，漏报 0 项，误报 0 项。** 报告列出 9 个受影响产物。支付事件和订单查询共同组成 K4，缺任意一端都算漏报。下表的路径都从 `REFUND` 出发，每行展示工具返回的一条路径。

| 编号 | 影响路径 | 核对位置 |
|---|---|---|
| K1 业务枚举 | STATUS | [部分与全额退款状态](../skills/common-develop-opt/tests/fixtures/partial_refund/orders/RefundStatus.java) |
| K2 状态转换 | STATUS → BALANCE | [可退金额与超额拒绝](../skills/common-develop-opt/tests/fixtures/partial_refund/orders/RefundBalance.java) |
| K3 数据库 | EVENT → LEDGER | [累计退款额和退款单主键](../skills/common-develop-opt/tests/fixtures/partial_refund/db/refunds.sql) |
| K4 事件与查询 | EVENT，以及 STATUS → BALANCE → QUERY | [支付成功事件](../skills/common-develop-opt/tests/fixtures/partial_refund/payments/RefundSucceeded.java)和[订单侧去重与查询约定](../skills/common-develop-opt/tests/fixtures/partial_refund/orders/query.md) |
| K5 前端 | STATUS → BALANCE → QUERY → DETAIL | [状态文案和分转元](../skills/common-develop-opt/tests/fixtures/partial_refund/web/refund.ts) |
| K6 报表 | EVENT → LEDGER → DAILY | [按成功日期扣减](../skills/common-develop-opt/tests/fixtures/partial_refund/finance/daily.sql) |
| K7 回归 | EVENT → RECONCILE → REGRESSION | [两次退款、超额和重复回调的测试设计](../skills/common-develop-opt/tests/fixtures/partial_refund/acceptance.md) |
| K8 下游服务 | EVENT → RECONCILE | [逐笔对账规则](../skills/common-develop-opt/tests/fixtures/partial_refund/downstream/reconciliation.md) |

[通知文案](../skills/common-develop-opt/tests/fixtures/partial_refund/downstream/messages.md)只出现在待确认列表里。由产品负责人决定是否改文案，再请通知服务负责人评估模板和触发条件。[仓库发货](../skills/common-develop-opt/tests/fixtures/partial_refund/downstream/warehouse.md)没有列入影响范围。两者都未进入影响适配器。

**怎样验证漏报和误报。** 在副本中删除对账服务的两条上游依赖，再给仓库接上一条支付事件依赖。声明本身仍能通过校验，与独立预期比对后得到 7 项命中、1 项漏报（对账）、1 项误报（仓库）。这说明只看依赖图无法发现未声明的业务关系。另测修改或移除支付事件源文件，分别返回 `STALE` 和 `UNKNOWN`，两种情况下都不提供可供确认的影响路径。

本次核对的是 12 份显式声明的覆盖情况。样例包含代码片段、设计文档和回归场景。没有执行项目构建、实际退款、数据库迁移或业务端到端测试。实际项目试点前仍需业务负责人独立确认影响范围。

## 验证与交接

在 macOS 26.1、Apple Silicon、Python 3.9.6 上运行。以下命令从仓库根目录执行。

```bash
skill=skills/common-develop-opt
python3 -m unittest discover -s "$skill/tests" -p test_project_discovery.py -v
python3 -m unittest discover -s "$skill/tests" -p test_refund_impact.py -v
python3 "$skill/scripts/baseline_guard.py" -g ProjectManagerAgent status --json
python3 "$skill/scripts/quality_gate.py" -g ProjectManagerAgent --profile full --json
```

- 全量测试运行 423 项，失败、跳过、超时均为 0。包检查、语义审计、CLI 帮助校验和 `quick_validate.py` 全部通过。基线为 `DEVELOPMENT_CLEAN`。维护时已按 [AGENTS.md](../AGENTS.md) 更新清单，上面的复查命令不会重写清单。
- 独立复核从 `661adea` 的临时副本运行 35 项测试和 6 个 Gradle 命令行场景，全部通过。复算八项业务预期后结论一致。可查[项目识别测试](../skills/common-develop-opt/tests/test_project_discovery.py)、[退款影响测试](../skills/common-develop-opt/tests/test_refund_impact.py)和[协议回归](../skills/common-develop-opt/tests/test_protocol_and_discovery.py)。
- 在仓库外的“安装 目录”和“订单 服务”中另跑一次。以 `REFUND` 为起点，`impact_adapter.py` 读取 12 份声明及其 12 份输入，报告写在样例目录外。通过 `wk env --check --impact-adapter-result` 校验，置信度为 `MEDIUM`。查询前后，项目内 28 个文件逐一比对 SHA-256，全部一致。
- 真实业务项目未复测。扩大试点仍需项目负责人确认。T12 是否启动取决于团队是否仍需频繁询问任务进度。

## 三平台复验

[分支提交 27098d8](https://github.com/szlwin/common-develop-opt/actions/runs/49832855634) 的 macOS ARM 作业在首次排队时因运行器不足被取消。单独重试后通过，执行 423 项。随后改用标准 macOS 26 Intel 运行器，并补充包变更说明。两次提交的运行代码和测试相同。

[提交 06f5a59](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207) 的五个作业均通过。各系统将包安装在仓库外，再从单独的项目目录启动。

| 环境 | Python | 执行 | 失败 | 跳过 | 超时 |
|---|---|---:|---:|---:|---:|
| [Windows CMD](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207/job/153558799044) | 3.11.9 | 423 | 0 | 0 | 0 |
| [Windows PowerShell](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207/job/153558799687) | 3.11.9 | 423 | 0 | 0 | 0 |
| [macOS 26 Intel Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207/job/153558799464) | 3.11.9 | 423 | 0 | 0 | 0 |
| [Linux Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207/job/153558799085) | 3.11.18 | 423 | 0 | 0 | 0 |

[Windows 普通账户](https://github.com/szlwin/common-develop-opt/actions/runs/49836654207/job/153558798548)另跑 12 项，11 项通过，1 项因创建符号链接返回 WinError 1314 而跳过。

**CD-P0-01** 安全例外继续有效。**CD-P2-14** 外部进程并发修改 Git 暂存区的问题继续延期。本次只读查询不涉及暂存区写入。
