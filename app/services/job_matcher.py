from __future__ import annotations

import re
from collections.abc import Iterable

from app.models import (
    ApplicationPreparation,
    ApplicationRecord,
    ApplicationRoute,
    ApprovedAnswer,
    FitDecision,
    JobFitAnalysis,
    JobPosting,
    ResumeAsset,
    SearchPreferences,
    VerifiedFact,
)

TOKEN_PATTERN = re.compile(r"[a-z0-9+#]+(?:\.[a-z0-9+#]+)*")
SALARY_PATTERN = re.compile(r"\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([kK]?)")
STOPWORDS = {
    "a",
    "an",
    "and",
    "for",
    "in",
    "of",
    "on",
    "or",
    "the",
    "to",
    "using",
    "with",
}
METRO_ALIASES: dict[str, set[str]] = {
    "New York City": {
        "new york",
        "new york city",
        "nyc",
        "manhattan",
        "brooklyn",
        "queens",
        "bronx",
    },
    "Boston": {"boston", "cambridge", "somerville"},
    "Washington DC": {
        "washington dc",
        "washington d.c.",
        "district of columbia",
        "arlington va",
        "alexandria va",
    },
    "Los Angeles": {
        "los angeles",
        "la",
        "santa monica",
        "culver city",
        "pasadena",
        "burbank",
    },
    "San Diego": {"san diego", "sd"},
    "San Francisco Bay Area": {
        "san francisco",
        "sf",
        "bay area",
        "berkeley",
        "oakland",
        "san jose",
        "santa clara",
        "mountain view",
        "sunnyvale",
        "cupertino",
        "menlo park",
        "palo alto",
        "redwood city",
    },
}


def _normalize(value: str | None) -> str:
    return " ".join(TOKEN_PATTERN.findall((value or "").lower()))


def _significant_tokens(value: str) -> set[str]:
    return {token for token in TOKEN_PATTERN.findall(value.lower()) if token not in STOPWORDS}


def _job_text(job: JobPosting) -> str:
    parts: Iterable[str | None] = (
        job.title,
        job.company,
        job.location,
        job.employment_type,
        job.salary,
        job.description,
        *job.requirements,
        *job.preferred_qualifications,
    )
    return _normalize(" ".join(part for part in parts if part))


def _salary_values(salary: str | None) -> list[int]:
    if not salary:
        return []
    values: list[int] = []
    hourly = bool(re.search(r"\b(hour|hourly|hr)\b", salary, re.IGNORECASE))
    for number, suffix in SALARY_PATTERN.findall(salary):
        amount = float(number.replace(",", ""))
        if suffix:
            amount *= 1000
        elif hourly and amount < 1000:
            amount *= 2080
        values.append(round(amount))
    return values


def _title_match(job: JobPosting, preferences: SearchPreferences) -> float:
    job_tokens = _significant_tokens(job.title or "")
    if not job_tokens:
        return 0
    best = 0.0
    for target in preferences.target_titles:
        target_tokens = _significant_tokens(target)
        if not target_tokens:
            continue
        best = max(best, len(job_tokens & target_tokens) / len(target_tokens))
    return best


def _location_or_mode_matches(job: JobPosting, preferences: SearchPreferences) -> list[str]:
    location_text = _normalize(job.location)
    description_text = _normalize((job.description or "")[:5000])
    combined = f" {location_text} {description_text} "
    metro_matches: list[str] = []
    for preference in preferences.locations:
        normalized_preference = _normalize(preference)
        terms = {normalized_preference}
        for canonical, aliases in METRO_ALIASES.items():
            normalized_aliases = {_normalize(alias) for alias in aliases}
            if normalized_preference in normalized_aliases or normalized_preference == _normalize(
                canonical
            ):
                terms = normalized_aliases
                break
        if any(term and f" {term} " in combined for term in terms):
            metro_matches.append(preference)
    mode_matches: list[str] = []
    for mode in preferences.workplace_modes:
        if f" {mode.value} " in combined:
            mode_matches.append(mode.value)
    if metro_matches:
        return list(dict.fromkeys([*metro_matches, *mode_matches]))
    if "remote" in mode_matches:
        return ["remote"]
    if not preferences.locations:
        return list(dict.fromkeys(mode_matches))
    return []


