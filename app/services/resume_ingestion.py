from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from app.models import FactCategory, ResumeAsset, VerifiedFact
from app.services.resume_render import ResumeRenderError, render_resume

KNOWN_SECTION_TERMS = {
    "EDUCATION",
    "SKILLS",
    "EXPERIENCE",
    "EXPERIENCES",
    "PROJECTS",
    "RESEARCH",
    "LEADERSHIP",
    "ACTIVITIES",
    "COMPETITIONS",
}
DATE_HINT = re.compile(
    r"\b(?:19|20)\d{2}\b|\bpresent\b|\bongoing\b|"
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b",
    re.IGNORECASE,
)
LOCATION_ONLY = re.compile(r"^[A-Za-z .'-]+,\s*[A-Z]{2}$")


class ResumeIngestionError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExtractedResume:
    asset: ResumeAsset
    facts: list[VerifiedFact]
    warnings: list[str]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_bullet(paragraph) -> bool:
    properties = paragraph._p.pPr
    has_numbering = properties is not None and properties.find(qn("w:numPr")) is not None
    style_name = (paragraph.style.name or "").lower()
    return has_numbering or "bullet" in style_name


def _is_section_header(text: str) -> bool:
    stripped = " ".join(text.split())
    if not stripped or stripped != stripped.upper() or len(stripped) > 80:
        return False
    words = set(re.findall(r"[A-Z]+", stripped))
    return bool(words & KNOWN_SECTION_TERMS)


def _section_category(section: str) -> FactCategory | None:
    if "EDUCATION" in section:
        return FactCategory.EDUCATION
    if "SKILL" in section:
        return FactCategory.SKILL
    if "EXPERIENCE" in section:
        return FactCategory.EMPLOYMENT
    if any(word in section for word in ("PROJECT", "RESEARCH", "COMPETITION", "ACTIVIT")):
        return FactCategory.PROJECT
    return None


def _short_label(prefix: str, value: str) -> str:
    cleaned = re.sub(r"\s+", " ", value).strip()
    words = cleaned.split()
    summary = " ".join(words[:10])
    if len(words) > 10:
        summary += "…"
    label = f"{prefix} — {summary}" if prefix else summary
    return label[:160]


def _unique_row_cells(row):
    seen: set[int] = set()
    for cell in row.cells:
        key = id(cell._tc)
        if key in seen:
            continue
        seen.add(key)
        yield cell


def _row_texts(row) -> list[list[str]]:
    return [
        [" ".join(paragraph.text.split()) for paragraph in cell.paragraphs if paragraph.text.strip()]
        for cell in _unique_row_cells(row)
    ]


def _extract_facts(document: Document, source_name: str) -> tuple[list[VerifiedFact], list[str]]:
    facts: list[VerifiedFact] = []
    section_headers: list[str] = []
    current_section = ""
    current_entry = ""
    current_date = ""

    for table in document.tables:
        for row in table.rows:
            cells = list(_unique_row_cells(row))
            text_groups = _row_texts(row)
            flattened = [text for group in text_groups for text in group]
            if not flattened:
                continue

            header = next((text for text in flattened if _is_section_header(text)), None)
            if header:
                current_section = header
                current_entry = ""
                current_date = ""
                section_headers.append(header)
                continue

            category = _section_category(current_section)
            if category is None:
                continue

            left_paragraphs = [
                paragraph
                for paragraph in cells[0].paragraphs
                if paragraph.text and paragraph.text.strip()
            ]
            left_texts = [" ".join(paragraph.text.split()) for paragraph in left_paragraphs]
            other_texts = [
                text
                for group in text_groups[1:]
                for text in group
                if text and DATE_HINT.search(text)
            ]

            if category in {FactCategory.EMPLOYMENT, FactCategory.PROJECT}:
                if other_texts and left_texts:
                    current_entry = left_texts[0]
                    current_date = other_texts[0]
                    continue

                for paragraph, value in zip(left_paragraphs, left_texts, strict=False):
                    if _is_bullet(paragraph):
                        source = f"{source_name}; {current_section}; {current_entry}".strip("; ")
                        facts.append(
                            VerifiedFact(
                                category=category,
                                label=_short_label(current_entry, value),
                                value=value,
                                source=source[:500],
                                verified=False,
                            )
                        )
                    elif current_entry and value and not LOCATION_ONLY.match(value):
                        role_value = (
                            f"{value} at {current_entry}"
                            f"{f' ({current_date})' if current_date else ''}"
                        )
                        facts.append(
                            VerifiedFact(
                                category=category,
                                label=_short_label(current_entry, value),
                                value=role_value,
                                source=f"{source_name}; {current_section}"[:500],
                                verified=False,
                            )
                        )
                continue

            for value in left_texts:
                if category == FactCategory.EDUCATION and LOCATION_ONLY.match(value):
                    continue
                fact_category = (
                    FactCategory.SKILL
                    if value.lower().startswith("relevant coursework")
                    else category
                )
                prefix = current_section.title()
                facts.append(
                    VerifiedFact(
                        category=fact_category,
                        label=_short_label(prefix, value),
                        value=value,
                        source=f"{source_name}; {current_section}"[:500],
                        verified=False,
                    )
                )

    deduplicated: dict[tuple[FactCategory, str], VerifiedFact] = {}
    for fact in facts:
        key = (fact.category, " ".join(fact.value.lower().split()))
        deduplicated.setdefault(key, fact)
    return list(deduplicated.values()), list(dict.fromkeys(section_headers))


