# Architecture

## What belongs where

### ChatGPT Scheduled Task

Use a scheduled task for recurring discovery and notification only:

1. Search for newly posted roles matching the user's criteria.
2. Deduplicate them against previously surfaced jobs.
3. Send a shortlist for selection.
4. Do not submit applications from the scheduled task.

For LinkedIn, prefer LinkedIn's native saved searches and alerts. The product accepts
user-supplied LinkedIn URLs and pasted descriptions; it does not scrape LinkedIn search results
or automate Easy Apply.

### Product codebase

The persistent application workflow belongs here:

- profile and approved-answer storage
- search preferences and hard filters
- a user Apply/Pass decision distinct from employer outcomes
- verified candidate facts and source-resume registration
- pending resume-fact extraction and explicit review
- approved one-page template selection
- deterministic, source-backed bullet prioritization
- rendered one-page validation and resume change audit
- job extraction and fit scoring
- LinkedIn Easy Apply versus external-ATS routing
- browser sessions
- draft application fields
- human review
- approval audit trail
- ATS-specific submission adapters
- confirmation capture

## Trust boundaries

- No invented qualifications or employment facts.
- No LinkedIn scraping or Easy Apply automation.
- Every tailored resume claim must cite one or more active verified facts.
- Registered source resumes are immutable; generated resumes are separate artifacts.
- CAPTCHA, assessments, two-factor authentication, and legal attestations require handoff.
- Submission requires both `state == approved` and `ALLOW_SUBMISSION=true`.
- Every proposed answer must record its source and confidence.

## MVP sequence

1. URL ingestion and ATS detection.
2. Structured job extraction.
3. Applicant profile, preferences, verified facts, resume registry, and answer library.
4. Resume ingestion, truthful tailoring, and change review. **Implemented.**
5. One-at-a-time review queue for hard-filter matches. **Implemented.**
6. Complete selected-job preparation packet and review screen with field-level approval. **Next.**
7. Greenhouse form inspection and draft filling.
7. Submission behind an explicit approval gate.
8. Lever and Ashby adapters.
9. Scheduled discovery and ranking.

## LinkedIn routing

Each job stores both a discovery source and an application route:

- `source=linkedin`, `application_route=linkedin_easy_apply`: prepare a resume and answer packet,
  then hand the application to the user for completion and submission on LinkedIn.
- `source=linkedin`, `application_route=external_ats`: retain the LinkedIn posting as the source
  while detecting the ATS from the external application URL.
- `application_route=unknown`: stop preparation after explaining that the user must identify the
  LinkedIn button type.

Fit analysis is deterministic and auditable. Hard failures currently include excluded keywords,
salary below the configured floor, missing salary when disclosure is required, and an explicit
required-experience minimum above the applicant's configured maximum. Preferred experience is
reported as a soft warning. Weighted signals cover title, metro-aware location/workplace mode,
partial keyword overlap, salary, and active verified facts.

Company career URLs with an `ashby_jid` query parameter are recognized as Ashby. The extractor
resolves the canonical Ashby posting, reads its structured job payload, and preserves the
company-hosted URL as the application route. Compensation selection favors base salary/pay
ranges and penalizes referral or signing-bonus amounts.

## Persistence

SQLite contains the original `applications` table and an idempotently-created `documents`
table. The latter stores versionable Pydantic documents by collection and ID for preferences,
the applicant profile, verified facts, approved answers, and registered resumes. Existing
application payloads remain readable because all new fields have backward-compatible defaults.
The review queue reads the current fit analysis, admits only `discovered` records with no hard
filter failures, and records `pending`, `apply`, or `pass` separately from the application state.

## Resume trust and formatting boundary

- Ingestion reads a user-owned DOCX, hashes it, renders it for page count, and proposes facts
  with `verified=false`.
- Template approval requires exactly one rendered page, unchanged all-caps section names,
  Times New Roman 13 pt bold section headers, and no `(planned)` text.
- Tailoring is blocked while any fact linked to the selected template remains pending.
- The deterministic pass moves complete bullet paragraph XML blocks; it does not rewrite claim
  text.
- Every moved bullet records its verified fact IDs and old/new positions.
- Generated files live separately under `GENERATED_RESUME_DIR`.
- The source hash is rechecked before generation.
- Only `word/document.xml` may differ from the source package. Relationships, styles,
  numbering, headers, footers, and other package parts must remain byte-for-byte identical.
- A generated resume is rejected and removed if LibreOffice renders anything other than one
  page.
