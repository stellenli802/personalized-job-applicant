from app.models import ATSKind
from app.services.ats_detector import ashby_job_url, detect_ats


def test_detects_supported_ats() -> None:
    assert detect_ats("https://www.linkedin.com/jobs/view/123") == ATSKind.LINKEDIN
    assert detect_ats("https://boards.greenhouse.io/acme/jobs/123") == ATSKind.GREENHOUSE
    assert detect_ats("https://jobs.lever.co/acme/123") == ATSKind.LEVER
    assert detect_ats("https://jobs.ashbyhq.com/acme/123") == ATSKind.ASHBY
    assert detect_ats("https://acme.wd5.myworkdayjobs.com/jobs/123") == ATSKind.WORKDAY


def test_falls_back_to_generic() -> None:
    assert detect_ats("https://careers.example.com/jobs/123") == ATSKind.GENERIC


def test_detects_ashby_job_embedded_on_company_site() -> None:
    url = (
        "https://www.voleon.com/jobs?"
        "ashby_jid=397d52ad-d965-4475-b869-a8de53600d9a&source=LinkedIn"
    )
    assert detect_ats(url) == ATSKind.ASHBY
    assert ashby_job_url(url) == (
        "https://jobs.ashbyhq.com/voleon/"
        "397d52ad-d965-4475-b869-a8de53600d9a?embed=js"
    )
