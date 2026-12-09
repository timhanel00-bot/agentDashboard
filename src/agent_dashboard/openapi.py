"""Write the OpenAPI schema to a file without starting a server (``make types``)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path


def main(target: str) -> None:
    with tempfile.TemporaryDirectory() as home:
        os.environ["AGENT_DASHBOARD_HOME"] = home
        from agent_dashboard.app import create_app

        app = create_app()
        schema = app.openapi()
        app.state.services.store.close()
    Path(target).write_text(json.dumps(schema, indent=2, sort_keys=True) + "\n")
    print(f"wrote {target} ({len(schema['paths'])} paths)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "frontend/src/api/openapi.json")
