# 需求与设计

## 快速规则

先确认当前任务的输入、revision、允许范围和停止条件。机器字段和参数边界统一见 [机器字段与状态边界](core/machine-boundaries.md)。

## 详细规则

需求阶段确认目标、范围、验收语义、影响模块和未决决策。设计阶段读取当前实现事实，明确 Model、Flow、Impact、数据边界、兼容性和实现策略。

只核对需求落位时，直接说明文档根目录下的 `version/{VERSION}/requirement/{REQUIREMENT_ID}/requirement.md`。未确认需求不预建目录，开发期间不向 `docs/module/` 双写。无需启动或预览任务。

按当前问题选读，已有上下文足够时跳过。

- 梳理需求先看[需求分析](requirement-design/requirement-analysis-core.md)。需要澄清范围时看[需求确认](requirement-design/requirement-confirmation-core.md)。
- 明确如何验收时看[验收条件](requirement-design/requirement-acceptance.md)，核对需求与测试的对应关系时看[需求追溯](requirement-design/requirement-traceability.md)。
- 设计阶段先看[设计规则](requirement-design/design-core.md)。接口涉及多个模块时，核对[跨模块影响](requirement-design/cross-module-impact.md)。
- 涉及业务对象或流程时，按需查[业务模型](requirement-design/business-model.md)或[业务流程](requirement-design/business-flow.md)。拆分开发任务时看[实施计划](requirement-design/implementation-plan.md)。
