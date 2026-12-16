"""Run local SQLite application checks."""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

if __name__ == "__main__":
    env = os.environ.copy()
    # Test fixtures use isolated temporary databases.
    for command in (["ruff", "check", "app", "tests", "scripts"], ["pytest", "-q"]):
        result = subprocess.run([sys.executable, "-m", *command], cwd=ROOT, env=env)
        if result.returncode:
            sys.exit(result.returncode)
