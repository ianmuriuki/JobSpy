from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jobspy.matching import classify_job, is_discovery_relevant

DB_PATH = Path(__file__).resolve().parents[1] / "jobspy.sqlite3"
APPLICATION_STATUSES = {"Interested", "Applied", "Interview", "Rejected", "Expired"}

CREATE_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    job_key TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL UNIQUE,
    canonical_url TEXT NOT NULL,
    title TEXT NOT NULL,
    company TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    sources TEXT NOT NULL DEFAULT '[]',
    original_url TEXT NOT NULL,
    application_url TEXT NOT NULL,
    published_at TEXT,
    publication_verified INTEGER NOT NULL DEFAULT 0,
    first_discovered_at TEXT NOT NULL,
    last_checked_at TEXT NOT NULL,
    deadline TEXT,
    employment_type TEXT NOT NULL DEFAULT 'Not specified',
    category TEXT NOT NULL DEFAULT 'entry_level',
    category_label TEXT NOT NULL DEFAULT 'Other entry-level',
    is_remote INTEGER NOT NULL DEFAULT 0,
    match_score INTEGER NOT NULL DEFAULT 0,
    match_classification TEXT NOT NULL DEFAULT 'learnable',
    match_explanation TEXT NOT NULL DEFAULT '',
    matched_skills TEXT NOT NULL DEFAULT '[]',
    application_status TEXT NOT NULL DEFAULT 'Interested',
    saved INTEGER NOT NULL DEFAULT 0,
    date_source TEXT NOT NULL DEFAULT 'unverified'
);
CREATE INDEX IF NOT EXISTS idx_jobs_published_at ON jobs(published_at);
CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs(category);
CREATE INDEX IF NOT EXISTS idx_jobs_match ON jobs(match_classification);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(application_status);
"""


def connect(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(CREATE_SCHEMA)
    return connection


@contextmanager
def _connection(path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _canonical_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    query = urlencode(
        [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
            if not key.casefold().startswith(("utm_", "tracking", "ref"))
        ]
    )
    return urlunsplit(
        (
            parsed.scheme.casefold(),
            parsed.netloc.casefold(),
            parsed.path.rstrip("/"),
            query,
            "",
        )
    )


def _fingerprint(job: dict[str, Any]) -> str:
    date_posted = re.sub(
        r"\s+",
        " ",
        str(job.get("verified_posted_at") or job.get("date_posted") or ""),
    ).strip()[:10]
    identity = (
        "|".join(
            (
                re.sub(
                    r"[^a-z0-9]+", " ", str(job.get("title") or "").casefold()
                ).strip(),
                re.sub(
                    r"[^a-z0-9]+", " ", str(job.get("company") or "").casefold()
                ).strip(),
                re.sub(
                    r"[^a-z0-9]+",
                    " ",
                    str(job.get("location") or "").split(",")[0].casefold(),
                ).strip(),
            )
        )
        + f"|{date_posted}"
    )
    if not date_posted:
        identity += f"|{_canonical_url(str(job.get('job_url') or ''))}"
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().casefold() in {"1", "true", "yes"}


def _string_list(value: object) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value]
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except json.JSONDecodeError:
            return [item.strip() for item in value.split(",") if item.strip()]
        if isinstance(decoded, list):
            return [str(item) for item in decoded]
    return []


def upsert_jobs(jobs: list[dict[str, Any]], path: Path = DB_PATH) -> tuple[int, int]:
    inserted = 0
    updated = 0
    checked_at = _now()
    with _connection(path) as connection:
        for job in jobs:
            original_url = str(job.get("job_url") or "").strip()
            if not original_url:
                continue
            canonical_url = _canonical_url(original_url)
            fingerprint = _fingerprint(job)
            job_key = hashlib.sha256(
                (canonical_url or fingerprint).encode("utf-8")
            ).hexdigest()
            source = str(job.get("site") or "unknown")
            existing = connection.execute(
                "SELECT job_key, sources FROM jobs "
                "WHERE canonical_url = ? OR fingerprint = ? LIMIT 1",
                (canonical_url, fingerprint),
            ).fetchone()
            source_list = json.loads(existing["sources"]) if existing else [source]
            if existing and source not in source_list:
                source_list.append(source)
            record = {
                "job_key": existing["job_key"] if existing else job_key,
                "fingerprint": fingerprint,
                "canonical_url": canonical_url,
                "title": str(job.get("title") or "Untitled job"),
                "company": str(job.get("company") or ""),
                "location": str(job.get("location") or ""),
                "description": str(job.get("description") or ""),
                "source": source,
                "sources": json.dumps(source_list),
                "original_url": original_url,
                "application_url": str(
                    job.get("final_application_url")
                    or job.get("job_url_direct")
                    or original_url
                ),
                "published_at": str(
                    job.get("verified_posted_at") or job.get("date_posted") or ""
                )
                or None,
                "publication_verified": int(
                    _truthy(job.get("publication_verified"))
                    or bool(job.get("verified_posted_at"))
                    or job.get("posting_date_source") == "job_board"
                ),
                "last_checked_at": checked_at,
                "deadline": job.get("deadline"),
                "employment_type": str(
                    job.get("employment_type") or job.get("job_type") or "Not specified"
                ),
                "category": str(job.get("category") or "entry_level"),
                "category_label": str(job.get("category_label") or "Other entry-level"),
                "is_remote": int(_truthy(job.get("is_remote"))),
                "match_score": int(job.get("match_score") or 0),
                "match_classification": str(
                    job.get("match_classification") or "learnable"
                ),
                "match_explanation": str(job.get("match_explanation") or ""),
                "matched_skills": json.dumps(_string_list(job.get("matched_skills"))),
                "date_source": str(job.get("posting_date_source") or "unverified"),
                "application_status": (
                    str(job.get("application_status"))
                    if job.get("application_status") in APPLICATION_STATUSES
                    else (
                        "Expired"
                        if _truthy(job.get("deadline_expired"))
                        else "Interested"
                    )
                ),
            }
            if existing:
                connection.execute(
                    """
                    UPDATE jobs SET
                        fingerprint=:fingerprint, canonical_url=:canonical_url,
                        title=:title, company=COALESCE(NULLIF(:company,''), company),
                        location=COALESCE(NULLIF(:location,''), location),
                        description=COALESCE(NULLIF(:description,''), description),
                        source=:source, sources=:sources,
                        application_url=COALESCE(NULLIF(:application_url,''), application_url),
                        published_at=COALESCE(:published_at, published_at),
                        publication_verified=MAX(publication_verified, :publication_verified),
                        last_checked_at=:last_checked_at,
                        deadline=COALESCE(:deadline, deadline),
                        employment_type=CASE WHEN :employment_type='Not specified'
                            THEN employment_type ELSE :employment_type END,
                        category=:category, category_label=:category_label,
                        is_remote=MAX(is_remote, :is_remote),
                        match_score=:match_score,
                        match_classification=:match_classification,
                        match_explanation=:match_explanation,
                        matched_skills=:matched_skills, date_source=:date_source
                    WHERE job_key=:job_key
                    """,
                    record,
                )
                updated += 1
            else:
                record["first_discovered_at"] = checked_at
                connection.execute(
                    """
                    INSERT INTO jobs (
                        job_key, fingerprint, canonical_url, title, company, location,
                        description, source, sources, original_url, application_url,
                        published_at, publication_verified, first_discovered_at,
                        last_checked_at, deadline, employment_type, category,
                        category_label, is_remote, match_score, match_classification,
                        match_explanation, matched_skills, date_source, application_status
                    ) VALUES (
                        :job_key, :fingerprint, :canonical_url, :title, :company, :location,
                        :description, :source, :sources, :original_url, :application_url,
                        :published_at, :publication_verified, :first_discovered_at,
                        :last_checked_at, :deadline, :employment_type, :category,
                        :category_label, :is_remote, :match_score, :match_classification,
                        :match_explanation, :matched_skills, :date_source,
                        :application_status
                    )
                    """,
                    record,
                )
                inserted += 1
    return inserted, updated


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    result["saved"] = bool(result["saved"])
    result["is_remote"] = bool(result["is_remote"])
    result["publication_verified"] = bool(result["publication_verified"])
    result["sources"] = json.loads(result["sources"])
    result["matched_skills"] = json.loads(result["matched_skills"])
    return result


def list_jobs(path: Path = DB_PATH) -> list[dict[str, Any]]:
    with _connection(path) as connection:
        rows = connection.execute(
            "SELECT * FROM jobs WHERE publication_verified=1 "
            "ORDER BY published_at DESC, first_discovered_at DESC"
        ).fetchall()
    return [_row_dict(row) for row in rows]


def refresh_job_matches(path: Path = DB_PATH) -> int:
    with _connection(path) as connection:
        rows = connection.execute(
            "SELECT job_key, title, description, is_remote FROM jobs"
        ).fetchall()
        for row in rows:
            match = classify_job(dict(row))
            connection.execute(
                """
                UPDATE jobs SET
                    category=:category,
                    category_label=:category_label,
                    match_score=:match_score,
                    match_classification=:match_classification,
                    match_explanation=:match_explanation,
                    matched_skills=:matched_skills,
                    deadline=COALESCE(:deadline, deadline),
                    is_remote=:is_remote
                WHERE job_key=:job_key
                """,
                {
                    **match,
                    "matched_skills": json.dumps(match["matched_skills"]),
                    "is_remote": int(match["is_remote"]),
                    "job_key": row["job_key"],
                },
            )
    return len(rows)


def update_job(
    job_key: str,
    *,
    application_status: str | None = None,
    saved: bool | None = None,
    path: Path = DB_PATH,
) -> dict[str, Any] | None:
    if (
        application_status is not None
        and application_status not in APPLICATION_STATUSES
    ):
        raise ValueError("Invalid application status.")
    if saved is not None and not isinstance(saved, bool):
        raise ValueError("Saved must be true or false.")
    assignments: list[str] = []
    values: list[Any] = []
    if application_status is not None:
        assignments.append("application_status = ?")
        values.append(application_status)
    if saved is not None:
        assignments.append("saved = ?")
        values.append(int(saved))
    if not assignments:
        raise ValueError("No job fields were provided to update.")
    with _connection(path) as connection:
        cursor = connection.execute(
            f"UPDATE jobs SET {', '.join(assignments)} WHERE job_key = ?",
            (*values, job_key),
        )
        if cursor.rowcount == 0:
            return None
        row = connection.execute(
            "SELECT * FROM jobs WHERE job_key = ?", (job_key,)
        ).fetchone()
    return _row_dict(row) if row else None


def dashboard_stats(path: Path = DB_PATH) -> dict[str, Any]:
    jobs = list_jobs(path)
    with _connection(path) as connection:
        unverified = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE publication_verified = 0"
        ).fetchone()[0]
        saved = connection.execute(
            "SELECT COUNT(*) FROM jobs WHERE saved = 1"
        ).fetchone()[0]
    today = datetime.now(timezone.utc).date()
    now = datetime.now(timezone.utc)
    counts = {
        "today": 0,
        "last_24_hours": 0,
        "last_72_hours": 0,
        "saved": saved,
        "unverified": unverified,
        "categories": {},
        "matches": {},
    }
    for job in jobs:
        if not is_discovery_relevant(job):
            continue
        deadline = job.get("deadline")
        if deadline:
            try:
                if datetime.fromisoformat(str(deadline)).date() < today:
                    continue
            except ValueError:
                continue
        value = job.get("published_at")
        try:
            published = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            published = published.astimezone(timezone.utc)
        except (TypeError, ValueError):
            continue
        age = now - published
        if age < -timedelta(minutes=5) or age > timedelta(hours=72):
            continue
        if published.date() == today:
            counts["today"] += 1
        if age <= timedelta(hours=24):
            counts["last_24_hours"] += 1
        counts["last_72_hours"] += 1
        for key, value in (
            ("categories", job["category_label"]),
            ("matches", job["match_classification"]),
        ):
            bucket = counts[key]
            bucket[value] = bucket.get(value, 0) + 1
    counts["total"] = counts["last_72_hours"]
    return counts
