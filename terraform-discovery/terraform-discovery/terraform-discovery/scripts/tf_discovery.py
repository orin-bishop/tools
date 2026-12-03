#!/usr/bin/env python3
"""Entry point: python3 scripts/tf_discovery.py run --repos-file repos.json"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tfscan.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
