"""Opt-in, bounded file observations. Never register capabilities or execute tools."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from xml.etree import ElementTree

SKIP = {"node_modules", "vendor", "target", "build", "dist", "venv", "__pycache__", "out"}
LOCKS = {"package-lock.json": "npm", "pnpm-lock.yaml": "pnpm", "yarn.lock": "yarn"}
SETTINGS = {"settings.gradle", "settings.gradle.kts"}
BUILDS = {"build.gradle", "build.gradle.kts"}
FILES = SETTINGS | BUILDS | LOCKS.keys() | {
    "pom.xml", "package.json", "go.mod", "pytest.ini", "pyproject.toml",
    "mvnw", "mvnw.cmd", "gradlew", "gradlew.bat",
}
MAX_BYTES = 512 * 1024
MAX_ENTRIES = 20000
MAX_FILES = 512


def _relative(base, path):
    return path.relative_to(base).as_posix()


def _inventory(root, unknown):
    """Do not follow links, including Windows junctions. Only retain supported files."""
    paths = set()
    count = 0

    def error(exc):
        unknown.append({"source": str(exc.filename), "reason": "目录无法读取"})

    for folder, dirs, files in os.walk(root, onerror=error):
        base = Path(folder)
        count += len(dirs) + len(files)
        if count > MAX_ENTRIES:
            unknown.append({"source": ".", "reason": "目录条目达到上限，未完成扫描"})
            break
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in SKIP)
        directory_names = set(dirs)
        for name in list(dirs) + sorted(files):
            directory = name in directory_names
            if not directory and name not in FILES and not name.endswith(".sql"):
                continue
            path = base / name
            try:
                if path.is_symlink() or path.resolve(strict=True) != path:
                    if directory:
                        dirs.remove(name)
                    unknown.append({"source": _relative(root, path), "reason": "跳过链接"})
                elif not directory and path.is_file():
                    paths.add(path)
                    if len(paths) >= MAX_FILES:
                        unknown.append({"source": ".", "reason": "候选文件达到上限，未完成扫描"})
                        return paths
            except (OSError, RuntimeError):
                if directory:
                    dirs.remove(name)
                unknown.append({"source": _relative(root, path), "reason": "路径无法核实"})
    return paths


def _read(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("文件超过 512 KiB")
    return data.decode("utf-8-sig")


def _launcher(folder, name, paths):
    wrapper = {"gradle": "gradlew", "mvn": "mvnw"}[name]
    if os.name == "nt":
        wrapper += ".bat" if name == "gradle" else ".cmd"
    return "./" + wrapper if folder / wrapper in paths else name


def _maven(path, text, paths, add, unknown):
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("不解析 XML 实体")
    project = ElementTree.fromstring(text)
    if project.tag.split("}")[-1] != "project" or not project.findtext("{*}artifactId"):
        raise ValueError("缺少 Maven 项目标识")
    modules = project.findall("{*}modules/{*}module")
    for item in modules:
        raw = (item.text or "").strip()
        if not raw or ".." in Path(raw).parts or Path(raw).anchor or "\\" in raw or "$" in raw:
            unknown(path, "无法确认模块 " + raw)
            continue
        pom = path.parent / raw / "pom.xml"
        if pom == path or pom not in paths:
            unknown(path, "找不到模块 " + raw)
            continue
        yield pom
    if modules or project.findtext("{*}packaging") == "pom":
        return
    tool = _launcher(path.parent, "mvn", paths)
    for kind, goal in (("build", "package"), ("test", "test")):
        add(path, kind, tool + " " + goal, "project.artifactId")


def _gradle(path, text, paths, add, unknown):
    # Only literal includes. Resolving arbitrary settings would execute project code.
    tool = _launcher(path.parent, "gradle", paths)
    text = re.sub(r"/\*.*?\*/|//[^\n]*", "", text, flags=re.S)
    if re.search(r"\bprojectDir\b|includeBuild\b", text):
        raise ValueError("自定义 Gradle 目录需要核对")
    # A control statement can govern the next line even without braces.
    # Do not try to evaluate conditions or expand multiline strings.
    if re.search(r"\b(?:if|else|when|for|while)\b|[\"']{3}", text):
        raise ValueError("Gradle 设置含控制语句或多行字符串，需核对模块")
    depth = 0
    for line in text.splitlines():
        line = line.strip()
        if depth or not re.match(r"include\b", line):
            if re.search(r"\binclude\b", line):
                unknown(path, "无法静态解析非顶层 include")
            depth += line.count("{") - line.count("}")
            continue
        names = line[len("include"):].strip().rstrip(";")
        if names.startswith("(") and names.endswith(")"):
            names = names[1:-1]
        for item in names.split(","):
            match = re.fullmatch(r"""(['"]):?([\w-]+(?::[\w-]+)*)\1""", item.strip())
            if not match:
                unknown(path, "无法静态解析 include")
                continue
            module = match[2]
            folder = path.parent.joinpath(*module.split(":"))
            builds = [folder / name for name in BUILDS if folder / name in paths]
            if len(builds) != 1:
                unknown(path, "无法确定构建文件 " + module)
                continue
            for kind in ("build", "test"):
                add(builds[0], kind, f"{tool} :{module}:{kind}", "include",
                    cwd=path.parent, moduleSource=path)


def _frontend(path, text, paths, add, conflict):
    from diagnostic_io import _object
    data = json.loads(text, object_pairs_hook=_object)
    if not isinstance(data, dict):
        raise ValueError("package.json 必须是对象")
    folder = path.parent
    managers = {folder / name: tool for name, tool in LOCKS.items() if folder / name in paths}
    if "packageManager" in data:
        manager = str(data["packageManager"]).split("@")[0]
        if manager not in LOCKS.values():
            raise ValueError("不支持的 packageManager")
        managers[path] = manager
    if len(set(managers.values())) > 1:
        conflict("包管理器声明不一致", managers)
        return
    if not isinstance(data.get("scripts"), dict):
        raise ValueError("缺少 scripts")
    manager = next(iter(managers.values()), "npm")
    deps = set()
    for section in ("dependencies", "devDependencies"):
        if isinstance(data.get(section), dict):
            deps.update(data[section])
    frameworks = [n for n in ("React", "TypeScript", "Vue") if n.lower() in deps]
    found = False
    for key, value in sorted(data["scripts"].items()):
        match = re.fullmatch(r"(build|test)(?::[\w-]+)*", key)
        if not match or not isinstance(value, str) or not value.strip():
            continue
        add(path, match[1], f"{manager} run {key}", "scripts." + key, frameworks=frameworks,
            managerSource=next(iter(managers), None))
        found = True
    if not found:
        raise ValueError("未声明可识别的 build 或 test 脚本")


def _dialects(text):
    # Hints only. Never return raw SQL, connection strings or database commands.
    sql = re.sub(r"/\*.*?\*/|--[^\n]*|'(?:''|[^'])*'", " ", text, flags=re.S)
    for name, pattern in (("MySQL", r"\b(?:AUTO_INCREMENT|ENGINE\s*=\s*InnoDB)\b"),
                          ("PostgreSQL", r"\b(?:BIGSERIAL|JSONB|SERIAL)\b")):
        if re.search(pattern, sql, re.I):
            yield name


def observe(root):
    unknowns, conflicts, suggestions, databases = [], [], [], []
    paths = _inventory(root, unknowns)
    parents = {}

    def unknown(path, reason):
        unknowns.append({"source": _relative(root, path), "reason": reason})

    def conflict(reason, sources):
        conflicts.append({"reason": reason, "sources": {_relative(root, p): v for p, v in sources.items()}})

    def add(path, kind, command, selector, cwd=None, **extra):
        row = {"kind": kind, "command": command, "selector": selector,
               "source": _relative(root, path), "cwd": _relative(root, cwd or path.parent)}
        row.update({k: _relative(root, v) if isinstance(v, Path) else v for k, v in extra.items()})
        suggestions.append(row)

    for path in sorted(paths):
        name = path.name
        if name in LOCKS or name in BUILDS or name.startswith(("mvnw", "gradlew")):
            continue
        try:
            text = _read(path)
            if name == "pom.xml":
                for child in _maven(path, text, paths, add, unknown):
                    parents[_relative(root, child)] = _relative(root, path)
            elif name in SETTINGS:
                _gradle(path, text, paths, add, unknown)
            elif name == "package.json":
                _frontend(path, text, paths, add, conflict)
            elif name == "go.mod":
                if not re.search(r"(?m)^\s*module[ \t]+\S+", text):
                    raise ValueError("缺少 module 声明")
                for kind in ("build", "test"):
                    add(path, kind, f"go {kind} ./...", "module")
            elif name in {"pytest.ini", "pyproject.toml"}:
                section = "pytest" if name == "pytest.ini" else "tool.pytest.ini_options"
                if not re.search(r"(?m)^\s*\[" + re.escape(section) + r"\]\s*$", text):
                    raise ValueError("未识别到 pytest 配置")
                add(path, "test", "python -m pytest", section)
            elif path.suffix == ".sql":
                names = list(_dialects(text))
                for dialect in names:
                    databases.append({"dialect": dialect, "source": _relative(root, path)})
                unknown(path, "仅有方言线索，需数据库负责人确认测试库和命令" if names else "无法判断数据库方言")
        except (OSError, UnicodeError, ElementTree.ParseError, json.JSONDecodeError, RecursionError):
            unknown(path, "无法读取或解析声明")
        except ValueError as exc:
            unknown(path, "重复的 JSON 键" if str(exc).startswith("DUPLICATE_JSON_KEY") else str(exc))

    for source in sorted({row["source"] for row in suggestions if "managerSource" in row and row["managerSource"] is None}):
        unknown(root / source, "未声明包管理器，需确认能否使用 npm")
    for row in suggestions:
        if row["source"] in parents:
            row["moduleSource"] = parents[row["source"]]
    if not suggestions and not unknowns and not conflicts:
        unknown(root, "未找到可识别的构建或测试声明")
    return {"authority": "DERIVED_NO_GATE", "readOnly": True, "requiresConfirmation": True,
            "suggestions": suggestions, "databases": databases, "unknowns": unknowns, "conflicts": conflicts}
