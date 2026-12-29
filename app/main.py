from __future__ import annotations

import os
import re
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Response, status
from fastapi.responses import FileResponse

from app.models import (
    AnswerAuditEntry,
    ApplicantProfile,
    ApplicationPreparation,
    ApplicationRecord,
    ApplicationRoute,
    ApplicationRouteUpdateRequest,
    ApplicationState,
    ApprovedAnswer,
    FactReviewRequest,
    JobIngestRequest,
    JobReviewDecision,
    JobReviewDecisionRequest,
    JobSource,
    RankedApplication,
    ResumeAsset,
    ResumeFactsReviewRequest,
    ResumeIngestionResult,
    ResumeIngestRequest,
    ResumeTailoringResult,
    ResumeTailorRequest,
    ReviewUpdateRequest,
    SearchPreferences,
    StateTransitionRequest,
    VerifiedFact,
)
from app.services.ats_detector import detect_ats
from app.services.job_extractor import JobExtractionError, extract_job
from app.services.job_matcher import analyze_job, build_preparation
from app.services.resume_ingestion import ResumeIngestionError, ingest_resume_file
from app.services.resume_tailor import (
    ResumeTailoringError,
    generated_resume_root,
    tailor_resume,
)
from app.services.store import ApplicationStore
from app.state_machine import InvalidTransition

app = FastAPI(title="Job Application Agent", version="0.1.0")
store = ApplicationStore()
STATIC_DIR = Path(__file__).parent / "static"


@app.get("/", include_in_schema=False)
def dashboard() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str | bool]:
    return {
        "status": "ok",
        "submission_enabled": os.getenv("ALLOW_SUBMISSION", "false").lower() == "true",
    }


@app.post("/api/applications", response_model=ApplicationRecord)
async def create_application(request: JobIngestRequest) -> ApplicationRecord:
    try:
        job = await extract_job(
            str(request.url),
            request.page_text,
            request.application_route,
            str(request.external_application_url) if request.external_application_url else None,
        )
    except JobExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    fit_analysis = analyze_job(job, store.get_preferences(), store.list_facts())
    return store.create(ApplicationRecord(job=job, fit_analysis=fit_analysis))


@app.get("/api/applications", response_model=list[ApplicationRecord])
def list_applications() -> list[ApplicationRecord]:
    return store.list()


