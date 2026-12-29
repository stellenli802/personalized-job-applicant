from __future__ import annotations

import json
import os
import re
from html import unescape

import httpx
from bs4 import BeautifulSoup
from pydantic import ValidationError

from app.models import ApplicationRoute, ATSKind, JobPosting, JobSource
from app.services.ats_detector import ashby_job_url, detect_ats, is_linkedin_url

USER_AGENT = (
    "Mozilla/5.0 (compatible; JobApplicationAgent/0.1; "
    "+human-in-the-loop personal productivity tool)"
)


class JobExtractionError(RuntimeError):
    pass


class AIExtractionError(RuntimeError):
    pass


def _html_text(value: str | None) -> str:
    if not value:
        return ""
    soup = BeautifulSoup(value, "html.parser")
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


def _ashby_structured_text(soup: BeautifulSoup) -> str | None:
    for script in soup.find_all("script"):
        raw = script.string or script.get_text()
        if "window.__appData" not in raw:
            continue
        try:
            start = raw.index("{", raw.index("window.__appData"))
            data, _ = json.JSONDecoder().raw_decode(raw[start:])
        except (ValueError, json.JSONDecodeError):
            continue
        posting = data.get("posting") or {}
        if not posting.get("title"):
            continue
        organization = data.get("organization") or {}
        locations = [posting.get("locationName"), *(posting.get("secondaryLocationNames") or [])]
        lines = [
            f"Title: {posting['title']}",
            f"Company: {organization.get('name', '')}",
            f"Location: {', '.join(location for location in locations if location)}",
            f"Employment Type: {posting.get('employmentType', '')}",
            f"Workplace Mode: {posting.get('workplaceType', '')}",
            f"Compensation Range: {posting.get('scrapeableCompensationSalarySummary', '')}",
            _html_text(posting.get("descriptionHtml")),
            _html_text(posting.get("compensationPhilosophyHtml")),
        ]
        return "\n".join(line for line in lines if line and not line.endswith(": "))
    return None


