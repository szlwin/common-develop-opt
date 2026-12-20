#!/usr/bin/env python3
"""Project technology-neutral capability projection from existing environment documents."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path, PureWindowsPath
from typing import Any

from document_core import agent_context
from document_core import simple_yaml

BLOCK_RE = re.compile(
    r"```(?P<format>json|yaml)\s+common-develop-capabilities\s*\n(?P<body>.*?)\n```",
    re.DOTALL | re.IGNORECASE,
)


class ProjectEnvironmentError(ValueError):
    pass


def _candidate_paths(project_root: Path, version: str = "", *, doc_root: Path | None = None) -> list[Path]:
    roots = [project_root, doc_root or project_root / "project_doc"]
    if doc_root is None and project_root.name == "project_doc":
        roots = [project_root]
    result: list[Path] = []
    for root in roots:
        result.extend([root / "project_env.md", root / "harness_env.md"])
        if version:
            result.extend([
                root / "version" / version / "project_env.md",
                root / "version" / version / "harness_env.md",
            ])
    seen: set[Path] = set()
    return [p for p in result if not (p in seen or seen.add(p))]


def _load_block(path: Path) -> dict[str, Any] | None:
    text = path.read_text(encoding="utf-8")
    matches = list(BLOCK_RE.finditer(text))
    if not matches:
        return None
    if len(matches) != 1:
        raise ProjectEnvironmentError(f"{path}: expected at most one common-develop-capabilities block")
    match = matches[0]
    body = match.group("body")
    try:
        value = json.loads(body) if match.group("format").lower() == "json" else simple_yaml.loads(body)
    except (json.JSONDecodeError, simple_yaml.YamlError) as exc:
        raise ProjectEnvironmentError(f"{path}: invalid capability block: {exc}") from exc
    if not isinstance(value, dict):
        raise ProjectEnvironmentError(f"{path}: capability block must be a mapping")
    capabilities = value.get("capabilities", value)
    if not isinstance(capabilities, dict):
        raise ProjectEnvironmentError(f"{path}: capabilities must be a mapping")
    return capabilities


def project_capabilities(project_root: Path, *, version: str = "") -> dict[str, Any]:
    project_root = Path(project_root).resolve()
    return _project_capabilities(project_root, version, _candidate_paths(project_root, version))


def _project_capabilities(project_root, version, paths):
    sources: list[dict[str, Any]] = []
    merged: dict[str, dict[str, Any]] = {}
    conflicts: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        capabilities = _load_block(path)
        sources.append({"path": str(path), "structured": capabilities is not None})
        if capabilities is None:
            continue
        for name, definition in capabilities.items():
            if not isinstance(name, str) or not name.strip() or not isinstance(definition, dict):
                raise ProjectEnvironmentError(f"{path}: each capability must be a named mapping")
            normalized = dict(definition)
            normalized.setdefault("available", True)
            normalized["source"] = str(path)
            prior = merged.get(name)
            if prior is not None:
                comparable_prior = {k: v for k, v in prior.items() if k != "source"}
                comparable_new = {k: v for k, v in normalized.items() if k != "source"}
                if comparable_prior != comparable_new:
                    conflicts.append(name)
                    continue
            merged[name] = normalized
    available = sorted(name for name, item in merged.items() if item.get("available") is True)
    unavailable = sorted(name for name, item in merged.items() if item.get("available") is not True)
    return {
        "status": "BLOCKED" if conflicts else "PASSED",
        "projectRoot": str(project_root),
        "version": version,
        "sources": sources,
        "capabilities": merged,
        "availableCapabilities": available,
        "unavailableCapabilities": unavailable,
        "conflicts": sorted(set(conflicts)),
        "structuredCapabilitySourcePresent": any(item["structured"] for item in sources),
        "machineSource": "project_env.md / harness_env.md common-develop-capabilities block",
    }


def environment_health(project_root: Path, *, version: str = "") -> dict[str, Any]:
    projection = project_capabilities(project_root, version=version)
    checks: list[dict[str, Any]] = []
    errors: list[str] = []
    warnings: list[str] = []
    checks.append({
        "id": "capability-source",
        "status": "PASSED" if projection.get("structuredCapabilitySourcePresent") else "NOT_DECLARED",
        "detail": "structured common-develop-capabilities block present" if projection.get("structuredCapabilitySourcePresent") else "no structured capability block declared",
    })
    conflicts = list(projection.get("conflicts") or [])
    checks.append({"id": "capability-conflicts", "status": "FAILED" if conflicts else "PASSED", "items": conflicts})
    errors.extend(f"conflicting capability declaration: {name}" for name in conflicts)
    for name, definition in (projection.get("capabilities") or {}).items():
        if not isinstance(definition, dict):
            errors.append(f"capability {name} definition must be an object")
            continue
        available = definition.get("available")
        if not isinstance(available, bool):
            errors.append(f"capability {name}.available must be boolean")
        for command_key in ("command", "adapterCommand"):
            if command_key in definition and (not isinstance(definition.get(command_key), str) or not str(definition.get(command_key)).strip()):
                errors.append(f"capability {name}.{command_key} must be a non-empty string when declared")
    checks.append({
        "id": "capability-shape",
        "status": "FAILED" if any(item.startswith("capability ") for item in errors) else "PASSED",
    })
    if not projection.get("structuredCapabilitySourcePresent"):
        warnings.append("no structured capability source is declared; commands may still be read manually from project environment docs")
    return {
        "status": "FAILED" if errors else "PASSED",
        "projection": projection,
        "checks": checks,
        "errors": errors,
        "warnings": warnings,
    }


def validation_capabilities(root: Path, doc_root: Path, version: str) -> dict[str, Any]:
    """Read the actual task's environment without following redirected sources."""
    from runtime.project_discovery import MAX_BYTES
    paths = _candidate_paths(root, version, doc_root=doc_root)
    for path in paths:
        if path.resolve() != path or (path.exists() and (not path.is_file() or path.stat().st_size > MAX_BYTES)):
            raise ProjectEnvironmentError("验证环境声明不能使用链接或非文件路径。")
    return _project_capabilities(root, version, paths)


