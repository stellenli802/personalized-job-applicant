from __future__ import annotations

import hashlib
import os
import re
import shutil
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from docx import Document
from lxml import etree

from app.models import (
    JobPosting,
    ResumeAsset,
    ResumeChange,
    ResumeChangeKind,
    ResumeTailoringResult,
    VerifiedFact,
)
from app.services.resume_ingestion import audit_resume_template, extract_resume_facts
from app.services.resume_render import ResumeRenderError, render_resume

WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": WORD_NS}
DOCUMENT_PART = "word/document.xml"
TOKEN_PATTERN = re.compile(r"[a-z0-9+#.]+")
STOPWORDS = {
    "a",
    "an",
    "and",
    "are",
    "as",
    "at",
    "be",
    "by",
    "for",
    "from",
    "in",
    "of",
    "on",
    "or",
    "the",
    "to",
    "using",
    "with",
}


class ResumeTailoringError(RuntimeError):
    pass


def generated_resume_root() -> Path:
    return Path(os.getenv("GENERATED_RESUME_DIR", "./data/generated_resumes")).resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _normalize(value: str) -> str:
    return " ".join(TOKEN_PATTERN.findall(value.lower()))


def _tokens(value: str) -> set[str]:
    return {
        token
        for token in TOKEN_PATTERN.findall(value.lower())
        if token not in STOPWORDS and len(token) > 1
    }


def _job_text(job: JobPosting) -> str:
    return "\n".join(
        value
        for value in (
            job.title,
            job.company,
            job.location,
            job.employment_type,
            job.description,
            *job.requirements,
            *job.preferred_qualifications,
        )
        if value
    )


def _document_text(path: Path) -> str:
    document = Document(path)
    values: list[str] = []
    values.extend(paragraph.text for paragraph in document.paragraphs if paragraph.text.strip())
    for table in document.tables:
        seen: set[int] = set()
        for row in table.rows:
            for cell in row.cells:
                key = id(cell._tc)
                if key in seen:
                    continue
                seen.add(key)
                values.extend(
                    paragraph.text for paragraph in cell.paragraphs if paragraph.text.strip()
                )
    return "\n".join(values)


def _resume_score(path: Path, job_tokens: set[str]) -> tuple[int, int]:
    resume_tokens = _tokens(_document_text(path))
    overlap = len(job_tokens & resume_tokens)
    return overlap, len(resume_tokens)


def select_source_resume(
    job: JobPosting,
    resumes: list[ResumeAsset],
    requested_resume_id: str | None,
) -> ResumeAsset:
    eligible = [
        resume
        for resume in resumes
        if resume.active
        and resume.template_approved
        and resume.file_type.lower() == "docx"
        and resume.page_count == 1
        and Path(resume.source_path).expanduser().is_file()
    ]
    if requested_resume_id:
        requested = next(
            (resume for resume in resumes if resume.id == requested_resume_id),
            None,
        )
        if requested is None:
            raise ResumeTailoringError("Requested resume was not found.")
        if requested not in eligible:
            raise ResumeTailoringError(
                "Requested resume is not an approved, active, one-page DOCX template."
            )
        return requested
    if not eligible:
        raise ResumeTailoringError(
            "No approved one-page resume template is available. "
            "Ingest a DOCX with template approval first."
        )

    job_tokens = _tokens(_job_text(job))
    return max(
        eligible,
        key=lambda resume: _resume_score(Path(resume.source_path), job_tokens),
    )


def _paragraph_text(paragraph) -> str:
    return "".join(paragraph.xpath(".//w:t/text()", namespaces=NS)).strip()


def _is_bullet(paragraph) -> bool:
    if paragraph.find("./w:pPr/w:numPr", namespaces=NS) is not None:
        return True
    style = paragraph.find("./w:pPr/w:pStyle", namespaces=NS)
    return style is not None and "bullet" in style.get(f"{{{WORD_NS}}}val", "").lower()


def _is_section_header(text: str, known_headers: set[str]) -> bool:
    return text in known_headers


