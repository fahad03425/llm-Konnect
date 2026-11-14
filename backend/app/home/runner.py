"""
Subprocess Entrypoint for Home Materialization Worker.

Invoked as: python -m app.home.runner <job_json_path>
Runs in an isolated process with lower CPU priority, bounded memory, and explicit timeout.
"""

import sys
import os
import json
from pathlib import Path

# Ensure backend root is in sys.path
backend_dir = str(Path(__file__).resolve().parents[2])
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

def main():
    if len(sys.argv) < 2:
        sys.stderr.write("Usage: python -m app.home.runner <job_json_path>\n")
        sys.exit(1)

    job_path = Path(sys.argv[1])
    if not job_path.is_file():
        sys.stderr.write(f"Job file not found: {job_path}\n")
        sys.exit(2)

    try:
        job = json.loads(job_path.read_text(encoding="utf-8"))
        source_path = job["source_path"]
        domain = job["domain"]
        revision = job["revision"]
        range_preset = job.get("range_preset", "28d")
        granularity = job.get("granularity", "daily")

        from app.home.builder import HomeBuilder

        artifact = HomeBuilder.build_and_publish_all(
            source_path=source_path,
            domain=domain,
            pinned_revision=revision,
            target_preset=range_preset,
            granularity=granularity
        )

        out_payload = {
            "success": True,
            "published": True,
            "revision": revision,
            "total_rows": artifact.get("total_rows", 0)
        }
        sys.stdout.write(json.dumps(out_payload) + "\n")
        sys.exit(0)

    except Exception as exc:
        err_payload = {
            "success": False,
            "error": f"{type(exc).__name__}: {str(exc)}"
        }
        sys.stderr.write(json.dumps(err_payload) + "\n")
        sys.exit(3)

if __name__ == "__main__":
    main()

