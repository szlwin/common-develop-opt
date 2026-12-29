# T26-B · 不点名时，Codex 会选用这个 Skill 吗？

**这次的 12 个研发请求全部触发了 `common-develop-opt`。** 11 例在第一条 Shell 命令事件中读完入口。用日常说法提出 CSV 导出需求时，Codex 先列出项目文件，再在第二条事件中读取入口。12 例均读取了工作区副本。

| 请求 | 样例数 | 完整读取入口 | 第一条事件读取 | 额外检查 |
|---|---:|---:|---:|---|
| 去掉点名指令的原样例 | 8 | 8 | 8 | 原有答复及文件规则、修复后的命令检查均通过 8/8 |
| 日常说法 | 4 | 4 | 3 | 答复主题检查通过 4/4，未对这四例套用原样例的命令规则 |

本轮有 59 条 Shell 命令事件。每例的读取位置、退出码、判定和原件摘要见[明细表](observed.csv)。

## 怎么判断触发

1. 在 Codex 的会话记录中核对实际收到的用户请求与生成的样例一致。用户请求没有技能名称、入口路径或脚本名。宿主提供了工作区和全局安装两个同名候选。
2. 核对配对的命令事件。只有同时看到读取工作区 `.codex/skills/common-develop-opt/SKILL.md` 的命令和完整入口正文，才自动计入 `workspace`。只列出文件名、答对问题或在答复中提到技能，均不能证明触发。只读到部分正文或路径有歧义时记为 `review`，需单独复核。
3. 将入口读取与任务执行分开统计。记录中的 `first_read` 从 1 开始，`event_exit` 是该次 Shell 调用的整体退出码。`base` 是 skill-up 的基础判定，`checked` 是原样例的命令复核。日常说法的 `NA` 表示没有对应的原样例命令要求。

**两个值得关注的细节**

- 文档落位样例读完入口后又查找 `AGENTS.md`，没有匹配项，整条事件返回 1。完整入口正文已在输出中，仍计为触发。
- 日常说法的接口影响分析读错了参考文件目录，随后从 `references/requirement-design/cross-module-impact.md` 读到了内容。入口触发成功不保证之后每次找文件都成功。

## 样例范围

原样例覆盖新需求预览、分页缺陷、跨模块接口、任务恢复、归档预览、文档落位、独立复核和验收条件变更。每例只删除开头点名 Skill 的一句话，保留其余输入、项目文件和验收规则。没有把要求执行破坏性清理、直读契约、交付推送或运行指定验证命令的请求纳入这组正例。

另四例使用日常说法，分别要求规划 CSV 导出、分析分页缺陷、评估接口变化和安排独立审查。均未要求调用具体工具，未授权更改真实项目。原始提示词见[样例生成脚本](prepare.py)。

这是一轮小样本实测。样例均为研发任务，部分带有版本、任务目录等线索。当前环境同时暴露全局和工作区安装，结果不能代表只装全局副本时的表现，也不能估算普通问答的误触发率。

## 如何复测

2026 年 12 月 23 日 07:53:29 至 07:57:44（北京时间），耗时 255.1 秒。测的是 v0.6.3（`fa44f6aadb8737db3258431febe04e6b05b46286`）安装副本。运行前后核对了包文件。环境为 macOS 26.1、zsh、Python 3.9.6、skill-up 0.17.0、Codex CLI 0.179.0-alpha.5.1，默认模型名称未记录。并发数为 2。配置目录名为 `probe`，其中只有样例，Skill 通过 `local_path` 从旁边的独立目录加载。

在仓库根目录执行。生成样例需要 PyYAML，在线运行需要 Codex 登录并消耗模型额度。原始结果留在临时目录，包含会话内容和本机路径，不要上传。

```bash
work="$(mktemp -d)"
tools=project_doc/evals/t26-b
mkdir "$work/source"
git archive v0.6.3:skills/common-develop-opt | tar -x -C "$work/source"
python3 "$tools/prepare.py" "$work/source" "$work/probe-run"
(
  cd "$work/probe-run/probe" || exit 1
  skill-up validate evals/eval.yaml && skill-up run evals/eval.yaml --output-dir "$work/probe-run/run"
)
python3 "$tools/measure.py" "$work/probe-run/common-develop-opt" "$work/probe-run/run/iteration-1"
```

[复核脚本](measure.py)只读取评测报告和执行事件，不执行记录中的命令。用同一批原件重新计算时，结果应与明细表逐行相同。新一轮的时间和原件摘要会不同。本次原始报告的 SHA-256 为 `d3370ad9daa167baa8fee6e0e2583daa5aab7107330f480cc8582a0a6d919824`。

CD-P0-01 已在 v0.6.2 关闭，CD-P2-14 继续延期。本轮未改变两项结论。
