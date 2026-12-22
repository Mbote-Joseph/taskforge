import re
from difflib import SequenceMatcher

from .providers import StageError, ask, stealth_sentences

# Structure, equations, references, and quantities stay outside the copy editor.
PROTECTED = re.compile(
    r"(?ms)```.*?```|~~~.*?~~~|\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|"
    r"(?-s:\$[^\n$]+\$|`[^`\n]+`|\[[^\n]+?\]\([^\n]+?\)|https?://\S+|"
    r"\[[\d,; –-]+\]|\([^\n()]+?,\s*(?:19|20)\d{2}[a-z]?\))"
)
SENSITIVE = re.compile(r"[\d=±≤≥≈≠×÷√∑∏∫∞∂Δµμσπθλ²³⁻⁺αβγδ]|\\[A-Za-z]+")
STRUCTURAL = re.compile(
    r"(?m)^\s*(?:#{1,6}\s|\||>|[-*+]\s|\d+[.)]\s|\[\^[^\]]+\]:|---\s*$|\s{4})"
)


def eligible(paragraph):
    return (len(paragraph.split()) >= 8 and not PROTECTED.search(paragraph)
            and not SENSITIVE.search(paragraph) and not STRUCTURAL.search(paragraph))


def light_enough(original, proposal):
    if not isinstance(proposal, str) or not proposal.strip() or "\n\n" in proposal:
        return False
    if SENSITIVE.search(proposal) or PROTECTED.search(proposal) or STRUCTURAL.search(proposal):
        return False
    return SequenceMatcher(None, original.split(), proposal.split(), autojunk=False).ratio() >= 0.82


def copyedit(task, draft):
    blocks = re.split(r"(\n\s*\n)", draft)
    selected = {}
    in_code = False
    in_math = False
    for index in range(0, len(blocks), 2):
        part = blocks[index]
        has_code = part.count("```") + part.count("~~~")
        has_math = part.count("$$") + part.count(r"\[") + part.count(r"\]")
        if not (in_code or in_math or has_code or has_math) and eligible(part):
            selected[index] = part
        in_code ^= bool(has_code % 2)
        in_math ^= bool(has_math % 2)
    if not selected or task.copyedit == "none":
        return draft, 0
    proposals = {}
    if task.copyedit == "stealth":
        combined = "\n\n".join(selected.values())
        edits = {}
        for item in stealth_sentences(combined):
            try:
                original = item["input_sentence"]
                suggestion = item["outputs"][0]["text"]
            except (IndexError, KeyError, TypeError) as exc:
                raise StageError("StealthWriter returned incomplete sentence data.", transient=True) from exc
            if isinstance(original, str) and light_enough(original, suggestion):
                edits[original] = suggestion
        for index, original in selected.items():
            # Match the documented input sentence once so layout and untouched text stay intact.
            proposal = original
            for sentence, suggestion in edits.items():
                if original.count(sentence) == 1 and proposal.count(sentence) == 1:
                    proposal = proposal.replace(sentence, suggestion, 1)
            proposals[index] = proposal
    else:
        response = ask(task.author, "Lightly copyedit only awkward phrasing. Keep meaning, voice,"
                        " terminology and paragraph boundaries. Return JSON {edits: {id: revised text}}."
                        " Omit paragraphs that read well. IDs must match the supplied keys.",
                       {"paragraphs": selected})
        edits = response.get("edits")
        if not isinstance(edits, dict):
            raise StageError("Copy editor response did not include an edits object.", transient=True)
        proposals = {index: edits.get(str(index)) for index in selected}
    accepted = 0
    for index, proposal in proposals.items():
        if proposal != blocks[index] and light_enough(blocks[index], proposal):
            blocks[index] = proposal
            accepted += 1
    return "".join(blocks), accepted
