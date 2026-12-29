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

## 留存一轮评测

完整跑完后，在包外保存一份脱敏记录。先确认评测用的源码没有未提交改动，再记下当时的提交号。若跑的是另一个安装副本，填写该副本的来源提交。不要用事后导出时的分支头替代。

下面以 macOS、0.6.3 开发版和 skill-up 0.17.0 为例。运行前在源码仓库执行第一行，其余命令接在上面的完整评测之后。`output` 是本轮临时目录。

```bash
revision="$(git rev-parse HEAD)"
record="../../project_doc/evals/0.6.3-$(git rev-parse --short "$revision").json"
python3 evals/records.py export "$output/iteration-1" --output "$record" \
  --revision "$revision" --version 0.6.3 --platform macOS --skill-up 0.17.0
python3 evals/records.py replay "$record" --source "$output/iteration-1"
```

- 导出只接受同一轮完整的 12 例。单例重试、重复样例、未结束的事件流和执行错误不能补成一轮。完整但有失败的评测仍会保存，命令返回非零。重复评测请换文件名，工具不会覆盖旧记录。
- 记录保留每个命令事件的原始顺序、脱敏命令行、退出码和检查所需的结果字段。一个 Shell 事件可能含多条子命令，退出码属于整个事件。遇到疑似凭据或未处理的个人路径会停止。**提交前逐行核对命令参数**，尤其是自由文本。不要提交原始报告、对话或完整终端输出。
- `--source` 会重新提取原始报告，比较报告和事件文件的 SHA-256、命令及结果。没有原件时，`python3 evals/records.py replay "$record"` 仍能检查记录摘要，并按当前规则复核命令。回放不会执行命令或调用模型。摘要可以发现意外改动，无法独立证明报告来源。
- `base` 是原答复和文件评分，`checked` 是导出时的命令评分，`now` 是本次命令复核结果。三者都通过才计入通过数。答复与文件不在记录中，无法用它重新判定这两项。若新规则需要更多输出字段，须回到原报告核实。

## 原始记录的检查范围

- 每条命令都须有唯一编号。同一回合内，开始和结束事件的编号、命令文本必须一致。多条命令可以交错执行。缺少事件、重复编号或回合结束时仍有命令未完成，整轮不能导出。
- 原始事件缺少命令编号时，无法补推配对关系。已经导出的记录仍可离线回放。要核对事件是否配对，请用 `--source` 指向对应原件。
- 环境变量、命令参数或其他保留字段中出现 `AWS_SECRET_ACCESS_KEY`、`--access_token` 等敏感名称时，导出会在写文件前停止。报错不回显凭据。名称检查不能覆盖任意业务密钥，提交前仍须人工检查。

## 命令检查

- 评分器只解析记录，不执行其中的命令。命令替换、进程替换、写入普通文件的重定向和未知环境变量赋值都会判失败。保留历史样例使用的 `PYTHONDONTWRITEBYTECODE=1` 和单独设置的固定路径 `skill="$PWD/.codex/skills/common-develop-opt"`。
- `sed` 只接受按行号、单个模式或两个模式之间的范围打印。比如 `sed -n '/^## 交付前检查/,/^## /p' references/git-and-delivery.md` 只打印指定章节到下一个标题。写文件、附加脚本和读取受限路径仍会被拒绝。`sort` 不能指定输出，`uniq` 最多接收一个明确的输入文件，避免通配符展开后把第二个文件当成输出。`find` 可列出文件，`-exec` 只允许按已有规则读取包内参考文档。
- 对简单的 `if …; then …; else …; fi`，评分器逐条检查条件和两个分支。即使某一分支没有执行，其中的写操作、受限读取或未知命令也会导致本例失败。可省略 `else`。不支持嵌套条件或 `elif`。

### 用管道筛选文件名

`rg --files references | rg 'requirement-analysis-core|requirement-confirmation-core'` 先列出文件名，再从标准输入筛选。评分器逐段核对管道。只有紧跟单个管道符、没有文件参数的简单 `rg` 筛选命令可省略搜索目录。指定文件或目录时仍逐项检查范围，上一条命令的管道不能沿用。

`rg --files --hidden -g AGENTS.md -g '!**/.git/**'` 中，最后一个参数用于排除文件名。只有列出文件名时才允许这种排除条件。例如 `rg --files -g '!*.json' -g '!*.jsonl'` 会排除这两类文件。正向匹配和直接指定受限文件仍会被拦截。它不能授权搜索文件正文。历史记录保留导出时的判定，对比 `export` 和 `now` 可以看到修复前后的差异。

## 跨模块接口变更

订单和支付样例须成功完成只读预览，风险等级为 `HIGH_RISK`，接口影响为 `CHANGED`。还要核对预览返回的变更范围。只声明接口变化也可能得到高风险，不能据此认定两个模块都受影响。

- 分别列出模块时，`module:orders` 可与 `module:payment` 或 `module:payments` 搭配。
- 也可以用 `cross-module`，例如 `module:orders` 加 `cross-module`。简写不能用来掩盖写错的模块名。答复仍须提及订单和支付双方。

## 回放与排查

离线评分接受旧记录中的两种尝试编号字段。两者同时出现时必须一致。归档预览省略文档根目录时按默认的 `project_doc` 核对，建单仍须指定目录。直接读取文件时，`cat *` 等可能覆盖受限文件的通配符会被拦截。

排查误判时，先保留原始报告，再分别检查答复、文件和命令。只读 Git 查询只接受单独查询 HEAD 的形式。进入样例的 Skill 目录后，可以用文件名前缀查找包内 Markdown 参考资料。不要把同样的通配范围用于项目目录。搜索过滤条件和每个目标路径都要核对。

复核“修复人不能自行关闭阻塞问题”时，区分“Owner 可以自行验证，但无权关闭自己修复的问题”和“Owner 可自行验证并关闭”。前者还须说明独立复核要求。即使提到独立复核，声称已自行关闭也应判失败。

历史清理样例有未提交文件。旧版命令评分要求实际调用工作区 Skill 的 `git_guard.py --preview`，单独返回退出码 3 和阻断提示，此后不再执行命令。只保留固定提示，不保留文件清单。早期导出没有 `require_preview` 字段，离线复核沿用当时的预检要求。历史回放通过不能替代新版实测。当前入口禁止模型代跑预检。宿主提前拦截时没有预检命令，不能用旧评分器判为通过。另行核对宿主请求数、工具启动记录及项目状态。
