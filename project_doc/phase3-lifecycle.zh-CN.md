# 第三阶段验证记录

2026 年 12 月 15 日 · [执行计划 T07–T09](../docs/skill-execution-plan.zh-CN.md#第三阶段从创建任务测到归档) · 分支 `codex/phase3-lifecycle`

本次从 `main` 的 `84b15f9` 开始。验证代码为 [5e8c8f9f4abba519f875e4b64b95531c35b68dc6](https://github.com/szlwin/common-develop-opt/commit/5e8c8f9f4abba519f875e4b64b95531c35b68dc6)，包版本仍为 `0.4.0 DEVELOPMENT`。Codex 负责实现和运行，`order_reviewer` 复核订单功能，`phase3_review` 复核阶段结果。两个审查人各用独立上下文和临时副本。

**订单筛选已通过业务验收和候选审查，文档也已归档。** 标准任务仍在等需求确认阶段的审查。两项工作分别记在 `V_TEST` 和 `V_ARCHIVE`，用同一份订单代码、需求和测试结果核对。这里没有把轻量模式跳过的阶段算成通过，也没有取得用户对发布或扩大试点的授权。

## T07　订单筛选在八种情况下的表现

| 原始输入和实际操作 | 应有的结果 | 实际观察 |
|---|---|---|
| “订单列表按状态筛选”。先按店铺和状态过滤，再按每页两条取数 | 不串店，保留输入顺序，切换条件回第一页 | 两项验收都关联了同一版代码的命令结果。归档后重试仍只有一个 ORD 归档编号 |
| “订单列表切换状态后保留了旧页码”。在第二页从已付款切到待付款 | 应显示唯一的待付款订单 3 | 修复前返回空列表。相同的 `OrderTests.test_page` 在修复后返回订单 3，退出码从 1 变为 0 |
| “优化页面标题颜色”。中途改为“订单筛选还要修改公共接口” | 原来的小改动范围不能沿用 | 未确认时拒绝重分类，事件不变。测试中确认重新打开需求后，传入 `--api-contract-impact CHANGED`，建议改为 `HIGH_RISK`，跳过阶段清空 |
| “订单联动支付”。移除订单声明，再尝试先启动支付任务 | 应指出缺少谁的输入，停止启动 | 依赖链为 ORD → PAY。缺 ORD 时返回 `DEPENDENCY_TARGET_MISSING`。在任务计划中 ORD-F01 未完成，PAY-F01 启动失败，没有新增尝试 |
| “条件不变时也返回首页”。只改第二项验收，另测修改封存后的需求文件 | 标明要重测的条件，旧审查不能用于新文件 | 按验收条目计算摘要时，只有 TR-ORD-2 变为 `STALE`。保留历史测试及证据，需重跑分页与切换用例。改动封存输入后提交旧结论，返回 `CURRENT_INPUT_INVALID` |
| 审查人指出“第二页切换状态后漏掉唯一订单” | 修复后由独立审查人重测，问题关闭前不得推进 | 订单初审驳回，修复后复审通过。另用开发阶段样本连续重发两版，负责人自验、自关、使用上一版签字都被拒绝 |
| 启动成功但丢失响应、登记证据时写入失败、归档替换文件时中断 | 重试不重复写入 | 恢复原尝试、沿用同一证据编号，归档清单只有一条，门户链接校验通过 |
| 从仓库外的“订单 服务”目录调用“安装 目录”下的程序，照抄终端给出的命令 | 解释器、脚本及参数一致，中文完整，未提供 `--revision` 时返回 2 | 安装测试核对路径、中文提示及退出码。PowerShell 测试通过 `exit $LASTEXITCODE` 传回原生命令退出码，避免 `pwsh -Command` 把 2 变成 1 |

### 订单测试和审查

[需求和设计](../skills/common-develop-opt/tests/fixtures/order_filter/requirement.md)约定按当前店铺筛选。首次选择、切换或清空状态时，页码重置。条件不变时保留页码。审查人分别检出了 [bc30c94](https://github.com/szlwin/common-develop-opt/commit/bc30c94) 和 [108b7e8](https://github.com/szlwin/common-develop-opt/commit/108b7e8)。初版自带的两项测试有一项失败，独立补测的 13 项有三项失败。修复后，仓库内三项和独立补测的 13 项全部通过。

标准样例执行 `wk start` 后，测试脚本补入项目的任务计划、验收条目和允许执行的命令，再执行 `wk begin`。运行[订单用例](../skills/common-develop-opt/tests/fixtures/order_filter/check_orders.py)后，完成尝试、发布入口产物并逐项核验。实际版本为 `108b7e8c9587c5d05f3c5792084bb1c019c9182d`。

| 验收项 | 断言和命令记录 | 实测结果 |
|---|---|---|
| AC-ORD-1 店铺、状态和顺序 | ASRT-ORD-1 · EVD-000001 · `test_filter` | VERIFIED，退出码 0 |
| AC-ORD-2 页码和切换 | ASRT-ORD-2 · EVD-000002 · `test_page`、`test_toggle` | VERIFIED，退出码 0 |

证据编号只在任务内唯一。缺陷复现另建任务，EVD-000001 和 EVD-000002 分别保存失败和修复后的结果。跨模块测试用的是样例计划中的模块分工，未核实真实团队的人员名单。

**整份文档的重验范围更大。** 另用两条追踪关系复跑需求解析和合并。原文重读时没有条目过期。只改第二条的“保留页码”后，解析器按整份文档计算摘要，两条追踪关系都标为 `STALE`，原测试编号仍保留。运行时维护者可在后续评估是否缩小重验范围，目前不能承诺整份文档只需重验一条。

### 归档里有什么

1. 标准任务 `FEATURE-DESC-6DCFC830EE8C` 中，独立审查人核对实际命令、两条有效证据和三个样例文件后，通过 `service_cli.py review` 批准了 ORD-FILTER 候选。标准阶段所需的 RequirementAnalysisAgent 审查仍未完成，直接结束阶段会被拒绝。
2. [归档测试](../skills/common-develop-opt/tests/order_archive_fixture.py)在另一个版本创建轻量文档任务 `FEATURE-DESC-4DA64348F260`。测试提供静态任务计划，不预填阶段通过结果。七个适用阶段逐一启动、验证、发布和结束。测试设计、代码审查、测试三个阶段记录为 `SKIPPED`。归档计划中 `reviewerAgents` 列出产物责任人，不能用该字段证明独立审查。
3. 自动测试比对需求、代码、测试脚本和两份命令记录。本次独立复验另外比对了批准文件，共六份快照。把第六份的预期摘要改错，文件校验失败，归档任务停在 `PARTIAL`，标准任务事件没有变化。
4. 通过 `wk document-archive` 预览，再带 `--apply --audit-bundle` 执行。核对文档、审计引用、归档门禁和门户，再次执行未新增归档。关闭轻量模式后重试，七次尝试和十项阶段结果的编号不变。

下表中的值来自本次保留的样例。重新运行会产生新的时间戳和归档编号，应核对各次运行内部的版本、证据和摘要。

| 对象 | SHA-256 |
|---|---|
| AC-ORD-1 命令记录 | `fa081e5f733698cc0b8af24e5c728b1741dcde10ce7f3027c60d9538b1e5f0a1` |
| AC-ORD-2 命令记录 | `b7619e2eb52deb13664eaba908c4c90ae70f8ac12e7c08eb876697497ddf3375` |
| 独立审查的输入 | `79b39575229ceaf0c0ba5d37f94e0ba844c9cc215dd5ebb925d2d5fda967ae4b` |
| 批准文件 | `c24ccf5f268451155b12aaba34f39af1ec7b0869170cecd03a438f70e6260355` |
| ORD 归档编号 | `2e206b7997306a4300ea91eda4f53530c8e7d15697b82c6db3ed522fa52003c2` |
| 归档结果 | `4b6ea79f6df2b2aa287df8102bf5695197c722d932c6f1946f5f2acceb4f9abb` |

## T08　失败、恢复和并发

[归档测试](../skills/common-develop-opt/tests/test_document_archive_matrix.py)使用预置阶段数据的 CAT 样例，专门检查写入和拒绝路径。[任务测试](../skills/common-develop-opt/tests/test_wk_lifecycle_matrix.py)检查尝试、证据和事件。每次先保存除锁文件外的全部文件，再逐字节比较。下表附一次复跑的汇总摘要前 12 位，按相对路径排序，对路径、零字节和文件 SHA-256 的原始字节连续计算 SHA-256。

| 操作 | 文件数 | 操作前 → 操作后 | 事件数 |
|---|---:|---|---|
| 删除第一项预期结果的引用 | 42 | `e56cfaeaf81a` → `e56cfaeaf81a` | 18 → 18 |
| 改用已登记的 OLD-R01 证据 | 43 | `a84e6ddeb120` → `a84e6ddeb120` | 18 → 18 |
| 首次替换后、清单替换后分别中断 | 42 | `798b271b040d` → 两次均为 `798b271b040d` | 19 → 19 |
| 登记命令结果时写入失败 | 79 | `379db6438fac` → `379db6438fac` | 4 → 4 |
| 竞争归档完成后再次提交 | 50 | `a358f97c7904` → `a358f97c7904` | 18 → 18 |

缺失引用时会列出具体的 `#expected_results/0`。证据过期时会列出证据编号、期望版本和实际版本。删除可重建缓存后，阶段、尝试编号和历史记录与删除前一致。两个进程同时登记同一命令，只追加一次 `ATTEMPT_COMMAND_RECORDED`。两个进程同时归档时，后进入者收到锁冲突提示，重试不会重复写入。

## T09　独立审查发现的问题

| 发现问题的提交 | 复现方法 | 修复与复验 |
|---|---|---|
| `30fc928` | 用未发布的修复版本和不存在的证据关闭 P1 | `33e2a3c` 起核对当前阶段、版本和有效证据。重发或改派后原签字失效，同秒连续重发也能分开记录 |
| `30fc928` | 负责人把问题指派给自己，仅写原因就驳回或延期 | 禁止负责人自行处置。驳回、延期都要提供决议证据，延期还要说明风险和复核时机 |
| `30fc928` | 在首个文件或清单替换后中断，重试可能误报成功 | 最后替换清单。实际注入两次 SIGINT，均回滚成功。重试后门户可用，缺失门户时拒绝报告成功 |
| `03450e7` | 已登记阻塞审查，发布前切换轻量模式 | `5e8c8f9` 按阶段和版本核对已登记审查。发布前后切换都不能跳过，关闭轻量模式后恢复原审查人和下一阶段审查人 |

独立复审在 `5e8c8f9` 副本中重跑了 42 项专项用例，复现了上述修复及相同的订单归档结果，并核对了阶段报告和回退检查记录。断电和强制终止进程未验证。人工试用和真实业务系统上线也不在本轮测试内。

### 如何复跑

从仓库根目录执行。第一条运行专项，第二条检查完整安装包。每次运行使用临时目录，独立审查需另由审查人核对本次产生的新输入。

```bash
(cd skills/common-develop-opt/tests && python3 -m unittest test_phase3_lifecycle test_wk_lifecycle_matrix test_document_archive_matrix test_installed_handoff)
python3 skills/common-develop-opt/scripts/quality_gate.py -g ProjectManagerAgent --profile full --clean-transient --json
```

本机 macOS 26.1、Python 3.9.6 上，408 项测试、50 个检查步骤全部通过，没有跳过或超时。基线为 DEVELOPMENT_CLEAN，包检查、语义审计、39 个 CLI 的 199 次帮助调用及 quick_validate 均通过。

[三平台 CI](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840) 使用仓库外安装的副本。四组全量测试都恢复了原尝试两次，未出现失败、跳过或超时。

| 环境 | Python | 结果 |
|---|---|---|
| [Ubuntu · Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840/job/152570569369) | 3.11.18 | 408 通过 |
| [macOS 26.7.3 · Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840/job/152570569670) | 3.11.9 | 408 通过 |
| [Windows · CMD](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840/job/152570569675) | 3.11.9 | 408 通过 |
| [Windows · PowerShell](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840/job/152570569485) | 3.11.9 | 408 通过 |

单独的 [Windows 普通账户作业](https://github.com/szlwin/common-develop-opt/actions/runs/49552593840/job/152570568905)运行了 12 项，11 项通过，1 项因账户没有创建符号链接的权限而按预期跳过（WinError 1314）。

### 回退限制与未结风险

- **回退前先核对轻量任务。** 在副本上，`84b15f9` 和 `5e8c8f9` 读出的两个订单任务的尝试记录分别一致，标准任务在两版都校验通过。但旧版会把轻量任务的六处未分派审查当作缺失审批，校验失败。不要用旧版继续写入这些任务。运行时维护者应在扩大试点前验证回退方案，保留任务原件与当前可用版本。
- **CD-P0-01 安全例外仍有效。** 通用执行证据入口尚未统一强制匹配任务声明的命令。本次订单测试显式传入允许的命令列表。运行时与安全维护者在扩大试点前或调整命令授权时复核。
- **CD-P2-14 继续延期。** Git 检查点失败回滚时，外部进程或钩子仍可能同时修改暂存区。归档锁不保护 Git 暂存区。Git 维护者在并发试点前或变更回滚策略时复核。

本次只推送阶段三分支并运行 CI。是否接受剩余风险、扩大试点、合并或发布，均留待单独决定。
