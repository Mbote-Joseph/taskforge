import io
import json
import re
import shutil
import subprocess
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader

MAX_FILE = 8 * 1024 * 1024
MAX_TEXT = 75_000
TEXT_FORMATS = {".txt", ".md", ".tex", ".csv", ".json", ".py", ".js", ".ts", ".html", ".css", ".sql", ".java"}
FORMATS = TEXT_FORMATS | {".docx", ".pdf"}


def pandoc(content, source, target, *, sandbox=True):
    if not shutil.which("pandoc"):
        raise ValueError("Install Pandoc for Word import and export.")
    try:
        result = subprocess.run(
            ["pandoc", *(["--sandbox"] if sandbox else []),
             f"--from={source}", f"--to={target}", "--wrap=none"],
            input=content, capture_output=True, check=True, timeout=30,
        )
        return result.stdout
    except (subprocess.SubprocessError, OSError) as exc:
        raise ValueError("Pandoc could not convert the document.") from exc


def extract(upload):
    name = Path(upload.name).name
    extension = Path(name).suffix.lower()
    if extension not in FORMATS or upload.size > MAX_FILE:
        raise ValueError(f"{name} must be a supported file under 8 MB.")
    raw = upload.read(MAX_FILE + 1)
    try:
        if extension == ".docx":
            with ZipFile(io.BytesIO(raw)) as archive:
                if sum(item.file_size for item in archive.infolist()) > 32 * 1024 * 1024:
                    raise ValueError("Expanded Word document is too large.")
                if any(item.startswith("word/media/") for item in archive.namelist()):
                    raise ValueError("Word figures require a separate text description or transcription.")
            text = pandoc(raw, "docx", "markdown").decode()
        elif extension == ".pdf":
            reader = PdfReader(io.BytesIO(raw))
            if reader.is_encrypted or len(reader.pages) > 80:
                raise ValueError("Use an unlocked PDF of at most 80 pages.")
            pages = [page.extract_text() or "" for page in reader.pages]
            if any(not page.strip() for page in pages):
                raise ValueError("At least one PDF page has no extractable text. Upload a transcription or OCR copy.")
            text = "\n\n".join(f"[Page {i}]\n{page}" for i, page in enumerate(pages, 1))
        else:
            text = raw.decode("utf-8-sig")
    except ValueError as exc:
        raise ValueError(f"{name}: {exc}") from exc
    except Exception as exc:
        raise ValueError(f"{name}: the file could not be read.") from exc
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text).strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"{name}: provide between 1 and {MAX_TEXT:,} readable characters.")
    return text


def word_export(markdown):
    document = json.loads(pandoc(markdown.encode(), "markdown-raw_html-raw_tex-yaml_metadata_block", "json"))

    def contains_image(node):
        if isinstance(node, dict):
            return node.get("t") == "Image" or any(contains_image(value) for value in node.values())
        if isinstance(node, list):
            return any(contains_image(item) for item in node)
        return False

    if contains_image(document):
        raise ValueError("Word export needs self-contained text. Request feedback to replace linked images.")
    # Some Pandoc builds require their local reference template for the DOCX writer.
    # The sandboxed parser and the image check keep document input from fetching files or URLs.
    document["meta"] = {}
    return pandoc(json.dumps(document).encode(), "json", "docx", sandbox=False)
