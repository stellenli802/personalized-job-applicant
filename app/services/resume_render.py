from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader


class ResumeRenderError(RuntimeError):
    pass


@dataclass(frozen=True)
class RenderedResume:
    page_count: int
    pdf_path: Path


def _find_soffice() -> str:
    configured = os.getenv("SOFFICE_PATH")
    candidates = [
        configured,
        str(
            Path.home()
            / ".cache/codex-runtimes/codex-primary-runtime/dependencies/bin/override/soffice"
        ),
        shutil.which("soffice"),
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    raise ResumeRenderError(
        "LibreOffice was not found. Set SOFFICE_PATH before ingesting or tailoring resumes."
    )


def render_resume(docx_path: Path, output_dir: Path) -> RenderedResume:
    source = docx_path.expanduser().resolve()
    destination = output_dir.expanduser().resolve()
    if not source.is_file():
        raise ResumeRenderError(f"Resume does not exist: {source}")

    destination.mkdir(parents=True, exist_ok=True)
    temp_base = "/private/tmp" if sys.platform == "darwin" else None
    with (
        tempfile.TemporaryDirectory(prefix="job-agent-lo-", dir=temp_base) as profile_dir,
        tempfile.TemporaryDirectory(prefix="job-agent-convert-", dir=temp_base) as convert_dir,
    ):
        profile_uri = Path(profile_dir).as_uri()
        env = os.environ.copy()
        env["HOME"] = profile_dir
        env["XDG_CONFIG_HOME"] = str(Path(profile_dir) / "xdg_config")
        env["XDG_CACHE_HOME"] = str(Path(profile_dir) / "xdg_cache")
        Path(env["XDG_CONFIG_HOME"]).mkdir()
        Path(env["XDG_CACHE_HOME"]).mkdir()
        if temp_base:
            env["TMPDIR"] = temp_base
            env["TEMP"] = temp_base
            env["TMP"] = temp_base
        result = subprocess.run(
            [
                _find_soffice(),
                f"-env:UserInstallation={profile_uri}",
                "--invisible",
                "--headless",
                "--norestore",
                "--convert-to",
                "pdf",
                "--outdir",
                convert_dir,
                str(source),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        converted_pdf = Path(convert_dir) / f"{source.stem}.pdf"
        pdf_path = destination / converted_pdf.name
        if converted_pdf.is_file() and converted_pdf.stat().st_size > 0:
            shutil.copy2(converted_pdf, pdf_path)

    if not pdf_path.is_file():
        details = (result.stderr or result.stdout or "Unknown conversion error").strip()
        raise ResumeRenderError(f"Could not render {source.name}: {details}")

    try:
        page_count = len(PdfReader(str(pdf_path)).pages)
    except Exception as exc:  # pragma: no cover - pypdf error type varies by input
        raise ResumeRenderError(f"Could not inspect rendered PDF: {pdf_path}") from exc
    if page_count < 1:
        raise ResumeRenderError(f"Rendered resume has no pages: {source}")
    return RenderedResume(page_count=page_count, pdf_path=pdf_path)
