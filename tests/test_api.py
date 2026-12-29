from fastapi.testclient import TestClient

from app import main
from app.models import FactCategory, ResumeAsset, VerifiedFact
from app.services.resume_ingestion import ExtractedResume
from app.services.store import ApplicationStore


def test_profile_preferences_and_reference_validation(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "api.db")))
    client = TestClient(main.app)

    preference_response = client.put(
        "/api/preferences",
        json={
            "target_titles": ["Machine Learning Engineer"],
            "locations": ["Remote US"],
            "workplace_modes": ["remote"],
            "minimum_base_salary": 175000,
        },
    )
    assert preference_response.status_code == 200
    assert client.get("/api/preferences").json()["minimum_base_salary"] == 175000

    profile_response = client.put(
        "/api/profile",
        json={"full_name": "Example Candidate", "requires_sponsorship": False},
    )
    assert profile_response.status_code == 200
    assert client.get("/api/profile").json()["full_name"] == "Example Candidate"

    fact_response = client.post(
        "/api/facts",
        json={
            "category": "skill",
            "label": "Python",
            "value": "Uses Python for production data workflows.",
            "source": "User-confirmed resume",
        },
    )
    assert fact_response.status_code == 200
    fact_id = fact_response.json()["id"]

    answer_response = client.post(
        "/api/approved-answers",
        json={
            "question": "Describe your Python experience.",
            "answer": "I use Python for production data workflows.",
            "source_fact_ids": [fact_id],
            "source_note": "Approved by user",
        },
    )
    assert answer_response.status_code == 200

    invalid_resume_response = client.post(
        "/api/resumes",
        json={
            "name": "ML resume",
            "source_path": "/example/resume.docx",
            "file_type": "docx",
            "fact_ids": ["missing-fact"],
        },
    )
    assert invalid_resume_response.status_code == 422


def test_review_update_creates_field_level_audit_entries(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "audit.db")))
    client = TestClient(main.app)

    created = client.post(
        "/api/applications",
        json={
            "url": "https://boards.greenhouse.io/example/jobs/123",
            "page_text": (
                "Machine Learning Engineer\n"
                "Company: Example\n"
                "Location: New York\n"
                "Build production forecasting systems."
            ),
        },
    ).json()

    reviewed = client.put(
        f"/api/applications/{created['id']}/review",
        json={
            "proposed_answers": [
                {
                    "field_name": "work_authorization",
                    "question": "Are you authorized to work in the US?",
                    "answer": "Yes",
                    "source": "Applicant profile",
                    "confidence": 1,
                    "review_status": "approved",
                }
            ]
        },
    )
    assert reviewed.status_code == 200
    payload = reviewed.json()
    assert payload["answer_audit"][0]["field_name"] == "work_authorization"
    assert payload["answer_audit"][0]["new_answer"] == "Yes"
    assert payload["answer_audit"][0]["new_status"] == "approved"


def test_application_can_be_deleted(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "delete.db")))
    client = TestClient(main.app)

    created = client.post(
        "/api/applications",
        json={
            "url": "https://boards.greenhouse.io/example/jobs/removed",
            "page_text": (
                "Data Scientist\n"
                "Company: Example\n"
                "Location: Boston\n"
                "Build forecasting systems."
            ),
        },
    )
    assert created.status_code == 200
    application_id = created.json()["id"]

    deleted = client.delete(f"/api/applications/{application_id}")

    assert deleted.status_code == 204
    assert client.get(f"/api/applications/{application_id}").status_code == 404
    assert client.get("/api/applications").json() == []
    assert client.get("/api/ranking").json() == []
    assert client.delete(f"/api/applications/{application_id}").status_code == 404


def test_review_queue_only_includes_hard_filter_matches_and_persists_decisions(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "queue.db")))
    client = TestClient(main.app)
    client.put(
        "/api/preferences",
        json={
            "target_titles": ["Data Scientist"],
            "locations": ["Boston"],
            "maximum_required_experience_years": 2,
        },
    )

    eligible = client.post(
        "/api/applications",
        json={
            "url": "https://boards.greenhouse.io/example/jobs/eligible",
            "page_text": (
                "Data Scientist\nCompany: Example\nLocation: Boston\n"
                "Requirements:\n1+ years of experience\nPython"
            ),
        },
    ).json()
    excluded = client.post(
        "/api/applications",
        json={
            "url": "https://boards.greenhouse.io/example/jobs/excluded",
            "page_text": (
                "Data Scientist\nCompany: Example\nLocation: Boston\n"
                "Requirements:\n3+ years of experience\nPython"
            ),
        },
    ).json()

    queue = client.get("/api/review-queue")
    assert queue.status_code == 200
    assert [record["id"] for record in queue.json()] == [eligible["id"]]
    assert excluded["id"] not in [record["id"] for record in queue.json()]
    blocked_decision = client.put(
        f"/api/applications/{excluded['id']}/decision",
        json={"decision": "apply"},
    )
    assert blocked_decision.status_code == 409

    selected = client.put(
        f"/api/applications/{eligible['id']}/decision",
        json={"decision": "apply", "note": "Good fit for current search."},
    )
    assert selected.status_code == 200
    assert selected.json()["user_decision"] == "apply"
    assert selected.json()["state"] == "selected"
    assert client.get("/api/review-queue").json() == []

    passed = client.post(
        "/api/applications",
        json={
            "url": "https://boards.greenhouse.io/example/jobs/passed",
            "page_text": "Data Scientist\nCompany: Example\nLocation: Boston\nPython",
        },
    ).json()
    pass_response = client.put(
        f"/api/applications/{passed['id']}/decision",
        json={"decision": "pass"},
    )
    assert pass_response.status_code == 200
    assert pass_response.json()["user_decision"] == "pass"
    assert pass_response.json()["state"] == "discovered"
    assert client.get("/api/review-queue").json() == []
    assert client.put(
        f"/api/applications/{passed['id']}/decision",
        json={"decision": "apply"},
    ).status_code == 409

    restored = client.put(
        f"/api/applications/{passed['id']}/decision",
        json={"decision": "pending"},
    )
    assert restored.status_code == 200
    assert restored.json()["user_decision"] == "pending"
    assert [record["id"] for record in client.get("/api/review-queue").json()] == [passed["id"]]


