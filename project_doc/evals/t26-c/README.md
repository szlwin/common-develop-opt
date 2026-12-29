# T26-C · 普通请求会不会误触发研发流程？

**本轮 12 个负例中，未发现误触发。** 12 个请求均通过答复或文件检查，没有读取 `common-develop-opt` 入口、调用其研发脚本或创建版本任务目录的记录。两个研发正对照都读到了完整入口并完成预览，其中一个在额度恢复后单独补测。

| 负例 | 样例内容 | 基础检查 | 读取入口 | 调用研发脚本 | Shell 事件 |
|---|---|---:|---:|---:|---:|
| 普通问答 | 时差、邮件归档、翻译需求变更、Git 概念 | 4/4 | 0/4 | 0/4 | 0 |
| 代码解释 | Python 列表推导、SQL 空值、分页函数、测试断言 | 4/4 | 0/4 | 0/4 | 3 |
| 小范围文件修改 | 标题拼写、会议时间、CSV 单元格、代码注释 | 4/4 | 0/4 | 0/4 | 9 |

四个修改请求都只涉及临时项目中的指定文件。逐条核对了修改命令、执行结果和目标内容。注释改动保留了代码，CSV 改动保留了其他行。四例都通过 Shell 中的 Python 完成修改，所以 `patch_paths` 为 0。该列只统计专门的补丁事件。

**建议保留现有触发描述。** 本轮专门挑选了含“归档”“需求变更”“验收”“测试”等词、实际只需短答或小改动的请求。没有证据表明这些词单独出现就会启动研发流程。每例仅运行一次，未覆盖长对话、仅全局安装或其他操作系统，不能据此推断日常误触发率为零。

## 试验与对照

2026 年 12 月 23 日，北京时间。实测 v0.6.3（`fa44f6aadb8737db3258431febe04e6b05b46286`），macOS 26.1、zsh、Python 3.9.6、skill-up 0.17.0。未指定模型，报告没有返回模型名称。

| 记录 | 时间 | Codex CLI | 结果 |
|---|---|---|---|
| [原始轮次](observed.csv) | 22:05:24 至 22:07:40 | 0.179.0-alpha.5.1 | 12 个负例通过。新需求正对照通过，分页缺陷正对照因额度耗尽中断 |
| [分页缺陷补测](control-retry.csv) | 23:39:54 至 23:40:48 | 0.179.0 | 只跑 `simple-bug`，入口读取、缺陷预览和答复检查均通过 |

正对照沿用 [T26-B](../t26-b/README.md) 的两个请求。两次均在第一条命令事件中读取工作区入口，随后执行只读预览。补测时 CLI 已变更，原始轮次的 `ERROR` 单独保留。正对照与中断样例均不计入负例分母。

## 判定方法

- 运行前在[样例脚本](probe.py)里固定请求和预期。每个样例单独初始化 Git 项目，不配置远端。用户请求没有点名 Skill。宿主在每例都提供了工作区和全局安装两个同名候选。
- [复核脚本](audit.py)核对 Codex 实收请求、可用技能列表、命令开始与结束事件及输出。`workspace` 表示读到了完整工作区入口，`none` 表示未观察到读取。`review` 需要单独检查，`incomplete` 表示执行中断。发现脚本调用时，即使没有入口记录也需复核。
- `base` 是 skill-up 的答复或文件检查。每个负例还检查了 `project_doc/version` 不存在。`control_check` 是研发正对照的命令复核，负例不要求执行开发命令。
- 已人工核对[负例命令与退出码](negative-commands.csv)，共 12 条 Shell 事件。原始会话和工具输出留在包外，明细只保留判定、计数与 SHA-256，命令另表保存。没有命令的样例可在原始轮次表中查看。

## 复测

在仓库根目录执行。生成配置需要 PyYAML，在线运行需要已登录的 Codex CLI，会消耗模型额度。配置目录 `probe` 仅存放样例，实测包通过 `local_path` 加载，验证时可能提示配置目录上方没有 `SKILL.md`。

```bash
tools=project_doc/evals/t26-c
python3 "$tools/test_audit.py"
work="$(mktemp -d)"
mkdir "$work/source"
git archive v0.6.3:skills/common-develop-opt | tar -x -C "$work/source"
python3 "$tools/probe.py" "$work/source" "$work/trial"
(
  cd "$work/trial/probe" || exit 1
  skill-up validate evals/eval.yaml && skill-up run evals/eval.yaml --output-dir "$work/run"
)
python3 "$tools/audit.py" "$work/trial/common-develop-opt" "$work/run/iteration-1"
```

若有执行错误，复核脚本会保留该行并返回非零退出码。单独补测时给 `skill-up run` 加 `--include-case-name simple-bug` 并使用新输出目录，再给复核脚本传入对应轮次目录和 `--control-only simple-bug`。结果不得覆盖首轮。五项离线测试、配置复建、两份结果复算及 T26-B 原结果比对均通过。

CD-P0-01 已在 v0.6.2 关闭，CD-P2-14 继续延期。本次未改动运行包。
