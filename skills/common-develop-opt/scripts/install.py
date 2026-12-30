"""Install a reviewed Skill, roll back an installation or start a checked project session."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime._wk import protection, setup_skill


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--global", dest="globally", action="store_true", help="install in the user home only")
    scope.add_argument("--project", type=Path, help="set read-only defaults, Git deny rules and project hooks, including in-place setups")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--rollback", metavar="ID", help="restore package and hook configuration from backup")
    action.add_argument("--launch", action="store_true", help="start Codex only after verifying project hooks")
    parser.add_argument("--write", action="store_true", help="request workspace-write with --launch")
    args = parser.parse_args(argv)
    if args.write and not args.launch or args.launch and args.globally:
        parser.error("--write requires --launch and --launch requires --project")
    try:
        if args.launch:
            return protection.launch(args.project, write=args.write)
        root = Path.home() if args.globally else args.project
        if args.globally and Path(os.getenv("CODEX_HOME") or root / ".codex").resolve() != (root / ".codex").resolve():
            raise ValueError("检测到自定义 CODEX_HOME，请确认安装位置，未改动默认目录")
        token = setup_skill.install(root, globally=args.globally, rollback=args.rollback)
        print("安装目录", setup_skill.destination(root.resolve(), args.globally))
        if token:
            print("回滚编号", token)
        else:
            print("已是相同版本和配置")
        if args.rollback:
            print("RESTORED 文件已恢复，保护状态另行检查。")
        if args.globally:
            print("仅处理全局 Skill，未配置任何项目的保护。")
            if not args.rollback:
                print("UNPROTECTED 全局安装不限制项目写入。请从已审查的副本运行 install.py --project 项目路径。")
        else:
            report = protection.inspect(root)
            if args.rollback and report.get("reason") == "VERSION_MISMATCH":
                print("保护尚未验证，请使用恢复版本对应的已审查工具重新检查。")
                return 0
            print(report["status"], report["message"])
            if not args.rollback:
                print("使用受控入口前，请核对并信任两项项目钩子。规则文件不能替代沙箱和钩子。")
                if os.name == "nt":
                    print("Windows PowerShell 含独立 -- 的 Git 命令可能漏拦。请确认保护状态为 PROTECTED。")
                if "codex.readOnlyDefault" in report["checks"]:
                    print("宿主已读取项目只读默认设置。显式沙箱选项可覆盖默认值。")
                else:
                    print("宿主尚未确认只读默认设置，请勿在可写会话中清理。")
            if report["status"] == "BROKEN":
                return 2
            if report["status"] != "PROTECTED" and not args.rollback:
                if report["status"] == "UNTRUSTED":
                    print("请在新会话通过 /hooks 核对并信任两项项目钩子，再运行 wk doctor --protection。")
                return 2
        return 0
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, subprocess.SubprocessError) as error:
        print("操作停止", error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