def _fact_matches(job_text: str, facts: list[VerifiedFact]) -> list[str]:
    job_tokens = set(job_text.split())
    matches: list[tuple[float, int, str]] = []
    for fact in facts:
        if not fact.active or not fact.verified:
            continue
        fact_tokens = _significant_tokens(f"{fact.label} {fact.value}")
        overlap = fact_tokens & job_tokens
        minimum_overlap = 1 if len(fact_tokens) <= 3 else 2
        if len(overlap) >= minimum_overlap and len(overlap) / len(fact_tokens) >= 0.15:
            matches.append((len(overlap) / len(fact_tokens), len(overlap), fact.id))
    matches.sort(reverse=True)
    return [fact_id for _, _, fact_id in matches[:12]]


EXPERIENCE_RANGE_PATTERN = re.compile(
    r"\b(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*(?:\+\s*)?years?\b",
    re.IGNORECASE,
)
EXPERIENCE_MINIMUM_PATTERNS = (
    re.compile(r"\b(\d{1,2})\s*\+\s*years?\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2})\s+or\s+more\s+years?\b", re.IGNORECASE),
    re.compile(
        r"\b(?:at\s+least|minimum(?:\s+of)?|requires?)\s+(\d{1,2})\s+years?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d{1,2})\s+years?\s+of\s+(?:[a-z-]+\s+){0,5}experience\b",
        re.IGNORECASE,
    ),
)


def _experience_minimums(lines: list[str]) -> list[int]:
    minimums: list[int] = []
    for line in lines:
        if re.search(r"\b(?:preferred|nice to have|bonus)\b", line, re.IGNORECASE):
            continue
        for match in EXPERIENCE_RANGE_PATTERN.finditer(line):
            minimums.append(min(int(match.group(1)), int(match.group(2))))
        for pattern in EXPERIENCE_MINIMUM_PATTERNS:
            minimums.extend(int(match.group(1)) for match in pattern.finditer(line))
    return minimums


def _required_experience_years(job: JobPosting) -> int | None:
    lines = job.requirements
    if not lines:
        lines = [
            line.strip()
            for line in (job.description or "").splitlines()
            if "year" in line.lower() and "experience" in line.lower()
        ]
    minimums = _experience_minimums(lines)
    return max(minimums) if minimums else None


def _preferred_experience_years(job: JobPosting) -> int | None:
    minimums = _experience_minimums(
        [re.sub(r"\bpreferred\b", "", line, flags=re.IGNORECASE) for line in job.preferred_qualifications]
    )
    return max(minimums) if minimums else None


