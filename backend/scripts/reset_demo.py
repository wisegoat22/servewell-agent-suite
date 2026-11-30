"""make demo-reset: put the demo back to its start (see agent_suite.services.demo)."""

from __future__ import annotations

import asyncio
import json
import sys

from agent_suite.services.demo import reset_demo

if __name__ == "__main__":
    print(json.dumps(asyncio.run(reset_demo())))
    sys.exit(0)
