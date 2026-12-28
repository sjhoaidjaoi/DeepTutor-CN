#!/usr/bin/env python3
"""CLI wrapper for the backend-owned frontend contract exporter."""

import os
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from deeptutor.api.contracts.export import main  # noqa: E402

if __name__ == "__main__":
    # Include the optional desktop timetable route in the browser contract.
    # This process exports schemas only. Never enable the route in a running server.
    os.environ["DEEPTUTOR_LOCAL_CAMPUS"] = "http://127.0.0.1:19066"
    raise SystemExit(main())
