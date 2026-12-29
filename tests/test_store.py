from app.models import (
    ApplicantProfile,
    ApplicationRecord,
    ApplicationState,
    ATSKind,
    FactCategory,
    JobPosting,
    SearchPreferences,
    VerifiedFact,
    WorkplaceMode,
)
from app.services.store import ApplicationStore


def test_store_round_trip_and_transition(tmp_path) -> None:
    store = ApplicationStore(str(tmp_path / "test.db"))
    record = ApplicationRecord(
        job=JobPosting(
            source_url="https://jobs.example.com/1",
            ats=ATSKind.GENERIC,
            title="Data Scientist",
        )
    )
    store.create(record)
    loaded = store.get(record.id)
    assert loaded is not None
    assert loaded.job.title == "Data Scientist"

    selected = store.transition(loaded, ApplicationState.SELECTED, "User chose this job")
    assert selected.state == ApplicationState.SELECTED


def test_store_persists_preferences_profile_and_verified_facts(tmp_path) -> None:
    store = ApplicationStore(str(tmp_path / "test.db"))

    preferences = store.save_preferences(
        SearchPreferences(
            target_titles=["Data Scientist"],
            locations=["New York"],
            workplace_modes=[WorkplaceMode.HYBRID],
            minimum_base_salary=150_000,
        )
    )
    assert preferences.id == "default"
    assert store.get_preferences().minimum_base_salary == 150_000

    store.save_profile(
        ApplicantProfile(
            full_name="Example Candidate",
            work_authorization="Authorized to work in the United States",
            requires_sponsorship=False,
        )
    )
    assert store.get_profile().full_name == "Example Candidate"

    fact = store.save_fact(
        VerifiedFact(
            category=FactCategory.METRIC,
            label="Forecast accuracy",
            value="Improved WWMAPE by 20% over the baseline.",
            source="User-confirmed resume bullet",
        )
    )
    assert store.get_fact(fact.id) == fact
    assert store.list_facts() == [fact]
