# Git、交付与恢复

## 快速规则

先确认当前任务的输入、revision、允许范围和停止条件。机器字段和参数边界统一见 [机器字段与状态边界](core/machine-boundaries.md)。

## 详细规则

阶段门禁通过后，按用户选择创建本地 checkpoint。`git push` 必须由用户明确启用并满足既有门禁；禁止隐式 merge、Release、部署和覆盖用户变更。

- 准备提交时，先核对[提交条件](git-delivery/git-checkpoint-core.md)，再查[操作步骤](git-delivery/git-checkpoint.md)。
- 恢复任务时，按需查阅[工作模式](core/work-mode-core.md)、[阶段流转](core/lifecycle-core.md)和[长任务记录](recovery-archive/long-task-core.md)。

## 交付前检查

先区分用户提供的测试结论和本次实际执行的检查。缺少任务目录时，说明哪些门禁无法核实，不自行补跑项目代码。每项检查单独执行，避免后一条命令的成功掩盖前面的错误。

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
