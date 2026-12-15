#!/usr/bin/env python3
"""Validate and archive version increments without materializing full API/DB documents."""

from __future__ import annotations

import argparse
import sys
import copy
import hashlib
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

_SCRIPT_ROOT = Path(__file__).resolve().parents[1]
_COMPAT_ROOT = _SCRIPT_ROOT / "compat"
if str(_COMPAT_ROOT) not in sys.path:
    sys.path.insert(0, str(_COMPAT_ROOT))
from typing import Any
from dataclasses import dataclass
from contextlib import contextmanager
from document_core.file_lock import nonblocking_file_lock

from document_core import simple_yaml
from document_core.common_utils import atomic_write_text, now, sha256_file as _sha256_file
from document_core import agent_context
from runtime import contract_normalization
from document_core import document_facts
from document_core import union_language
from document_core import document_portal
from runtime import artifact_relations
from document_core import business_flow
import render_relationships
from runtime import work_mode
from runtime import work_mode_events
from runtime import long_task
from runtime import doc_layout
from runtime.error_catalog import emit_cli_error

try:
    import jsonschema
except ImportError:  # pragma: no cover - validated by scripts/check_skill.py
    jsonschema = None


ASSET_ROOT = Path(__file__).resolve().parents[2] / "assets"
SCHEMA_ROOT = ASSET_ROOT / "structured-docs"
try:
    RUNTIME_CONTRACT = contract_normalization.load_runtime_contract(ASSET_ROOT / "runtime-contract.json")
except contract_normalization.ContractNormalizationError as exc:  # package corruption; checked again by check_skill.py
    raise RuntimeError(f"cannot load common-develop runtime contract: {exc}") from exc

from document_core._merge_docs.constants import (
    ALLOWED_OPERATIONS, ARTIFACT_COLLECTIONS, ARTIFACT_SCHEMA_FILES,
    BUSINESS_PREFIX_COLLECTION, GENERATED_MARKER, INITIAL_REVISIONS,
    PROJECT_FACT_ARTIFACTS, SCHEMA_ROOT, VERSION_DELTA_ARTIFACTS,
)

_ARCHIVE_GATE_MAP = RUNTIME_CONTRACT.get("archiveGateMap", {})
_CANONICAL_PHASES = [
    phase.get("id")
    for phase in RUNTIME_CONTRACT.get("canonicalPhases", [])
    if phase.get("phaseKind", "CANONICAL") == "CANONICAL"
]
try:
    ARCHIVE_GATE_KEYS = tuple(_ARCHIVE_GATE_MAP[phase] for phase in _CANONICAL_PHASES)
except KeyError as exc:
    raise RuntimeError(f"runtime contract has no archive gate for canonical phase: {exc.args[0]}") from exc
ARCHIVE_CORE_GATES = tuple(gate for gate in ARCHIVE_GATE_KEYS if gate != "businessModel")


from document_core._merge_docs.model import (
    MergeError, canonical_path, changes_root, design_index_payload,
    discover_changesets, empty_changeset_template, empty_document, empty_manifest, generated_root,
    load_manifest, markdown_path, public_snapshot_record, require_list, require_mapping, require_text,
    simulate, simulate_business_flows, simulate_design_snapshots, validate_json_schema,
)
from document_core._merge_docs.rendering import (
    md_cell, render_business_model,
)
from document_core._merge_docs.validation import (
    plan_comparable as _plan_comparable,
    validate_artifact_merges,
    validate_gate_outcome,
)
from document_core._merge_docs.archive_validation import (
    standard_skip_archive_gates as _standard_skip_archive_gates,
    validate_archive_runtime_refs as _validate_archive_runtime_refs,
)
from document_core._merge_docs.archive_plan import validate_merge_plan as _validate_merge_plan_impl
from document_core._merge_docs.persistence import persist_apply as _persist_apply_impl


RENDERERS = {
    "business_model": render_business_model,
}


@dataclass
class PendingMerge:
    """All deterministic merge inputs shared by validate/preview/apply/archive."""

    state: dict[str, dict[str, Any]]
    records: list[dict[str, Any]]
    summaries: list[str]
    skipped: list[str]
    artifact_merges: list[dict[str, Any]]
    flow_simulations: list[business_flow.GroupSimulation]


def gather_pending(args: argparse.Namespace) -> PendingMerge:
    """Collect every pending merge source once for a command invocation."""
    state, records, summaries, skipped = simulate(args)
    artifact_merges = simulate_artifact_merges(Path(args.doc_root), args.version, args.module)
    flow_simulations = simulate_business_flows(args, artifact_merges)
    for item in flow_simulations:
        records.extend(item.records)
        summaries.extend(item.summaries)
        skipped.extend(item.skipped)
    return PendingMerge(
        state=state,
        records=records,
        summaries=summaries,
        skipped=skipped,
        artifact_merges=artifact_merges,
        flow_simulations=flow_simulations,
    )


def atomic_yaml(path: Path, document: dict[str, Any]) -> None:
    atomic_write_text(path, simple_yaml.dumps(document))


def _changeset_artifact(document: dict[str, Any]) -> str:
    """Return the script-facing artifact kind for a version changeset."""
    if document.get("artifact") == "dependency_impact_changeset":
        return "dependency-impact"
    operations = document.get("operations")
    if isinstance(operations, list):
        artifacts = {str(item.get("artifact")) for item in operations if isinstance(item, dict)}
        if artifacts and artifacts <= {"api"}:
            return "api"
        if artifacts and artifacts <= {"db"}:
            return "db"
        if artifacts & {"api", "db"}:
            return "api-db"
    return "unknown"


