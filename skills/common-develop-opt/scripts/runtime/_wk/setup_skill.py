"""Install from a reviewed source tree. Never grant Codex trust or run project code."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import tempfile
import uuid

from . import protection
from .protection import ROOT, local, digest, verify, identity, project_file, POLICY_PATH, RULES_PATH

NAME = "common-develop-opt"


def destination(root, globally):
    if not globally:
        return local(root, f".agents/skills/{NAME}")
    target = local(root, ".codex/skills") / NAME
    # Some existing installations use Codex's alias to the same home directory.
    if target.is_symlink():
        canonical = local(root, f".agents/skills/{NAME}")
        if target.resolve(strict=True) == canonical:
            return canonical
    return local(root, f".codex/skills/{NAME}")


def read_config(path):
    if path is None or not path.exists():
        return None
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("hooks.json 必须是普通文件")
    return path.read_bytes()


def write_config(path, raw, *, expected):
    def check():
        if read_config(local(path.parent.parent, ".codex/hooks.json")) != expected:
            raise ValueError("钩子配置被其他进程改动，保留现有内容")

    if raw is None:
        check()
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(raw)
    try:
        check()
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def defaults():
    return {POLICY_PATH: protection.DEFAULT_POLICY, RULES_PATH: protection.RULES.read_bytes()}


def check_files(root, expected):
    for name, raw in expected.items():
        if project_file(root, name) != raw:
            raise ValueError(f"安装期间项目 {name} 已变化，拒绝覆盖")


@contextmanager
def change_default(root, name, before, after):
    """Create or remove only our exact default. Keep later edits on failure."""
    check_files(root, {name: before})
    path = local(root, name)
    template = defaults()[name]
    if before is None and after == template:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with local(root, name).open("xb") as stream:
            stream.write(after)
    elif before == template and after is None:
        path.unlink()
    else:
        raise ValueError(f"拒绝改写项目 {name}")
    try:
        yield
    except BaseException:
        if project_file(root, name) == after:
            if before is None:
                local(root, name).unlink()
            else:
                with local(root, name).open("xb") as stream:
                    stream.write(before)
        raise


def exclude_private_files(root, *, created):
    # These machine-specific files may contain previous user commands and paths.
    # Never follow a worktree's .git pointer or edit shared .gitignore rules.
    if not local(root, ".git").is_dir():
        return
    path = local(root, ".git/info/exclude")
    path.parent.mkdir(exist_ok=True)
    if path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError("无法安全更新本地 Git 排除列表")
    existing = path.read_bytes().splitlines() if path.exists() else []
    lines = [b"/.codex/git-guard/", b"/.codex/git-guard-state/", b"/.codex/hooks.json"]
    lines.extend(b"/" + name.encode() for name in created)
    missing = [rule for rule in lines if rule not in existing]
    if missing:
        with path.open("ab") as stream:
            stream.write(b"\n# Local common-develop-opt protection\n" + b"\n".join(missing) + b"\n")


def prepare_hooks(root, before):
    config = protection.decode(before if before is not None else b'{"hooks":{}}')
    state = local(root, ".codex/git-guard-state")
    if state.exists() and not state.is_dir():
        raise ValueError("状态路径不是目录")
    snapshot = protection.snapshot(root)
    if not snapshot.exists():
        snapshot.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with snapshot.open("xb") as stream:
            stream.write(protection.HOOK.read_bytes())
        snapshot.chmod(0o400)
    expected = protection.definitions(root)
    for event, new in expected.items():
        groups = config["hooks"].setdefault(event, [])
        existing = []
        for index, group in enumerate(groups):
            for handler in group["hooks"]:
                command = str(handler.get("command", ""))
                if "git_guard.py" not in command:
                    continue
                # Only supersede our own standalone, project-bound handlers.
                option = "--guard-turn" if event == "PreToolUse" else "--prompt"
                prefix = str(root / ".codex/git-guard")
                if os.name != "nt":
                    words = shlex.split(command)
                    valid = (len(words) in (5, 6) and words[1:3] == ["-I", "-B"]
                             and words[4] == option and words[3].startswith(prefix + "/")
                             and re.fullmatch(r"[0-9a-f]{16}/hooks/git_guard.py", words[3][len(prefix)+1:])
                             and (words[5:] == [str(state)] or len(words) == 5 and option == "--prompt"))
                else:
                    valid = re.fullmatch(r'(?:"[^"]+"|[^" ]+) -I -B "?'
                                         + re.escape(prefix) + r'\\[0-9a-f]{16}\\hooks\\git_guard\.py"? '
                                         + option + r' "?' + re.escape(str(state)) + '"?', command)
                if (not valid or len(group["hooks"]) != 1 or set(group) != {"hooks"}
                        or handler.get("type") != "command"
                        or not set(handler) <= {"type", "command", "timeout", "onFailure"}):
                    raise ValueError("遇到自定义 git_guard.py 钩子，请先核对来源")
                existing.append(index)
        if len(existing) > 1:
            raise ValueError(f"{event} 有多项旧保护配置，请先核对")
        if existing:
            groups[existing[0]] = new[0]
        else:
            groups.extend(new)
    if before is not None and protection.decode(before) == config:
        return before
    return (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode()


@contextmanager
def exclusive(storage):
    storage.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = storage / ".installing"
    try:
        lock.mkdir()
    except FileExistsError:
        raise ValueError("存在未完成的安装，请核对备份目录") from None
    try:
        yield
    finally:
        lock.rmdir()


def snapshot_digests(storage, raw):
    """Pin the managed files referenced by the saved configuration, not just its text."""
    if raw is None:
        return {}
    groups = protection.decode(raw)["hooks"]
    result = {}
    for event in protection.EVENTS:
        for group in groups.get(event, []):
            for handler in group["hooks"]:
                command = str(handler.get("command", ""))
                if "git_guard.py" not in command:
                    continue
                match = re.search(r"[\\/]git-guard[\\/]([0-9a-f]{16})[\\/]hooks[\\/]git_guard\.py", command)
                if not match:
                    raise ValueError("无法确认备份中的受管脚本路径")
                key = match.group(1)
                script = local(storage.parents[2], f".codex/git-guard/{key}/hooks/git_guard.py")
                info = script.stat()
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o222:
                    raise ValueError("备份引用的受管脚本不再是独立只读文件")
                result[key] = digest(script.read_bytes())
                if not result[key].startswith(key):
                    raise ValueError("备份引用的受管脚本已变化")
    return result


def restore_source(storage, token, target, current, before, files):
    if not re.fullmatch("[0-9a-f]{32}", token):
        raise ValueError("回滚编号无效")
    backup = local(storage, token)
    record = json.loads(local(backup, "receipt").read_bytes())
    if (record["target"] != str(target) or record["installed"] != current
            or record["configured"] != digest(before)):
        raise ValueError("安装目录或钩子配置已变化，拒绝覆盖")
    restored = files.copy()
    # Receipts predating rule installation never own a project rules file.
    for name, key, previous in ((POLICY_PATH, "policy", "previousPolicy"),
                                (RULES_PATH, "rules", "previousRules")):
        if key not in record:
            continue
        if name not in files or record[key] != digest(files[name]):
            raise ValueError(f"项目 {name} 已变化，拒绝回滚")
        if record[previous] != record[key]:
            template = defaults()[name]
            restored[name] = template if files[name] is None else None
            if digest(restored[name]) != record[previous] or files[name] not in (None, template):
                raise ValueError(f"项目 {name} 备份记录不符")
    package = target if record.get("configOnly") else local(backup, "package")
    saved = read_config(local(backup, "hooks.previous"))
    if record["previous"] != identity(package) or record["original"] != digest(saved):
        raise ValueError("备份内容与记录不一致")
    if record.get("snapshots", {}) != snapshot_digests(storage, saved):
        raise ValueError("无法确认旧钩子副本，拒绝恢复")
    return package if package.exists() else None, saved, restored


def replace(target, config, before, after, storage, source, current, files, desired):
    token = uuid.uuid4().hex
    backup = storage / token
    backup.mkdir(mode=0o700)
    if before is not None:
        (backup / "hooks.previous").write_bytes(before)
    staged = backup / "next"
    config_only = source == target
    if config_only:
        staged = target
    elif source is not None:
        if source == ROOT:
            staged.mkdir()
            for name in [*verify(ROOT), "./FILE_MANIFEST.sha256"]:
                path = staged / name
                path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source / name, path)
            if verify(staged) != verify(ROOT):
                raise ValueError("安装副本与来源不一致")
        else:
            shutil.copytree(source, staged)
        if source != ROOT and identity(staged) != identity(source):
            raise ValueError("安装副本验证失败")
    receipt = dict(target=str(target), installed=identity(staged), configured=digest(after),
                   previous=current, original=digest(before), snapshots=snapshot_digests(storage, before))
    if config is not None:
        receipt.update(configOnly=config_only,
                       previousPolicy=digest(files[POLICY_PATH]), policy=digest(desired[POLICY_PATH]),
                       previousRules=digest(files[RULES_PATH]), rules=digest(desired[RULES_PATH]))
        root = config.parent.parent
        check_files(root, files)
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if identity(target) != current or read_config(config) != before:
        raise ValueError("安装期间目标已变化")
    updated = False
    previous = backup / "package"
    changed = [name for name in files if files[name] != desired[name]]
    with ExitStack() as changes:
        for name in changed:
            if desired[name] is not None:
                changes.enter_context(change_default(root, name, files[name], desired[name]))
        try:
            if current is not None and not config_only:
                target.rename(previous)
            if source is not None and not config_only:
                staged.rename(target)
            if config is not None and before != after:
                write_config(config, after, expected=before)
                updated = True
            # Keep the read-only default in place through all other removals.
            for name in reversed(changed):
                if desired[name] is None:
                    changes.enter_context(change_default(root, name, files[name], None))
            if config is not None:
                check_files(root, desired)
            (backup / "receipt").write_text(json.dumps(receipt), encoding="utf-8")
        except BaseException:
            if source is not None and not config_only and not staged.exists():
                target.rename(staged)
            if previous.exists():
                previous.rename(target)
            if updated and read_config(config) == after:
                write_config(config, before, expected=after)
            raise
    return token


def install(project: Path, *, globally=False, rollback=None):
    root = project.resolve(strict=True)
    if not root.is_dir() or (not globally and root in {Path.home().resolve(), Path(root.anchor)}):
        raise ValueError("请选择具体的项目目录")
    if not globally:
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
        if home == (root / ".codex").resolve():
            raise ValueError("项目配置与 CODEX_HOME 重合，拒绝改动用户级配置")
    target = destination(root, globally)
    if (globally and target == ROOT) or target in ROOT.parents or ROOT in target.parents:
        raise ValueError("请从安装目标之外的发布副本执行安装或回滚")
    config = None if globally else local(root, ".codex/hooks.json")
    storage = local(root, ".codex/git-guard/" + ("global-backups" if globally else "project-backups"))
    verify(ROOT)
    with exclusive(storage):
        templates = {} if globally else defaults()
        files = {name: project_file(root, name) for name in templates}
        current = identity(target)
        before = read_config(config)
        if rollback is not None:
            source, after, desired = restore_source(storage, rollback, target, current, before, files)
            if target == ROOT and source != target:
                raise ValueError("请从安装目标之外的发布副本回滚包文件")
        else:
            source = ROOT
            desired = files.copy()
            if not globally:
                if files[POLICY_PATH] is not None:
                    protection.check_policy(files[POLICY_PATH])
                if files[RULES_PATH] not in (None, templates[RULES_PATH]):
                    raise ValueError(f"{RULES_PATH} 与安装包不同，保留现有规则，请先核对")
                created = [name for name in files if files[name] is None]
                for name in created:
                    desired[name] = templates[name]
                after = prepare_hooks(root, before)
                exclude_private_files(root, created=created)
            else:
                after = None
            if (before == after and files == desired
                    and (source == target or current == identity(source, complete=False))):
                return None
        return replace(target, config, before, after, storage, source, current, files, desired)
