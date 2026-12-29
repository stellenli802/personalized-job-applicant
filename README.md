# Job Application Agent

A human-in-the-loop system for preparing truthful job applications and requiring review before submission.

## Current MVP

- Paste a LinkedIn job URL and job description, or ingest a direct employer URL.
- Detect Greenhouse, Lever, Ashby, Workday, SmartRecruiters, iCIMS, or generic sites.
- Extract basic structured job data, optionally using the OpenAI Responses API.
- Rank jobs against title, location, workplace-mode, salary, keyword, and verified-fact signals.
- Expand accepted metro areas through city aliases (for example, Berkeley and Palo Alto count
  as the San Francisco Bay Area).
- Hard-exclude roles whose explicit required experience exceeds the configured maximum.
- Resolve company-hosted links containing an Ashby job ID to the structured Ashby posting.
- Prefer stated base compensation over referral and signing-bonus amounts.
- Distinguish LinkedIn Easy Apply from external employer applications.
- Keep Easy Apply manual while routing external applications toward ATS draft automation.
- Store job-search preferences and hard filters.
- Store applicant contact and eligibility details.
- Maintain a verified-fact library that resume tailoring may use.
- Ingest DOCX resumes without overwriting them.
- Extract pending fact proposals for explicit approval or rejection.
- Register an approved one-page formatting template.
- Select the strongest approved source for a job.
- Reorder intact, verified source bullets by job-description relevance.
- Preserve all DOCX package parts outside `word/document.xml`.
- Reject tailored resumes that do not render to exactly one page.
- Produce a downloadable DOCX, PDF preview, and source-backed change audit.
- Store approved reusable answers with links to their supporting facts.
- Store application records in SQLite.
- Put newly discovered, hard-filtered jobs into a one-at-a-time review queue.
- Persist a separate Apply/Pass decision without conflating it with employer rejection status.
- Move records through an enforced application state machine.
- Keep a field-level audit trail when proposed answers change.
- Manage the workflow in a small browser dashboard.
- Block submission unless the application has been approved and submission is explicitly enabled.

The code does **not** submit applications yet. That is intentional. Resume ingestion, a
conservative tailoring workflow, and a human review queue are implemented. The next
implementation step is to turn selected jobs into a complete preparation packet, then add a
Greenhouse adapter that inspects and fills a draft, uploads the reviewed resume, and stops
before Submit.

## LinkedIn workflow

LinkedIn is the primary discovery source, but this application does not scrape LinkedIn or
automate Easy Apply:

1. Use LinkedIn's searches and job alerts.
2. Paste a LinkedIn job URL and its description into the dashboard.
3. Mark the posting as Easy Apply, external application, or not checked.
4. Review only jobs that pass hard filters and choose Apply or Pass.
5. Generate and review a one-page tailored resume from approved facts.
6. Complete Easy Apply manually, or continue an external application through an ATS adapter.

A LinkedIn URL without pasted posting text is rejected by design.

## Where scheduling fits

Use ChatGPT Scheduled Tasks for job discovery and notifications. Run this codebase as the persistent system that stores applicant information, opens job forms, prepares answers, records approval, and later submits.

## Run locally

```bash
cd job-application-agent
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload
```

Open `http://127.0.0.1:8000`.

An OpenAI API key is optional. Without it, the app uses a conservative basic parser and keeps the raw posting text for review.

The basic parser understands structured Ashby postings, requirements versus preferred
qualifications, compensation ranges, and common experience phrases such as `3+ years` or
`at least 3 years`.

LibreOffice is required for the one-page resume gate. Set `SOFFICE_PATH` if `soffice` is not
available on `PATH`. In Codex Desktop, the app also checks the bundled workspace runtime.

## Test

```bash
pytest
ruff check .
```

## Resume workflow

1. Ingest each user-owned DOCX resume.
2. Review extracted facts individually, or approve all facts linked to a reviewed resume.
3. Mark exactly reviewed, one-page files as formatting templates.
4. Add a LinkedIn job URL and pasted description, or a direct employer URL.
5. Generate a tailored copy from an approved template.
6. Review the PDF preview and bullet-position audit before using the DOCX.

The current deterministic pass does not rewrite claims. It selects the strongest approved
one-page template and reorders intact, verified bullets. Later semantic rewriting must retain
the same fact-citation and one-page gates.

## Suggested next milestone

Implement the Greenhouse adapter to inspect fields, map them to approved profile data and
answers, upload the reviewed tailored resume, save a field-level draft audit, and stop before
the final Submit button.

## Safety and reliability rules

- Never invent experience, skills, dates, authorization, salary expectations, or demographic answers.
- Never bypass CAPTCHA or two-factor authentication.
- Never complete assessments automatically.
- Require approval for final submission.
- Keep a field-level audit trail of every answer and its source.