def _standard_yaml_load(path: Path) -> Any:
    """Read legacy YAML while rejecting duplicate mapping keys."""
    try:
        import yaml  # type: ignore
    except ImportError as exc:
        raise MergeError("legacy YAML syntax requires PyYAML") from exc

    class UniqueLoader(yaml.SafeLoader):
        pass

    def mapping(loader: Any, node: Any) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node)
            if key in result:
                raise MergeError(f"duplicate YAML key in {path}: {key}")
            result[key] = loader.construct_object(value_node)
        return result

    UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader)
    except yaml.YAMLError as exc:
        raise MergeError(f"invalid changeset {path}: {exc}") from exc


def _changeset_candidates(args: argparse.Namespace) -> list[Path]:
    """Resolve changeset inputs without exposing raw file reads to callers."""
    doc_root = Path(args.doc_root).resolve()
    version_root = doc_root / "version" / args.version
    roots = [
        changes_root(doc_root, args.version, args.module).resolve(),
        (version_root / "requirement" / args.module / "changes").resolve(),
        (version_root / "doc" / args.module / "changes").resolve(),
    ]
    values = getattr(args, "changeset", None) or []
    if values:
        paths = [Path(value).resolve() for value in values]
    else:
        populated = [
            (root, [path for path in root.glob("*.y*ml") if not path.name.endswith((".template.yaml", ".template.yml"))])
            for root in roots if root.is_dir()
        ]
        populated = [(root, files) for root, files in populated if files]
        if len(populated) > 1:
            raise MergeError("changesets exist in multiple active layouts; pass an explicit --changeset path")
        paths = sorted(populated[0][1]) if populated else []
    result: list[Path] = []
    for path in paths:
        if not any(path.is_relative_to(root) for root in roots):
            raise MergeError(f"changeset must stay under the current version changes directory: {roots}")
        if path.name.endswith((".template.yaml", ".template.yml")):
            continue
        if path.is_file():
            result.append(path)
        elif values:
            raise MergeError(f"changeset does not exist: {path}")
    return result


def _load_changeset_document(path: Path) -> dict[str, Any]:
    try:
        value = simple_yaml.load(path)
    except simple_yaml.YamlError as exc:
        # The package writer emits the restricted deterministic YAML subset,
        # while query is also the compatibility boundary for existing projects
        # that use standard indentless YAML sequences.  Keep that compatibility
        # inside the script; callers still never read the source file directly.
        value = _standard_yaml_load(path)
    except OSError as exc:
        raise MergeError(f"invalid changeset {path}: {exc}") from exc
    return require_mapping(value, str(path))


def _changeset_query_result(args: argparse.Namespace) -> dict[str, Any]:
    artifact_filter = getattr(args, "artifact", "") or ""
    target_filter = getattr(args, "target_id", "") or ""
    change_filter = getattr(args, "change_set_id", "") or ""
    full = bool(getattr(args, "full", False))
    if full and not target_filter:
        raise MergeError("--full requires --target-id")
    records: list[dict[str, Any]] = []
    for path in _changeset_candidates(args):
        document = _load_changeset_document(path)
        artifact = _changeset_artifact(document)
        if artifact == "unknown":
            continue
        if artifact == "dependency-impact":
            validate_json_schema(
                document,
                "dependency-impact.changeset.schema.json",
                "dependency impact changeset",
            )
        else:
            validate_json_schema(document, "changeset.schema.json", "changeset")
        if artifact_filter and artifact_filter not in ({"api", "db"} if artifact == "api-db" else {artifact}):
            continue
        change_set = require_mapping(document.get("changeSet"), f"{path}.changeSet")
        if change_filter and str(change_set.get("id")) != change_filter:
            continue
        all_operations = require_list(document.get("operations"), f"{path}.operations")
        operations: list[dict[str, Any]] = []
        matching_count = 0
        for raw in all_operations:
            operation = require_mapping(raw, f"{path}.operations[]")
            if artifact == "api-db" and artifact_filter and operation.get("artifact") != artifact_filter:
                continue
            if target_filter and str(operation.get("targetId")) != target_filter:
                continue
            matching_count += 1
            if full:
                operations.append(operation)
            elif target_filter:
                operations.append({
                    key: operation.get(key)
                    for key in ("artifact", "operation", "targetId", "collection", "reason")
                    if key in operation
                })
        if target_filter and not operations:
            continue
        record: dict[str, Any] = {
            "path": str(path),
            "artifact": artifact,
            "changeSet": {
                key: change_set.get(key) for key in (
                    "id", "version", "module", "featureCode", "baseRevision", "resultRevision",
                    "baseRevisions", "resultRevisions",
                ) if key in change_set
            },
            "affectedTraceCount": len(change_set.get("affectedTraceIds") or []),
            "operationCount": matching_count if (target_filter or artifact_filter) else len(all_operations),
            "operations": operations,
            "sourceDigest": _sha256_file(path),
        }
        records.append(record)
    return {
        "schemaVersion": 1,
        "status": "PASSED",
        "docRoot": str(Path(args.doc_root).resolve()),
        "version": args.version,
        "module": args.module,
        "changesets": records,
    }


def command_query(args: argparse.Namespace) -> int:
    agent_context.authorize_command(args, "merge_docs", "query")
    result = _changeset_query_result(args)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for item in result["changesets"]:
            print(f"{item['changeSet'].get('id')} {item['artifact']} {item['path']}")
            for operation in item["operations"]:
                print(f"  {operation.get('operation', '')} {operation.get('targetId', '')}")
    return 0


