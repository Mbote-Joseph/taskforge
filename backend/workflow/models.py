import uuid

from django.db import models
from django.utils import timezone


class Task(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.CharField(max_length=32, db_index=True)
    title = models.CharField(max_length=120)
    kind = models.CharField(max_length=20)
    instructions = models.TextField()
    sources = models.JSONField(default=list)
    author = models.CharField(max_length=20)
    reviewer = models.CharField(max_length=20)
    copyedit = models.CharField(max_length=20)
    created = models.DateTimeField(auto_now_add=True)


class Revision(models.Model):
    task = models.ForeignKey(Task, related_name="revisions", on_delete=models.CASCADE)
    number = models.PositiveIntegerField()
    feedback = models.TextField(blank=True)
    status = models.CharField(max_length=20, default="queued", db_index=True)
    stage = models.CharField(max_length=20, default="brief")
    data = models.JSONField(default=dict)
    iteration = models.PositiveIntegerField(default=1)
    retries = models.PositiveIntegerField(default=0)
    retryable = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    token = models.UUIDField(null=True)
    lease_until = models.DateTimeField(null=True)
    available = models.DateTimeField(default=timezone.now)
    docx = models.BinaryField(null=True, editable=False)
    created = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["task", "number"], name="unique_task_revision")]
        indexes = [models.Index(fields=["status", "available"])]
