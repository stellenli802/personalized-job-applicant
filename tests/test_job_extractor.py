import pytest

from app.models import ApplicationRoute, ATSKind, JobSource
from app.services import job_extractor
from app.services.job_extractor import _simple_extract, extract_job


def test_simple_extractor_prefers_compensation_over_referral_bonus() -> None:
    text = """About the job
Voleon is a technology company applying machine learning to finance.
As a Data Scientist, you will analyze complex datasets.

Requirements
1+ years of applied industry experience, including internships
Fluency with SQL, Pandas, and R

Preferred Qualifications
Prior finance experience

Friends of Voleon Candidate Referral Program
Earn $7,500 for a successful referral.
Compensation Range: $150K - $190K
"""

    job = _simple_extract(
        "https://www.voleon.com/jobs",
        text,
        ATSKind.ASHBY,
        JobSource.DIRECT,
        ApplicationRoute.EXTERNAL_ATS,
        None,
    )

    assert job.title == "Data Scientist"
    assert job.company == "Voleon"
    assert job.salary == "$150K - $190K"
    assert job.requirements[0].startswith("1+ years")
    assert job.preferred_qualifications == ["Prior finance experience"]


@pytest.mark.asyncio
async def test_linkedin_external_ashby_link_uses_external_posting_text(monkeypatch) -> None:
    async def fake_fetch_page_text(url: str) -> str:
        assert "jobs.ashbyhq.com/voleon/" in url
        return """Title: Data Scientist
Company: The Voleon Group
Location: Berkeley, CA, New York City, NY
Compensation Range: $150K - $190K
Requirements
1+ years of experience, including internships
"""

    monkeypatch.setattr(job_extractor, "fetch_page_text", fake_fetch_page_text)
    external_url = (
        "https://www.voleon.com/jobs?"
        "ashby_jid=397d52ad-d965-4475-b869-a8de53600d9a"
    )
    job = await extract_job(
        "https://www.linkedin.com/jobs/view/123",
        supplied_text="About the job\nFallback LinkedIn description.",
        requested_route=ApplicationRoute.EXTERNAL_ATS,
        external_application_url=external_url,
    )

    assert job.ats == ATSKind.ASHBY
    assert job.title == "Data Scientist"
    assert job.location == "Berkeley, CA, New York City, NY"
    assert job.salary == "$150K - $190K"
