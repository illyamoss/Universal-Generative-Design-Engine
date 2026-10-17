"""The selected Celery/Redis transport; no custom task scheduler."""

from typing import Any


def build_queue(broker_url: str) -> Any:
    try:
        from celery import Celery  # type: ignore[import-untyped]  # Celery exposes untyped runtime task APIs.
    except ImportError as exc:
        raise QueueFailure(
            "Install requirements-engineering.lock to enable queued analysis"
        ) from exc

    app = Celery("ugde", broker=broker_url)
    app.conf.update(
        task_serializer="json",
        accept_content=["json"],
        result_serializer="json",
        task_ignore_result=True,
        task_acks_late=True,
        task_reject_on_worker_lost=True,
        worker_prefetch_multiplier=1,
        broker_connection_timeout=3,
        broker_connection_retry_on_startup=True,
        task_publish_retry=False,
        broker_transport_options={"visibility_timeout": 300},
        task_default_queue="analysis",
    )
    return app


class QueueFailure(Exception):
    """The selected broker could not accept a job message."""


def publish(broker_url: str, workspace: str, identity: str) -> None:
    try:
        from kombu.exceptions import OperationalError  # type: ignore[import-untyped]  # Broker exception type is untyped.
    except ImportError as exc:
        raise QueueFailure(
            "Install requirements-engineering.lock to enable queued analysis"
        ) from exc

    app = build_queue(broker_url)
    try:
        app.send_task("ugde.analysis", args=[workspace, identity], task_id=identity, retry=False)
    except OperationalError as exc:
        raise QueueFailure("Analysis broker is unavailable") from exc
    finally:
        app.close()
