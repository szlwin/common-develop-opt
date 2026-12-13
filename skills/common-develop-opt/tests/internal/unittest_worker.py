#!/usr/bin/env python3
"""Bootstrap package tests and use the same worker as the runtime."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "tests", ROOT / "scripts"):
    lexical = str(_path)
    if lexical not in sys.path:
        sys.path.insert(0, lexical)


from runtime.unittest_worker import cli

if __name__ == "__main__":
    cli()