def _bullet_score(text: str, job_tokens: set[str]) -> tuple[int, int]:
    bullet_tokens = _tokens(text)
    overlap = len(bullet_tokens & job_tokens)
    metric_bonus = 1 if re.search(r"\d|%|\$|\+", text) else 0
    return overlap, metric_bonus


def _verified_fact_map(
    resume: ResumeAsset,
    facts: list[VerifiedFact],
) -> dict[str, list[str]]:
    by_id = {fact.id: fact for fact in facts}
    missing = [
        fact_id
        for fact_id in resume.fact_ids
        if fact_id not in by_id or not by_id[fact_id].verified or not by_id[fact_id].active
    ]
    if missing:
        raise ResumeTailoringError(
            f"{len(missing)} fact(s) linked to this resume still require review. "
            "Approve every accurate fact before tailoring; correct the source template "
            "if any linked claim is rejected."
        )

    result: dict[str, list[str]] = {}
    for fact_id in resume.fact_ids:
        fact = by_id[fact_id]
        result.setdefault(_normalize(fact.value), []).append(fact_id)
    return result


def _reorder_bullets(
    xml_bytes: bytes,
    known_headers: list[str],
    fact_map: dict[str, list[str]],
    job_text: str,
) -> tuple[bytes, list[ResumeChange], list[str]]:
    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False)
    root = etree.fromstring(xml_bytes, parser)
    job_tokens = _tokens(job_text)
    changes: list[ResumeChange] = []
    used_fact_ids: list[str] = []
    current_section = ""
    known_header_set = set(known_headers)

    for row in root.xpath(".//w:tbl/w:tr", namespaces=NS):
        row_text = " ".join(
            text
            for text in (
                _paragraph_text(paragraph)
                for paragraph in row.xpath("./w:tc/w:p", namespaces=NS)
            )
            if text
        )
        if _is_section_header(row_text, known_header_set):
            current_section = row_text
            continue

        for cell in row.xpath("./w:tc", namespaces=NS):
            bullets = [
                paragraph
                for paragraph in cell.xpath("./w:p", namespaces=NS)
                if _is_bullet(paragraph) and _paragraph_text(paragraph)
            ]
            if not bullets:
                continue

            missing_bullets = [
                _paragraph_text(paragraph)
                for paragraph in bullets
                if _normalize(_paragraph_text(paragraph)) not in fact_map
            ]
            if missing_bullets:
                raise ResumeTailoringError(
                    "The approved template contains bullet claims that are not linked to "
                    "verified facts. Re-ingest the template and review all proposed facts."
                )

            original = list(bullets)
            ranked = sorted(
                enumerate(original),
                key=lambda item: (
                    -_bullet_score(_paragraph_text(item[1]), job_tokens)[0],
                    -_bullet_score(_paragraph_text(item[1]), job_tokens)[1],
                    item[0],
                ),
            )
            reordered = [paragraph for _, paragraph in ranked]
            if reordered == original:
                for paragraph in original:
                    used_fact_ids.extend(fact_map[_normalize(_paragraph_text(paragraph))])
                continue

            first_index = cell.index(original[0])
            for paragraph in original:
                cell.remove(paragraph)
            for offset, paragraph in enumerate(reordered):
                cell.insert(first_index + offset, paragraph)

            previous_positions = {id(paragraph): index for index, paragraph in enumerate(original)}
            for new_position, paragraph in enumerate(reordered):
                text = _paragraph_text(paragraph)
                fact_ids = fact_map[_normalize(text)]
                used_fact_ids.extend(fact_ids)
                previous_position = previous_positions[id(paragraph)]
                if previous_position != new_position:
                    changes.append(
                        ResumeChange(
                            kind=ResumeChangeKind.REORDERED_BULLET,
                            section=current_section or "Resume",
                            text=text,
                            previous_position=previous_position + 1,
                            new_position=new_position + 1,
                            source_fact_ids=fact_ids,
                            explanation=(
                                "Moved an existing source bullet based on overlap with the "
                                "job description; wording was not changed."
                            ),
                        )
                    )

    output = etree.tostring(
        root,
        encoding="UTF-8",
        xml_declaration=True,
        standalone=True,
    )
    return output, changes, list(dict.fromkeys(used_fact_ids))


