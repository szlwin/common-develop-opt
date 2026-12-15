"""Run the order documentation workflow without pre-setting any stage outcomes."""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
from pathlib import Path

from archive_fixture import ArchiveFixture, MergeScenario
from document_core import acceptance, document_facts, evidence, merge_docs, simple_yaml, storage
from document_core.common_utils import now, sha256_file
from runtime import long_task, work_mode
from runtime._long_task.commands.initialization import build_entry_execution_plan
from runtime._long_task.phase_policy import phase_input_revisions
from runtime._long_task import lifecycle_decision
from test_wk_functional import AGENT, run_wk

VERSION = "V_ARCHIVE"


def prepare_docs(root, trace_ids):
    # Reuse only the shape of a changeset. There are no database or API changes.
    doc = root / "project_doc"
    sample = ArchiveFixture()
    sample.root = doc
    sample.scenario = MergeScenario("orders", VERSION, "ORD", "ORD1001", "ORDER", "订单", "order")
    sample.call(merge_docs.command_init, sample.args(changeset=None))
    req = doc / "version" / VERSION / "requirement/ORD/requirement.md"
    req.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / "requirement.md", req)
    module = doc / "docs/module/ORD"
    module.mkdir(parents=True, exist_ok=True)
    (module / "ORD_desc.md").write_text(document_facts.module_desc_template(
        "ORD", VERSION, project=True), encoding="utf-8")
    design = "# DEC-ORD-001　先按店铺和状态筛选，再分页\n\n" + req.read_text(encoding="utf-8")
    (module / "ORD_design.md").write_text(design, encoding="utf-8")

    change = sample.changeset()
    metadata = change["changeSet"]
    metadata["affectedTraceIds"] = trace_ids
    for name in ("resultRevisions", "baseRevisions"):
        metadata[name] = {"business_model": metadata[name]["business_model"]}
    entity, trace = [op for op in change["operations"] if op.get("collection") in {"entities", "traceability"}]
    entity["after"].update(identity="id", traceIds=trace_ids, behaviors=["filterByShopAndStatus", "page"],
        attributes=[dict(name=key, type=kind, required=True, constraints=[])
                    for key, kind in (("id", "long"), ("shop", "string"), ("status", "string"))])
    change["operations"] = [entity] + [
        dict(trace, targetId=key, after={"modelRefs": [entity["targetId"]]}) for key in trace_ids]
    simple_yaml.dump(change, merge_docs.changes_root(doc, VERSION, "ORD") / sample.scenario.change_filename)


def invoke(task, command, agent=AGENT, **options):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        result = command(argparse.Namespace(task_dir=task, agent=agent, **options))
    if result:
        raise AssertionError(out.getvalue())
    return json.loads(out.getvalue())


def plan_documentation(task, traces):
    invoke(task, long_task.command_sync_work_mode)
    state = long_task.runtime_state(task)
    tasks = []
    for phase in long_task.PHASES:
        if phase in work_mode.LIGHTWEIGHT_PHASES:
            continue
        item, = build_entry_execution_plan(task, dict(state, current_phase=phase))["tasks"]
        item["input_revisions"] = phase_input_revisions(state, phase, minimal=True)
        item["acceptance_trace_ids"] = [t["id"] for t in traces]
        item["expected_results"] = ["归档与原订单候选一致的材料 " + phase]
        tasks.append(item)
    for trace in traces:
        trace.update(business_model_refs=["ORD#ENT-ORDER"], design_refs=["ORD_design.md"],
                     implementation_refs=["orders.py"], plan_task_ids=[t["id"] for t in tasks])
    storage.write_json(storage.path(task, "traceability"), dict(schema_version=1, items=traces))
    storage.write_json(storage.path(task, "plan"), dict(schema_version=1, tasks=tasks))
    return tasks


def bind_snapshots(task, tasks, phase, revision, owner, snapshots):
    """Bind prior measured files. No business tests or new reviews run in pair mode."""
    ids = []
    for i, (path, expected) in enumerate(snapshots, 1):
        ref = "evidence/" + path.name
        shutil.copyfile(path, task / ref)
        key = f"AC-ORD-{(i - 1) % 2 + 1}"
        entry = evidence.register_evidence(task, agent=owner,
            evidence_type="code_ref" if path.suffix == ".py" else "document_ref", ref=ref,
            revision=revision, phase=phase, scope_refs=[key])
        ids.append(entry["evidence_id"])
        acceptance.add_assertion(task, assertion_id=f"ASRT-SNAPSHOT-{i}", acceptance_id=key,
            statement="归档文件与候选一致 " + path.name, assertion_type="FILE_DIGEST",
            phase=phase, revision=revision, blocking=True,
            parameters={"expected_digest": expected, "operator": "EQUALS"},
            source_refs=[f"{t['id']}#expected_results/0" for t in tasks])
    return ids


