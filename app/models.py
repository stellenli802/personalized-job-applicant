from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, HttpUrl


class ApplicationState(StrEnum):
    DISCOVERED = "discovered"
    SELECTED = "selected"
    APPLICATION_OPENED = "application_opened"
    FILLED = "filled"
    NEEDS_USER_INPUT = "needs_user_input"
    REVIEW_READY = "review_ready"
    APPROVED = "approved"
    SUBMITTED = "submitted"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    FAILED = "failed"


class JobReviewDecision(StrEnum):
    PENDING = "pending"
    APPLY = "apply"
    PASS = "pass"


class ATSKind(StrEnum):
    LINKEDIN = "linkedin"
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKDAY = "workday"
    SMARTRECRUITERS = "smartrecruiters"
    ICIMS = "icims"
    GENERIC = "generic"


class JobSource(StrEnum):
    LINKEDIN = "linkedin"
    DIRECT = "direct"


class ApplicationRoute(StrEnum):
    LINKEDIN_EASY_APPLY = "linkedin_easy_apply"
    EXTERNAL_ATS = "external_ats"
    UNKNOWN = "unknown"


class FitDecision(StrEnum):
    STRONG_MATCH = "strong_match"
    POTENTIAL_MATCH = "potential_match"
    LOW_MATCH = "low_match"
    EXCLUDED = "excluded"
    INCOMPLETE = "incomplete"


