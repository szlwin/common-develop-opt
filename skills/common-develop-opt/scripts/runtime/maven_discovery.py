"""Static Maven hints only. Never resolve external parents, plugins or artifacts."""
from __future__ import annotations

from collections import defaultdict, deque
import os
import posixpath
import re


def _text(node, name):
    return (node.findtext("{*}" + name) or "").strip()


def _expand(value, properties):
    # Only simple local properties. Bound both recursion and output size.
    for _ in range(6):
        if len(value) > 160:
            return ""
        if "$" not in value:
            return value
        value = re.sub(r"\$\{([\w.-]+)\}", lambda m: properties.get(m[1], m[0])[:161], value)
    return ""


def requirements(project, declare, unknown):
    properties = _properties(project)
    minimum = _text(project, "prerequisites/{*}maven")
    if minimum:
        declare("Maven", _expand(minimum, properties), "prerequisites.maven")
    for plugin in project.findall("{*}build/{*}plugins/{*}plugin"):
        if (_text(plugin, "artifactId") != "maven-enforcer-plugin"
                or _text(plugin, "groupId") not in ("", "org.apache.maven.plugins")):
            continue
        base_skip = _text(plugin, "configuration/{*}skip")
        for config in [plugin, *plugin.findall("{*}executions/{*}execution")]:
            raw = _text(config, "configuration/{*}skip") or base_skip or "false"
            skip = _expand(raw, properties).lower()
            if skip not in {"true", "false"}:
                unknown("无法静态确认 Maven Enforcer 是否启用")
            if skip != "false":
                continue
            for rule, tool in (("requireMavenVersion", "Maven"), ("requireJavaVersion", "JDK")):
                for node in config.findall("{*}configuration/{*}rules/{*}" + rule):
                    declare(tool, _expand(_text(node, "version"), properties),
                            "maven-enforcer-plugin.rules." + rule)


def _properties(project):
    return {p.tag.split("}")[-1]: (p.text or "").strip()
            for p in project.findall("{*}properties/*")}


def _coordinates(node):
    return tuple(_text(node, key) for key in ("groupId", "artifactId", "version"))


def _dependencies(nodes):
    # Maven inheritance distinguishes the main JAR from test JARs and classifiers.
    result = {}
    for dep in nodes:
        group, artifact, version = _coordinates(dep)
        key = (group, artifact, _text(dep, "type") or "jar", _text(dep, "classifier"))
        result[key] = (version, _text(dep, "scope"), _text(dep, "optional"))
    return result


def module(project):
    """Retain only facts needed to match local consumers."""
    parent = project.find("{*}parent")
    parent_id = _coordinates(parent) if parent is not None else ("", "", "")
    group, artifact, version = _coordinates(project)
    return {
        "id": (group or parent_id[0], artifact, version or parent_id[2]),
        "parent": parent_id, "properties": _properties(project),
        "relative": (parent.findtext("{*}relativePath", "../pom.xml") or "").strip() if parent is not None else "",
        "managed": _dependencies(project.findall("{*}dependencyManagement/{*}dependencies/{*}dependency")),
        "deps": _dependencies(project.findall("{*}dependencies/{*}dependency")),
    }


def _key(value):
    return os.path.normcase(posixpath.normpath(value.replace("\\", "/")))


def _settings(source, modules, local_paths, unknowns):
    # Resolve only parents already present in the bounded reactor inventory.
    chain = []
    while source not in chain:
        chain.append(source)
        info = modules[source]
        if not info["relative"]:
            if any(info["parent"]):
                unknowns.append({"source": source, "reason": "外部父 POM 的继承关系需确认"})
            break
        path = posixpath.join(posixpath.dirname(source), info["relative"].replace("\\", "/"))
        parent = local_paths.get(_key(path)) or local_paths.get(_key(posixpath.join(path, "pom.xml")))
        if not parent or modules[parent]["id"] != info["parent"] or parent in chain:
            unknowns.append({"source": source, "reason": "无法在当前聚合项目中核实父 POM"})
            break
        source = parent
    properties, managed, dependencies = {}, {}, {}
    for key in reversed(chain):
        properties.update(modules[key]["properties"])
        managed.update(modules[key]["managed"])
        for identity, attributes in modules[key]["deps"].items():
            dependencies[identity] = (*attributes, key)
    group, _, version = modules[chain[0]]["id"]
    properties.update({"project.groupId": group, "project.version": version})
    return properties, managed, dependencies.items()


