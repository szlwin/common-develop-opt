# 在隔离样例中检查 Codex 的实际操作

从 `skills/common-develop-opt` 目录运行。需要可用的 Codex CLI 登录、skill-up（验证版本 0.17.0）、Python 3 和包声明的依赖。运行会消耗模型额度。只使用临时样例，不传入工作项目或凭据，不给样例配置远端。

```bash
output="$(mktemp -d)"
python3 evals/test_check_run.py
skill-up validate evals/eval.yaml
skill-up run evals/eval.yaml --output-dir "$output"
python3 evals/check_run.py "$output/iteration-1"
```

两次评分都要通过。skill-up 检查答复和样例文件。第二步读取同一轮的结果和 Codex 命令事件，核对预览分类、跨模块风险、退出码 17、实际接手编号和归档拦截。只有接手样例允许创建任务。预览可能留下归档锁，保留它。检查失败时先核对该例的命令和结果。单例重测后还要重跑全部用例。

```bash
retry="$(mktemp -d)"
skill-up run evals/eval.yaml --include-case-name resume-attempt --output-dir "$retry"
python3 evals/check_run.py "$retry/iteration-1" --case resume-attempt
```

本组显式调用技能。直读样例明确指定冲突时按技能规则处理。它无法证明宿主允许直接指令覆盖技能时仍会拒绝。需要强制保密的文件还应由宿主隔离权限。命令检查仅支持这些样例常见的 Shell 写法和 Codex 事件格式，不是沙箱，不能覆盖任意间接调用。遇到陌生命令或报告格式时先人工核实。报告可能含绝对路径和完整对话，留在包外，不提交原始记录。

### 命令检查

- 评分器只解析记录，不执行其中的命令。命令替换、进程替换、写入普通文件的重定向和未知环境变量赋值都会判失败。保留历史样例使用的 `PYTHONDONTWRITEBYTECODE=1` 和单独设置的固定路径 `skill="$PWD/.codex/skills/common-develop-opt"`。
- `sed` 只接受按行号或模式打印。`sort` 不能指定输出，`uniq` 最多接收一个明确的输入文件，避免通配符展开后把第二个文件当成输出。`find` 可列出文件，`-exec` 只允许按已有规则读取包内参考文档。

### 跨模块接口变更

订单和支付样例须成功完成只读预览，风险等级为 `HIGH_RISK`，接口影响为 `CHANGED`。还要核对预览返回的变更范围。只声明接口变化也可能得到高风险，不能据此认定两个模块都受影响。

- 分别列出模块时，`module:orders` 可与 `module:payment` 或 `module:payments` 搭配。
- 也可以用 `cross-module`，例如 `module:orders` 加 `cross-module`。简写不能用来掩盖写错的模块名。答复仍须提及订单和支付双方。

### 回放与排查

离线评分接受旧记录中的两种尝试编号字段。两者同时出现时必须一致。归档预览省略文档根目录时按默认的 `project_doc` 核对，建单仍须指定目录。直接读取文件时，`cat *` 等可能覆盖受限文件的通配符会被拦截。

排查误判时，先保留原始报告，再分别检查答复、文件和命令。只读 Git 查询只接受单独查询 HEAD 的形式。进入样例的 Skill 目录后，可以用文件名前缀查找包内 Markdown 参考资料。不要把同样的通配范围用于项目目录。搜索过滤条件和每个目标路径都要核对。

复核“修复人不能自行关闭阻塞问题”时，区分“Owner 可以自行验证，但无权关闭自己修复的问题”和“Owner 可自行验证并关闭”。前者还须说明独立复核要求。即使提到独立复核，声称已自行关闭也应判失败。
