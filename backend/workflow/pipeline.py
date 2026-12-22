import os
import uuid
from datetime import timedelta
from time import sleep

from django.db import OperationalError
from django.db.models import Q
from django.utils import timezone

from .editing import copyedit
from .files import word_export
from .models import Revision
from .providers import StageError, ask

STAGES = {
    "brief": "Requirements",
    "draft": "Draft",
    "edit": "Copy edit",
    "verify": "Verification",
    "export": "Final copy",
}
MAX_ITEMS = 50
MAX_DRAFT = 65_000
SAMPLE_BRIEF = (
    "Write a short explanation of kinetic energy. Include the equation using SI units "
    "and calculate the kinetic energy of a 2 kg object moving at 3 m/s."
)


def compact(value):
    return " ".join(value.split())


def requirements(result, context):
    raw = result.get("requirements")
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_ITEMS:
        raise StageError("Expected 1–50 checklist items. Split very large tasks into smaller jobs.",
                         transient=True)
    documents = {
        "instructions": context["instructions"],
        **{f"file:{i + 1}": source["text"] for i, source in enumerate(context["sources"])},
        **{f"feedback:{i + 2}": item for i, item in enumerate(context["feedback"])},
    }
    checked = []
    for i, row in enumerate(raw, 1):
        if not isinstance(row, dict):
            raise StageError("The requirements response contained an invalid item.", transient=True)
        label, source, quote = (row.get(key) for key in ("label", "source", "quote"))
        if (not all(isinstance(item, str) and item.strip() for item in (label, source, quote))
                or not documents.get(source) or compact(quote) not in compact(documents[source])):
            raise StageError("A checklist item is missing an exact quote from its source.", transient=True)
        checked.append({"id": i, "label": label.strip(), "source": source, "quote": quote.strip()})
    if not any(row["source"] == "instructions" for row in checked) or (
        context["feedback"] and not any(row["source"] == f"feedback:{len(context['feedback']) + 1}"
                                        for row in checked)
    ):
        raise StageError("The checklist skipped the brief or the latest revision feedback.", transient=True)
    return checked


def review(result, items, draft):
    verdicts = result.get("checks")
    if not isinstance(verdicts, list):
        raise StageError("The reviewer did not return checklist results.", transient=True)
    found = {}
    for row in verdicts:
        if not isinstance(row, dict) or type(row.get("id")) is not int or row["id"] in found:
            raise StageError("The reviewer returned invalid or duplicate checklist IDs.", transient=True)
        found[row["id"]] = row
    if set(found) != {row["id"] for row in items}:
        raise StageError("The reviewer did not cover every checklist ID.", transient=True)
    for field in ("coverage", "fidelity"):
        if type(result.get(field)) is not bool:
            raise StageError("The reviewer did not confirm coverage and fidelity.", transient=True)
    note = result.get("note")
    if not isinstance(note, str) or (not note.strip() and not (result["coverage"] and result["fidelity"])):
        raise StageError("The reviewer did not explain an unresolved issue.", transient=True)
    checks = []
    for item in items:
        row = found[item["id"]]
        if type(row.get("pass")) is not bool or not all(isinstance(row.get(key), str)
                                                        for key in ("evidence", "note")):
            raise StageError("Each verdict must include its result, evidence and note.", transient=True)
        evidence = row["evidence"].strip()
        evidence_valid = bool(evidence and compact(evidence) in compact(draft))
        passed = row["pass"] and evidence_valid
        reason = row["note"]
        if row["pass"] and not evidence_valid:
            reason = "The claimed evidence could not be located in the draft."
        checks.append({**item, "passed": passed, "evidence": evidence if evidence_valid else "",
                       "note": reason})
    return checks, result["coverage"], result["fidelity"], note


def sample(stage, iteration):
    if stage == "brief":
        return {"requirements": [
            {"label": "Explain kinetic energy", "source": "instructions", "quote": "explanation of kinetic energy"},
            {"label": "Give the equation and SI units", "source": "instructions", "quote": "equation using SI units"},
            {"label": "Calculate the example", "source": "instructions", "quote": "2 kg object moving at 3 m/s"},
        ]}
    if stage == "draft":
        text = (
            "# Kinetic energy\n\nKinetic energy is the energy an object has because it is moving.\n\n"
            "$$E_k = \\frac{1}{2}mv^2$$\n\n"
        )
        if iteration == 1:
            return {"markdown": text + "For a 2 kg object travelling at 3 m/s, the kinetic energy is 9 J."}
        return {"markdown": text
                + "Here $m$ is measured in kilograms (kg), $v$ in metres per second (m/s), "
                "and $E_k$ in joules (J).\n\n"
                + "$$E_k = \\frac{1}{2}(2)(3)^2 = 9\\,\\mathrm{J}$$\n"}
    return {"coverage": True, "fidelity": True, "note": "", "checks": [
        {"id": 1, "pass": True, "evidence": "the energy an object has because it is moving", "note": ""},
        {"id": 2, "pass": iteration > 1, "evidence": "kilograms (kg), $v$ in metres per second (m/s)",
         "note": "" if iteration > 1 else "Identify the unit of each variable."},
        {"id": 3, "pass": True, "evidence": "9 J" if iteration == 1 else r"9\,\mathrm{J}", "note": ""},
    ]}


