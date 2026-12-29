from __future__ import annotations

import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from app.models import (
    ApplicantProfile,
    ApplicationRecord,
    ApplicationState,
    ApprovedAnswer,
    ResumeAsset,
    SearchPreferences,
    VerifiedFact,
)
from app.state_machine import validate_transition

Document = TypeVar("Document", bound=BaseModel)


class ApplicationStore:
    def __init__(self, database_path: str | None = None) -> None:
        raw_path = database_path or os.getenv("DATABASE_PATH", "./data/applications.db")
        self.path = Path(raw_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS applications (
                    id TEXT PRIMARY KEY,
                    state TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    collection TEXT NOT NULL,
                    id TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (collection, id)
                )
                """
            )

    def create(self, record: ApplicationRecord) -> ApplicationRecord:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO applications (id, state, payload, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (
                    record.id,
                    record.state.value,
                    record.model_dump_json(),
                    record.created_at.isoformat(),
                    record.updated_at.isoformat(),
                ),
            )
        return record

    def list(self) -> list[ApplicationRecord]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM applications ORDER BY updated_at DESC"
            ).fetchall()
        return [ApplicationRecord.model_validate_json(row["payload"]) for row in rows]

    def get(self, application_id: str) -> ApplicationRecord | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM applications WHERE id = ?", (application_id,)
            ).fetchone()
        return ApplicationRecord.model_validate_json(row["payload"]) if row else None

    def save(self, record: ApplicationRecord) -> ApplicationRecord:
        record.updated_at = datetime.now(UTC)
        with self._connect() as connection:
            connection.execute(
                "UPDATE applications SET state = ?, payload = ?, updated_at = ? WHERE id = ?",
                (
                    record.state.value,
                    record.model_dump_json(),
                    record.updated_at.isoformat(),
                    record.id,
                ),
            )
        return record

    def delete(self, application_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                "DELETE FROM applications WHERE id = ?", (application_id,)
            )
        return cursor.rowcount > 0

    def transition(
        self,
        record: ApplicationRecord,
        target: ApplicationState,
        reason: str | None = None,
    ) -> ApplicationRecord:
        validate_transition(record.state, target)
        record.state = target
        if reason:
            record.notes.append(f"State change: {reason}")
        if target == ApplicationState.SUBMITTED:
            record.submitted_at = datetime.now(UTC)
        return self.save(record)

    def _save_document(self, collection: str, document: Document) -> Document:
        now = datetime.now(UTC)
        if hasattr(document, "updated_at"):
            document.updated_at = now
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO documents (collection, id, payload, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(collection, id) DO UPDATE SET
                    payload = excluded.payload,
                    updated_at = excluded.updated_at
                """,
                (collection, str(document.id), document.model_dump_json(), now.isoformat()),
            )
        return document

    def _get_document(
        self,
        collection: str,
        document_id: str,
        model: type[Document],
    ) -> Document | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM documents WHERE collection = ? AND id = ?",
                (collection, document_id),
            ).fetchone()
        return model.model_validate_json(row["payload"]) if row else None

    def _list_documents(self, collection: str, model: type[Document]) -> list[Document]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT payload FROM documents
                WHERE collection = ?
                ORDER BY updated_at DESC
                """,
                (collection,),
            ).fetchall()
        return [model.model_validate_json(row["payload"]) for row in rows]

    def get_preferences(self) -> SearchPreferences:
        return (
            self._get_document("preferences", "default", SearchPreferences) or SearchPreferences()
        )

    def save_preferences(self, preferences: SearchPreferences) -> SearchPreferences:
        preferences.id = "default"
        return self._save_document("preferences", preferences)

    def get_profile(self) -> ApplicantProfile:
        return self._get_document("profiles", "default", ApplicantProfile) or ApplicantProfile()

    def save_profile(self, profile: ApplicantProfile) -> ApplicantProfile:
        profile.id = "default"
        return self._save_document("profiles", profile)

    def list_facts(self) -> list[VerifiedFact]:
        return self._list_documents("facts", VerifiedFact)

    def get_fact(self, fact_id: str) -> VerifiedFact | None:
        return self._get_document("facts", fact_id, VerifiedFact)

    def save_fact(self, fact: VerifiedFact) -> VerifiedFact:
        return self._save_document("facts", fact)

    def list_approved_answers(self) -> list[ApprovedAnswer]:
        return self._list_documents("approved_answers", ApprovedAnswer)

    def get_approved_answer(self, answer_id: str) -> ApprovedAnswer | None:
        return self._get_document("approved_answers", answer_id, ApprovedAnswer)

    def save_approved_answer(self, answer: ApprovedAnswer) -> ApprovedAnswer:
        return self._save_document("approved_answers", answer)

    def list_resumes(self) -> list[ResumeAsset]:
        return self._list_documents("resumes", ResumeAsset)

    def get_resume(self, resume_id: str) -> ResumeAsset | None:
        return self._get_document("resumes", resume_id, ResumeAsset)

    def save_resume(self, resume: ResumeAsset) -> ResumeAsset:
        return self._save_document("resumes", resume)
