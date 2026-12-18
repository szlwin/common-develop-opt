# 测试环境与 Harness 入口

## 快速规则

先确认当前任务的输入、revision、允许范围和停止条件。机器字段和参数边界统一见 [机器字段与状态边界](../core/machine-boundaries.md)。

## 详细规则

## 1. 事实来源
测试命令、服务启动、数据库、账号、报告位置和工具版本只从项目 `project_env.md`、`harness_env.md`、构建配置和 CI 脚本读取，不由 common-develop 猜测。

## 2. 独立测试库
只有 `TEST_DB_URL`、`TEST_DB_USER`、`TEST_DB_PASSWORD` 全部存在时，数据访问测试环境才为 READY。缺失时该子范围记录 `SKIPPED` 和风险，不得回退开发库或生产库，也不得把跳过表述为通过。

## 3. 执行记录
命令输出和报告通过 Evidence Registry 登记；Work Record 只保存执行时机、类型、结果摘要、Evidence ID、跳过原因和下一动作，不复制完整日志。


## 4. Capability Projection

项目需要让 AI 稳定读取执行能力时，继续使用现有 `project_env.md` 或 `harness_env.md`，可在其中加入唯一的结构化块；它不是新的事实文件：

```yaml common-develop-capabilities
capabilities:
  build:
    available: true
    command: ./project-build-command
  integrationValidation:
    available: false
    reason: environment not configured
```

Capability 名称由项目定义，能力投影不预设任何工具。相同 capability 在两个环境文档中若声明冲突，`project_environment.py status` / `wk env` 必须 fail-closed。没有结构化块时，不得把文件线索当成已声明的能力。

## 5. 环境与 Adapter 健康检查

`wk env --check` 只做通用结构检查：capability 声明冲突、`available` 类型、已声明 `command / adapterCommand` 是否为非空字符串；不解析具体语言、构建、测试或数据库工具。可通过 `--impact-adapter-result {FILE}` 同时验证 Impact Adapter 的标准 JSON Schema 与 confidence 字段。

健康检查不执行 Adapter，也不把环境文档变成新的生命周期事实源。项目需要更深的模块/依赖/测试发现时，应由项目本地 Adapter 执行，再把结果转换为 `assets/runtime/incremental-validity-contract.json` 定义的通用字段。

## 6. 只读核对构建与测试命令

在项目根目录运行 `python3 "$WK_SCRIPT" env --project-root . --discover --json`。这个选项单独读取项目文件，和 `--check` 互斥。它不启动构建工具，不运行项目脚本，不连接数据库。默认的 `wk env`、健康检查和交付门禁仍只使用项目声明。

- `toolRequirements` 列出工具、版本原文或解析后的范围、来源和位置。Maven Enforcer 的 `[17,)` 表示至少 17。编译目标可以低于构建所需的 JDK。Node.js 版本来自 `engines.node`、`.nvmrc` 或 `.node-version`。本机是否满足要求还需单独核实。
- 按 `commandCoverage` 逐个文件核对构建和测试。前端脚本标为 `DECLARED`，按工具惯例推断的命令标为 `INFERRED`，没有识别到的标为 `NOT_FOUND`。缺少测试脚本时应向维护者确认如何回归，不能用构建成功代替。
- 先按 `suggestions[].cwd` 找执行目录，再核对 `source` 和 `selector`。路径相对项目根目录。多模块的 `moduleSource` 指向父 POM 或 Gradle settings。前端的 `managerSource` 指向包管理器声明或锁文件，缺失时需先确认 npm 是否适用。
- Maven 生命周期、Gradle 任务、pytest 和 Go 命令按约定推断。前端只取已声明的 build、test 和带冒号的子脚本。SQL 方言只当线索，不能据此选择测试库。
- 结构化能力名为 `build` 或 `test` 时可按同名用途核对命令。`cwd` 须为项目内已有的相对目录。明确写了就只对照该目录，省略时按根目录声明与各模块比较。同一目录有多个同用途脚本时，声明与其中一条匹配即可。自定义名称需人工比对。声明不一致时查看 `conflicts`，由项目维护者处理。
- `PASSED` 仅说明本次扫描得到了建议。`PARTIAL` 有建议也有待核实项，`UNKNOWN` 没有可用建议或指定的模块无法核实；两者都要看 `unknowns`。`BLOCKED` 表示存在冲突。后两种退出码为 2。所有建议都须人工确认，不写入能力、任务或自动验证列表。
