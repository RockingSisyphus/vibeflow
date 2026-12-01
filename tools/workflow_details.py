#!/usr/bin/env python3
"""Run the workflow details command from a VibeFlow source checkout."""

from pathlib import Path
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from vibeflow.tooling.application.workflow_details import main


if __name__ == "__main__":
    raise SystemExit(main())