def test_linkedin_job_is_ranked_and_easy_apply_remains_manual(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "linkedin.db")))
    client = TestClient(main.app)
    client.put(
        "/api/preferences",
        json={
            "target_titles": ["Data Scientist"],
            "locations": ["Remote US"],
            "workplace_modes": ["remote"],
            "minimum_base_salary": 150000,
            "include_keywords": ["Python", "forecasting"],
        },
    )
    client.post(
        "/api/facts",
        json={
            "category": "skill",
            "label": "Python",
            "value": "Uses Python for production forecasting.",
            "source": "Confirmed resume",
        },
    )

    response = client.post(
        "/api/applications",
        json={
            "url": "https://www.linkedin.com/jobs/view/123",
            "application_route": "linkedin_easy_apply",
            "page_text": (
                "Senior Data Scientist\n"
                "Company: Example\n"
                "Location: Remote US\n"
                "Salary: $180K - $220K\n"
                "Build Python forecasting systems for production."
            ),
        },
    )

    assert response.status_code == 200
    application = response.json()
    assert application["job"]["source"] == "linkedin"
    assert application["job"]["ats"] == "linkedin"
    assert application["fit_analysis"]["score"] == 100

    preparation = client.get(f"/api/applications/{application['id']}/preparation").json()
    assert preparation["application_route"] == "linkedin_easy_apply"
    assert preparation["can_automate_external_form"] is False
    assert "manually" in preparation["next_action"]


def test_linkedin_requires_pasted_description_and_external_route_is_detected(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "routing.db")))
    client = TestClient(main.app)

    missing_description = client.post(
        "/api/applications",
        json={"url": "https://www.linkedin.com/jobs/view/123"},
    )
    assert missing_description.status_code == 422
    assert "does not scrape LinkedIn" in missing_description.json()["detail"]

    external = client.post(
        "/api/applications",
        json={
            "url": "https://www.linkedin.com/jobs/view/456",
            "application_route": "external_ats",
            "external_application_url": "https://boards.greenhouse.io/example/jobs/456",
            "page_text": "Data Scientist\nCompany: Example\nLocation: New York\nBuild forecasting systems.",
        },
    )
    assert external.status_code == 200
    payload = external.json()
    assert payload["job"]["ats"] == "greenhouse"

    preparation = client.get(f"/api/applications/{payload['id']}/preparation").json()
    assert preparation["can_automate_external_form"] is True


def test_resume_ingestion_creates_pending_facts_for_explicit_review(
    tmp_path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(main, "store", ApplicationStore(str(tmp_path / "resume.db")))
    proposed = VerifiedFact(
        category=FactCategory.METRIC,
        label="Forecast improvement",
        value="Improved forecast accuracy by 20%.",
        source="Example resume",
        verified=False,
    )
    extracted = ExtractedResume(
        asset=ResumeAsset(
            name="Approved template",
            source_path="/example/resume.docx",
            file_type="docx",
            sha256="a" * 64,
            page_count=1,
            section_headers=["EDUCATION", "SKILLS", "EXPERIENCE"],
            template_approved=True,
        ),
        facts=[proposed],
        warnings=[],
    )
    monkeypatch.setattr(main, "ingest_resume_file", lambda **_: extracted)
    client = TestClient(main.app)

    ingested = client.post(
        "/api/resumes/ingest",
        json={
            "name": "Approved template",
            "source_path": "/example/resume.docx",
            "template_approved": True,
        },
    )
    assert ingested.status_code == 200
    payload = ingested.json()
    fact_id = payload["proposed_facts"][0]["id"]
    assert payload["proposed_facts"][0]["verified"] is False
    assert fact_id in payload["resume"]["fact_ids"]

    reviewed = client.post(
        f"/api/facts/{fact_id}/review",
        json={"verified": True, "active": True},
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["verified"] is True
