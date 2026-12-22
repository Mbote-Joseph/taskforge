import os
import uuid

from django.db import IntegrityError, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.utils.text import slugify
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .files import MAX_FILE, MAX_TEXT, extract
from .models import Revision, Task
from .pipeline import SAMPLE_BRIEF, STAGES
from .providers import configured

KINDS = {"assignment", "report", "project", "other"}


def error(message, status=400):
    return JsonResponse({"error": message}, status=status)


def owner(request):
    identity = request.session.get("workspace")
    if not identity:
        identity = uuid.uuid4().hex
        request.session["workspace"] = identity
    return identity


def find_task(request, task_id):
    return Task.objects.filter(pk=task_id, owner=owner(request)).first()


def revision_summary(revision):
    data = revision.data
    checks = data.get("checks", [])
    verified = sum(1 for item in checks if item["passed"])
    total = len(data.get("requirements", []))
    index = list(STAGES).index(revision.stage)
    complete = revision.status == "complete"
    progress = 100 if complete else index * 20
    score = None if not checks else round(
        100 * (verified + bool(data.get("coverage")) + bool(data.get("fidelity"))) / (total + 2)
    )
    if score == 100 and (verified != total or not (data.get("coverage") and data.get("fidelity"))):
        score = 99
    return {
        "number": revision.number, "status": revision.status, "stage": revision.stage,
        "progress": progress, "iteration": revision.iteration, "error": revision.error,
        "retryable": revision.status == "failed" and revision.retryable,
        "score": score, "passed": verified, "total": total, "created": revision.created,
        "stages": [
            {"id": code, "label": label, "percent": 100 if complete or position < index else 0}
            for position, (code, label) in enumerate(STAGES.items())
        ],
    }


def serialize(task, full=False):
    history = task.revisions.defer("docx").order_by("-number")
    revisions = list(history) if full else [history.first()]
    latest = revisions[0]
    summary = {
        "id": task.id, "title": task.title, "kind": task.kind, "created": task.created,
        "author": task.author, "reviewer": task.reviewer, "copyedit": task.copyedit,
        **revision_summary(latest),
    }
    if full:
        summary.update(
            instructions=task.instructions, files=[{"name": source["name"], "role": source["role"]}
                                                   for source in task.sources],
            requirements=latest.data.get("requirements", []), checks=latest.data.get("checks", []),
            note=latest.data.get("review_note", ""), draft=latest.data.get("draft", ""),
            coverage=latest.data.get("coverage"), fidelity=latest.data.get("fidelity"),
            edited_blocks=latest.data.get("edited_blocks", 0),
            edit_reverted=latest.data.get("edit_reverted", False),
            reviews=latest.data.get("review_history", []),
            history=[{**revision_summary(item), "feedback": item.feedback} for item in revisions],
        )
    return summary


@require_GET
@ensure_csrf_cookie
def workspace(request):
    owner(request)
    return JsonResponse({
        "providers": configured(), "stealth": bool(os.getenv("STEALTHWRITER_API_KEY")),
    })


@require_http_methods(["GET", "POST"])
def tasks(request):
    identity = owner(request)
    if request.method == "GET":
        return JsonResponse({"tasks": [
            serialize(task) for task in Task.objects.filter(owner=identity).defer("sources", "instructions").order_by("-created")
        ]})
    sample = request.POST.get("sample") == "1"
    sources = []
    if sample:
        fields = dict(title="Kinetic energy · Sample report", kind="report", instructions=SAMPLE_BRIEF,
                      author="sample", reviewer="sample", copyedit="none")
    else:
        fields = {key: request.POST.get(key, "").strip() for key in (
            "title", "kind", "instructions", "author", "reviewer", "copyedit",
        )}
        if not 1 <= len(fields["title"]) <= 120 or not 1 <= len(fields["instructions"]) <= 16_000:
            return error("Enter a title and instructions of up to 120 and 16,000 characters respectively.")
        providers = configured()
        if fields["author"] not in providers or fields["reviewer"] not in providers:
            return error("Choose configured model providers for writing and verification.")
        if fields["kind"] not in KINDS or fields["copyedit"] not in {"none", "light", "stealth"}:
            return error("Choose a valid task type and editing mode.")
        if fields["kind"] != "report":
            fields["copyedit"] = "none"
        if fields["copyedit"] == "stealth" and not os.getenv("STEALTHWRITER_API_KEY"):
            return error("StealthWriter is unavailable until an API key is configured.")
        uploads = [(role, item) for role in ("rubric", "reference") for item in request.FILES.getlist(role)]
        if len(uploads) > 5 or sum(item.size for _, item in uploads) > 5 * MAX_FILE:
            return error("Upload up to five attachments, with a maximum of 8 MB each.")
        try:
            sources = [{"name": item.name, "role": role, "text": extract(item)} for role, item in uploads]
            if sum(len(item["text"]) for item in sources) > MAX_TEXT:
                return error(f"Attachments must contain at most {MAX_TEXT:,} combined text characters.")
        except ValueError as exc:
            return error(str(exc))
    with transaction.atomic():
        task = Task.objects.create(owner=identity, sources=sources, **fields)
        Revision.objects.create(task=task, number=1)
    return JsonResponse(serialize(task, full=True), status=201)


