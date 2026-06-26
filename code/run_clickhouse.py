from __future__ import annotations

import os
import sys

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(PROJECT_DIR)
os.environ["CPI_MODE"] = "clickhouse"

from calculate import main


if __name__ == "__main__":
    sys.argv = [sys.argv[0], "--mode", "clickhouse"]
    raise SystemExit(main())