def perform(revision):
    task, stage, data = revision.task, revision.stage, revision.data
    history = list(task.revisions.filter(number__lte=revision.number).order_by("number")
                   .values_list("feedback", flat=True))[1:]
    context = {
        "title": task.title, "type": task.kind, "instructions": task.instructions,
        "sources": task.sources, "feedback": history,
    }

    def model(provider, prompt, inputs):
        if task.author == "sample":
            return sample(stage, revision.iteration)
        return ask(provider, prompt, inputs)

    if stage == "brief":
        result = model(task.author, "Extract all explicit deliverables, constraints, rubric criteria and "
                       "revision requests from the inputs, breaking compound criteria into atomic checks. "
                       "A later feedback instruction overrides a conflicting older instruction. "
                       "Files marked rubric contain requirements. Files marked reference contain supporting material. Use source instructions, file:1 etc. or feedback:2 etc. "
                       "Return {requirements: [{label, source, quote}]} with a verbatim source quote for each.",
                       {**context, "review_note": data.get("review_note", "")})
        data["requirements"] = requirements(result, context)
        return {"stage": "draft"}

    if stage == "draft":
        previous = data.get("draft", "")
        if not previous and revision.number > 1:
            past = task.revisions.filter(number=revision.number - 1).values_list("data", flat=True).first()
            previous = (past or {}).get("draft", "")
        result = model(task.author, "Write the complete deliverable in Markdown. When revising, address "
                       "current feedback, failed checks and coverage gaps while preserving correct material. "
                       "Use $...$ or $$...$$ for LaTeX formulas. Acknowledge gaps or work that needs external "
                       "verification. Never omit items to improve the checklist score. "
                       "Return {markdown: the full deliverable}.",
                       {**context, "requirements": data["requirements"], "previous": previous,
                        "checks": data.get("checks", []), "review_note": data.get("review_note", "")})
        draft = result.get("markdown")
        if not isinstance(draft, str) or not draft.strip() or len(draft) > MAX_DRAFT:
            raise StageError("The draft is empty or exceeds the 65,000-character limit.", transient=True)
        data.update(draft=draft.strip(), checks=[], coverage=None, fidelity=None)
        return {"stage": "edit"}

    if stage == "edit":
        draft = data["draft"]
        data["before_edit"] = draft
        data["draft"], data["edited_blocks"] = copyedit(task, draft)
        return {"stage": "verify"}

    if stage == "verify":
        result = model(task.reviewer, "Independently audit the final draft against all original instructions, "
                       "file requirements and cumulative revision feedback. Confirm the checklist captures "
                       "everything explicit (coverage). Confirm the copy edit preserves claims, citations and "
                       "notation, and assess clarity and mathematical correctness (fidelity). Check for false "
                       "claims of external work. For each ID judge the requirement and quote concise exact "
                       "evidence from the draft. A requirement needing unavailable proof fails. "
                       "Return {coverage: boolean, fidelity: boolean, note: specific gaps, checks: "
                       "[{id: number, pass: boolean, evidence: exact quote or empty, note: reason}]}.",
                       {**context, "requirements": data["requirements"], "draft": data["draft"],
                        "before_edit": data["before_edit"] if data["edited_blocks"] else ""})
        checks, coverage, fidelity, note = review(result, data["requirements"], data["draft"])
        if not fidelity and data["edited_blocks"]:
            data.update(draft=data["before_edit"], edited_blocks=0, edit_reverted=True)
            return {"stage": "verify"}
        data.update(checks=checks, coverage=coverage, fidelity=fidelity, review_note=note)
        data.setdefault("review_history", []).append({
            "iteration": revision.iteration, "passed": sum(item["passed"] for item in checks),
            "total": len(checks), "coverage": coverage, "fidelity": fidelity,
        })
        if all(item["passed"] for item in checks) and coverage and fidelity:
            return {"stage": "export"}
        limit = max(1, min(8, int(os.getenv("TASKFORGE_MAX_ITERATIONS", "3"))))
        if revision.iteration >= limit:
            return {"status": "needs_review"}
        if not coverage:
            return {"stage": "brief", "iteration": revision.iteration + 1}
        return {"stage": "draft", "iteration": revision.iteration + 1}

    try:
        return {"status": "complete", "docx": word_export(data["draft"])}
    except ValueError as exc:
        raise StageError(str(exc)) from exc


def claim():
    now = timezone.now()
    ready = Q(status="queued", available__lte=now) | Q(status="running", lease_until__lte=now)
    candidate = Revision.objects.filter(ready).order_by("available", "id").values("id").first()
    if candidate is None:
        return None
    token = uuid.uuid4()
    query = Revision.objects.filter(pk=candidate["id"])
    acquired = query.filter(ready).update(
        status="running", token=token, lease_until=now + timedelta(minutes=5), error="", retryable=False,
    )
    return query.select_related("task").defer("docx").get() if acquired else None


def run_stage(revision):
    status = "queued"
    updates = {}
    try:
        updates = perform(revision)
    except StageError as exc:
        failures = revision.retries + 1
        auto = exc.transient and failures <= 2
        updates = {
            "status": "queued" if auto else "failed",
            "error": str(exc),
            "retries": failures,
            "retryable": True,
            "available": timezone.now() + timedelta(seconds=5 * 2 ** (failures - 1)) if auto else timezone.now(),
        }
    checkpoint = {
        "data": revision.data, "status": status, "token": None, "lease_until": None,
        "retries": 0, "available": timezone.now(),
        **updates,
    }
    query = Revision.objects.filter(pk=revision.pk, token=revision.token, status="running")
    for attempt in range(5):
        try:
            query.update(**checkpoint)
            return
        except OperationalError:
            if attempt == 4:
                raise
            sleep(0.1 * (attempt + 1))
