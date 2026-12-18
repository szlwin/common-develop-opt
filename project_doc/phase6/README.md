# 怎么复核第六阶段的数据

[试点记录](../phase6-pilot.zh-CN.md)说明了项目范围、版本、耗时和未覆盖的指标。这里只保存脱敏数据和本地测量脚本。

## 复算已记录的均值

从仓库根目录执行，无需模型或业务项目。

```bash
python3 project_doc/phase6/summary.py
python3 project_doc/phase6/test_summary.py
```

- [samples.csv](samples.csv) 的每行是一组命令。时间单位为毫秒，Token 是返回文本分词数。每对数据用版本、任务和轮次对应。汇总只比较 `expanded` 和 `direct`。缺失、重复、非正数或接手状态不匹配时停止。
- [examples.csv](examples.csv) 的每行是一个已通过两级检查的 Codex 样例。平台的 `input_tokens` 加 `output_tokens` 后按轮求均值。命令组按一次 Shell 调用计数，组内可以有多条命令。重复数为同例中完全相同的命令从第二次开始的次数，非零退出数另列。
- [format.csv](format.csv) 每行是同一批 500 个时间值的两次执行。预热一次，交替先后次序，保留了全部六轮。它只用于 P03 的前端验证。

## 用两份发布包重跑第一轮接手测量

首次测量使用 macOS、Python 3.9.6、tiktoken 0.14.0 和已配置的 Skill 依赖。操作前确认两个项目副本和两个发布包均可信。项目不需启动服务。脚本仅在新输出目录创建任务，不复用其他人的任务目录。该目录含未脱敏的本地文件，请放在仓库外。

准备两个按提交导出的项目副本。将 `JAVA_COPY` 和 `WEB_COPY` 分别设为副本的绝对目录。用 Git 标签解出两版 Skill 后执行下列命令。

```bash
set -eu
: "${JAVA_COPY:?请指定 Java 项目副本}"
: "${WEB_COPY:?请指定前端项目副本}"
run_dir="$(mktemp -d)"
for version in 0.4.0 0.5.0; do
  mkdir "$run_dir/$version"
  git archive "v$version:skills/common-develop-opt" | tar -x -C "$run_dir/$version"
  python3 "$run_dir/$version/scripts/wk.py" doctor --installation --json
done
python3 project_doc/phase6/measure.py \
  --before "$run_dir/0.4.0" --after "$run_dir/0.5.0" \
  --java "$JAVA_COPY" --web "$WEB_COPY" --output "$run_dir/results"
python3 project_doc/phase6/summary.py "$run_dir/results/samples.csv"
```

两版在同一台机器上交替先后执行。每个任务先预览，再创建，使用同一角色查询。每个版本和任务都先执行一次 `begin` 核对返回字段，预热一对路径，再计时四对。P05 另启动一次、恢复两次，每次用 `long_task.py task-context` 核对尝试编号、尝试数、事件序号和摘要。复核查询不计入接手时间。路径长度、系统负载和时钟会改变测量值。

这段脚本只复现 Skill 侧的操作。Java 测试和前端修改在隔离副本中另行执行，未将业务代码、补丁或原始日志带入本仓库。Java 用 JDK 21、Maven 3.9.15 在离线模式运行指定模块和上游依赖，按测试类分别回放，再联合执行。前端使用 Node.js 24.18.0、pnpm 11.2.2，在副本中运行 `pnpm install --offline --frozen-lockfile --ignore-scripts` 和 `pnpm run build`。断言使用 UTC、固定时间和本地模拟响应，不访问真实后端。

## 第二轮怎样测量模型用量

[安装记录](installation.csv)来自两个新建的 Python 3.9.6 虚拟环境。两者都先确认无法导入 jsonschema，再从同一批预先下载的 wheel 离线安装依赖，执行 `wk doctor --installation --json`。耗时不含下载。两版依赖均解析为 jsonschema 4.25.1。

[模型测量](usage.csv)在同一台 macOS 机器上串行执行。测试工具为 skill-up 0.17.0 和 Codex CLI 0.178.0-alpha.5。运行记录没有返回具体模型名，因此仅能确认引擎和客户端版本一致。每条路径使用新建项目和新会话，没有复用对话。开始前已按第一轮的五类输入预览并建单。

1. 在隔离目录准备同一版 Skill 和同一任务的两份副本。给两个会话相同的业务描述、角色、验证权限和输出格式。多查组额外要求运行三条查询，所以两组提示长度也有差异。
2. 先读工作区入口。直接组只运行 `wk begin`。多查组先运行 `wk status`、`wk next --explain` 和 `wk context`，随后同样运行 `wk begin`。均使用 ProjectManagerAgent 和完整的 JSON 输出。P01、P03、P05 先测直接组，P02、P04 先测多查组。
3. P05 由固定本地脚本按获准角色启动尝试并接手两次。每次用 `long_task.py task-context` 检查尝试数、编号、事件序号和摘要。其余样例不推进任务。
4. 运行各自固定的本地验证脚本。同一对的脚本内容逐字节相同。Java 采用离线 Maven，P01 运行 7 个资源清理用例，P04 运行两项旧格式兼容用例，P05 运行包含这两项的 6 个兼容与拒绝路径用例。前端在一次性副本里运行 15 项断言、TypeScript 编译及 Vite 构建。模型只看到成功或失败、检查数量和耗时，不接收业务源码。P04 和 P05 的断言有重叠，不累计成独立用例总数。
5. 从评测工具的外部报告核对实际命令顺序、退出码和测试数。忽略临时目录名后，同组的任务、角色、阶段、revision、风险、动作、输入、阻断与停止条件必须相同。核对引擎统计与终端事件中的输入和输出 Token。失败运行也留在表中。

`ms` 从评测启动会话到模型给出最后答复，包含本地验证，未计入预先建单。末次命令内部的验证时间为 `regression_ms`。两者相减仍包含启动、网络和模型执行等开销，不能解释成人工等待。总量为 `input_tokens + output_tokens`。缓存命中已包含在输入中，扣除命中后的量为总量减 `cached_input_tokens`。未获取价格或账单。用以下命令复算，不需要登录模型。

```bash
python3 project_doc/phase6/usage.py
python3 -m unittest discover -s project_doc/phase6 -p 'test_*.py'
```

复算程序要求每类各有一对完整通过的记录。无效用量、缺少的回归、重复通过或不成对时停止。首次运行失败的两条记录单独求和，不混入成功样本的均值。表内的命令数按模型发起的 Shell 调用计，固定本地脚本内部的命令不重复计数。
