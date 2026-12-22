# Taskforge

Taskforge is a local workspace for turning instructions and attachments into a checked document. Angular 20 provides the dashboard. Django 5.2 handles intake, revision history, the API, and a persistent SQLite job queue. A separate worker runs model stages concurrently. Pandoc creates Word files with native equations from supported LaTeX math.

## Run it locally

Install Python 3.12 or later, Node.js 22.12+ in the 22.x series or Node.js 24, npm, and Pandoc 3. On macOS with Homebrew:

```bash
brew install python@3.12 node@24 pandoc
export PATH="$(brew --prefix node@24)/bin:$PATH"
```

From the extracted `taskforge` folder:

```bash
PYTHON_BIN=python3.12 bash ./run-local.sh
```

Open [http://127.0.0.1:4200](http://127.0.0.1:4200). Select **Run sample** to exercise the workflow before configuring providers. The scripted sample intentionally misses one criterion on its first pass and fixes it on the second. It uses no model API credits.

### Configure providers

```bash
cp backend/.env.example backend/.env
```

Set a key and model ID for OpenAI, Claude, or both. Choose model IDs enabled for your API account. The app uses the OpenAI Responses API and Anthropic Messages API. Set `STEALTHWRITER_API_KEY` if you want the optional StealthWriter editing mode for reports. API access and provider billing are configured independently of this application. Restart the app after changing the environment file.

On **New task**, choose the drafting and verification providers. When both providers are configured, the app defaults to separate providers. With one provider, verification still runs as a separate request. A light model copy edit is available for reports using the drafting provider.

## Workflow

| Stage | What happens | Completion signal |
| --- | --- | --- |
| Requirements | Extracts discrete requirements from the brief, rubrics and revision feedback. | Each checklist item has a quote found in its stated source. |
| Draft | Generates the document or revises the earlier draft. | A complete Markdown draft is saved. |
| Copy edit | Applies small edits to eligible prose in reports. | Protected sections stay intact and accepted edits are saved. |
| Verification | Reviews every criterion with draft evidence and independently checks coverage and fidelity. | Every criterion and both document-level checks pass, or a new iteration begins. |
| Final copy | Creates the Word document and enables the exports. | Versioned Word, Markdown and checklist JSON downloads are ready. |

The progress bar measures completed stages in the current iteration. The checklist score measures passed requirements plus coverage and fidelity. Iteration progress can move back when the worker starts a new draft or rechecks coverage. A checklist score of 100% means that all recorded verification checks passed. Model judgments still need human review where factual or technical accuracy is consequential.

The worker defaults to three concurrent jobs. Change the local launcher setting with `TASKFORGE_CONCURRENCY=5 bash ./run-local.sh`. Temporary errors retry the affected stage twice. Other provider errors pause the task so you can check the configuration and retry the failed stage. After a hard shutdown, the worker can reclaim an abandoned stage when its five-minute lease expires. That may repeat a provider call if the previous response was received but the checkpoint was never saved.

The worker defaults to three review iterations per revision. Change `TASKFORGE_MAX_ITERATIONS` in `backend/.env` for one to eight iterations. If a task still has open requirements, it stops at **Needs review**. Submit specific feedback to create a new version. Earlier approved versions stay available in **Revisions**.

## Supported work

- Brief uploads accept PDF with selectable text, DOCX, Markdown, LaTeX, text, CSV, JSON and supported text-based code files. The UI accepts at most five attachments, 8 MB each, and 75,000 total extracted characters.
- The primary deliverable is a text-based document. The worker does not execute generated code, train models, run experiments, browse the web, or create native multi-file projects, spreadsheets, or slide decks. Provide externally verified results or sources in the brief when a task depends on them.
- Image-only pages require OCR or transcription. Provide text descriptions of figures and verify symbols extracted from PDFs. The Word export renders supported LaTeX equations as native Word math.
- The copy editor sends only eligible prose to StealthWriter, when selected. It skips protected blocks and rejects large rewrites. The verification model checks meaning and notation and can restore the pre-edit draft. The app does not score AI-detection avoidance and cannot promise a detector result.
- Task text, revisions, and generated files are stored locally in `backend/db.sqlite3`. Owner isolation uses a browser session. Use the same browser and host name to reopen work. Model requests send the relevant instructions, extracted attachments and draft content to the chosen providers. This local setup is designed for a single operator on loopback. A shared deployment requires authenticated accounts, durable storage and production hosting.

## Development

| Directory | Role |
| --- | --- |
| `frontend/src` | Angular dashboard, upload form, workflow views and downloads |
| `backend/forge` | Django HTTP configuration and API routes |
| `backend/workflow` | Tasks, revisions, attachments, provider adapters and review pipeline |
| `backend/workflow/management/commands` | Background queue worker |

Run checks once dependencies are installed:

```bash
(cd backend && .venv/bin/python manage.py check)
(cd backend && .venv/bin/python manage.py test)
npm --prefix frontend run build
```

## Documentation

- [Angular 20 HTTP setup](https://v20.angular.dev/guide/http/setup)
- [Django database transactions](https://docs.djangoproject.com/en/5.2/topics/db/transactions/)
- [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)
- [Claude API quickstart](https://platform.claude.com/docs/en/get-started)
- [StealthWriter API](https://stealthwriter.io/stealthwriter-api-documentation)
