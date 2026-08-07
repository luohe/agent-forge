"""Fail-fast stub for removed workflow schedule execution.

The workflow schedule trigger execution was removed along with the workflow engine.
This module is retained so that `schedule/workflow_schedule_task.py` can import
`run_schedule_trigger` without an ImportError at Celery beat load time.

Exit condition: AgentForge runtime supports scheduled agent execution.
"""

from celery import shared_task


@shared_task(queue="triggered_workflow_dispatcher")
def run_schedule_trigger(schedule_id: str) -> None:
    raise NotImplementedError(
        "Workflow engine removed: schedule trigger execution requires AgentForge runtime"
    )
