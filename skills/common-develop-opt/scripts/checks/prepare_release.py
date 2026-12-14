"""Stage the release metadata for an already committed implementation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from checks import baseline_guard as guard
from checks._check_skill.manifest import write_manifest
from document_core.common_utils import atomic_write_text
from resource_catalog import INDEX_PATH


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-g", "--agent", required=True, choices=["ProjectManagerAgent"])
    parser.add_argument("--apply", action="store_true", help="write metadata only, without Git changes to the index or refs")
    args = parser.parse_args()
    root = guard.ROOT
    release = guard.load_release_contract(root)
    if release.get("releaseStage") != "DEVELOPMENT":
        parser.error("expected a development package")
    if guard.inspect_baseline()["status"] != "DEVELOPMENT_CLEAN":
        parser.error("verify the package identity and manifest before preparing a release")
    if guard._git(root, "status", "--porcelain", "--", ".").stdout:
        parser.error("commit the implementation before preparing a release")
    baseline = guard._git(root, "rev-parse", "HEAD").stdout.strip()
    version = release["packageVersion"]
    print(f"{release['packageName']} {version} STABLE, implementation {baseline}")
    if not args.apply:
        return 0

    changelog = root / "CHANGELOG.md"
    heading = f"## {version} DEVELOPMENT"
    text = changelog.read_text(encoding="utf-8")
    if text.count(heading) != 1:
        parser.error("expected one development heading for this package version")
    release.update(releaseStage="STABLE", baselineMode=guard.RELEASE_ENVELOPE_MODE, baselineTag=baseline)
    if INDEX_PATH not in release["releaseEnvelopeFiles"]:
        release["releaseEnvelopeFiles"].append(INDEX_PATH)
    atomic_write_text(guard.RELEASE_CONTRACT, json.dumps(release, ensure_ascii=False, indent=2) + "\n")
    atomic_write_text(changelog, text.replace(heading, f"## {version} STABLE"))
    write_manifest()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