def _json_ld_job_text(soup: BeautifulSoup) -> str | None:
    for script in soup.find_all("script", {"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for candidate in candidates:
            if not isinstance(candidate, dict) or candidate.get("@type") != "JobPosting":
                continue
            organization = candidate.get("hiringOrganization") or {}
            locations = candidate.get("jobLocation") or []
            if isinstance(locations, dict):
                locations = [locations]
            location_values: list[str] = []
            for location in locations:
                address = location.get("address") or {}
                location_values.append(
                    ", ".join(
                        value
                        for value in (
                            address.get("addressLocality"),
                            address.get("addressRegion"),
                            address.get("addressCountry"),
                        )
                        if value
                    )
                )
            salary = candidate.get("baseSalary") or {}
            salary_value = salary.get("value") or {}
            salary_text = ""
            if salary_value.get("minValue") is not None:
                salary_text = (
                    f"${salary_value['minValue']:,} - ${salary_value.get('maxValue', salary_value['minValue']):,}"
                    f" {salary.get('currency', '')} {salary_value.get('unitText', '')}"
                )
            lines = [
                f"Title: {candidate.get('title', '')}",
                f"Company: {organization.get('name', '')}",
                f"Location: {', '.join(value for value in location_values if value)}",
                f"Employment Type: {candidate.get('employmentType', '')}",
                f"Compensation Range: {salary_text}",
                _html_text(candidate.get("description")),
            ]
            return "\n".join(line for line in lines if line and not line.endswith(": "))
    return None


async def fetch_page_text(url: str) -> str:
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=20,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        response = await client.get(url)
        response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    structured = _ashby_structured_text(soup) or _json_ld_job_text(soup)
    if structured:
        return structured
    for element in soup(["script", "style", "noscript", "svg"]):
        element.decompose()
    return "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())


MONEY_PATTERN = re.compile(
    r"\$\s*[\d,]+(?:\.\d+)?\s*[kK]?"
    r"(?:\s*[-–]\s*\$?\s*[\d,]+(?:\.\d+)?\s*[kK]?)?"
    r"(?:\s*(?:per|/)\s*(?:year|hour|hr))?"
)
GENERIC_TITLE_LINES = {
    "about the job",
    "careers",
    "job description",
    "job listing",
    "job listings",
    "overview",
}


def _explicit_value(lines: list[str], label: str) -> str | None:
    prefix = f"{label.lower()}:"
    for line in lines[:80]:
        if line.lower().startswith(prefix):
            value = line.split(":", 1)[1].strip()
            if value:
                return value
    return None


def _extract_title(lines: list[str]) -> str | None:
    explicit = _explicit_value(lines, "title")
    if explicit:
        return explicit[:180]
    for line in lines[:80]:
        match = re.search(r"\bAs (?:an?|the) ([^,.;:]{2,120}),?\s+you\b", line, re.IGNORECASE)
        if match:
            return match.group(1).strip()[:180]
    for line in lines[:20]:
        candidate = line.split(" @ ", 1)[0].strip()
        if candidate.lower() in GENERIC_TITLE_LINES or "job listings" in candidate.lower():
            continue
        if not candidate.lower().startswith(("company:", "location:", "salary:")):
            return candidate[:180]
    return None


def _extract_company(lines: list[str]) -> str | None:
    explicit = _explicit_value(lines, "company")
    if explicit:
        return explicit[:180]
    if lines and " @ " in lines[0]:
        return lines[0].split(" @ ", 1)[1].strip()[:180]
    for line in lines[:30]:
        match = re.match(r"^(.{2,100}?)\s+is\s+(?:a|an|the)\s+", line, re.IGNORECASE)
        if match:
            return match.group(1).strip()[:180]
    return None


def _extract_salary(lines: list[str]) -> str | None:
    candidates: list[tuple[int, int, str]] = []
    for line in lines:
        low = line.lower()
        for match in MONEY_PATTERN.finditer(line):
            value = match.group(0).strip()
            numbers = re.findall(r"([\d,]+(?:\.\d+)?)\s*([kK]?)", value)
            annual_values = [
                round(float(number.replace(",", "")) * (1000 if suffix else 1))
                for number, suffix in numbers
            ]
            maximum = max(annual_values) if annual_values else 0
            score = 0
            if any(word in low for word in ("salary", "compensation", "pay range", "base pay")):
                score += 8
            if "base" in low:
                score += 3
            if "-" in value or "–" in value:
                score += 3
            if any(word in low for word in ("referral", "sign-on", "signing bonus")):
                score -= 12
            if maximum >= 50_000:
                score += 2
            candidates.append((score, maximum, value))
    return max(candidates, default=(0, 0, None), key=lambda item: (item[0], item[1]))[2]


def _extract_qualification_sections(lines: list[str]) -> tuple[list[str], list[str]]:
    requirements: list[str] = []
    preferred: list[str] = []
    current: list[str] | None = None
    for line in lines:
        header = re.sub(r"[^a-z ]", "", line.lower()).strip()
        if "referral program" in header or header.startswith("compensation range"):
            current = None
            continue
        if header in {
            "requirements",
            "minimum qualifications",
            "required qualifications",
            "qualifications",
            "what youll need",
        }:
            current = requirements
            continue
        if header in {"preferred qualifications", "nice to have", "preferred"}:
            current = preferred
            continue
        if header in {
            "responsibilities",
            "overview",
            "application",
            "benefits",
            "about us",
            "equal opportunity employer",
        }:
            current = None
            continue
        if current is not None and 3 <= len(line) <= 1000:
            current.append(line)
    return requirements, preferred


def _simple_extract(
    url: str,
    text: str,
    ats: ATSKind,
    source: JobSource,
    application_route: ApplicationRoute,
    external_application_url: str | None,
) -> JobPosting:
    lines = [unescape(line).strip() for line in text.splitlines() if line.strip()]
    title = _extract_title(lines)
    company = _extract_company(lines)
    location = _explicit_value(lines, "location")
    salary = _extract_salary(lines)
    employment_type = _explicit_value(lines, "employment type")
    requirements, preferred_qualifications = _extract_qualification_sections(lines)

    return JobPosting(
        source_url=url,
        source=source,
        ats=ats,
        application_route=application_route,
        external_application_url=external_application_url,
        title=title,
        company=company,
        location=location,
        employment_type=employment_type,
        salary=salary,
        description=text[:30000],
        requirements=requirements,
        preferred_qualifications=preferred_qualifications,
    )


def _ai_extract(
    url: str,
    text: str,
    ats: ATSKind,
    source: JobSource,
    application_route: ApplicationRoute,
    external_application_url: str | None,
) -> JobPosting | None:
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return None

    # Import lazily so the rest of the app works without API credentials.
    from openai import OpenAI, OpenAIError

    try:
        client = OpenAI(api_key=api_key)
        model = os.getenv("OPENAI_MODEL", "gpt-5.6-terra")
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "title": {"type": ["string", "null"]},
                "company": {"type": ["string", "null"]},
                "location": {"type": ["string", "null"]},
                "employment_type": {"type": ["string", "null"]},
                "salary": {"type": ["string", "null"]},
                "description": {"type": ["string", "null"]},
                "requirements": {"type": "array", "items": {"type": "string"}},
                "preferred_qualifications": {"type": "array", "items": {"type": "string"}},
            },
            "required": [
                "title",
                "company",
                "location",
                "employment_type",
                "salary",
                "description",
                "requirements",
                "preferred_qualifications",
            ],
        }

        response = client.responses.create(
            model=model,
            reasoning={"effort": "low"},
            input=[
                {
                    "role": "system",
                    "content": (
                        "Extract only facts explicitly present in the job posting. "
                        "Do not infer missing employer, location, salary, or requirements."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Job URL: {url}\n\nPosting text:\n{text[:50000]}",
                },
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "job_posting",
                    "strict": True,
                    "schema": schema,
                }
            },
        )
        data = json.loads(response.output_text)
        return JobPosting(
            source_url=url,
            source=source,
            ats=ats,
            application_route=application_route,
            external_application_url=external_application_url,
            **data,
        )
    except (OpenAIError, json.JSONDecodeError, ValidationError, ValueError) as exc:
        raise AIExtractionError from exc