@app.get("/api/applications/{application_id}", response_model=ApplicationRecord)
def get_application(application_id: str) -> ApplicationRecord:
    record = store.get(application_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Application not found")
    return record


@app.delete(
    "/api/applications/{application_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_application(application_id: str) -> Response:
    if not store.delete(application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _current_fit_analysis(record: ApplicationRecord):
    return analyze_job(record.job, store.get_preferences(), store.list_facts())


@app.get("/api/review-queue", response_model=list[ApplicationRecord])
def list_review_queue() -> list[ApplicationRecord]:
    queue: list[ApplicationRecord] = []
    for record in store.list():
        fit_analysis = _current_fit_analysis(record)
        if (
            record.state == ApplicationState.DISCOVERED
            and record.user_decision == JobReviewDecision.PENDING
            and not fit_analysis.hard_filter_failures
        ):
            record.fit_analysis = fit_analysis
            queue.append(record)
    return sorted(
        queue,
        key=lambda record: (
            record.fit_analysis.score if record.fit_analysis else 0,
            record.created_at,
        ),
        reverse=True,
    )


@app.put(
    "/api/applications/{application_id}/decision",
    response_model=ApplicationRecord,
)
def decide_application(
    application_id: str,
    request: JobReviewDecisionRequest,
) -> ApplicationRecord:
    record = get_application(application_id)
    fit_analysis = _current_fit_analysis(record)
    if fit_analysis.hard_filter_failures:
        raise HTTPException(
            status_code=409,
            detail="This job cannot be decided from the review queue because it fails a hard filter.",
        )

    if request.decision == JobReviewDecision.PENDING:
        if record.user_decision != JobReviewDecision.PASS:
            raise HTTPException(
                status_code=409,
                detail="Only a passed job can be returned to the review queue.",
            )
        record.user_decision = JobReviewDecision.PENDING
        record.user_decision_at = None
        record.user_decision_note = None
        record.notes.append("Review queue: returned job to pending.")
    else:
        if record.state != ApplicationState.DISCOVERED:
            raise HTTPException(
                status_code=409,
                detail="Only newly discovered jobs can be decided from the review queue.",
            )
        if record.user_decision != JobReviewDecision.PENDING:
            raise HTTPException(
                status_code=409,
                detail="Return a passed job to the review queue before changing its decision.",
            )
        record.user_decision = request.decision
        record.user_decision_at = datetime.now(UTC)
        record.user_decision_note = request.note
        if request.decision == JobReviewDecision.APPLY:
            record.state = ApplicationState.SELECTED
            record.notes.append("Review queue: selected job for application preparation.")
        else:
            record.notes.append("Review queue: passed on job.")
        if request.note:
            record.notes.append(f"Review queue note: {request.note}")

    record.fit_analysis = fit_analysis
    return store.save(record)


@app.get("/api/ranking", response_model=list[RankedApplication])
def rank_applications() -> list[RankedApplication]:
    ranked: list[RankedApplication] = []
    for record in store.list():
        fit = analyze_job(record.job, store.get_preferences(), store.list_facts())
        ranked.append(
            RankedApplication(
                application_id=record.id,
                title=record.job.title,
                company=record.job.company,
                source=record.job.source,
                application_route=record.job.application_route,
                score=fit.score,
                decision=fit.decision,
            )
        )
    return sorted(ranked, key=lambda item: item.score, reverse=True)


@app.post(
    "/api/applications/{application_id}/reanalyze",
    response_model=ApplicationRecord,
)
def reanalyze_application(application_id: str) -> ApplicationRecord:
    record = get_application(application_id)
    record.fit_analysis = analyze_job(record.job, store.get_preferences(), store.list_facts())
    return store.save(record)


@app.post(
    "/api/applications/{application_id}/refresh",
    response_model=ApplicationRecord,
)
async def refresh_application(application_id: str) -> ApplicationRecord:
    record = get_application(application_id)
    supplied_text = record.job.description if record.job.source == JobSource.LINKEDIN else None
    try:
        record.job = await extract_job(
            record.job.source_url,
            supplied_text,
            record.job.application_route,
            record.job.external_application_url,
        )
    except JobExtractionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record.fit_analysis = analyze_job(record.job, store.get_preferences(), store.list_facts())
    return store.save(record)


@app.get(
    "/api/applications/{application_id}/preparation",
    response_model=ApplicationPreparation,
)
def prepare_application(application_id: str) -> ApplicationPreparation:
    record = get_application(application_id)
    if record.fit_analysis is None:
        record = reanalyze_application(application_id)
    return build_preparation(record, store.list_resumes(), store.list_approved_answers())


@app.put(
    "/api/applications/{application_id}/route",
    response_model=ApplicationRecord,
)
def update_application_route(
    application_id: str,
    request: ApplicationRouteUpdateRequest,
) -> ApplicationRecord:
    record = get_application(application_id)
    record.job.application_route = request.application_route
    record.job.external_application_url = (
        str(request.external_application_url) if request.external_application_url else None
    )
    if request.application_route == ApplicationRoute.EXTERNAL_ATS:
        if request.external_application_url:
            record.job.ats = detect_ats(str(request.external_application_url))
    else:
        record.job.ats = detect_ats(record.job.source_url)
    record.fit_analysis = analyze_job(record.job, store.get_preferences(), store.list_facts())
    return store.save(record)


@app.put("/api/applications/{application_id}/review", response_model=ApplicationRecord)
def update_review(application_id: str, request: ReviewUpdateRequest) -> ApplicationRecord:
    record = get_application(application_id)
    previous_by_field = {answer.field_name: answer for answer in record.proposed_answers}
    for answer in request.proposed_answers:
        previous = previous_by_field.get(answer.field_name)
        if (
            previous is None
            or previous.answer != answer.answer
            or previous.review_status != answer.review_status
        ):
            record.answer_audit.append(
                AnswerAuditEntry(
                    field_name=answer.field_name,
                    previous_answer=previous.answer if previous else None,
                    new_answer=answer.answer,
                    previous_status=previous.review_status if previous else None,
                    new_status=answer.review_status,
                )
            )
    record.proposed_answers = request.proposed_answers
    record.resume_profile = request.resume_profile
    record.resume_asset_id = request.resume_asset_id
    if request.note:
        record.notes.append(request.note)
    return store.save(record)


@app.post("/api/applications/{application_id}/transition", response_model=ApplicationRecord)
def transition_application(
    application_id: str,
    request: StateTransitionRequest,
) -> ApplicationRecord:
    record = get_application(application_id)
    try:
        return store.transition(record, request.target_state, request.reason)
    except InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.get("/api/preferences", response_model=SearchPreferences)
def get_preferences() -> SearchPreferences:
    return store.get_preferences()


@app.put("/api/preferences", response_model=SearchPreferences)
def update_preferences(preferences: SearchPreferences) -> SearchPreferences:
    return store.save_preferences(preferences)


@app.get("/api/profile", response_model=ApplicantProfile)
def get_profile() -> ApplicantProfile:
    return store.get_profile()


@app.put("/api/profile", response_model=ApplicantProfile)
def update_profile(profile: ApplicantProfile) -> ApplicantProfile:
    return store.save_profile(profile)


@app.get("/api/facts", response_model=list[VerifiedFact])
def list_facts() -> list[VerifiedFact]:
    return store.list_facts()


@app.post("/api/facts", response_model=VerifiedFact)
def create_fact(fact: VerifiedFact) -> VerifiedFact:
    if store.get_fact(fact.id) is not None:
        raise HTTPException(status_code=409, detail="Verified fact already exists")
    return store.save_fact(fact)


@app.post("/api/facts/{fact_id}/review", response_model=VerifiedFact)
def review_fact(fact_id: str, request: FactReviewRequest) -> VerifiedFact:
    fact = store.get_fact(fact_id)
    if fact is None:
        raise HTTPException(status_code=404, detail="Verified fact not found")
    fact.verified = request.verified
    fact.active = request.active
    return store.save_fact(fact)


@app.put("/api/facts/{fact_id}", response_model=VerifiedFact)
def update_fact(fact_id: str, fact: VerifiedFact) -> VerifiedFact:
    if fact.id != fact_id:
        raise HTTPException(status_code=422, detail="Fact ID does not match URL")
    if store.get_fact(fact_id) is None:
        raise HTTPException(status_code=404, detail="Verified fact not found")
    return store.save_fact(fact)


@app.get("/api/approved-answers", response_model=list[ApprovedAnswer])
def list_approved_answers() -> list[ApprovedAnswer]:
    return store.list_approved_answers()


@app.post("/api/approved-answers", response_model=ApprovedAnswer)
def create_approved_answer(answer: ApprovedAnswer) -> ApprovedAnswer:
    if store.get_approved_answer(answer.id) is not None:
        raise HTTPException(status_code=409, detail="Approved answer already exists")
    _validate_answer_references(answer)
    return store.save_approved_answer(answer)


def _validate_answer_references(answer: ApprovedAnswer) -> None:
    missing_fact_ids = [
        fact_id for fact_id in answer.source_fact_ids if store.get_fact(fact_id) is None
    ]
    if missing_fact_ids:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown source fact IDs: {', '.join(missing_fact_ids)}",
        )


@app.put("/api/approved-answers/{answer_id}", response_model=ApprovedAnswer)
def update_approved_answer(answer_id: str, answer: ApprovedAnswer) -> ApprovedAnswer:
    if answer.id != answer_id:
        raise HTTPException(status_code=422, detail="Approved answer ID does not match URL")
    if store.get_approved_answer(answer_id) is None:
        raise HTTPException(status_code=404, detail="Approved answer not found")
    _validate_answer_references(answer)
    return store.save_approved_answer(answer)


@app.get("/api/resumes", response_model=list[ResumeAsset])
def list_resumes() -> list[ResumeAsset]:
    return store.list_resumes()


def _fact_key(fact: VerifiedFact) -> tuple[str, str]:
    normalized = " ".join(re.findall(r"[a-z0-9+#.]+", fact.value.lower()))
    return fact.category.value, normalized


@app.post("/api/resumes/ingest", response_model=ResumeIngestionResult)
def ingest_resume(request: ResumeIngestRequest) -> ResumeIngestionResult:
    render_root = Path(os.getenv("RESUME_PREVIEW_DIR", "./data/resume_previews")).resolve()
    render_dir = render_root / str(uuid4())
    try:
        extracted = ingest_resume_file(
            name=request.name,
            source_path=request.source_path,
            notes=request.notes,
            template_approved=request.template_approved,
            render_dir=render_dir,
        )
    except ResumeIngestionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    existing_facts = {_fact_key(fact): fact for fact in store.list_facts()}
    proposed_facts: list[VerifiedFact] = []
    reused_fact_ids: list[str] = []
    linked_fact_ids: list[str] = []
    for candidate in extracted.facts:
        existing = existing_facts.get(_fact_key(candidate))
        if existing is not None:
            linked_fact_ids.append(existing.id)
            reused_fact_ids.append(existing.id)
            continue
        saved = store.save_fact(candidate)
        existing_facts[_fact_key(saved)] = saved
        linked_fact_ids.append(saved.id)
        proposed_facts.append(saved)

    existing_resume = next(
        (
            resume
            for resume in store.list_resumes()
            if resume.sha256 == extracted.asset.sha256
        ),
        None,
    )
    resume = extracted.asset
    if existing_resume is not None:
        resume.id = existing_resume.id
        resume.created_at = existing_resume.created_at
        linked_fact_ids.extend(existing_resume.fact_ids)
    resume.fact_ids = list(dict.fromkeys(linked_fact_ids))
    resume = store.save_resume(resume)
    return ResumeIngestionResult(
        resume=resume,
        proposed_facts=proposed_facts,
        reused_fact_ids=list(dict.fromkeys(reused_fact_ids)),
        warnings=extracted.warnings,
    )


@app.post("/api/resumes", response_model=ResumeAsset)
def create_resume(resume: ResumeAsset) -> ResumeAsset:
    if store.get_resume(resume.id) is not None:
        raise HTTPException(status_code=409, detail="Resume already exists")
    _validate_resume_references(resume)
    return store.save_resume(resume)


@app.post("/api/resumes/{resume_id}/facts/review", response_model=list[VerifiedFact])
def review_resume_facts(
    resume_id: str,
    request: ResumeFactsReviewRequest,
) -> list[VerifiedFact]:
    resume = store.get_resume(resume_id)
    if resume is None:
        raise HTTPException(status_code=404, detail="Resume not found")
    reviewed: list[VerifiedFact] = []
    for fact_id in resume.fact_ids:
        fact = store.get_fact(fact_id)
        if fact is None:
            continue
        fact.verified = request.verified
        fact.active = request.active
        reviewed.append(store.save_fact(fact))
    return reviewed


def _validate_resume_references(resume: ResumeAsset) -> None:
    missing_fact_ids = [fact_id for fact_id in resume.fact_ids if store.get_fact(fact_id) is None]
    if missing_fact_ids:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown fact IDs: {', '.join(missing_fact_ids)}",
        )


@app.put("/api/resumes/{resume_id}", response_model=ResumeAsset)
def update_resume(resume_id: str, resume: ResumeAsset) -> ResumeAsset:
    if resume.id != resume_id:
        raise HTTPException(status_code=422, detail="Resume ID does not match URL")
    if store.get_resume(resume_id) is None:
        raise HTTPException(status_code=404, detail="Resume not found")
    _validate_resume_references(resume)
    return store.save_resume(resume)


@app.post(
    "/api/applications/{application_id}/tailor-resume",
    response_model=ResumeTailoringResult,
)
def create_tailored_resume(
    application_id: str,
    request: ResumeTailorRequest,
) -> ResumeTailoringResult:
    record = get_application(application_id)
    try:
        result = tailor_resume(
            application_id=record.id,
            job=record.job,
            resumes=store.list_resumes(),
            facts=store.list_facts(),
            requested_resume_id=request.resume_asset_id,
        )
    except ResumeTailoringError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    record.resume_asset_id = result.selected_resume_id
    record.resume_profile = result.selected_resume_name
    record.tailored_resume = result
    record.notes.append(
        f"Generated one-page tailored resume from {result.selected_resume_name}."
    )
    store.save(record)
    return result


def _generated_file(application_id: str, *, preview: bool) -> Path:
    record = get_application(application_id)
    if record.tailored_resume is None:
        raise HTTPException(status_code=404, detail="No tailored resume is available")
    raw_path = (
        record.tailored_resume.preview_pdf_path
        if preview
        else record.tailored_resume.output_path
    )
    path = Path(raw_path).resolve()
    root = generated_resume_root()
    if not path.is_relative_to(root) or not path.is_file():
        raise HTTPException(status_code=404, detail="Generated resume file is unavailable")
    return path


@app.get("/api/applications/{application_id}/tailored-resume")
def download_tailored_resume(application_id: str) -> FileResponse:
    path = _generated_file(application_id, preview=False)
    return FileResponse(
        path,
        media_type=(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        ),
        filename=path.name,
    )


@app.get("/api/applications/{application_id}/tailored-resume/preview")
def preview_tailored_resume(application_id: str) -> FileResponse:
    path = _generated_file(application_id, preview=True)
    return FileResponse(path, media_type="application/pdf", filename=path.name)