def _declared_directory(root: Path, raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or PureWindowsPath(raw).anchor:
        return None
    relative = Path(raw.replace("\\", "/"))
    if ".." in relative.parts:
        return None
    path = root / relative
    try:
        if path.resolve(strict=True) == path and path.is_dir():
            return relative.as_posix()
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _command_conflicts(root, capabilities, suggestions):
    # A manifest can offer several scripts for the same purpose. An explicit
    # choice of one of them is sufficient for this directory.
    for key in ("build", "test"):
        definition = capabilities.get(key)
        if not definition:
            continue
        source = Path(definition["source"]).relative_to(root).as_posix()
        cwd = _declared_directory(root, definition.get("cwd", "."))
        if cwd is None:
            yield {"source": source, "capability": key, "reason": "cwd 必须指向项目内的有效相对目录"}
            continue
        groups = {}
        for row in suggestions:
            if row["kind"] == key and ("cwd" not in definition or cwd == row["cwd"]):
                groups.setdefault(row["cwd"], []).append(row)
        declared = definition.get("command")
        for folder, choices in groups.items():
            if definition["available"] is True and ("command" not in definition or
                    (cwd == folder and any(declared == row["command"] for row in choices))):
                continue
            yield {"source": source, "capability": key, "cwd": cwd, "command": declared,
                   "available": definition["available"], "inferred": choices,
                   "reason": "项目声明和建议不同，请维护者确认"}


def discover_commands(project_root: Path, *, version: str = "", changed_module: str | None = None,
                      excluded=()) -> dict[str, Any]:
    """Compare opt-in observations with declarations without merging the two."""
    from runtime.project_discovery import MAX_BYTES, observe

    root = project_root.resolve(strict=True)
    if not root.is_dir() or (version and (version in (".", "..") or "/" in version or "\\" in version or ":" in version)):
        raise ProjectEnvironmentError("项目目录或版本无效")
    report = observe(root, changed_module=changed_module, excluded=excluded)
    report["projectRoot"] = str(root)
    paths = []
    conflicts = report["conflicts"]
    for path in _candidate_paths(root, version):
        source = path.relative_to(root).as_posix()
        try:
            if path.resolve() != path or (path.is_file() and path.stat().st_size > MAX_BYTES):
                conflicts.append({"source": source, "reason": "环境声明为链接或超过大小限制"})
                continue
        except (OSError, RuntimeError):
            conflicts.append({"source": source, "reason": "环境声明无法核实"})
            continue
        paths.append(path)
    try:
        projection = _project_capabilities(root, version, paths)
    except (OSError, ValueError, RecursionError):
        conflicts.append({"reason": "环境声明无法解析，请运行 wk env --check"})
    else:
        for key in projection["conflicts"]:
            conflicts.append({"reason": "项目环境声明不一致，请运行 wk env --check",
                              "capability": key, "sources": [s["path"] for s in projection["sources"] if s["structured"]]})
        conflicts.extend(_command_conflicts(root, projection["capabilities"], report["suggestions"]))
    report["status"] = ("BLOCKED" if report["conflicts"] else "UNKNOWN" if not report["suggestions"]
                        or (changed_module is not None and "moduleImpact" not in report)
                        else "PARTIAL" if report["unknowns"] else "PASSED")
    return report


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    status = commands.add_parser("status", help="project environment capabilities without technology assumptions")
    agent_context.add_agent_argument(status)
    status.add_argument("--project-root", required=True)
    status.add_argument("--version", default="")
    status.add_argument("--json", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        agent = agent_context.authorize_command(args, "project_environment", "status", declared=True)
        payload = project_capabilities(Path(args.project_root), version=args.version)
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"ENV {payload['status']} root={payload['projectRoot']}")
            for name in payload["availableCapabilities"]:
                print(f"AVAILABLE {name}")
            for name in payload["unavailableCapabilities"]:
                print(f"UNAVAILABLE {name}")
            for name in payload["conflicts"]:
                print(f"CONFLICT {name}")
        return 2 if payload["status"] == "BLOCKED" else 0
    except (ProjectEnvironmentError, agent_context.AgentAuthorizationError, OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
