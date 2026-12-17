# 机器字段与状态边界

本文件只定义读取边界，不重复机器 Schema。

通用输入、范围、revision 和停止条件见 [Skill 入口](../../SKILL.md)。主题文档沿用该边界，不重复列出禁止项。

下文的契约路径只标识来源。Agent 不得直接打开或扫描运行时、契约 JSON 或 JSONL。按任务、阶段、角色或 ID 限定范围，用脚本的 `--help` 核实参数。

| 需要核对 | 查询入口 |
|---|---|
| 阶段、命令、角色权限 | `runtime_contract.py phase`、`command`、`permissions` |
| Review 的角色、标准和策略 | `review_contract.py required`、`criterion`、`policy` |
| 证据和验收 | `evidence.py query` 或 `show`，`wk context --acceptance-id` |
| 当前任务和追踪关系 | `wk status --summary`、`wk context --trace-id`，必要时用 `task_layout.py view` |
| 身份、引用、摘要和任务计划 | 按当前动作调用对应检查或查询命令。缺少选择器时先补输入 |
| API、DB 与依赖影响变更集 | 只用 `merge_docs.py query` 查询，获准写入后用 `merge_docs.py write` |

Reference 只解释决策、边界和示例；不要在正文重新定义必填字段、状态枚举、默认值或完整 JSON/YAML 结构。示例必须标注为非权威。

维护时，`check_skill.py --json` 的 `details.assetMetadata` 返回全部 JSON Asset 的元数据观察；单个资源可通过内部 API `schema_protocol.resource_metadata(logicalPath)` 查询。返回值带 target、字段来源和声明状态；没有声明的字段为 `NOT_DECLARED`，不补造 owner 或版本。Schema 顶层版本与 `properties.schemaVersion/schema_version` 的实例约束分开报告。

目录映射、派生索引和完整性清单的权威边界由 [Catalog Schema](../../assets/package/resource-catalog.schema.json) 定义；资源删除记录与历史指针见 [兼容边界](compatibility-boundary.md)。
