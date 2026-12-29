from app.models import (
    ATSKind,
    FactCategory,
    FitDecision,
    JobPosting,
    SearchPreferences,
    VerifiedFact,
    WorkplaceMode,
)
from app.services.job_matcher import analyze_job


def test_job_matcher_scores_preferences_salary_and_verified_facts() -> None:
    preferences = SearchPreferences(
        target_titles=["Data Scientist"],
        locations=["Remote US"],
        workplace_modes=[WorkplaceMode.REMOTE],
        minimum_base_salary=150_000,
        include_keywords=["Python", "forecasting"],
        exclude_keywords=["unpaid"],
    )
    fact = VerifiedFact(
        category=FactCategory.SKILL,
        label="Python",
        value="Uses Python for production forecasting.",
        source="Confirmed resume",
    )
    job = JobPosting(
        source_url="https://www.linkedin.com/jobs/view/123",
        ats=ATSKind.LINKEDIN,
        title="Senior Data Scientist",
        location="Remote US",
        salary="$180K - $220K",
        description="Build Python forecasting systems for production.",
    )

    fit = analyze_job(job, preferences, [fact])

    assert fit.score == 100
    assert fit.decision == FitDecision.STRONG_MATCH
    assert fit.matched_fact_ids == [fact.id]
    assert fit.hard_filter_failures == []


def test_job_matcher_enforces_excluded_keywords_and_salary_floor() -> None:
    preferences = SearchPreferences(
        minimum_base_salary=150_000,
        exclude_keywords=["commission only"],
    )
    job = JobPosting(
        source_url="https://www.linkedin.com/jobs/view/456",
        ats=ATSKind.LINKEDIN,
        title="Sales Data Analyst",
        salary="$60K - $80K",
        description="This is a commission only role.",
    )

    fit = analyze_job(job, preferences, [])

    assert fit.score == 0
    assert fit.decision == FitDecision.EXCLUDED
    assert len(fit.hard_filter_failures) == 2


def test_job_matcher_excludes_required_three_plus_years() -> None:
    preferences = SearchPreferences(maximum_required_experience_years=2)
    job = JobPosting(
        source_url="https://jobs.example.com/experienced",
        ats=ATSKind.GENERIC,
        title="Data Scientist",
        description="Data scientist role.",
        requirements=["3+ years of professional data science experience"],
    )

    fit = analyze_job(job, preferences, [])

    assert fit.decision == FitDecision.EXCLUDED
    assert "at least 3 years" in fit.hard_filter_failures[0]


def test_job_matcher_allows_one_year_and_preferred_experience_is_not_a_hard_filter() -> None:
    preferences = SearchPreferences(
        target_titles=["Data Scientist"],
        locations=["San Francisco Bay Area"],
        maximum_required_experience_years=2,
    )
    job = JobPosting(
        source_url="https://jobs.example.com/early-career",
        ats=ATSKind.ASHBY,
        title="Data Scientist",
        location="Berkeley, CA",
        description="Analyze complex datasets.",
        requirements=["1+ years of experience, including internships"],
        preferred_qualifications=["4+ years of experience preferred"],
    )

    fit = analyze_job(job, preferences, [])

    assert fit.decision != FitDecision.EXCLUDED
    assert "Required experience: 1 year(s)." in fit.matched_preferences
    assert any("San Francisco Bay Area" in item for item in fit.matched_preferences)
    assert any("Preferred experience is 4 years" in item for item in fit.explanation)


def test_onsite_mode_does_not_override_an_unaccepted_metro() -> None:
    preferences = SearchPreferences(
        locations=["New York City", "Boston"],
        workplace_modes=[WorkplaceMode.ONSITE],
    )
    job = JobPosting(
        source_url="https://jobs.example.com/chicago",
        ats=ATSKind.GENERIC,
        title="Data Scientist",
        location="Chicago, IL",
        description="This is an onsite role.",
    )

    fit = analyze_job(job, preferences, [])

    assert not any("Location/work mode" in item for item in fit.matched_preferences)
    assert "Location and workplace mode did not match preferences." in fit.explanation
