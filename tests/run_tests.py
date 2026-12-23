#!/usr/bin/env python3
"""Unified test runner for LinProof."""

from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    loader = unittest.TestLoader()
    suite = loader.discover(str(Path(__file__).resolve().parent), pattern="test_*.py")
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    # Optional JS syntax verification if node is available
    js_ok = True
    node = shutil.which("node")
    js_file = ROOT / "web" / "app.js"
    if node and js_file.is_file():
        proc = subprocess.run([node, "--check", str(js_file)], capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"JS syntax check FAILED:\n{proc.stderr}", file=sys.stderr)
            js_ok = False
        else:
            print("JS syntax check (node --check web/app.js): OK")

    return 0 if (result.wasSuccessful() and js_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
