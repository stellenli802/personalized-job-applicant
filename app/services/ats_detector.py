from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from app.models import ATSKind

HOST_RULES: tuple[tuple[str, ATSKind], ...] = (
    ("linkedin.com", ATSKind.LINKEDIN),
    ("greenhouse.io", ATSKind.GREENHOUSE),
    ("boards.greenhouse.io", ATSKind.GREENHOUSE),
    ("lever.co", ATSKind.LEVER),
    ("jobs.ashbyhq.com", ATSKind.ASHBY),
    ("myworkdayjobs.com", ATSKind.WORKDAY),
    ("smartrecruiters.com", ATSKind.SMARTRECRUITERS),
    ("icims.com", ATSKind.ICIMS),
)


def is_linkedin_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def detect_ats(url: str) -> ATSKind:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parse_qs(parsed.query).get("ashby_jid"):
        return ATSKind.ASHBY
    for marker, ats in HOST_RULES:
        if host == marker or host.endswith(f".{marker}"):
            return ats
    return ATSKind.GENERIC


def ashby_job_url(url: str) -> str | None:
    parsed = urlparse(url)
    job_ids = parse_qs(parsed.query).get("ashby_jid")
    if not job_ids:
        return None
    job_id = job_ids[0]
    if not re.fullmatch(r"[0-9a-fA-F-]{36}", job_id):
        return None

    host_parts = (parsed.hostname or "").lower().split(".")
    if len(host_parts) < 2:
        return None
    organization_slug = re.sub(r"[^a-z0-9-]", "", host_parts[-2])
    if not organization_slug:
        return None
    return f"https://jobs.ashbyhq.com/{organization_slug}/{job_id}?embed=js"
