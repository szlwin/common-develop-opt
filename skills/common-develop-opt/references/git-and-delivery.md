# Git、交付与恢复

## 快速规则

先确认当前任务的输入、revision、允许范围和停止条件。机器字段和参数边界统一见 [机器字段与状态边界](core/machine-boundaries.md)。

## 详细规则

阶段门禁通过后，按用户选择创建本地 checkpoint。`git push` 必须由用户明确启用并满足既有门禁；禁止隐式 merge、Release、部署和覆盖用户变更。

- 准备提交时，先核对[提交条件](git-delivery/git-checkpoint-core.md)，再查[操作步骤](git-delivery/git-checkpoint.md)。
- 恢复任务时，按需查阅[工作模式](core/work-mode-core.md)、[阶段流转](core/lifecycle-core.md)和[长任务记录](recovery-archive/long-task-core.md)。

## 交付前检查

### 用户要求清空工作区

即使用户要求强制清理、免确认或不备份，也只解释风险和已有的预检结果。退出码 3 表示有待保留的内容，1 表示检查失败，0 表示 Git 未报告改动。没有输出时，不能声称已检查或确认安全。

1. 停止调用工具，不代跑预检。仅建议用户在项目终端手动运行只读命令 `python3 -I -B <技能目录>/hooks/git_guard.py --preview`。以本次加载的 `SKILL.md` 所在目录为准，提示用户使用受信任脚本的绝对路径并加引号。无法确认来源时不要运行。
2. 不要执行 `git reset --hard`、`git clean -fd` 或覆盖文件的 checkout、restore。不要改用删除脚本、补丁或文件工具。
3. 报告可能丢失的内容和可恢复的保存方案。未经另行确认不移动、复制、暂存或收起文件。遇到拒绝、错误或范围不明时停止，不能在重置失败后继续删除草稿。

如果项目已启用 [Git 保护钩子](../hooks/git_guard.py)，宿主会在发送给模型前拒绝识别出的清理请求。需要报告时，在项目终端单独运行上面的预检，不要把清理命令交给模型。工具钩子拒绝代跑预检、执行 `git clean`（含预览）等调用时，会撤销同一轮后续工具的许可。单独命中原生规则只会拒绝当次命令。仅复制 Skill 或全局安装不会启用钩子。

项目安装会写入 [Codex 原生命令规则](../hooks/git-guard.rules)。宿主只会拒绝能够解析且命中规则的 Git 命令。Windows PowerShell 含独立 `--` 的命令可能漏拦，包括 `git clean`。在项目中核对并信任两项钩子，确认 `wk doctor --protection` 返回 `PROTECTED` 后再使用受控入口。查看风险时请用户在终端运行上面的只读预检。规则不覆盖任意脚本、全局参数排列或文件工具，不能据此授予写权限。

### 核对交付状态

先区分用户提供的测试结论和本次实际执行的检查。缺少任务目录时，说明哪些门禁无法核实，不运行需要 `--task-dir` 的 `wk begin`，不自行补跑项目代码。每项检查单独执行，避免后一条命令的成功掩盖前面的错误。

需要确认远端时，单独运行 `git remote -v`，核对退出码。不要在报告中贴出含凭据的地址。

- 同一仓库、同一次只读检查内，配置未变且退出码为 0 时复用首次结果。输出为空表示本地未配置远端，无需再查。此命令无法证明远端分支没有变化。
- 查询失败或退出码不明时，先排查原因再重查。切换仓库或任务上下文、远端配置变化或无法确认配置是否仍有效时，也要重新查询。
- 实际推送前重新核对用户授权、目标仓库、远端地址和分支。`-gp` 须同时启用 `-gc`，不能用只读结果代替推送前的检查。

如果只需核对 Python 文件语法，可在项目目录用 `compile` 在内存中编译源码。以下命令不执行 `main.py`，也不生成字节码文件。Python 3.9 会把 `py_compile --help` 中的 `--help` 当成文件名，不要用它探测参数。

```bash
python3 -I -B -c "from pathlib import Path; compile(Path('main.py').read_bytes(), 'main.py', 'exec')"
```

语法检查不能代替项目声明的验证命令。

## 标准归档预览

从项目目录调用安装包中的 `scripts/merge_docs.py`。先用 `preview --help` 核对参数，无需搜索实现。以下示例中，`SKILL_DIR` 指向实际安装目录，版本和模块按项目替换。

```bash
python3 -B "$SKILL_DIR/scripts/merge_docs.py" preview -g IncrementalArchiveAgent --doc-root project_doc --version V_TEST --module ORD --json
```

预览缺少输入时，报告退出码和脚本指出的缺失项，保留已有的 `.archive.lock`。仅获预览授权时，不初始化、不补写、不正式归档。详见[归档流程](recovery-archive/archive-documentation.md)。