def _audit_template(document: Document, section_headers: list[str]) -> list[str]:
    errors: list[str] = []
    required_groups = [
        {"EDUCATION"},
        {"SKILLS"},
        {"EXPERIENCE", "EXPERIENCES"},
    ]
    header_set = set(section_headers)
    for group in required_groups:
        if not header_set & group:
            errors.append(f"Missing required section header: {' or '.join(sorted(group))}")

    for table in document.tables:
        for row in table.rows:
            for cell in _unique_row_cells(row):
                for paragraph in cell.paragraphs:
                    text = " ".join(paragraph.text.split())
                    if text not in header_set:
                        continue
                    if text != text.upper():
                        errors.append(f"Section header is not all caps: {text}")
                    for run in paragraph.runs:
                        if not run.text.strip():
                            continue
                        size = run.font.size.pt if run.font.size else None
                        if run.font.name != "Times New Roman" or size != 13 or run.bold is not True:
                            errors.append(
                                f"Section header must be Times New Roman 13 pt bold: {text}"
                            )
                            break
    full_text = "\n".join(
        paragraph.text
        for table in document.tables
        for row in table.rows
        for cell in _unique_row_cells(row)
        for paragraph in cell.paragraphs
    )
    if "(planned)" in full_text.lower():
        errors.append('Template contains prohibited "(planned)" text.')
    return list(dict.fromkeys(errors))


def audit_resume_template(document: Document, section_headers: list[str]) -> list[str]:
    return _audit_template(document, section_headers)


def extract_resume_facts(
    document: Document,
    source_name: str,
) -> tuple[list[VerifiedFact], list[str]]:
    return _extract_facts(document, source_name)


def ingest_resume_file(
    *,
    name: str,
    source_path: str,
    notes: str | None,
    template_approved: bool,
    render_dir: Path,
) -> ExtractedResume:
    path = Path(source_path).expanduser().resolve()
    if path.suffix.lower() != ".docx":
        raise ResumeIngestionError("Only DOCX resumes are supported in this milestone.")
    if not path.is_file():
        raise ResumeIngestionError(f"Resume does not exist: {path}")

    try:
        document = Document(path)
    except Exception as exc:
        raise ResumeIngestionError(f"Could not read DOCX resume: {path}") from exc

    facts, headers = _extract_facts(document, path.name)
    warnings: list[str] = []
    try:
        rendered = render_resume(path, render_dir)
        page_count = rendered.page_count
    except ResumeRenderError as exc:
        if template_approved:
            raise ResumeIngestionError(str(exc)) from exc
        page_count = None
        warnings.append(str(exc))

    if template_approved:
        template_errors = _audit_template(document, headers)
        if page_count != 1:
            template_errors.append(
                f"Approved resume templates must render to exactly one page; found {page_count}."
            )
        if template_errors:
            raise ResumeIngestionError(" ".join(template_errors))

    asset = ResumeAsset(
        name=name,
        source_path=str(path),
        file_type="docx",
        sha256=_sha256(path),
        notes=notes,
        page_count=page_count,
        section_headers=headers,
        template_approved=template_approved,
    )
    if not facts:
        warnings.append("No fact proposals were extracted from this resume.")
    return ExtractedResume(asset=asset, facts=facts, warnings=warnings)