def _resolve_route(
    source: JobSource,
    requested_route: ApplicationRoute,
    text: str | None,
    external_application_url: str | None,
) -> ApplicationRoute:
    if requested_route != ApplicationRoute.UNKNOWN:
        return requested_route
    if source == JobSource.DIRECT or external_application_url:
        return ApplicationRoute.EXTERNAL_ATS
    if text and "easy apply" in text.lower():
        return ApplicationRoute.LINKEDIN_EASY_APPLY
    return ApplicationRoute.UNKNOWN


async def extract_job(
    url: str,
    supplied_text: str | None = None,
    requested_route: ApplicationRoute = ApplicationRoute.UNKNOWN,
    external_application_url: str | None = None,
) -> JobPosting:
    source = JobSource.LINKEDIN if is_linkedin_url(url) else JobSource.DIRECT
    route = _resolve_route(source, requested_route, supplied_text, external_application_url)
    ats_url = external_application_url if route == ApplicationRoute.EXTERNAL_ATS else url
    ats = detect_ats(ats_url or url)
    text = supplied_text
    if (
        source == JobSource.LINKEDIN
        and route == ApplicationRoute.EXTERNAL_ATS
        and external_application_url
        and ats == ATSKind.ASHBY
    ):
        external_fetch_url = ashby_job_url(external_application_url) or external_application_url
        try:
            external_text = await fetch_page_text(external_fetch_url)
            if len(external_text.strip()) >= 40:
                text = external_text
        except (httpx.HTTPError, ValueError):
            # Keep the pasted LinkedIn text as the reliable fallback when an employer
            # application page blocks automated retrieval.
            pass
    if not text:
        if source == JobSource.LINKEDIN:
            raise JobExtractionError(
                "Paste the LinkedIn job description. This app does not scrape LinkedIn pages."
            )
        fetch_url = ashby_job_url(url) or url
        try:
            text = await fetch_page_text(fetch_url)
        except (httpx.HTTPError, ValueError) as exc:
            raise JobExtractionError(
                "The page could not be fetched. Paste the job description in the form and retry."
            ) from exc

    if not text or len(text.strip()) < 40:
        raise JobExtractionError("The job posting text is empty or too short.")

    try:
        ai_result = _ai_extract(
            url,
            text,
            ats,
            source,
            route,
            external_application_url,
        )
    except AIExtractionError:
        # Extraction must remain usable if an API call fails. The review screen exposes
        # the raw text so the user can correct the parsed fields.
        ai_result = None
    return ai_result or _simple_extract(
        url,
        text,
        ats,
        source,
        route,
        external_application_url,
    )
