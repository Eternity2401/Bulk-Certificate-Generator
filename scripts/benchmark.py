"""Run from the repo root. Starts an isolated local service with disposable data."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import uuid4

import httpx


def measure(client, size):
    body = {"course_name": "Demo", "issue_date": "2026-12-19",
            "recipients": [{"name": f"Sample {i}"} for i in range(size)]}
    start = time.perf_counter()
    response = client.post("/api/v1/certificates/generate", json=body,
                           headers={"Idempotency-Key": str(uuid4())})
    response.raise_for_status()
    accepted = time.perf_counter() - start
    job_id = response.json()["job_id"]
    while time.perf_counter() - start < 600:
        job = client.get(f"/api/v1/certificates/jobs/{job_id}").raise_for_status().json()
        if job["status"] in ("COMPLETED", "FAILED", "COMPLETED_WITH_ERRORS"):
            duration = time.perf_counter() - start
            print(json.dumps(dict(size=size, accepted_ms=round(1000 * accepted, 1),
                                  elapsed_s=round(duration, 3), failed=job["failed"],
                                  pdf_per_s=round(job["completed"]/duration, 2))), flush=True)
            assert job["completed"] == size
            return
        time.sleep(0.1)
    raise TimeoutError(job_id)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".") as directory:
        root = Path(directory).resolve()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        env = dict(os.environ, DATABASE_URL=f"sqlite:///{root}/bench.db",
                   STORAGE_DIR=str(root / "pdfs"), BASE_URL=base)
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app",
                                 "--host", "127.0.0.1", "--port", str(port), "--no-access-log"], env=env)
        try:
            with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
                for _ in range(100):
                    if proc.poll() is not None:
                        raise RuntimeError("Uvicorn stopped during startup")
                    try:
                        client.get("/health").raise_for_status()
                        break
                    except httpx.ConnectError:
                        time.sleep(0.1)
                else:
                    raise TimeoutError("Server did not start")
                for n in (10, 100, 1000):
                    measure(client, n)
        finally:
            proc.terminate()
            proc.wait()