@require_GET
def detail(request, task_id):
    task = find_task(request, task_id)
    return JsonResponse(serialize(task, full=True)) if task else error("Task was not found.", 404)


@require_POST
def retry(request, task_id):
    task = find_task(request, task_id)
    if not task:
        return error("Task was not found.", 404)
    latest = task.revisions.defer("docx").latest("number")
    changed = task.revisions.filter(pk=latest.pk, status="failed", retryable=True).update(
        status="queued", error="", retries=0, retryable=False, available=timezone.now(),
    )
    return JsonResponse(serialize(task, full=True)) if changed else error("No failed stage can be retried.", 409)


@require_POST
def feedback(request, task_id):
    task = find_task(request, task_id)
    if not task:
        return error("Task was not found.", 404)
    comment = request.POST.get("feedback", "").strip()
    if not 1 <= len(comment) <= 8000:
        return error("Enter feedback of up to 8,000 characters.")
    latest = task.revisions.defer("docx").latest("number")
    if task.author == "sample":
        return error("The sample is scripted. Create your own task to use revisions.", 409)
    if latest.status not in {"complete", "needs_review", "failed"}:
        return error("Wait until the current revision stops before submitting feedback.", 409)
    try:
        number = int(request.POST.get("number", ""))
    except ValueError:
        return error("The current revision number is required.")
    if number != latest.number:
        return error("A newer revision was already submitted.", 409)
    try:
        with transaction.atomic():
            # Match the previous state under the database write lock so a stage retry cannot race feedback.
            matched = task.revisions.filter(pk=latest.pk, status=latest.status).update(status=latest.status)
            if not matched:
                return error("The previous revision changed. Refresh and try again.", 409)
            if latest.status == "failed":
                task.revisions.filter(pk=latest.pk).update(retryable=False)
            Revision.objects.create(task=task, number=number + 1, feedback=comment)
    except IntegrityError:
        return error("A newer revision was already submitted.", 409)
    return JsonResponse(serialize(task, full=True), status=201)


@require_GET
def download(request, task_id, number, format):
    revision = Revision.objects.filter(
        task_id=task_id, task__owner=owner(request), number=number, status="complete",
    ).select_related("task").first()
    if revision is None:
        return error("This final copy is unavailable.", 404)
    filename = f"{slugify(revision.task.title) or 'task'}-v{number}"
    if format == "md":
        response = HttpResponse(revision.data["draft"], content_type="text/markdown; charset=utf-8")
    elif format == "docx":
        response = HttpResponse(revision.docx, content_type=
                                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    elif format == "json":
        response = JsonResponse({
            "title": revision.task.title, "revision": number, "checks": revision.data["checks"],
            "coverage": revision.data["coverage"], "fidelity": revision.data["fidelity"],
            "reviewer": revision.task.reviewer,
        }, json_dumps_params={"indent": 2, "ensure_ascii": False})
    else:
        return error("Unknown export format.", 404)
    response["Content-Disposition"] = f'attachment; filename="{filename}.{format}"'
    response["Cache-Control"] = "private, no-store"
    return response
