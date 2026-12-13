"""Read-only installation checks. Keep imports usable without site-packages."""
from __future__ import annotations

import codecs
from importlib import metadata
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import Any

from .command_paths import SCRIPTS, render_command

ROOT = SCRIPTS.parent


def pip_command() -> str:
    return render_command([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])


def _dependency() -> str:
    requirement = (ROOT / "requirements.txt").read_text(encoding="utf-8").strip()
    match = re.fullmatch(r"jsonschema>=(\d+)\.(\d+),<(\d+)", requirement)
    if not match:
        raise ValueError(f"无法核对依赖版本范围 {requirement}")
    from jsonschema import Draft202012Validator
    installed = metadata.version("jsonschema")
    major, minor, upper = map(int, match.groups())
    version = tuple(map(int, installed.split(".")[:2]))
    if not (major, minor) <= version < (upper, 0):
        raise ValueError(f"jsonschema {installed} 不满足 {requirement}")
    return f"jsonschema {installed} ({Draft202012Validator.__name__})"


def _manifest() -> str:
    from checks._check_skill.manifest import manifest_diff
    diff = manifest_diff((ROOT / "FILE_MANIFEST.sha256").read_text(encoding="utf-8"))
    if any(diff.values()):
        raise ValueError(str({k: v[:5] if isinstance(v, list) else v for k, v in diff.items() if v}))
    return "文件与清单一致"


def _run(args: list[str]) -> str:
    result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    if result.returncode:
        raise ValueError(f"exit {result.returncode} {result.stderr[-500:]}")
    return result.stdout.strip()


def inspect(project_root: Path, agent: str) -> dict[str, Any]:
    from runtime.project_environment import environment_health
    root = project_root.resolve()
    retry = render_command([sys.executable, str(SCRIPTS / "wk.py"), "doctor", "-g", agent,
                            "--installation", "--project-root", str(root), "--json"])
    checks = []

    def check(name, probe, impact, remedy):
        try:
            message = probe()
            status = "PASSED"
        except (ImportError, OSError, ValueError, subprocess.SubprocessError) as exc:
            status = "WARNING" if name == "symlink" and getattr(exc, "winerror", None) == 1314 else "FAILED"
            message = f"{exc}。影响{impact}。{remedy}"
        checks.append({"id": name, "status": status, "message": message})

    def python_version():
        if sys.version_info < (3, 9):
            raise ValueError(sys.version)
        return f"{sys.executable} ({sys.version.split()[0]})"

    def encoding():
        names = [sys.getfilesystemencoding(), sys.stdout.encoding, sys.stderr.encoding]
        if not all(name and codecs.lookup(name).name == "utf-8" for name in names):
            raise ValueError(str(names))
        return "UTF-8"

    def access(*, link=False):
        with tempfile.TemporaryDirectory(dir=root, prefix=".wk-") as directory:
            sample = Path(directory) / "读写 测试"
            sample.write_text("测试", encoding="utf-8")
            if link:
                alias = sample.with_name("link")
                alias.symlink_to(sample)
                sample = alias
            if sample.read_text(encoding="utf-8") != "测试":
                raise ValueError("临时文件内容不一致")
        return str(root)

    def environment():
        result = environment_health(root)
        if result["errors"]:
            raise ValueError(", ".join(result["errors"]))
        return "项目声明一致" if result["projection"]["structuredCapabilitySourcePresent"] else "未声明项目环境，可稍后配置"

    check("python", python_version, "脚本启动", "请使用 Python 3.9 或更新版本。")
    check("dependency", _dependency, "Schema 校验", f"请在当前解释器中安装依赖，可运行 {pip_command()}")
    check("manifest", _manifest, "安装包完整性", "请从同一版本重新复制完整安装包，将虚拟环境移到包外。")
    check("git", lambda: _run(["git", "--version"]), "验证记录和本地提交", "请安装 Git 并检查 PATH。")
    check("utf8", encoding, "中文路径和终端输出", "请设置 PYTHONUTF8=1 后重新启动。")
    check("directory", access, "项目文件读写", "请用 --project-root 指向已有且可写的目录。")
    check("symlink", lambda: access(link=True), "符号链接测试", "请在允许创建符号链接的目录或账户下复查。")
    check("cli", lambda: _run([sys.executable, str(SCRIPTS / "wk.py"), "help", "-g", agent, "--json"]) and "wk help",
          "命令行启动", "请检查安装目录和上述依赖检查结果。")
    check("environment", environment, "项目能力选择", "请核对 project_env.md 和 harness_env.md 中的能力声明。")
    return {"status": "FAILED" if any(c["status"] == "FAILED" for c in checks) else "PASSED",
            "readOnly": True, "python": sys.executable, "projectRoot": str(root),
            "checks": checks, "recheckCommand": retry}
