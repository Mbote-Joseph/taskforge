import io
import shutil
from datetime import timedelta
from unittest.mock import patch
from unittest import skipUnless
from zipfile import ZipFile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.utils import timezone

from .editing import copyedit
from .files import extract
from .models import Revision, Task
from .pipeline import claim, review, run_stage
from .providers import StageError


class WorkflowTests(TestCase):
    def setUp(self):
        self.client.get("/api/workspace/")

    def sample(self):
        response = self.client.post("/api/tasks/", {"sample": "1"})
        self.assertEqual(response.status_code, 201)
        return response.json()["id"]

    def test_parallel_claims_are_distinct_and_expired_lease_is_fenced(self):
        self.sample()
        self.sample()
        first, second = claim(), claim()
        self.assertNotEqual(first.pk, second.pk)
        self.assertIsNone(claim())

        Revision.objects.filter(pk=first.pk).update(lease_until=timezone.now() - timedelta(seconds=1))
        recovered = claim()
        self.assertEqual(recovered.pk, first.pk)
        self.assertNotEqual(recovered.token, first.token)
        run_stage(first)
        recovered.refresh_from_db()
        self.assertEqual(recovered.stage, "brief")
        self.assertEqual(recovered.status, "running")

    def test_automatic_retry_then_manual_retry_preserve_stage(self):
        task_id = self.sample()
        with patch("workflow.pipeline.perform", side_effect=StageError("Temporary failure", transient=True)):
            for count in range(1, 4):
                Revision.objects.update(available=timezone.now())
                revision = claim()
                run_stage(revision)
                revision.refresh_from_db()
                self.assertEqual(revision.retries, count)
                self.assertEqual(revision.stage, "brief")
                self.assertEqual(revision.status, "queued" if count < 3 else "failed")

        response = self.client.post(f"/api/tasks/{task_id}/retry/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "queued")
        self.assertEqual(Revision.objects.get().retries, 0)

    @skipUnless(shutil.which("pandoc"), "Requires Pandoc")
    def test_sample_iterates_before_export_and_keeps_native_word_math(self):
        task_id = self.sample()
        base = f"/api/tasks/{task_id}/"
        self.assertEqual(self.client.get(base + "download/1/docx/").status_code, 404)
        for _ in range(10):
            revision = claim()
            if revision is None:
                break
            run_stage(revision)
        task = self.client.get(base).json()
        self.assertEqual(task["status"], "complete")
        self.assertEqual(task["iteration"], 2)
        self.assertEqual([row["passed"] for row in task["reviews"]], [2, 3])
        self.assertEqual((task["score"], task["progress"]), (100, 100))
        document = self.client.get(base + "download/1/docx/")
        self.assertEqual(document.status_code, 200)
        with ZipFile(io.BytesIO(document.content)) as archive:
            self.assertIn(b"<m:oMath>", archive.read("word/document.xml"))
        uploaded = SimpleUploadedFile("sample.docx", document.content)
        self.assertIn(r"\frac{1}{2}", extract(uploaded))
        self.assertEqual(Client().get(base + "download/1/docx/").status_code, 404)

    def test_evidence_must_exist_in_draft(self):
        items = [{"id": 1, "label": "Include a result", "source": "instructions", "quote": "result"}]
        verdicts = {"checks": [{"id": 1, "pass": True, "evidence": "invented", "note": ""}],
                    "coverage": True, "fidelity": True, "note": ""}
        checks, *_ = review(verdicts, items, "No result supplied.")
        self.assertFalse(checks[0]["passed"])

    def test_copyedit_protects_math_and_rejects_heavy_rewrites(self):
        original = ("The conclusion of the report is stated clearly below for the reader.\n\n"
                    "$$E=mc^2$$\n\nThe experiment used 35 samples and reported σ = 2.")
        with patch("workflow.editing.ask", return_value={"edits": {
            "0": "The conclusion of the report is stated plainly below for the reader.",
            "2": "unwanted change", "4": "unwanted change",
        }}) as editor:
            draft, count = copyedit(Task(copyedit="light", author="openai"), original)
        self.assertEqual(count, 1)
        self.assertIn("stated plainly", draft)
        self.assertIn("$$E=mc^2$$", draft)
        self.assertIn("σ = 2", draft)
        self.assertEqual(list(editor.call_args.args[2]["paragraphs"]), [0])

    def test_feedback_opens_new_version_without_overwriting_prior_copy(self):
        task_id = self.sample()
        task = Task.objects.get(pk=task_id)
        task.author = "openai"
        task.save(update_fields=["author"])
        Revision.objects.filter(task=task).update(
            status="complete", stage="export", data={"draft": "# Approved original"}, docx=b"word-copy",
        )
        base = f"/api/tasks/{task_id}/"
        feedback = {"feedback": "Clarify variable units.", "number": "1"}
        response = self.client.post(base + "feedback/", feedback)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["number"], 2)
        self.assertEqual(self.client.get(base + "download/1/md/").content, b"# Approved original")
        self.assertEqual(self.client.get(base + "download/2/md/").status_code, 404)
        self.assertEqual(self.client.post(base + "feedback/", feedback).status_code, 409)

    def test_create_valid_task_with_file_and_configured_providers(self):
        payload = {"title": "Write a report", "instructions": "Include a summary.", "kind": "report",
                   "author": "openai", "reviewer": "anthropic", "copyedit": "light",
                   "rubric": SimpleUploadedFile("rubric.txt", b"Give three examples.")}
        with patch("workflow.views.configured", return_value={"openai": "OpenAI", "anthropic": "Claude"}):
            response = self.client.post("/api/tasks/", payload)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Task.objects.get().sources,
                         [{"name": "rubric.txt", "role": "rubric", "text": "Give three examples."}])
