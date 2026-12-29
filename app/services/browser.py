from __future__ import annotations

import os
from dataclasses import dataclass

from app.models import ApplicationRecord, ApplicationState


@dataclass(frozen=True)
class BrowserPlan:
    url: str
    ats: str
    resume_profile: str | None
    answer_count: int
    may_submit: bool


class SubmissionBlocked(RuntimeError):
    pass


def build_browser_plan(record: ApplicationRecord) -> BrowserPlan:
    return BrowserPlan(
        url=record.job.source_url,
        ats=record.job.ats.value,
        resume_profile=record.resume_profile,
        answer_count=len(record.proposed_answers),
        may_submit=(
            record.state == ApplicationState.APPROVED
            and os.getenv("ALLOW_SUBMISSION", "false").lower() == "true"
        ),
    )


async def submit_application(record: ApplicationRecord) -> None:
    """Submission boundary.

    Playwright integration will be implemented ATS by ATS. This function intentionally
    refuses to submit unless the record is approved and ALLOW_SUBMISSION=true.
    """
    plan = build_browser_plan(record)
    if not plan.may_submit:
        raise SubmissionBlocked(
            "Submission is disabled. Approve the application and explicitly set "
            "ALLOW_SUBMISSION=true only after reviewing the browser run."
        )
    raise NotImplementedError("ATS-specific Playwright submission is not implemented yet.")