def command_write(args: argparse.Namespace) -> int:
    agent_context.authorize_command(args, "merge_docs", "write")
    paths = _changeset_candidates(args)
    if len(paths) != 1:
        raise MergeError("write requires exactly one --changeset path")
    source = Path(args.document_file).resolve()
    if not source.is_file():
        raise MergeError(f"changeset input document does not exist: {source}")
    try:
        if source.suffix.lower() in {".yaml", ".yml"}:
            document = _load_changeset_document(source)
        else:
            document = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, simple_yaml.YamlError, json.JSONDecodeError) as exc:
        raise MergeError(f"invalid changeset input document {source}: {exc}") from exc
    document = require_mapping(document, str(source))
    artifact = _changeset_artifact(document)
    if artifact == "dependency-impact":
        validate_json_schema(document, "dependency-impact.changeset.schema.json", "dependency impact changeset")
    elif artifact in {"api", "db", "api-db"}:
        validate_json_schema(document, "changeset.schema.json", "changeset")
    else:
        raise MergeError("changeset document must contain api/db operations or dependency impact artifact")
    change_set = require_mapping(document.get("changeSet"), "changeset.changeSet")
    if change_set.get("version") != args.version or change_set.get("module") != args.module:
        raise MergeError("changeset version/module does not match current scope")
    target = paths[0]
    current = _load_changeset_document(target)
    current_artifact = _changeset_artifact(current)
    if current_artifact == "dependency-impact":
        validate_json_schema(
            current,
            "dependency-impact.changeset.schema.json",
            "current dependency impact changeset",
        )
    else:
        validate_json_schema(current, "changeset.schema.json", "current changeset")
    current_change_set = require_mapping(current.get("changeSet"), f"{target}.changeSet")
    if change_set.get("id") != current_change_set.get("id"):
        raise MergeError("write cannot change the current changeset ID")
    if artifact != current_artifact:
        raise MergeError("write cannot change the current changeset artifact")
    source_digest = _sha256_file(target)
    expected_digest = getattr(args, "expected_sha256", "") or ""
    if args.apply and expected_digest != source_digest:
        raise MergeError("changeset source changed; query/preview again and pass --expected-sha256")
    if not args.apply:
        result = {"status": "PREVIEW", "path": str(target), "artifact": artifact, "changeSetId": change_set.get("id"), "sourceDigest": source_digest}
    else:
        atomic_yaml(target, document)
        result = {"status": "WRITTEN", "path": str(target), "artifact": artifact, "changeSetId": change_set.get("id"), "sourceDigest": source_digest, "resultDigest": _sha256_file(target)}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"{result['status']} {result['path']}")
    return 0


def markdown_target(path: Path) -> tuple[Path, str]:
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if GENERATED_MARKER not in existing:
            sibling = path.with_name(path.stem + ".generated.md")
            if sibling.exists() and GENERATED_MARKER not in sibling.read_text(encoding="utf-8"):
                raise MergeError(
                    f"cannot safely generate Markdown: both canonical and generated sibling are hand-written: "
                    f"{path}, {sibling}"
                )
            return sibling, "existing hand-written Markdown preserved; generated sibling created"
    return path, "generated"


def transactional_write(payloads: dict[Path, bytes]) -> None:
    """Replace a related file set as one best-effort transaction with rollback."""
    # macOS exposes the same temporary directory through both /var and
    # /private/var.  Collapse aliases before creating sibling .tmp files so a
    # logically identical target is replaced exactly once.
    payloads = {Path(path).resolve(): content for path, content in payloads.items()}
    backups: dict[Path, bytes | None] = {}
    temporary_paths: dict[Path, Path] = {}
    replaced: list[Path] = []
    try:
        for path, content in payloads.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            backups[path] = path.read_bytes() if path.exists() else None
            temporary = path.with_name(path.name + ".tmp")
            temporary_paths[path] = temporary
            temporary.write_bytes(content)
        for path, temporary in temporary_paths.items():
            # A signal can arrive after the rename but before Python resumes.
            replaced.append(path)
            os.replace(temporary, path)
    except BaseException:
        for path in reversed(replaced):
            if temporary_paths[path].exists():
                continue  # rename failed before changing this target
            previous = backups[path]
            if previous is None:
                path.unlink(missing_ok=True)
            else:
                rollback = path.with_name(path.name + ".rollback.tmp")
                rollback.write_bytes(previous)
                os.replace(rollback, path)
        raise
    finally:
        for temporary in temporary_paths.values():
            temporary.unlink(missing_ok=True)


