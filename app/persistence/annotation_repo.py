"""P24 in-memory Annotation repository proof."""

from __future__ import annotations

from dataclasses import dataclass, field

from app.evaluation.annotation import AnnotationTask
from app.gateway.resource_scope import ResourceScope


@dataclass
class InMemoryAnnotationRepository:
    tasks: dict[str, AnnotationTask] = field(default_factory=dict)

    def put(self, task: AnnotationTask) -> None:
        self.tasks[task.task_id] = task

    def get(self, task_id: str, *, scope: ResourceScope) -> AnnotationTask:
        task = self.tasks[task_id]
        scope.assert_same_authority(task.example.scope)
        return task
