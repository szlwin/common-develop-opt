"""Compare the observed declaration closure against the independent business checklist."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from discover_dependencies import discover
from impact_adapter import build_adapter
from refund_fixture import make_refund_project

# K1..K8. The payment event and order query together cover the interface item.
EXPECTED = ({"STATUS"}, {"BALANCE"}, {"LEDGER"}, {"EVENT", "QUERY"},
            {"DETAIL"}, {"DAILY"}, {"REGRESSION"}, {"RECONCILE"})


class RefundImpactTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "退款 服务"
        self.profile = make_refund_project(self.root)

    def run_inspection(self):
        profile = self.root.parent / "profile.json"
        report = self.root.parent / "report.json"
        profile.write_text(json.dumps(self.profile), encoding="utf-8")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        run = subprocess.run([sys.executable, str(ROOT / "scripts/discover_dependencies.py"),
                              "--root", str(self.root), "--profile", str(profile),
                              "--changed", "REFUND", "--output", str(report)],
                             cwd=self.root.parent, capture_output=True, timeout=30)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        return json.loads(report.read_text(encoding="utf-8"))

    def test_eight_business_impacts_and_two_controls(self):
        observed = self.run_inspection()
        evidence = observed["impactEvidence"]
        affected = {x["artifactId"] for x in evidence["affected"]}
        self.assertEqual(set().union(*EXPECTED), affected)
        self.assertEqual(8, sum(group <= affected for group in EXPECTED))
        self.assertEqual(["MESSAGE"], [x["artifactId"] for x in evidence["needsConfirmation"]])
        self.assertNotIn("WAREHOUSE", str(evidence))
        for item in evidence["affected"] + evidence["needsConfirmation"]:
            self.assertTrue((self.root / item["sourceLocator"]).is_file())
            self.assertTrue((self.root / item["declaration"]).is_file())
            self.assertEqual("R1", item["revision"])
            self.assertEqual("REFUND", item["path"][0])
            self.assertEqual(item["artifactId"], item["path"][-1])
        adapter = build_adapter(observed, "REFUND", "R0", "R1")
        self.assertEqual(affected | {"REFUND"}, set(adapter["affectedArtifacts"]))
        self.assertFalse(adapter["affectedScopes"])
        self.assertEqual("DERIVED_NO_GATE", observed["authority"])

    def test_missing_edge_and_false_positive_are_visible_to_independent_comparison(self):
        for key, upstream in (("RECONCILE", None), ("WAREHOUSE", "EVENT")):
            file = self.root / "declarations" / (key + ".artifact.json")
            spec = json.loads(file.read_text())
            ref = json.loads((file.parent / "BALANCE.artifact.json").read_text())
            spec["dependencies"] = [d for d in ref["dependencies"] if d["artifactId"] == upstream]
            file.write_text(json.dumps(spec))
        evidence = self.run_inspection()["impactEvidence"]
        affected = {x["artifactId"] for x in evidence["affected"]}
        self.assertEqual([8], [n for n, group in enumerate(EXPECTED, 1) if not group <= affected])
        self.assertEqual({"WAREHOUSE"}, affected - set().union(*EXPECTED))

    def test_stale_or_missing_inputs_cannot_supply_verified_paths(self):
        path = self.root / "payments/RefundSucceeded.java"
        path.write_text("changed")
        stale = discover(self.root, self.profile, "REFUND")
        self.assertEqual("STALE", stale["status"])
        self.assertNotIn("impactEvidence", stale)
        path.unlink()
        missing = discover(self.root, self.profile, "REFUND")
        self.assertEqual("UNKNOWN", missing["status"])
        self.assertNotIn("impactEvidence", missing)

    def test_other_change_cannot_reuse_paths(self):
        observed = discover(self.root, self.profile, "QUERY")
        self.assertEqual({"DETAIL", "REGRESSION"},
                         {x["artifactId"] for x in observed["impactEvidence"]["affected"]})
        self.assertFalse(observed["impactEvidence"]["needsConfirmation"])
        self.assertEqual("UNKNOWN", build_adapter(observed, "REFUND", "R0", "R1")["confidence"])
