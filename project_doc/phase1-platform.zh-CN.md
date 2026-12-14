# 第一阶段验证记录

2026 年 12 月 14 日 · [执行计划 T01–T04](../docs/skill-execution-plan.zh-CN.md#第一阶段安装后能直接开工) · 分支 `codex/phase1-platform`

这次用“订单列表按状态筛选”走了一遍创建、首次验证和两次接手。测试从空目录开始，每次调用都启动新的进程。它能检查命令能否直接执行、记录能否恢复。提示是否容易理解，还需要一位初次使用的同事实际试用。

## 测试发现的两个问题

**T01　解释器选错了。** 在 [7eccd27](https://github.com/szlwin/common-develop-opt/commit/7eccd27e5e4cd36b6cf7a9f26fd77919eae1a757) 上用虚拟环境启动，清掉 PATH 中的 Python 后，推荐命令仍调用 `python3`。Bash 退出码为 127。现在推荐命令使用当前解释器和安装包的绝对路径，内部验证直接传参数列表。旧任务按原命令查找证据，项目声明的命令继续使用原来的终端、目录、权限和超时设置。

**T02　Windows 读到了旧的资源路径。** [首次完整运行](https://github.com/szlwin/common-develop-opt/actions/runs/49122192651)中，两个 Windows 终端都完成了任务接手，但同一个资源缓存测试失败了。将映射从 `a.json` 改为 `b.json`，再还原修改时间，读取结果仍为 `a.json`。Windows 上的 `st_ctime` 记录创建时间。[修复](../skills/common-develop-opt/scripts/resource_paths.py)改为读取 Windows 提供的文件变更时间，保留原来的测试和缓存。

## 怎样核对三平台结果

[运行代码 e1a2b7d](https://github.com/szlwin/common-develop-opt/commit/e1a2b7d392bf5ff16fd4dd6b58b87c105517f400) · [对应测试记录](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604) · [分支最新运行](https://github.com/szlwin/common-develop-opt/actions?query=branch%3Acodex%2Fphase1-platform)

本轮三个系统的四组全量测试各执行 **382 项，全部通过，零跳过、零超时**。四组都恢复了同一个尝试编号，验证记录未重复。下表对应 `e1a2b7d`。后续提交的报告按各自的提交号单独生成。

每次运行都在仓库外安装包，在另一个目录创建虚拟环境，再从空项目启动。全量测试之后，另建没有安装依赖的环境，只通过 `PYTHONPATH` 提供依赖，复查帮助命令的子进程。四份全量报告必须来自同一次运行。

| 系统和终端 | Python | 通过 / 跳过 | 报告名称 |
|---|---|---|---|
| [Windows CMD](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604/job/151295683806) | 3.11.9 | 382 / 0 | `windows-latest-cmd` |
| [Windows PowerShell](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604/job/151295683714) | 3.11.9 | 382 / 0 | `windows-latest-powershell` |
| [macOS Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604/job/151295683702) | 3.11.9 | 382 / 0 | `macos-latest-bash` |
| [Linux Bash](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604/job/151295683653) | 3.11.18 | 382 / 0 | `ubuntu-latest-bash` |

[Windows 普通账户专项](https://github.com/szlwin/common-develop-opt/actions/runs/49181642604/job/151295683435)单列。11 个常规用例通过。第 12 个用例直接调用 Windows 接口，不使用开发者模式的免授权选项。系统返回 WinError 1314，只有该项跳过。早期日志中的用户名取自继承的环境变量，后续改为向 Windows 查询进程身份并校验账户名。

报告保留 14 天。`summary.json` 记录提交、系统、Python 版本、终端、实际执行数、失败批次、跳过、超时和接手结果。详细日志在 `full.json`，安装诊断在 `installation.json`，依赖隔离检查在 `pythonpath.json`。普通账户报告为 `limited.log`。只允许实际创建链接遇到 WinError 1314 时跳过该用例，其他错误按失败处理。

## T03　还没创建项目时怎样检查安装

按[安装指南](../INSTALL.md#check-setup-from-a-project-directory)在准备工作的目录运行 `wk doctor --installation --json`。若提示缺少依赖，先核对 `python`。用它安装依赖后，执行 `recheckCommand`。诊断不会自动安装软件、提升权限或创建任务。

[安装测试](../skills/common-develop-opt/tests/test_installation.py)覆盖了依赖缺失、包内容被改动、入口导入失败、项目环境声明冲突、目录权限不足和误用修复参数。项目建好后，原来的 `wk doctor --doc-root … --version …` 仍负责检查版本目录和任务记录。

## T04　怎样复现接手过程

在仓库根目录用已装好依赖的解释器执行下面的命令。Windows PowerShell 先设置 `$env:WK_SHELL = 'powershell'`。测试会创建临时安装目录和空项目，结束时清理。也可以照[首次使用示例](../README.zh-CN.md#首次使用的最小示例)手工操作。

```bash
python -m unittest discover -s skills/common-develop-opt/tests -p test_installed_handoff.py -v
```

[示例测试](../skills/common-develop-opt/tests/test_installed_handoff.py)没有预填任务计划、通过结论或证据。未提供分类时，预览要求补充 `--classification`，可执行动作列表为空。确认是新需求后，预览不写入文件，加 `--apply` 才创建任务。

下面是本机 Bash 日志。为保护本地路径，将临时目录前缀替换为 `<tmp>`，将实际虚拟环境解释器 `解释器 目录/bin/python` 的绝对路径替换为 `<python>`。工作目录为 `<tmp>/订单 服务`。执行时直接使用返回的命令，两次退出码都是 0。

```text
'<python>' '<tmp>/安装 目录/scripts/wk.py' begin -g ProjectManagerAgent --task-dir '<tmp>/订单 服务/project_doc/version/V_TEST/task/FEATURE-DESC-6DCFC830EE8C' --json
'<python>' '<tmp>/安装 目录/scripts/long_task.py' start-attempt -g RequirementConfirmationAgent --task-dir '<tmp>/订单 服务/project_doc/version/V_TEST/task/FEATURE-DESC-6DCFC830EE8C' --task-id TASK-FEATURE-DESC-6DCFC830EE8C-REQUIREMENT-CONFIRMATION
```

| 检查点 | macOS 本机结果 |
|---|---|
| 尝试编号 | `ATTEMPT-TASK-FEATURE-DESC-6DCFC830EE8C-REQUIREMENT-CONFIRMATION-I001-A001` |
| 首次验证 | `REQ-R01`，退出码 0，结果 `PASSED`，登记 `EVD-000001` |
| 后续状态 | `wk finish` 返回 2 和 `ACTIVE_ATTEMPT`。验证已登记，需求确认仍在进行 |
| 两次重新接手 | 都返回 `resumed=true`，尝试编号不变，仍只有一条验证记录，事件文件逐字节相同 |

## 本地复查

macOS 上使用 Python 3.9.6。包基线为 `DEVELOPMENT_CLEAN`，25 项自检、语义审计、39 个入口的 199 次帮助调用和 `quick_validate.py` 都通过了。完整测试覆盖 46 个模块。执行命令见[仓库维护说明](../AGENTS.md#运行验证)。

[验证命令测试](../skills/common-develop-opt/tests/test_wk_lifecycle_matrix.py)还检查了未声明命令不会启动、旧命令仍能登记证据。补测超时时，让真实子进程先输出 `42` 再等待 3 秒。设置 1 秒超时，验证结果为 124，已输出的 `42` 仍在记录中。

## 交接

代码和自动化验证由 Codex 执行。独立审查和新成员真人试用尚未进行。试用人应在自己的空项目里原样执行命令，记录任何不得不手改的地方。维护者复核后再决定是否合并。阶段一验收时仅推送了分支并运行 CI。[最终开发提交 66a124c 的五组检查](https://github.com/szlwin/common-develop-opt/actions/runs/49182567944)全部通过，普通账户核验为 `wkLimited`。后续已获合并和发布授权，版本说明见 [v0.3.0](../releases/v0.3.0.md)。

- **CD-P0-01**　原安全例外继续有效。
- **CD-P2-14**　外部进程并发修改 Git 暂存区的问题仍延期处理。