def impact(modules, parents, changed, unknowns, excluded):
    """Return one shortest path per candidate within the same reactor."""
    folders = {source: source.rpartition("/")[0] or "." for source in modules}
    selected = next((s for s, folder in folders.items() if _key(folder) == _key(changed) and changed), None)
    if not selected:
        unknowns.append({"source": ".", "reason": "请用 --changed-module 指定已识别的 Maven 模块相对目录"})
        return None

    def reactor(source):
        seen = set()
        while source in parents and source not in seen:
            seen.add(source)
            source = parents[source]
        return source

    changed = folders[selected]
    root = reactor(selected)
    local = sorted(s for s in modules if reactor(s) == root)
    index = defaultdict(list)
    settings = {}
    local_paths = {_key(s): s for s in local}
    for source in local:
        settings[source] = _settings(source, modules, local_paths, unknowns)
        properties = settings[source][0]
        coords = tuple(_expand(x, properties) for x in modules[source]["id"])
        if all(coords):
            index[coords].append(source)
        else:
            unknowns.append({"source": source, "reason": "模块坐标或版本不完整"})
    pairs = {coords[:2] for coords in index}
    edges = defaultdict(list)
    for source in local:
        properties, managed, dependencies = settings[source]
        for identity, (version, scope, optional, declaration) in dependencies:
            resolved = tuple(_expand(x, properties) for x in identity)
            pair = resolved[:2]
            if not all(pair):
                unknowns.append({"source": source, "reason": "依赖坐标无法静态解析"})
                continue
            if pair not in pairs:
                continue
            default_version, default_scope, default_optional = managed.get(resolved, ("", "", ""))
            version = _expand(version or default_version, properties)
            scope = _expand(scope or default_scope or "compile", properties)
            optional = _expand(optional or default_optional or "false", properties).lower()
            if optional not in {"true", "false"}:
                unknowns.append({"source": source, "reason": "无法确认依赖是否可选"})
            targets = index.get((*pair, version), [])
            if len(targets) != 1 or scope not in {"compile", "runtime", "provided", "test"}:
                unknowns.append({"source": source, "reason": "模块依赖版本、范围或目标不唯一，需核对"})
                continue
            edges[targets[0]].append((source, scope, optional, declaration))

    queue = deque([(selected, [changed])])
    expanded = {selected}
    candidates = {}
    while queue:
        current, path = queue.popleft()
        for source, scope, optional, declaration in edges[current]:
            if source == selected:
                continue
            target = folders[source]
            route = path + [target]
            propagate = scope in {"runtime", "compile"} and optional == "false"
            existing = candidates.get(target)
            if not existing or (propagate and source not in expanded and len(route) == len(existing["path"])):
                candidates[target] = {"module": target, "path": route, "source": declaration,
                                      "scope": scope, "optional": optional}
            if propagate and source not in expanded:
                expanded.add(source)
                queue.append((source, route))
    # Apply owner decisions after traversal. Excluding an application must not
    # remove independent consumers reached through that application.
    canonical = {_key(name): name for name in candidates}
    omitted = {canonical.get(_key(name)) for name in excluded}
    if not omitted <= candidates.keys():
        unknowns.append({"source": ".", "reason": "--exclude-module 必须是本次发现的下游模块目录"})
        return None
    return {"changed": changed,
            "needsConfirmation": [row for key, row in candidates.items() if key not in omitted],
            "excluded": [row for key, row in candidates.items() if key in omitted]}
