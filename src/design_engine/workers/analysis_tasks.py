"""Celery bootstrap for the configured local analysis workspace."""

import os
from pathlib import Path
from typing import Any

from design_engine.adapters.job_store import JobBusy
from design_engine.adapters.queue import build_queue
from design_engine.application import Engine
from design_engine.jobs import AnalysisJobs

app = build_queue(os.environ.get("UGDE_BROKER_URL", "redis://127.0.0.1:6379/0"))


@app.task(bind=True, name="ugde.analysis", max_retries=3)  # type: ignore[untyped-decorator]  # Celery's task registration is a runtime API.
def run_analysis(task: Any, workspace: str, identity: str) -> dict[str, Any]:
    engine = Engine(Path(os.environ.get("UGDE_DATA_DIR", ".data")))
    jobs = AnalysisJobs(engine, str(app.conf.broker_url))
    try:
        return jobs.run(workspace, identity)
    except JobBusy as exc:
        raise task.retry(countdown=max(1, int(exc.delay) + 1), max_retries=3) from exc