class WorkplaceMode(StrEnum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"


class FactCategory(StrEnum):
    PERSONAL = "personal"
    EMPLOYMENT = "employment"
    EDUCATION = "education"
    SKILL = "skill"
    METRIC = "metric"
    PROJECT = "project"
    CERTIFICATION = "certification"
    ELIGIBILITY = "eligibility"


class AnswerReviewStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    NEEDS_INPUT = "needs_input"


class ResumeChangeKind(StrEnum):
    SELECTED_SOURCE = "selected_source"
    REORDERED_BULLET = "reordered_bullet"


class SearchPreferences(BaseModel):
    id: str = "default"
    target_titles: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    workplace_modes: list[WorkplaceMode] = Field(default_factory=list)
    minimum_base_salary: int | None = Field(default=None, ge=0)
    salary_currency: str = Field(default="USD", min_length=3, max_length=3)
    employment_types: list[str] = Field(default_factory=list)
    include_keywords: list[str] = Field(default_factory=list)
    exclude_keywords: list[str] = Field(default_factory=list)
    maximum_required_experience_years: int | None = Field(default=None, ge=0, le=50)
    maximum_posting_age_days: int = Field(default=14, ge=1, le=365)
    require_salary_disclosed: bool = False
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ApplicantProfile(BaseModel):
    id: str = "default"
    full_name: str | None = None
    preferred_name: str | None = None
    email: str | None = None
    phone: str | None = None
    city: str | None = None
    region: str | None = None
    country: str | None = None
    postal_code: str | None = None
    linkedin_url: str | None = None
    portfolio_url: str | None = None
    work_authorization: str | None = None
    requires_sponsorship: bool | None = None
    willing_to_relocate: bool | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class VerifiedFact(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    category: FactCategory
    label: str = Field(min_length=1, max_length=160)
    value: str = Field(min_length=1, max_length=5000)
    source: str = Field(
        min_length=1,
        max_length=500,
        description="Where this fact was verified, such as a resume filename or user confirmation.",
    )
    verified: bool = True
    active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ApprovedAnswer(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    question: str = Field(min_length=1, max_length=1000)
    answer: str = Field(min_length=1, max_length=10000)
    source_fact_ids: list[str] = Field(default_factory=list)
    source_note: str = Field(default="User approved", min_length=1, max_length=500)
    sensitive: bool = False
    active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ResumeAsset(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    name: str = Field(min_length=1, max_length=200)
    source_path: str = Field(
        min_length=1,
        max_length=2000,
        description="Local path to the user-owned source resume.",
    )
    file_type: str = Field(min_length=1, max_length=20)
    sha256: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{64}$")
    fact_ids: list[str] = Field(default_factory=list)
    notes: str | None = Field(default=None, max_length=2000)
    page_count: int | None = Field(default=None, ge=1)
    section_headers: list[str] = Field(default_factory=list)
    template_approved: bool = False
    active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ResumeIngestRequest(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    source_path: str = Field(min_length=1, max_length=2000)
    notes: str | None = Field(default=None, max_length=2000)
    template_approved: bool = False


class ResumeIngestionResult(BaseModel):
    resume: ResumeAsset
    proposed_facts: list[VerifiedFact] = Field(default_factory=list)
    reused_fact_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class FactReviewRequest(BaseModel):
    verified: bool
    active: bool = True


class ResumeFactsReviewRequest(BaseModel):
    verified: bool
    active: bool = True


class ResumeTailorRequest(BaseModel):
    resume_asset_id: str | None = None


class ResumeChange(BaseModel):
    kind: ResumeChangeKind
    section: str
    text: str
    previous_position: int | None = None
    new_position: int | None = None
    source_fact_ids: list[str] = Field(default_factory=list)
    explanation: str


class ResumeTailoringResult(BaseModel):
    application_id: str
    selected_resume_id: str
    selected_resume_name: str
    source_path: str
    output_path: str
    preview_pdf_path: str
    page_count: int
    section_headers: list[str] = Field(default_factory=list)
    used_fact_ids: list[str] = Field(default_factory=list)
    changes: list[ResumeChange] = Field(default_factory=list)
    review_ready: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class JobIngestRequest(BaseModel):
    url: HttpUrl
    page_text: str | None = Field(
        default=None,
        description=(
            "Pasted job description. Required for LinkedIn so the app does not scrape LinkedIn."
        ),
    )
    application_route: ApplicationRoute = ApplicationRoute.UNKNOWN
    external_application_url: HttpUrl | None = None


class JobPosting(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    source_url: str
    source: JobSource = JobSource.DIRECT
    ats: ATSKind
    application_route: ApplicationRoute = ApplicationRoute.UNKNOWN
    external_application_url: str | None = None
    title: str | None = None
    company: str | None = None
    location: str | None = None
    employment_type: str | None = None
    salary: str | None = None
    description: str | None = None
    requirements: list[str] = Field(default_factory=list)
    preferred_qualifications: list[str] = Field(default_factory=list)
    extracted_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class JobFitAnalysis(BaseModel):
    score: int = Field(ge=0, le=100)
    decision: FitDecision
    hard_filter_failures: list[str] = Field(default_factory=list)
    matched_preferences: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    matched_fact_ids: list[str] = Field(default_factory=list)
    explanation: list[str] = Field(default_factory=list)
    analyzed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ProposedAnswer(BaseModel):
    field_name: str
    question: str
    answer: str | None = None
    source: str
    confidence: float = Field(ge=0, le=1)
    requires_review: bool = True
    sensitive: bool = False
    source_fact_ids: list[str] = Field(default_factory=list)
    source_answer_id: str | None = None
    review_status: AnswerReviewStatus = AnswerReviewStatus.PENDING


class AnswerAuditEntry(BaseModel):
    field_name: str
    previous_answer: str | None = None
    new_answer: str | None = None
    previous_status: AnswerReviewStatus | None = None
    new_status: AnswerReviewStatus
    changed_by: str = "user"
    changed_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ApplicationRecord(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    job: JobPosting
    fit_analysis: JobFitAnalysis | None = None
    state: ApplicationState = ApplicationState.DISCOVERED
    user_decision: JobReviewDecision = JobReviewDecision.PENDING
    user_decision_at: datetime | None = None
    user_decision_note: str | None = Field(default=None, max_length=500)
    proposed_answers: list[ProposedAnswer] = Field(default_factory=list)
    answer_audit: list[AnswerAuditEntry] = Field(default_factory=list)
    resume_profile: str | None = None
    resume_asset_id: str | None = None
    tailored_resume: ResumeTailoringResult | None = None
    notes: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    submitted_at: datetime | None = None
    confirmation: dict[str, Any] | None = None


class ApplicationPreparation(BaseModel):
    application_id: str
    fit_analysis: JobFitAnalysis
    application_route: ApplicationRoute
    can_automate_external_form: bool
    next_action: str
    preparation_steps: list[str]
    available_resume_ids: list[str] = Field(default_factory=list)
    approved_answer_count: int = 0


class RankedApplication(BaseModel):
    application_id: str
    title: str | None
    company: str | None
    source: JobSource
    application_route: ApplicationRoute
    score: int
    decision: FitDecision


class StateTransitionRequest(BaseModel):
    target_state: ApplicationState
    reason: str | None = None


class JobReviewDecisionRequest(BaseModel):
    decision: JobReviewDecision
    note: str | None = Field(default=None, max_length=500)


class ReviewUpdateRequest(BaseModel):
    proposed_answers: list[ProposedAnswer]
    resume_profile: str | None = None
    resume_asset_id: str | None = None
    note: str | None = None


class ApplicationRouteUpdateRequest(BaseModel):
    application_route: ApplicationRoute
    external_application_url: HttpUrl | None = None