def analyze_job(
    job: JobPosting,
    preferences: SearchPreferences,
    facts: list[VerifiedFact],
) -> JobFitAnalysis:
    text = _job_text(job)
    hard_failures: list[str] = []
    matched: list[str] = []
    missing: list[str] = []
    explanation: list[str] = []
    earned = 0.0
    possible = 0.0

    excluded_matches = [
        keyword
        for keyword in preferences.exclude_keywords
        if _normalize(keyword) and _normalize(keyword) in text
    ]
    if excluded_matches:
        hard_failures.append(f"Excluded keyword found: {', '.join(excluded_matches)}")

    if preferences.maximum_required_experience_years is not None:
        required_years = _required_experience_years(job)
        maximum_years = preferences.maximum_required_experience_years
        if required_years is not None and required_years > maximum_years:
            hard_failures.append(
                f"Role requires at least {required_years} years of experience; "
                f"your maximum is {maximum_years}."
            )
        elif required_years is not None:
            matched.append(f"Required experience: {required_years} year(s).")
        preferred_years = _preferred_experience_years(job)
        if preferred_years is not None and preferred_years > maximum_years:
            explanation.append(
                f"Preferred experience is {preferred_years} years, but it is not required."
            )

    if preferences.target_titles:
        possible += 25
        if not job.title:
            missing.append("Job title was not extracted.")
        else:
            title_ratio = _title_match(job, preferences)
            earned += 25 * title_ratio
            if title_ratio:
                matched.append(f"Title alignment: {round(title_ratio * 100)}%")
            else:
                explanation.append("The title did not match a target title.")

    if preferences.locations or preferences.workplace_modes:
        location_matches = _location_or_mode_matches(job, preferences)
        if location_matches:
            possible += 20
            earned += 20
            matched.append(f"Location/work mode: {', '.join(location_matches)}")
        elif not job.location:
            missing.append("Location or workplace mode was not extracted.")
        else:
            possible += 20
            explanation.append("Location and workplace mode did not match preferences.")

    if preferences.include_keywords:
        possible += 25
        text_tokens = set(text.split())
        keyword_scores: list[tuple[str, float]] = []
        for keyword in preferences.include_keywords:
            keyword_tokens = _significant_tokens(keyword)
            ratio = len(keyword_tokens & text_tokens) / len(keyword_tokens) if keyword_tokens else 0
            keyword_scores.append((keyword, ratio))
        keyword_matches = [keyword for keyword, ratio in keyword_scores if ratio > 0]
        keyword_ratio = sum(ratio for _, ratio in keyword_scores) / len(keyword_scores)
        earned += 25 * keyword_ratio
        if keyword_matches:
            matched.append(f"Required keywords: {', '.join(keyword_matches)}")
        missing_keywords = [keyword for keyword, ratio in keyword_scores if ratio == 0]
        if missing_keywords:
            explanation.append(f"Keywords not found: {', '.join(missing_keywords)}")

    if preferences.minimum_base_salary is not None or preferences.require_salary_disclosed:
        salaries = _salary_values(job.salary)
        if not salaries:
            missing.append("Salary was not disclosed or extracted.")
            if preferences.require_salary_disclosed:
                possible += 15
                hard_failures.append("Salary disclosure is required.")
        elif preferences.minimum_base_salary is not None:
            possible += 15
            minimum = preferences.minimum_base_salary
            if max(salaries) < minimum:
                hard_failures.append(
                    f"Maximum disclosed salary is below {preferences.salary_currency} {minimum:,}."
                )
            elif min(salaries) >= minimum:
                earned += 15
                matched.append("The full disclosed salary range meets the minimum.")
            else:
                earned += 8
                matched.append("The disclosed salary range partially meets the minimum.")
        else:
            possible += 15
            earned += 15
            matched.append("Salary is disclosed.")

    active_facts = [fact for fact in facts if fact.active and fact.verified]
    matched_fact_ids = _fact_matches(text, active_facts)
    if active_facts:
        possible += 15
        fact_ratio = min(len(matched_fact_ids) / min(len(active_facts), 3), 1)
        earned += 15 * fact_ratio
        if matched_fact_ids:
            matched.append(f"{len(matched_fact_ids)} verified fact(s) align with the posting.")
        else:
            explanation.append("No verified fact labels matched the posting text.")
    else:
        missing.append("No verified candidate facts are available for experience matching.")

    score = round((earned / possible) * 100) if possible else 0
    if hard_failures:
        decision = FitDecision.EXCLUDED
        score = 0
    elif not job.description or possible == 0:
        decision = FitDecision.INCOMPLETE
    elif score >= 75:
        decision = FitDecision.STRONG_MATCH
    elif score >= 50:
        decision = FitDecision.POTENTIAL_MATCH
    else:
        decision = FitDecision.LOW_MATCH

    return JobFitAnalysis(
        score=score,
        decision=decision,
        hard_filter_failures=hard_failures,
        matched_preferences=matched,
        missing_information=missing,
        matched_fact_ids=matched_fact_ids,
        explanation=explanation,
    )


def build_preparation(
    record: ApplicationRecord,
    resumes: list[ResumeAsset],
    answers: list[ApprovedAnswer],
) -> ApplicationPreparation:
    if record.fit_analysis is None:
        raise ValueError("Fit analysis is required before preparing an application.")

    active_resumes = [resume for resume in resumes if resume.active]
    active_answers = [answer for answer in answers if answer.active]
    route = record.job.application_route
    base_steps = [
        "Review the fit analysis and confirm that the role is worth pursuing.",
        "Select a source resume and generate a tailored copy from verified facts.",
        "Review every resume change and proposed application answer.",
    ]

    if route == ApplicationRoute.LINKEDIN_EASY_APPLY:
        next_action = "Prepare the application packet, then complete LinkedIn Easy Apply manually."
        steps = [
            *base_steps,
            "Open Easy Apply yourself and enter or paste the reviewed information.",
            "Use LinkedIn's Review screen, then submit the application yourself.",
        ]
        can_automate = False
    elif route == ApplicationRoute.EXTERNAL_ATS:
        next_action = "Prepare a draft for the external employer application."
        steps = [
            *base_steps,
            "Open the external ATS and fill only fields supported by verified information.",
            "Pause before final submission for your review.",
        ]
        can_automate = bool(record.job.external_application_url or record.job.source_url)
    else:
        next_action = "Confirm whether this job uses Easy Apply or an external application."
        steps = [
            "Open the LinkedIn job and identify the Easy Apply or Apply button.",
            "Update the application route before continuing.",
            *base_steps,
        ]
        can_automate = False

    return ApplicationPreparation(
        application_id=record.id,
        fit_analysis=record.fit_analysis,
        application_route=route,
        can_automate_external_form=can_automate,
        next_action=next_action,
        preparation_steps=steps,
        available_resume_ids=[resume.id for resume in active_resumes],
        approved_answer_count=len(active_answers),
    )