def run_phases(case, task, tasks, revision, snapshots):
    for item in tasks:
        phase, owner = item["phase"], item["owner_agent"]
        output = phase + "@" + revision
        invoke(task, long_task.command_start_attempt, owner, task_id=item["id"],
               input_revision="", summary=phase, next_action="")
        attempt = long_task.load_task_history(task)["attempts"][-1]["attempt_id"]
        invoke(task, long_task.command_finish_attempt, owner, attempt_id=attempt, status="PASSED",
               output_revision=output, failure_type="", failure_reason="", modified_file=[], command_ref=[],
               evidence_ref=[], auto_evidence=True, check=item["validation_commands"][0],
               summary=phase, next_action="", next_agent=AGENT)
        final = phase == "completion_verification"
        ids = bind_snapshots(task, tasks, phase, output, owner, snapshots) if final else []
        published = invoke(task, long_task.command_publish_artifact, owner, attempt_id=attempt,
                           evidence_id=ids, open_risk=[], stage_result="")
        case.assertEqual([], published["reviewerAgents"])
        for i, key in enumerate(ids, 1):
            invoke(task, acceptance.command_verify, owner, assertion_id=f"ASRT-SNAPSHOT-{i}", evidence_id=[key])
        case.assertNotEqual("REVIEW_PENDING", lifecycle_decision.evaluate(task, long_task)["currentState"])
        invoke(task, long_task.command_finalize_phase)
        if not final:
            invoke(task, long_task.command_advance_phase)
    state = long_task.runtime_state(task)
    case.assertEqual("COMPLETED", state["task_status"])
    case.assertFalse(any(r.get("independent_conclusions") or r["status"] == "PASSED"
                         for r in state["collaboration_reviews"].values()))


def archive_order(case, root, revision, snapshots):
    doc = root / "project_doc"
    traces, _ = case.order_traces([])
    prepare_docs(root, [t["id"] for t in traces])
    args = ["--doc-root", str(doc), "--version", VERSION]
    code, data, _, err = run_wk(["start", *args, "-f", "归档订单列表按状态筛选",
                                "--classification", "new-requirement", "-ws", "--apply"])
    case.assertEqual(0, code, err)
    task = Path(data["taskDir"])
    tasks = plan_documentation(task, traces)
    run_phases(case, task, tasks, revision, snapshots)

    def archive(expected, *flags):
        code, data, _, err = run_wk(["document-archive", *args, "--module", "ORD", "-g", AGENT, *flags])
        case.assertEqual(0, code, err)
        case.assertEqual(expected, data["status"])

    archive("PREVIEW")
    path = merge_docs.generated_root(doc, VERSION, "ORD") / "merge_plan.yaml"
    plan = simple_yaml.load(path)
    outcomes = {o["phase"]: o for o in long_task.load_task_history(task)["outcomes"]}
    for phase, key in merge_docs._ARCHIVE_GATE_MAP.items():
        gate = plan["archiveGate"]["gates"][key]
        if gate["status"] == "NOT_APPLICABLE":
            case.assertIn(phase, work_mode.LIGHTWEIGHT_PHASES)
            continue
        row = outcomes[phase]
        case.assertEqual("PASSED", row["status"])
        gate.update(status=row["status"], revision=row["output_revision"], stageOutcomeRefs=[row["id"]],
                    evidenceIds=row["evidence_ids"], reviewerAgents=[row["produced_by_agent"]], reason="")
    plan["archiveGate"].update(status="READY", authorizedBy=AGENT, authorizedAt=now(),
                               decisionRef="DEC-ORD-001", userConfirmed=False)
    simple_yaml.dump(plan, path)
    archive("APPLIED", "--apply", "--audit-bundle")
    archive("APPLIED", "--apply")
    record, = simple_yaml.load(doc / "archive_manifest.yaml")["archives"]
    manifest = storage.read_json(doc / record["manifestRef"])
    gate = storage.read_json(doc / manifest["gate"]["ref"])
    case.assertEqual(record["resultDigest"], gate["resultDigest"])
    case.assertEqual("PASSED", gate["status"])
    for group in manifest["auditRefs"].values():
        for item in group:
            case.assertEqual(item["digest"], sha256_file(doc / item["path"]))
    for name, expected in manifest["documentDigests"].items():
        case.assertEqual(expected, sha256_file(doc / name))
    case.assertTrue(merge_docs.document_portal.validate_existing(doc, versions=[VERSION])["valid"])
    print("ORD-ARCHIVE", task.name, record["id"], record["resultDigest"])
    return record
