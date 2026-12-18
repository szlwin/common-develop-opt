"""Static Maven hints only. Never resolve external parents, plugins or artifacts."""
from __future__ import annotations

from collections import defaultdict, deque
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


def requirements(project, declare):
    properties = _properties(project)
    minimum = _text(project, "prerequisites/{*}maven")
    if minimum:
        declare("Maven", _expand(minimum, properties), "prerequisites.maven")
    for plugin in project.findall("{*}build/{*}plugins/{*}plugin"):
        if (_text(plugin, "artifactId") != "maven-enforcer-plugin"
                or _text(plugin, "groupId") not in ("", "org.apache.maven.plugins")):
            continue
        if _text(plugin, "configuration/{*}skip") == "true":
            continue
        for config in [plugin, *plugin.findall("{*}executions/{*}execution")]:
            if _text(config, "configuration/{*}skip") == "true":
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


def module(project):
    """Retain only facts needed to match local consumers."""
    parent = project.find("{*}parent")
    parent_id = _coordinates(parent) if parent is not None else ("", "", "")
    group, artifact, version = _coordinates(project)
    return {
        "id": (group or parent_id[0], artifact, version or parent_id[2]),
        "parent": parent_id, "properties": _properties(project),
        "managed": {_coordinates(dep)[:2]: (_text(dep, "version"), _text(dep, "scope"))
                    for dep in project.findall("{*}dependencyManagement/{*}dependencies/{*}dependency")
                    if _text(dep, "type") in ("", "jar") and not _text(dep, "classifier")},
        "deps": [(_coordinates(dep), _text(dep, "scope"))
                 for dep in project.findall("{*}dependencies/{*}dependency")],
    }


def _settings(source, modules, parents):
    # Reactor membership alone does not establish property or version inheritance.
    chain = []
    while source in modules and source not in chain:
        chain.append(source)
        parent = parents.get(source)
        if parent not in modules or modules[source]["parent"] != modules[parent]["id"]:
            break
        source = parent
    properties, managed = {}, {}
    for key in reversed(chain):
        properties.update(modules[key]["properties"])
        managed.update(modules[key]["managed"])
    group, _, version = modules[chain[0]]["id"]
    properties.update({"project.groupId": group, "project.version": version})
    return properties, managed


def impact(modules, parents, changed, unknowns, excluded):
    """Return one shortest path per candidate within the same reactor."""
    folders = {source: source.rpartition("/")[0] or "." for source in modules}
    selected = next((s for s, folder in folders.items() if folder == changed), None)
    if not selected:
        unknowns.append({"source": ".", "reason": "请用 --changed-module 指定已识别的 Maven 模块相对目录"})
        return None

    def reactor(source):
        seen = set()
        while source in parents and source not in seen:
            seen.add(source)
            source = parents[source]
        return source

    root = reactor(selected)
    local = sorted(s for s in modules if reactor(s) == root)
    index = defaultdict(list)
    settings = {}
    for source in local:
        properties, managed = _settings(source, modules, parents)
        settings[source] = properties, managed
        coords = tuple(_expand(x, properties) for x in modules[source]["id"])
        if all(coords):
            index[coords].append(source)
        else:
            unknowns.append({"source": source, "reason": "模块坐标或版本不完整"})
    pairs = {coords[:2] for coords in index}
    edges = defaultdict(list)
    for source in local:
        properties, managed = settings[source]
        for coords, scope in modules[source]["deps"]:
            pair = tuple(_expand(x, properties) for x in coords[:2])
            if not all(pair):
                unknowns.append({"source": source, "reason": "依赖坐标无法静态解析"})
                continue
            if pair not in pairs:
                continue
            default_version, default_scope = managed.get(pair, ("", ""))
            version = _expand(coords[2] or default_version, properties)
            scope = scope or default_scope or "compile"
            targets = index.get((*pair, version), [])
            if len(targets) != 1 or scope not in {"compile", "runtime", "provided", "test"}:
                unknowns.append({"source": source, "reason": "模块依赖版本、范围或目标不唯一，需核对"})
                continue
            edges[targets[0]].append((source, scope))

    queue = deque([(selected, [changed])])
    expanded = {selected}
    candidates = {}
    while queue:
        current, path = queue.popleft()
        for source, scope in edges[current]:
            if source == selected:
                continue
            target = folders[source]
            route = path + [target]
            candidates.setdefault(target, {"module": target, "path": route,
                                           "source": source, "scope": scope})
            if scope != "test" and source not in expanded:
                expanded.add(source)
                queue.append((source, route))
    # Apply owner decisions after traversal. Excluding an application must not
    # remove independent consumers reached through that application.
    omitted = set(excluded)
    if not omitted <= candidates.keys():
        unknowns.append({"source": ".", "reason": "--exclude-module 必须是本次发现的下游模块目录"})
        return None
    return {"changed": changed,
            "needsConfirmation": [row for key, row in candidates.items() if key not in omitted],
            "excluded": [row for key, row in candidates.items() if key in omitted]}