def merge_digest(
    state: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    artifact_merges: list[dict[str, Any]] | None = None,
    work_mode_record: dict[str, Any] | None = None,
    business_flow_merges: list[dict[str, Any]] | None = None,
) -> str:
    # Local source paths are evidence locations, not semantic merge content. Excluding
    # them keeps the digest stable when the same reviewed increment moves directories.
    semantic_records = [
        {key: value for key, value in record.items() if key not in {"source", "appliedAt", "approval", "mergePlan"}}
        for record in records
    ]
    artifact_merges = artifact_merges or []
    business_flow_merges = business_flow_merges or []
    semantic_artifact_merges = [
        {
            key: value
            for key, value in record.items()
            if key not in {"sourceRef", "targetRef", "evidenceRefs", "reason"}
        }
        for record in artifact_merges
    ]
    payload = json.dumps(
        {
            "state": state,
            "records": semantic_records,
            "artifactMerges": semantic_artifact_merges,
            "businessFlowMerges": business_flow_merges,
            "workMode": work_mode_record or {},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def simulate_artifact_merges(doc_root: Path, version: str, module: str) -> list[dict[str, Any]]:
    records = list(document_facts.simulate_merges(doc_root, version, module))
    version_doc_root = doc_root / "version" / version / "module"
    for source in sorted(version_doc_root.glob("*/*_desc.md")):
        participant_module = source.parent.name
        if participant_module == module:
            continue
        records.extend(
            record
            for record in document_facts.simulate_merges(doc_root, version, participant_module)
            if record.get("artifactType") == "module_desc"
        )
    records.extend(simulate_design_snapshots(doc_root, version, module))
    return records


def public_artifact_record(record: dict[str, Any], evidence_ref: str | None = None) -> dict[str, Any]:
    if record.get("artifactType") in {"design_topic", "page_behavior"}:
        value = public_snapshot_record(record)
        value["evidenceRefs"] = [evidence_ref] if evidence_ref else list(record.get("evidenceRefs", []))
        return value
    return document_facts.public_record(record, evidence_ref)


def write_artifact_previews(root: Path, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    document_records = [
        record for record in records if record.get("artifactType") in {"requirement_list", "module_desc", "union_language"}
    ]
    snapshot_records = [
        record for record in records if record.get("artifactType") in {"design_topic", "page_behavior"}
    ]
    public = document_facts.write_previews(root, document_records)
    for record in snapshot_records:
        preview = root / f"{record['stableId'].lower()}.snapshot.preview.md"
        preview.write_bytes(bytes(record["resultContent"]))
        public.append(public_artifact_record(record, str(preview)))
    return sorted(public, key=lambda item: (str(item.get("artifactType")), str(item.get("targetRef"))))


def expected_public_artifact_merges(
    root: Path, records: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Recreate reviewed preview records without rewriting their evidence files."""
    public: list[dict[str, Any]] = []
    for record in records:
        if record.get("artifactType") in {"design_topic", "page_behavior"}:
            evidence = root / f"{record['stableId'].lower()}.snapshot.preview.md"
        else:
            evidence = root / str(record["previewName"])
        public.append(public_artifact_record(record, str(evidence)))
    return sorted(public, key=lambda item: (str(item.get("artifactType")), str(item.get("targetRef"))))


def historical_lightweight_state(doc_root: Path, version: str) -> dict[str, Any]:
    """Read version-level mode history from the canonical event ledger."""
    return work_mode_events.historical_lightweight_state(doc_root, version)


def current_work_mode_record(doc_root: Path, version: str, *, create_default: bool = False) -> dict[str, Any]:
    try:
        mode, path = work_mode.load_mode(doc_root, version, create_default=create_default)
    except work_mode.WorkModeError as exc:
        raise MergeError(str(exc)) from exc
    try:
        work_ref = path.relative_to(doc_root).as_posix()
    except ValueError:
        work_ref = str(path)
    historical = historical_lightweight_state(doc_root, version)
    record = mode.to_record()
    record.update(
        {
            "lightweightWaived": bool(historical["waived"]),
            "workRef": work_ref,
            "workDigest": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    )
    if historical["waived"] and not mode.lightweight:
        record["skippedPhases"] = historical["skippedPhases"]
    return record


def gate_template(status: str = "PENDING", reason: str = "") -> dict[str, Any]:
    return {
        "status": status,
        "revision": "",
        "stageOutcomeRefs": [],
        "evidenceIds": [],
        "reviewerAgents": [],
        "reason": reason,
    }


def aggregate_plan_metadata(
    state: dict[str, dict[str, Any]], records: list[dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], list[str], list[str]]:
    raw_artifacts = {artifact for record in records for artifact in record.get("artifacts", [])}
    affected_artifacts = sorted({
        "business_flow" if str(artifact).startswith("business_flow__") else str(artifact)
        for artifact in raw_artifacts
    })
    base_revisions: dict[str, Any] = {}
    result_revisions: dict[str, Any] = {}
    for record in records:
        for artifact, revision in record.get("baseRevisions", {}).items():
            base_revisions.setdefault(artifact, revision)
        result_revisions.update(record.get("resultRevisions", {}))
    for artifact in affected_artifacts:
        if artifact in state:
            result_revisions[artifact] = state[artifact]["revision"]
    affected_trace_ids = sorted(
        {trace_id for record in records for trace_id in record.get("affectedTraceIds", [])}
    )
    return base_revisions, result_revisions, affected_artifacts, affected_trace_ids


def archive_gate_template(
    affected_artifacts: list[str],
    work_mode_record: dict[str, Any],
    standard_skip_gates: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    gates = {gate: gate_template() for gate in ARCHIVE_GATE_KEYS}
    if "business_model" not in affected_artifacts:
        gates["businessModel"] = gate_template("NOT_APPLICABLE", "本次 merge plan 不包含 business_model 增量。")
    if work_mode_record["minimal"]:
        for gate in work_mode.minimal_archive_gate_keys():
            gates[gate] = gate_template(
                work_mode.MINIMAL_ARCHIVE_GATE_STATUS,
                work_mode.MINIMAL_SKIP_REASON,
            )
    if work_mode_record.get("lightweight") or work_mode_record.get("lightweightWaived"):
        for gate in work_mode.lightweight_archive_gate_keys():
            gates[gate] = gate_template(
                work_mode.LIGHTWEIGHT_ARCHIVE_GATE_STATUS,
                work_mode.LIGHTWEIGHT_SKIP_REASON,
            )
    gates.update(copy.deepcopy(standard_skip_gates or {}))
    return {
        "status": "DRAFT",
        "gates": gates,
        "openIssueIds": [],
        "authorizedBy": "",
        "authorizedAt": "",
        "decisionRef": "",
        "userConfirmed": False,
        "notes": (
            "用于 wk -d 将当前版本已确认事实归档；API/DB 只保留版本增量引用，不生成项目级全量文档；不是发布审批。"
            + (" 当前版本使用 wk -auto，仍需 Agent 完成门禁和授权，但无需用户确认。" if work_mode_record["auto"] else "")
        ),
    }


def build_merge_plan(
    args: argparse.Namespace,
    state: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    public_artifact_merges: list[dict[str, Any]],
    business_flow_merges: list[dict[str, Any]],
    *,
    generated_at: str | None = None,
    archive_gate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    work_mode_record = current_work_mode_record(Path(args.doc_root), args.version, create_default=True)
    base_revisions, result_revisions, affected_artifacts, affected_trace_ids = aggregate_plan_metadata(state, records)
    standard_skip_gates = _standard_skip_archive_gates(
        Path(args.doc_root), args.version,
        archive_gate_map=_ARCHIVE_GATE_MAP,
        long_task_runtime=long_task,
        module=str(args.module or ""),
        affected_trace_ids=set(affected_trace_ids),
        feature_codes={
            str(record.get("featureCode")) for record in records
            if str(record.get("featureCode") or "")
        },
    )
    project_fact_artifacts = set(affected_artifacts) & set(PROJECT_FACT_ARTIFACTS)
    if "business_flow" in affected_artifacts:
        project_fact_artifacts.add("business_flow")
    if "dependency_impact" in affected_artifacts:
        project_fact_artifacts.add("dependency_impact")
    plan = {
        "schemaVersion": 1,
        "mergeMode": "VERSION_DELTA_ARCHIVE",
        "version": args.version,
        "module": args.module,
        "changeSetIds": [record["id"] for record in records],
        "baseRevisions": base_revisions,
        "resultRevisions": result_revisions,
        "structuredArtifacts": affected_artifacts,
        "projectFactArtifacts": sorted(project_fact_artifacts),
        "versionDeltaArtifacts": sorted(set(affected_artifacts) & set(VERSION_DELTA_ARTIFACTS)),
        "documentArtifacts": sorted({item["artifactType"] for item in public_artifact_merges}),
        "artifactMerges": public_artifact_merges,
        "conflictDecisions": [],
        "businessFlowMerges": business_flow_merges,
        "affectedTraceIds": affected_trace_ids,
        "workMode": work_mode_record,
        "resultDigest": merge_digest(
            state, records, public_artifact_merges, work_mode_record, business_flow_merges
        ),
        "archiveGate": archive_gate or archive_gate_template(
            affected_artifacts, work_mode_record, standard_skip_gates
        ),
        "generatedAt": generated_at or now(),
    }
    validate_json_schema(plan, "merge-plan.schema.json", "merge plan")
    return plan


def write_preview(
    args: argparse.Namespace,
    state: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    summaries: list[str],
    skipped: list[str],
    artifact_merges: list[dict[str, Any]],
    flow_simulations: list[business_flow.GroupSimulation],
) -> dict[str, Any]:
    root = generated_root(Path(args.doc_root), args.version, args.module)
    root.mkdir(parents=True, exist_ok=True)
    for artifact in PROJECT_FACT_ARTIFACTS:
        document = state[artifact]
        suffix = "business_model"
        atomic_yaml(root / f"{args.module}_{suffix}_preview.yaml", document)
        (root / f"{args.module}_{suffix}_preview.md").write_text(RENDERERS[artifact](document), encoding="utf-8")
    for artifact in VERSION_DELTA_ARTIFACTS:
        delta = version_delta_preview(Path(args.doc_root), args.version, args.module, records, artifact)
        if delta["changes"]:
            atomic_yaml(root / f"{args.module}_{artifact}_delta_preview.yaml", delta)
            (root / f"{args.module}_{artifact}_delta_preview.md").write_text(
                render_version_delta(delta), encoding="utf-8"
            )
    if "dependency_impact" in state:
        dependency_document = state["dependency_impact"]
        atomic_yaml(root / f"{args.module}_dependency_impact_preview.yaml", dependency_document)
        (root / f"{args.module}_dependency_impact_preview.md").write_text(
            render_relationships.render(dependency_document), encoding="utf-8"
        )
    public_artifact_merges = write_artifact_previews(root, artifact_merges)
    try:
        business_flow_merges = business_flow.write_previews(
            Path(args.doc_root), args.version, flow_simulations
        )
    except business_flow.BusinessFlowError as exc:
        raise MergeError(str(exc)) from exc
    plan = build_merge_plan(args, state, records, public_artifact_merges, business_flow_merges)
    atomic_yaml(root / "merge_plan.yaml", plan)
    report = [
        "# 结构化文档增量合并预览",
        "",
        f"- 版本：{args.version}",
        f"- 模块：{args.module}",
        f"- 当前 Agent：{agent_context.selected_agent(args)}",
        f"- 基线 revisions：{plan['baseRevisions']}",
        f"- 结果 revisions：{plan['resultRevisions']}",
        f"- 工作模式：model_code={str(plan['workMode']['modelCode']).lower()} page_design={str(plan['workMode']['pageDesign']).lower()} minimal={str(plan['workMode']['minimal']).lower()} auto={str(plan['workMode']['auto']).lower()} architecture_review={str(plan['workMode']['architectureReview']).lower()} git_checkpoint={str(plan['workMode']['gitCheckpoint']).lower()} git_push={str(plan['workMode']['gitPush']).lower()} lightweight={str(plan['workMode'].get('lightweight', False)).lower()}",
        "- 归档门禁：请在同一 merge_plan.yaml 的 archiveGate 中补充证据和授权结论",
        "",
        "## 变更",
        "",
    ]
    report.extend(f"- {item}" for item in summaries)
    if business_flow_merges:
        report.extend(["", "## 业务流程事实合并", ""] + [
            f"- {item['flowGroup']}：{item['baseRevision']} -> {item['resultRevision']}"
            for item in business_flow_merges
        ])
    if public_artifact_merges:
        report.extend(["", "## Markdown 事实合并", ""] + [
            f"- {item['artifactType']}：{item['sourceRef']} -> {item['targetRef']}"
            for item in public_artifact_merges
        ])
    if skipped:
        report.extend(["", "## 已应用并跳过", ""] + [f"- {item}" for item in skipped])
    (root / "merge_report.md").write_text("\n".join(report).rstrip() + "\n", encoding="utf-8")
    return plan


def version_delta_preview(
    doc_root: Path,
    version: str,
    module: str,
    records: list[dict[str, Any]],
    artifact: str,
) -> dict[str, Any]:
    """Build a version-local API/DB delta projection from canonical changesets."""
    changes: list[dict[str, Any]] = []
    for record in records:
        if artifact not in set(record.get("versionDeltaArtifacts") or []):
            continue
        source_ref = str(record.get("sourceRef") or record.get("source") or "")
        source_path = Path(source_ref)
        if not source_path.is_absolute():
            source_path = doc_root / source_path
        document = simple_yaml.load(source_path)
        operations = [
            copy.deepcopy(item)
            for item in document.get("operations", [])
            if isinstance(item, dict) and item.get("artifact") == artifact
        ]
        if operations:
            changes.append(
                {
                    "changeSetId": record["id"],
                    "sourceRef": source_ref,
                    "sourceDigest": record.get("sourceDigest", ""),
                    "baseRevision": record.get("baseRevisions", {}).get(artifact, ""),
                    "resultRevision": record.get("resultRevisions", {}).get(artifact, ""),
                    "operations": operations,
                }
            )
    result = {
        "schemaVersion": 1,
        "artifact": f"{artifact}_delta",
        "version": version,
        "module": module,
        "authority": "VERSION_CHANGESET",
        "currentImplementationAuthority": "CODE_OPENAPI_DDL_MIGRATION",
        "changes": changes,
    }
    validate_json_schema(result, "version-delta.schema.json", f"{artifact} version delta")
    return result


def render_version_delta(document: dict[str, Any]) -> str:
    artifact = str(document["artifact"]).removesuffix("_delta").upper()
    lines = [
        GENERATED_MARKER,
        f"# {document['module']} {artifact} 版本增量预览",
        "",
        f"- 版本：{document['version']}",
        "- 当前实现权威：代码、OpenAPI、DDL、Migration 或项目声明的等价来源",
        "- 本文件仅展示当前版本增量，不构成项目级全量契约。",
        "",
        "| Changeset | 操作 | 目标 | 原因 | 来源 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for change in document["changes"]:
        for operation in change["operations"]:
            lines.append(
                "| " + " | ".join(
                    md_cell(str(value))
                    for value in (
                        change["changeSetId"],
                        operation.get("operation", ""),
                        operation.get("targetId", ""),
                        operation.get("reason", ""),
                        change["sourceRef"],
                    )
                ) + " |"
            )
    return "\n".join(lines).rstrip() + "\n"


def command_init(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "init")
    doc_root = Path(args.doc_root)
    created: list[Path] = []
    for artifact in PROJECT_FACT_ARTIFACTS:
        path = canonical_path(doc_root, args.module, artifact)
        if not path.exists():
            atomic_yaml(path, empty_document(args.module, artifact))
            created.append(path)
    changes_dir = changes_root(doc_root, args.version, args.module)
    changes_dir.mkdir(parents=True, exist_ok=True)
    template = changes_dir / "changeset.template.yaml"
    if not template.exists():
        atomic_yaml(template, empty_changeset_template(args.version, args.module))
        created.append(template)
    dependency_template = changes_dir / "dependency-impact.changeset.template.yaml"
    if not dependency_template.exists():
        atomic_yaml(
            dependency_template,
            {
                "schemaVersion": 1,
                "artifact": "dependency_impact_changeset",
                "changeSet": {
                    "id": f"DICHG-{args.version}-{args.module}-FEATURE",
                    "version": args.version,
                    "module": args.module,
                    "reason": "说明本版本为何新增、调整或废弃跨模块关系",
                    "baseRevision": "DI-R00@init",
                    "resultRevision": f"DI-R01@{args.version}",
                },
                "operations": [
                    {
                        "operation": "add",
                        "collection": "nodes",
                        "targetId": f"MODULE-{args.module}",
                        "reason": "登记参与本次跨模块实现的模块",
                        "after": {
                            "id": f"MODULE-{args.module}",
                            "type": "MODULE",
                            "name": args.module,
                            "module": args.module,
                            "refs": [f"docs/module/{args.module}/{args.module}_desc.md"],
                        },
                    }
                ],
            },
        )
        created.append(dependency_template)
    generated_root(doc_root, args.version, args.module).mkdir(parents=True, exist_ok=True)
    created.extend(document_facts.ensure_templates(doc_root, args.version, args.module))
    union_project = union_language.project_path(doc_root)
    if not union_project.exists():
        union_project.parent.mkdir(parents=True, exist_ok=True)
        union_project.write_text(union_language.render_project([]), encoding="utf-8")
        created.append(union_project)
    union_changes = union_language.changes_path(doc_root, args.version)
    if not union_changes.exists():
        union_changes.parent.mkdir(parents=True, exist_ok=True)
        union_changes.write_text(union_language.render_changes(args.version, []), encoding="utf-8")
        created.append(union_changes)
    work_file = work_mode.work_path(doc_root, args.version)
    if not work_file.exists():
        work_mode.ensure_work_file(doc_root, args.version)
        created.append(work_file)
    work_record_file = doc_root / 'version' / args.version / 'work_record.md'
    if not work_record_file.exists():
        long_task.ensure_work_record(doc_root / 'version' / args.version, args.version)
        created.append(work_record_file)
    manifest = doc_root / "archive_manifest.yaml"
    if not manifest.exists():
        atomic_yaml(manifest, empty_manifest())
        created.append(manifest)
    created.extend(path for path in document_portal.write_portals(doc_root, versions=[args.version]) if path not in created)
    for path in created:
        print(f"CREATED {path}")
    if not created:
        print("No files created; structured document baseline already exists.")
    return 0


def command_validate(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "validate")
    pending = gather_pending(args)
    print(
        f"Validated {len(pending.records)} changeset(s), {len(pending.artifact_merges)} deterministic artifact merge(s), "
        f"and {len(pending.flow_simulations)} business flow group(s)."
    )
    for summary in pending.summaries:
        print(summary)
    for summary in pending.skipped:
        print(summary)
    return 0


@contextmanager
def _archive_writer(doc_root: str):
    """The manifest and portals are shared across all modules and versions."""
    root = Path(doc_root).resolve()
    if not root.is_dir():
        raise MergeError(f"document root does not exist: {root}")
    with (root / ".archive.lock").open("a+b") as handle:
        try:
            with nonblocking_file_lock(handle):
                yield
        except BlockingIOError as exc:
            raise MergeError("another archive writer is active. 请等待本次归档结束后重试。") from exc


def command_preview(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "preview")
    with _archive_writer(args.doc_root):
        pending = gather_pending(args)
        if not pending.records and not pending.artifact_merges:
            print("增量已合并，无需重复执行")
            return 0
        write_preview(args, pending.state, pending.records, pending.summaries, pending.skipped, pending.artifact_merges, pending.flow_simulations)
        print("Preview written. Complete generated/merge_plan.yaml archiveGate before archive.")
        return 0


def persist_apply(
    args: argparse.Namespace,
    state: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    summaries: list[str],
    artifact_merges: list[dict[str, Any]],
    flow_simulations: list[business_flow.GroupSimulation],
    archive_plan: dict[str, Any] | None = None,
) -> int:
    """Compatibility facade for the extracted merge persistence pipeline."""
    return _persist_apply_impl(
        args,
        state,
        records,
        summaries,
        artifact_merges,
        flow_simulations,
        archive_plan=archive_plan,
        renderers=RENDERERS,
        markdown_target=markdown_target,
        transactional_write=transactional_write,
        public_artifact_record=public_artifact_record,
    )


def command_apply(args: argparse.Namespace) -> int:
    with _archive_writer(args.doc_root):
        pending = gather_pending(args)
        if not pending.records and not pending.artifact_merges:
            print("增量已合并，无需重复执行")
            return 0
        write_preview(args, pending.state, pending.records, pending.summaries, pending.skipped, pending.artifact_merges, pending.flow_simulations)
        return persist_apply(args, pending.state, pending.records, pending.summaries, pending.artifact_merges, pending.flow_simulations)


def command_apply_cli(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "apply")
    if not getattr(args, "allow_low_level_apply", False):
        raise MergeError(
            "apply writes structured document changes directly, including project facts and delta archive records; use archive for wk -d gated version-delta archival "
            "or pass --allow-low-level-apply explicitly"
        )
    return command_apply(args)


def merge_plan_path(args: argparse.Namespace) -> Path:
    return generated_root(Path(args.doc_root), args.version, args.module) / "merge_plan.yaml"

















def validate_merge_plan(
    args: argparse.Namespace,
    state: dict[str, dict[str, Any]],
    records: list[dict[str, Any]],
    expected_artifact_merges: list[dict[str, Any]],
    expected_business_flow_merges: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compatibility wrapper around the dependency-injected archive validator."""
    return _validate_merge_plan_impl(
        args, state, records, expected_artifact_merges, expected_business_flow_merges,
        merge_plan_path=merge_plan_path,
        require_mapping=require_mapping, require_list=require_list, require_text=require_text,
        load_yaml=simple_yaml.load, validate_json_schema=validate_json_schema,
        current_work_mode_record=current_work_mode_record, build_merge_plan=build_merge_plan,
        plan_comparable=_plan_comparable, validate_artifact_merges=validate_artifact_merges,
        validate_gate_outcome=validate_gate_outcome,
        minimal_archive_gate_keys=work_mode.minimal_archive_gate_keys,
        lightweight_archive_gate_keys=work_mode.lightweight_archive_gate_keys,
        validate_archive_runtime_refs=_validate_archive_runtime_refs,
        runtime_contract=RUNTIME_CONTRACT, archive_gate_map=_ARCHIVE_GATE_MAP,
        long_task_runtime=long_task,
    )


def command_archive(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "archive")
    with _archive_writer(args.doc_root):
        pending = gather_pending(args)
        if not pending.records and not pending.artifact_merges:
            manifest = load_manifest(Path(args.doc_root))
            if any(item.get("version") == args.version and item.get("module") == args.module
                   for item in manifest.get("archives", [])):
                portal = document_portal.validate_existing(Path(args.doc_root), versions=[args.version])
                if not portal["valid"]:
                    raise MergeError("; ".join(portal["errors"]))
            if getattr(args, "audit_bundle", False):
                from document_core._merge_docs.archive_output import export_existing_audit
                payloads = export_existing_audit(Path(args.doc_root), args, manifest)
                transactional_write(payloads)
            print("增量已合并，无需重复执行")
            return 0
        root = generated_root(Path(args.doc_root), args.version, args.module)
        expected_artifact_merges = expected_public_artifact_merges(root, pending.artifact_merges)
        expected_business_flow_merges = business_flow.simulation_plan_records(
            Path(args.doc_root), args.version, pending.flow_simulations
        )
        plan = validate_merge_plan(
            args, pending.state, pending.records, expected_artifact_merges, expected_business_flow_merges
        )
        for record in pending.records:
            record["mergeDigest"] = plan["resultDigest"]
            record["mergePlan"] = {
                "file": str(merge_plan_path(args)),
                "gates": plan["archiveGate"]["gates"],
                "authorizedBy": plan["archiveGate"]["authorizedBy"],
                "authorizedAt": plan["archiveGate"]["authorizedAt"],
                "decisionRef": plan["archiveGate"].get("decisionRef", ""),
                "userConfirmed": plan["archiveGate"].get("userConfirmed", False),
                "baseRevisions": plan["baseRevisions"],
                "resultRevisions": plan["resultRevisions"],
                "structuredArtifacts": plan["structuredArtifacts"],
                "artifactMerges": plan["artifactMerges"],
                "conflictDecisions": plan["conflictDecisions"],
                "affectedTraceIds": plan["affectedTraceIds"],
                "workMode": plan["workMode"],
            }
        return persist_apply(
            args, pending.state, pending.records, pending.summaries, pending.artifact_merges,
            pending.flow_simulations, archive_plan=plan
        )

def command_status(args: argparse.Namespace) -> int:
    agent = agent_context.authorize_command(args, "merge_docs", "status")
    manifest = load_manifest(Path(args.doc_root))
    records = [
        item
        for item in manifest.get("appliedChangeSets", [])
        if item.get("module") == args.module and (not args.version or item.get("version") == args.version)
    ]
    if not records:
        print("No applied changesets.")
        return 0
    for item in records:
        print(f"{item.get('id')} {item.get('version')} {item.get('module')} {item.get('appliedAt', '')}")
    return 0


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description=__doc__)
    sub = result.add_subparsers(dest="command", required=True)
    help_text = {
        "init": "initialize project facts and a version changeset draft; API/DB stay version-local deltas",
        "validate": "validate baseline, changesets, revisions, stable IDs, and cross-document references",
        "preview": "simulate the increment and write the single merge plan plus preview documents",
        "apply": "low-level apply without archive gates; disabled unless an explicit override is supplied",
        "archive": "archive a READY increment; API/DB are referenced as version deltas only",
        "status": "show current revisions and already applied changesets",
        "query": "read version changesets through the script boundary; never open the YAML directly",
        "write": "validate and atomically write one version changeset through the script boundary",
    }
    for name in ("init", "validate", "preview", "apply", "archive", "status", "query", "write"):
        command = sub.add_parser(name, help=help_text[name], description=help_text[name])
        agent_context.add_agent_argument(command)
        command.add_argument("--doc-root", default="project_doc", help="root of project research/development facts")
        command.add_argument("--module", required=True, help="module code")
        command.add_argument("--version", required=name != "status", help="source version containing increments")
        if name in {"validate", "preview", "apply", "archive", "query", "write"}:
            command.add_argument("--changeset", action="append", help="explicit changeset path; repeatable")
        if name == "query":
            command.add_argument("--artifact", choices=("api", "db", "dependency-impact"), default="")
            command.add_argument("--target-id", default="")
            command.add_argument("--change-set-id", default="")
            command.add_argument("--full", action="store_true", help="include complete operation payloads")
        if name == "write":
            command.add_argument("--document-file", required=True, help="JSON/YAML document validated before writing")
            command.add_argument("--expected-sha256", default="", help="digest returned by query/preview; required for apply")
            command.add_argument("--apply", action="store_true", help="atomically replace the changeset")
        if name == "archive":
            command.add_argument(
                "--audit-bundle", action="store_true",
                help="also write a machine-readable audit bundle; knowledge archive output remains unchanged",
            )
            command.add_argument(
                "--require-user-confirmation",
                action="store_true",
                help="require merge_plan.archiveGate.userConfirmed=true before applying the increment",
            )
        if name == "apply":
            command.add_argument(
                "--allow-low-level-apply",
                action="store_true",
                help="explicitly run the low-level apply command for controlled diagnostics",
            )
    for command_parser in sub.choices.values():
        command_parser.add_argument("--json", action="store_true", help="emit machine-readable result or error")

    sub.choices["init"].set_defaults(handler=command_init)
    sub.choices["validate"].set_defaults(handler=command_validate)
    sub.choices["preview"].set_defaults(handler=command_preview)
    sub.choices["apply"].set_defaults(handler=command_apply_cli)
    sub.choices["archive"].set_defaults(handler=command_archive)
    sub.choices["status"].set_defaults(handler=command_status)
    sub.choices["query"].set_defaults(handler=command_query)
    sub.choices["write"].set_defaults(handler=command_write)
    return result


def main() -> int:
    args = parser().parse_args()
    try:
        if args.command in {"query", "write"}:
            root = Path(args.doc_root).expanduser().resolve()
            if not root.is_dir():
                raise MergeError(f"DOC_ROOT must be an existing directory: {root}")
        else:
            doc_layout.validate_cli_namespace(args)
        return int(args.handler(args))
    except (agent_context.AgentAuthorizationError, MergeError, doc_layout.DocumentLayoutError, simple_yaml.YamlError, OSError, ValueError) as exc:
        emit_cli_error(exc, json_output=bool(getattr(args, "json", False)), stream=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

# Static CLI discovery alias retained for package validators.
build_parser = parser
