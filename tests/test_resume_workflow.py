from __future__ import annotations

import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest
from docx import Document
from docx.shared import Pt

from app.models import JobPosting
from app.services import resume_ingestion, resume_tailor
from app.services.resume_ingestion import ResumeIngestionError, ingest_resume_file
from app.services.resume_render import RenderedResume
from app.services.resume_tailor import tailor_resume


def _add_header(cell, text: str) -> None:
    paragraph = cell.paragraphs[0]
    run = paragraph.add_run(text)
    run.font.name = "Times New Roman"
    run.font.size = Pt(13)
    run.bold = True


def _build_resume(path: Path) -> None:
    document = Document()
    table = document.add_table(rows=10, cols=2)
    _add_header(table.cell(0, 0), "EDUCATION")
    table.cell(1, 0).text = "Example University"
    table.cell(2, 0).text = "MS Statistics"
    _add_header(table.cell(3, 0), "SKILLS")
    table.cell(4, 0).text = "Python, forecasting, SQL"
    _add_header(table.cell(5, 0), "EXPERIENCE")
    table.cell(6, 0).text = "Example Health"
    table.cell(6, 1).text = "Jun 2025 - Present"
    table.cell(7, 0).text = "Data Science Intern"
    bullet_cell = table.cell(8, 0)
    bullet_cell.paragraphs[0].text = "Prepared stakeholder presentations"
    bullet_cell.paragraphs[0].style = "List Bullet"
    second = bullet_cell.add_paragraph(
        "Built Python forecasting models that improved accuracy by 20%",
        style="List Bullet",
    )
    assert second.text
    _add_header(table.cell(9, 0), "PROJECTS")
    document.save(path)


def _render_one_page(path: Path, output_dir: Path) -> RenderedResume:
    output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = output_dir / f"{path.stem}.pdf"
    pdf_path.write_bytes(b"%PDF-1.4\n%%EOF")
    return RenderedResume(page_count=1, pdf_path=pdf_path)


def test_ingestion_extracts_pending_facts_and_audits_template(
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "resume.docx"
    _build_resume(source)
    monkeypatch.setattr(resume_ingestion, "render_resume", _render_one_page)

    extracted = ingest_resume_file(
        name="Approved template",
        source_path=str(source),
        notes="Test resume",
        template_approved=True,
        render_dir=tmp_path / "render",
    )

    assert extracted.asset.page_count == 1
    assert extracted.asset.template_approved is True
    assert extracted.asset.section_headers == ["EDUCATION", "SKILLS", "EXPERIENCE", "PROJECTS"]
    assert extracted.facts
    assert all(fact.verified is False for fact in extracted.facts)
    assert any("forecasting models" in fact.value for fact in extracted.facts)


def test_ingestion_rejects_two_page_template(tmp_path, monkeypatch) -> None:
    source = tmp_path / "resume.docx"
    _build_resume(source)

    def render_two_pages(path: Path, output_dir: Path) -> RenderedResume:
        rendered = _render_one_page(path, output_dir)
        return RenderedResume(page_count=2, pdf_path=rendered.pdf_path)

    monkeypatch.setattr(resume_ingestion, "render_resume", render_two_pages)
    with pytest.raises(ResumeIngestionError, match="exactly one page"):
        ingest_resume_file(
            name="Invalid template",
            source_path=str(source),
            notes=None,
            template_approved=True,
            render_dir=tmp_path / "render",
        )


def test_tailoring_reorders_verified_bullets_and_preserves_package(
    tmp_path,
    monkeypatch,
) -> None:
    source = tmp_path / "resume.docx"
    _build_resume(source)
    monkeypatch.setattr(resume_ingestion, "render_resume", _render_one_page)
    monkeypatch.setattr(resume_tailor, "render_resume", _render_one_page)
    monkeypatch.setattr(
        resume_tailor,
        "generated_resume_root",
        lambda: tmp_path / "generated",
    )

    extracted = ingest_resume_file(
        name="Approved template",
        source_path=str(source),
        notes=None,
        template_approved=True,
        render_dir=tmp_path / "source-render",
    )
    for fact in extracted.facts:
        fact.verified = True
    extracted.asset.fact_ids = [fact.id for fact in extracted.facts]
    before_hash = hashlib.sha256(source.read_bytes()).hexdigest()

    result = tailor_resume(
        application_id="application-1",
        job=JobPosting(
            source_url="https://jobs.example.com/1",
            ats="generic",
            title="Forecasting Data Scientist",
            description="Build Python forecasting models for healthcare data.",
        ),
        resumes=[extracted.asset],
        facts=extracted.facts,
    )

    assert result.page_count == 1
    assert result.review_ready is True
    assert any(change.kind == "reordered_bullet" for change in result.changes)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before_hash

    output = Path(result.output_path)
    assert output.is_file()
    with ZipFile(source) as source_zip, ZipFile(output) as output_zip:
        for name in source_zip.namelist():
            if name != "word/document.xml":
                assert source_zip.read(name) == output_zip.read(name)

    output_document = Document(output)
    bullet_text = [
        paragraph.text
        for table in output_document.tables
        for row in table.rows
        for cell in row.cells
        for paragraph in cell.paragraphs
        if "Bullet" in paragraph.style.name
    ]
    assert bullet_text[0].startswith("Built Python forecasting")