def _write_package(source: Path, output: Path, document_xml: bytes) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix(".tmp.docx")
    with ZipFile(source, "r") as input_zip, ZipFile(
        temporary,
        "w",
        compression=ZIP_DEFLATED,
    ) as output_zip:
        for info in input_zip.infolist():
            data = document_xml if info.filename == DOCUMENT_PART else input_zip.read(info.filename)
            output_zip.writestr(info, data)
    temporary.replace(output)


def _verify_package_preservation(source: Path, output: Path) -> None:
    with ZipFile(source) as source_zip, ZipFile(output) as output_zip:
        source_names = set(source_zip.namelist())
        output_names = set(output_zip.namelist())
        if source_names != output_names:
            raise ResumeTailoringError("Generated DOCX package parts do not match the source.")
        changed = [
            name
            for name in source_names
            if name != DOCUMENT_PART and source_zip.read(name) != output_zip.read(name)
        ]
    if changed:
        raise ResumeTailoringError(
            f"Generated DOCX changed preserve-only package parts: {', '.join(changed)}"
        )


def _safe_filename(job: JobPosting) -> str:
    raw = " - ".join(value for value in (job.company, job.title) if value) or "Tailored Resume"
    safe = re.sub(r"[^A-Za-z0-9._ -]+", "", raw).strip(" .")
    return f"Stellen Li Resume - {safe[:100]}.docx"


def tailor_resume(
    *,
    application_id: str,
    job: JobPosting,
    resumes: list[ResumeAsset],
    facts: list[VerifiedFact],
    requested_resume_id: str | None = None,
) -> ResumeTailoringResult:
    selected = select_source_resume(job, resumes, requested_resume_id)
    source = Path(selected.source_path).expanduser().resolve()
    if selected.sha256 and _sha256(source).lower() != selected.sha256.lower():
        raise ResumeTailoringError(
            "The source resume changed after ingestion. Re-ingest it before tailoring."
        )

    document = Document(source)
    _, current_headers = extract_resume_facts(document, source.name)
    if current_headers != selected.section_headers:
        raise ResumeTailoringError(
            "The source resume section structure changed after ingestion. Re-ingest it."
        )
    template_errors = audit_resume_template(document, current_headers)
    if template_errors:
        raise ResumeTailoringError(" ".join(template_errors))

    fact_map = _verified_fact_map(selected, facts)
    with ZipFile(source) as source_zip:
        document_xml = source_zip.read(DOCUMENT_PART)
    updated_xml, changes, used_fact_ids = _reorder_bullets(
        document_xml,
        current_headers,
        fact_map,
        _job_text(job),
    )

    output_dir = generated_resume_root() / application_id
    output_path = output_dir / _safe_filename(job)
    _write_package(source, output_path, updated_xml)
    try:
        _verify_package_preservation(source, output_path)
        rendered = render_resume(output_path, output_dir / "render")
        if rendered.page_count != 1:
            raise ResumeTailoringError(
                f"Tailoring produced {rendered.page_count} pages; output was rejected."
            )
    except ResumeRenderError as exc:
        output_path.unlink(missing_ok=True)
        shutil.rmtree(output_dir / "render", ignore_errors=True)
        raise ResumeTailoringError(str(exc)) from exc
    except ResumeTailoringError:
        output_path.unlink(missing_ok=True)
        shutil.rmtree(output_dir / "render", ignore_errors=True)
        raise

    changes.insert(
        0,
        ResumeChange(
            kind=ResumeChangeKind.SELECTED_SOURCE,
            section="Resume",
            text=selected.name,
            source_fact_ids=[],
            explanation=(
                "Selected the strongest approved one-page source resume by overlap with "
                "the job description."
            ),
        ),
    )
    return ResumeTailoringResult(
        application_id=application_id,
        selected_resume_id=selected.id,
        selected_resume_name=selected.name,
        source_path=str(source),
        output_path=str(output_path),
        preview_pdf_path=str(rendered.pdf_path),
        page_count=rendered.page_count,
        section_headers=current_headers,
        used_fact_ids=used_fact_ids,
        changes=changes,
        review_ready=True,
    )
