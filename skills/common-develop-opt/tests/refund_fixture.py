"""Materialize a small project's explicit dependency declarations in a scratch directory."""
import json
from pathlib import Path
import shutil

from artifact_identity import identity


def make_refund_project(root):
    shutil.copytree(Path(__file__).parent / "fixtures/partial_refund", root, dirs_exist_ok=True)
    declarations = root / "declarations"
    declarations.mkdir()
    records = {}

    def declare(key, kind, source, *dependencies, relation="consumes"):
        spec = {
            "artifactId": key, "artifactType": kind, "revision": "R1", "category": "WORKING_SOURCE",
            "lifecycleBinding": {"task": "REFUND", "phase": "analysis", "iteration": "I1"},
            "inputs": [{"path": source}],
            "dependencies": [{"artifactId": upstream, "kind": relation, "revision": "R1",
                              "contentDigest": records[upstream]["contentDigest"]} for upstream in dependencies],
        }
        records[key] = identity(spec, root)["artifact"]
        (declarations / (key + ".artifact.json")).write_text(json.dumps(spec), encoding="utf-8")

    declare("REFUND", "requirement", "requirement.md")
    declare("STATUS", "model", "orders/RefundStatus.java", "REFUND")
    declare("EVENT", "design", "payments/RefundSucceeded.java", "REFUND")
    declare("BALANCE", "flow", "orders/RefundBalance.java", "STATUS", "EVENT")
    declare("LEDGER", "model", "db/refunds.sql", "EVENT")
    declare("QUERY", "design", "orders/query.md", "BALANCE", "LEDGER")
    declare("DETAIL", "design", "web/refund.ts", "QUERY")
    declare("DAILY", "design", "finance/daily.sql", "LEDGER")
    declare("RECONCILE", "design", "downstream/reconciliation.md", "LEDGER", "EVENT")
    declare("REGRESSION", "testCase", "acceptance.md", "DETAIL", "DAILY", "RECONCILE", relation="verifies")
    declare("MESSAGE", "design", "downstream/messages.md", "EVENT", relation="contextual")
    declare("WAREHOUSE", "design", "downstream/warehouse.md")
    return {"schemaVersion": 1, "roots": ["declarations"], "requiredArtifactIds": ["REFUND"]}
