from __future__ import annotations

import csv
import ipaddress
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from jobspy.matching import (
    CATEGORY_LABELS,
    CATEGORY_QUERIES,
    build_category_query,
    classify_job,
    is_discovery_relevant,
)
from jobspy.tracking import (
    APPLICATION_STATUSES,
    DB_PATH,
    dashboard_stats,
    refresh_job_matches,
    upsert_jobs,
)
from jobspy.tracking import (
    list_jobs as list_tracked_jobs,
)
from jobspy.tracking import (
    update_job as update_tracked_job,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "job_searches"
INDEX_FILE = ROOT / "web" / "index.html"
SITES = {"brighter_monday", "fuzu", "myjobmag", "linkedin", "google"}
BOARD_HOSTS = {
    "brighter_monday": "brightermonday.co.ke",
    "fuzu": "fuzu.com",
    "myjobmag": "myjobmag.co.ke",
    "linkedin": "linkedin.com",
    "google": "google.com",
}
MAX_POSTING_AGE = timedelta(hours=72)
MAX_BOARD_POSTING_AGE_DAYS = 2
USER_AGENT = "JobSpyDashboard/1.0 (+https://github.com/speedyapply/JobSpy)"


def csv_files() -> list[Path]:
    DATA_DIR.mkdir(exist_ok=True)
    files = [*ROOT.glob("*.csv"), *DATA_DIR.glob("*.csv")]
    return sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)


def board_warnings(stderr: str) -> str:
    return "\n".join(
        line for line in stderr.splitlines() if line.startswith(("WARNING:", "ERROR:"))
    )


def posted_at(job: dict[str, str | None]) -> datetime | None:
    value = job.get("verified_posted_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def has_recent_board_date(
    job: dict[str, str | None], now: datetime | None = None
) -> bool:
    value = job.get("date_posted")
    if not value:
        return False
    try:
        posted = date.fromisoformat(value)
    except ValueError:
        return False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must include a timezone.")
    age_days = (now.astimezone(timezone.utc).date() - posted).days
    return 0 <= age_days <= MAX_BOARD_POSTING_AGE_DAYS


def is_relevant_job(job: dict[str, str | None]) -> bool:
    return is_discovery_relevant(job)


def is_eligible_job(job: dict[str, str | None], now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must include a timezone.")
    verified = posted_at(job)
    if verified is not None:
        age = now.astimezone(timezone.utc) - verified
        is_recent = timedelta(0) <= age <= MAX_POSTING_AGE
    else:
        is_recent = has_recent_board_date(job, now)
    deadline = job.get("deadline")
    if deadline:
        try:
            if date.fromisoformat(deadline) < now.astimezone(timezone.utc).date():
                return False
        except ValueError:
            return False
    return is_recent and is_relevant_job(job)


def _is_public_http_url(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return False
    try:
        return ipaddress.ip_address(parsed.hostname).is_global
    except ValueError:
        hostname = parsed.hostname.casefold()
        if hostname.endswith((".localhost", ".local")):
            return False
        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            addresses = {
                ipaddress.ip_address(result[4][0])
                for result in socket.getaddrinfo(hostname, port)
            }
        except (socket.gaierror, ValueError):
            return False
        return bool(addresses) and all(address.is_global for address in addresses)


@lru_cache(maxsize=64)
def _robots_parser(origin: str) -> RobotFileParser:
    response = requests.get(
        urljoin(origin, "/robots.txt"),
        headers={"User-Agent": USER_AGENT},
        allow_redirects=False,
        timeout=8,
    )
    if response.status_code not in {200, 404, 410}:
        raise ValueError(f"Could not check {origin}/robots.txt.")
    parser = RobotFileParser(urljoin(origin, "/robots.txt"))
    parser.parse(response.text.splitlines() if response.status_code == 200 else [])
    return parser


def _aware_datetime(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo else None


def _posting_dates(value: object) -> list[datetime]:
    dates: list[datetime] = []
    if isinstance(value, list):
        for item in value:
            dates.extend(_posting_dates(item))
    elif isinstance(value, dict):
        job_type = value.get("@type")
        is_job_posting = (
            job_type == "JobPosting"
            or isinstance(job_type, list)
            and "JobPosting" in job_type
        )
        posted = value.get("datePosted")
        if is_job_posting and isinstance(posted, str):
            parsed = _aware_datetime(posted)
            if parsed is not None:
                dates.append(parsed)
        for child in value.values():
            dates.extend(_posting_dates(child))
    return dates


def verified_posting_time(html: str) -> datetime | None:
    soup = BeautifulSoup(html, "html.parser")
    dates = [
        parsed
        for node in soup.select(
            '[itemprop="datePosted"][datetime], [itemprop="datePosted"][content]'
        )
        if (parsed := _aware_datetime(str(node.get("datetime") or node.get("content"))))
        is not None
    ]
    if dates:
        return max(dates)
    for script in soup.select('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.string or script.get_text())
        except (json.JSONDecodeError, TypeError):
            continue
        dates = _posting_dates(data)
        if dates:
            return max(dates)
    return None


def _get_public_page(url: str) -> requests.Response:
    current_url = url
    for _ in range(6):
        if not _is_public_http_url(current_url):
            raise ValueError("The application link is not a public HTTP(S) URL.")
        parsed = urlsplit(current_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if not _robots_parser(origin).can_fetch("JobSpyDashboard", current_url):
            raise ValueError(
                f"robots.txt disallows the application page: {current_url}"
            )
        response = requests.get(
            current_url,
            headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
            allow_redirects=False,
            timeout=8,
        )
        if response.is_redirect or response.is_permanent_redirect:
            location = response.headers.get("Location")
            if not location:
                raise ValueError("The application link returned an empty redirect.")
            current_url = urljoin(current_url, location)
            continue
        response.raise_for_status()
        return response
    raise ValueError("The application link redirected too many times.")


def verify_final_listing(
    job: dict[str, str | None], now: datetime | None = None
) -> tuple[str | None, str | None, str | None]:
    source_url = job.get("job_url_direct") or job.get("job_url")
    if not source_url:
        return None, None, "No job listing URL was provided."
    try:
        source = _get_public_page(source_url)
    except (requests.RequestException, ValueError) as error:
        return None, None, f"Could not open the job listing: {error}"

    source_host = (urlsplit(source.url).hostname or "").casefold()
    board_host = BOARD_HOSTS.get(job.get("site") or "")
    is_aggregator = bool(
        board_host
        and (source_host == board_host or source_host.endswith(f".{board_host}"))
    )
    final_url = source.url
    if is_aggregator or job.get("site") == "company_web":
        soup = BeautifulSoup(source.text, "html.parser")
        apply_link = next(
            (
                urljoin(source.url, str(anchor.get("href")))
                for anchor in soup.select("a[href]")
                if re.search(
                    r"\b(?:apply|application|careers?)\b",
                    anchor.get_text(" ", strip=True),
                    re.I,
                )
                and urlsplit(urljoin(source.url, str(anchor.get("href")))).hostname
                != source_host
                and urlsplit(urljoin(source.url, str(anchor.get("href")))).scheme
                in {"http", "https"}
            ),
            None,
        )
        if apply_link:
            try:
                source = _get_public_page(apply_link)
            except (requests.RequestException, ValueError) as error:
                return (
                    None,
                    None,
                    f"Could not open the direct application page: {error}",
                )
            final_url = source.url

    verified = verified_posting_time(source.text)
    if verified is None:
        return None, None, "The final listing has no timezone-aware JobPosting date."
    now = now or datetime.now(timezone.utc)
    age = now.astimezone(timezone.utc) - verified
    if age < timedelta(0) or age > MAX_POSTING_AGE:
        return None, None, "The final listing is outside the last 72 hours."
    return verified.isoformat(), final_url, None


def verify_search_file(path: Path) -> tuple[int, int, list[str]]:
    with path.open(newline="", encoding="utf-8-sig") as source_file:
        reader = csv.DictReader(source_file)
        fieldnames = list(reader.fieldnames or [])
        rows = list(reader)
    for field in (
        "verified_posted_at",
        "final_application_url",
        "posting_date_source",
        "publication_verified",
        "category",
        "category_label",
        "match_score",
        "match_classification",
        "match_explanation",
        "matched_skills",
        "deadline",
        "deadline_expired",
        "employment_type",
        "is_remote",
    ):
        if field not in fieldnames:
            fieldnames.append(field)

    candidate_indexes: list[int] = []
    examples: list[str] = []
    for index, row in enumerate(rows):
        match = classify_job(row)
        row["verified_posted_at"] = ""
        row["final_application_url"] = ""
        row["posting_date_source"] = ""
        row["publication_verified"] = "false"
        row["category"] = match["category"]
        row["category_label"] = match["category_label"]
        row["match_score"] = str(match["match_score"])
        row["match_classification"] = match["match_classification"]
        row["match_explanation"] = match["match_explanation"]
        row["matched_skills"] = json.dumps(match["matched_skills"])
        row["deadline"] = match["deadline"] or ""
        row["deadline_expired"] = str(match["deadline_expired"]).lower()
        row["employment_type"] = match["employment_type"]
        row["is_remote"] = str(match["is_remote"]).lower()
        row["verification_error"] = ""
        if is_relevant_job(row):
            candidate_indexes.append(index)
        else:
            row["verification_error"] = "No supported job category matched."
            if len(examples) < 3:
                examples.append(
                    f"{row.get('title') or 'Untitled job'}: "
                    "no supported job category matched"
                )

    with ThreadPoolExecutor(max_workers=8) as executor:
        verifications = list(
            executor.map(
                verify_final_listing,
                (rows[index] for index in candidate_indexes),
            )
        )

    accepted_count = 0
    for index, (timestamp, final_url, reason) in zip(
        candidate_indexes, verifications, strict=True
    ):
        row = rows[index]
        row["verified_posted_at"] = timestamp or ""
        if timestamp:
            row["final_application_url"] = final_url or ""
            row["posting_date_source"] = "application_page"
            row["publication_verified"] = "true"
        elif (
            reason != "The final listing is outside the last 72 hours."
            and has_recent_board_date(row)
        ):
            row["final_application_url"] = (
                row.get("job_url_direct") or row.get("job_url") or ""
            )
            row["posting_date_source"] = "job_board"
            row["publication_verified"] = "true"
            row["verification_error"] = (
                "Using the recent job-board posting date; "
                "the application page timestamp could not be verified."
            )
        else:
            row["final_application_url"] = final_url or ""
            row["posting_date_source"] = ""
            row["verification_error"] = reason or ""
        if row["deadline_expired"] == "true":
            row["application_status"] = "Expired"
            row["verification_error"] = (
                f"The listed application deadline ({row['deadline']}) has passed."
            )
        elif row["publication_verified"] == "true":
            accepted_count += 1
        if not timestamp and row["posting_date_source"] != "job_board" and reason:
            if len(examples) < 3:
                examples.append(f"{row.get('title') or 'Untitled job'}: {reason}")
    if "application_status" not in fieldnames:
        fieldnames.append("application_status")
    if "verification_error" not in fieldnames:
        fieldnames.append("verification_error")

    with path.open("w", newline="", encoding="utf-8") as output_file:
        writer = csv.DictWriter(
            output_file, fieldnames=fieldnames, extrasaction="ignore"
        )
        writer.writeheader()
        writer.writerows(rows)
    return accepted_count, len(rows) - accepted_count, examples


def filtered_jobs(filters: dict[str, str]) -> list[dict[str, object]]:
    now = datetime.now(timezone.utc)
    categories = {
        category for category in filters.get("category", "").split(",") if category
    }
    query = filters.get("q", "").strip().casefold()
    location = filters.get("location", "").strip().casefold()
    employment = filters.get("employment_type", "").strip().casefold()
    match = filters.get("match", "").strip()
    status = filters.get("status", "").strip()
    remote = filters.get("remote", "")
    saved_only = filters.get("saved") == "true"
    period = filters.get("period", "72h")
    result: list[dict[str, object]] = []

    for job in list_tracked_jobs(DB_PATH):
        if not is_relevant_job(job) and not saved_only:
            continue
        publication = str(job.get("published_at") or "")
        try:
            published = datetime.fromisoformat(publication.replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=timezone.utc)
            published = published.astimezone(timezone.utc)
        except ValueError:
            continue
        age = now - published
        if age < timedelta(0) or age > MAX_POSTING_AGE and not saved_only:
            continue
        deadline = str(job.get("deadline") or "")
        if deadline:
            try:
                if date.fromisoformat(deadline) < now.date():
                    if status != "Expired" and not saved_only:
                        continue
            except ValueError:
                continue
        if period == "today" and published.date() != now.date():
            continue
        if period == "24h" and age > timedelta(hours=24):
            continue
        if categories and job.get("category") not in categories:
            continue
        if location and location not in str(job.get("location") or "").casefold():
            continue
        if (
            employment
            and employment not in str(job.get("employment_type") or "").casefold()
        ):
            continue
        if match and job.get("match_classification") != match:
            continue
        if status and job.get("application_status") != status:
            continue
        if saved_only and not job.get("saved"):
            continue
        if remote == "remote" and not job.get("is_remote"):
            continue
        if remote == "onsite" and job.get("is_remote"):
            continue
        if (
            query
            and query
            not in " ".join(
                str(job.get(field) or "")
                for field in ("title", "company", "location", "description", "source")
            ).casefold()
        ):
            continue
        result.append(job)

    result.sort(key=lambda job: str(job.get("published_at") or ""), reverse=True)
    return result


class DashboardHandler(BaseHTTPRequestHandler):
    server_version = "JobSpyDashboard/1.0"

    def send_body(self, body: bytes, content_type: str, status: int = 200) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, payload: object, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_body(body, "application/json; charset=utf-8", status)

    def do_GET(self) -> None:
        request = urlparse(self.path)
        if request.path == "/":
            try:
                body = INDEX_FILE.read_bytes()
            except OSError as error:
                self.send_json({"error": str(error)}, 500)
                return
            self.send_body(body, "text/html; charset=utf-8")
            return

        if request.path == "/app.js":
            try:
                body = (ROOT / "web" / "app.js").read_bytes()
            except OSError as error:
                self.send_json({"error": str(error)}, 500)
                return
            self.send_body(body, "text/javascript; charset=utf-8")
            return

        if request.path == "/api/jobs":
            filters = {
                key: value[0] for key, value in parse_qs(request.query).items() if value
            }
            try:
                jobs = filtered_jobs(filters)
            except (OSError, sqlite3.Error, ValueError) as error:
                self.send_json({"error": f"Could not read tracked jobs: {error}"}, 500)
                return
            self.send_json({"jobs": jobs, "total": len(jobs)})
            return

        if request.path == "/api/stats":
            try:
                self.send_json(dashboard_stats(DB_PATH))
            except (OSError, sqlite3.Error, ValueError) as error:
                self.send_json(
                    {"error": f"Could not read dashboard statistics: {error}"}, 500
                )
            return

        if request.path == "/api/categories":
            self.send_json(
                {
                    "categories": [
                        {"id": key, "label": value}
                        for key, value in CATEGORY_LABELS.items()
                    ],
                    "match_classifications": [
                        "strong_match",
                        "reasonable_match",
                        "learnable",
                        "not_suitable",
                    ],
                    "application_statuses": sorted(APPLICATION_STATUSES),
                }
            )
            return

        if request.path == "/api/searches":
            try:
                searches = []
                for path in csv_files():
                    with path.open(newline="", encoding="utf-8-sig") as source_file:
                        count = sum(1 for _ in csv.DictReader(source_file))
                    searches.append({"file": path.name, "count": count})
            except (OSError, UnicodeError, csv.Error) as error:
                self.send_json({"error": f"Could not list saved results: {error}"}, 500)
                return
            self.send_json({"searches": searches})
            return

        self.send_json({"error": "Not found."}, 404)

    def do_POST(self) -> None:
        request_path = urlparse(self.path).path
        if request_path.startswith("/api/jobs/"):
            job_key = request_path.removeprefix("/api/jobs/")
            if not re.fullmatch(r"[a-f0-9]{64}", job_key):
                self.send_json({"error": "Invalid job identifier."}, 400)
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self.send_json({"error": "Invalid request length."}, 400)
                return
            if length < 0 or length > 4096:
                self.send_json({"error": "Job update is too large."}, 413)
                return
            try:
                payload = json.loads(self.rfile.read(length))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.send_json({"error": "Request must contain valid JSON."}, 400)
                return
            if not isinstance(payload, dict) or set(payload) - {
                "application_status",
                "saved",
            }:
                self.send_json({"error": "Invalid job update."}, 400)
                return
            try:
                job = update_tracked_job(
                    job_key,
                    application_status=payload.get("application_status"),
                    saved=payload.get("saved"),
                    path=DB_PATH,
                )
            except ValueError as error:
                self.send_json({"error": str(error)}, 400)
                return
            except sqlite3.Error as error:
                self.send_json({"error": f"Could not update tracked job: {error}"}, 500)
                return
            if job is None:
                self.send_json({"error": "Tracked job not found."}, 404)
                return
            self.send_json({"job": job})
            return

        if request_path != "/api/search":
            self.send_json({"error": "Not found."}, 404)
            return

        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.send_json({"error": "Invalid request length."}, 400)
            return
        if length < 0 or length > 16_384:
            self.send_json({"error": "Search request is too large."}, 413)
            return
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json({"error": "Request must contain valid JSON."}, 400)
            return
        if not isinstance(payload, dict):
            self.send_json({"error": "Request must be a JSON object."}, 400)
            return

        query = payload.get("query", "")
        categories = payload.get("categories")
        location = payload.get("location")
        sites = payload.get("sites")
        results_wanted = payload.get("results_wanted", 10)
        include_remote = payload.get("include_remote", True)
        fetch_description = payload.get("fetch_description", True)
        if not isinstance(query, str) or len(query) > 500:
            self.send_json(
                {"error": "Search keywords must be at most 500 characters."}, 400
            )
            return
        if (
            not isinstance(categories, list)
            or not categories
            or any(
                not isinstance(category, str) or category not in CATEGORY_QUERIES
                for category in categories
            )
        ):
            self.send_json({"error": "Choose at least one job category."}, 400)
            return
        if not isinstance(location, str) or not location.strip() or len(location) > 200:
            self.send_json({"error": "Enter a location (up to 200 characters)."}, 400)
            return
        if (
            not isinstance(sites, list)
            or not sites
            or any(not isinstance(site, str) or site not in SITES for site in sites)
        ):
            self.send_json({"error": "Choose at least one supported source."}, 400)
            return
        if (
            not isinstance(results_wanted, int)
            or isinstance(results_wanted, bool)
            or not 1 <= results_wanted <= 50
        ):
            self.send_json({"error": "Results must be between 1 and 50."}, 400)
            return
        if not isinstance(include_remote, bool):
            self.send_json({"error": "Include remote must be true or false."}, 400)
            return
        if not isinstance(fetch_description, bool):
            self.send_json({"error": "Fetch descriptions must be true or false."}, 400)
            return
        search_query = build_category_query(categories, query)
        if not search_query:
            self.send_json(
                {"error": "Select categories or enter search keywords."}, 400
            )
            return
        slug = re.sub(r"[^a-z0-9]+", "-", search_query.lower()).strip("-")[:48]
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        DATA_DIR.mkdir(exist_ok=True)
        search_runs = [False, True] if include_remote else [False]
        output_files: list[Path] = []
        discovered: list[dict[str, object]] = []
        warnings: list[str] = []
        verification_errors: list[str] = []
        accepted_count = 0
        failed_runs = 0

        for run_index, remote_only in enumerate(search_runs):
            output = DATA_DIR / f"{timestamp}-{run_index}-{slug or 'jobs'}.csv"
            command = [
                sys.executable,
                "-m",
                "jobspy",
                search_query,
                "--site",
                ",".join(dict.fromkeys(sites)),
                "--location",
                location.strip(),
                "--hours-old",
                "72",
                "-n",
                str(results_wanted),
                "-o",
                str(output),
            ]
            if remote_only:
                command.append("--remote")
            if fetch_description:
                command.append("--fetch-description")
            try:
                result = subprocess.run(
                    command,
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=150,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                failed_runs += 1
                warnings.append(
                    "Remote search timed out."
                    if remote_only
                    else "Kenya-wide search timed out."
                )
                output.unlink(missing_ok=True)
                continue

            if source_warnings := board_warnings(result.stderr):
                warnings.append(source_warnings)
            if result.returncode != 0:
                failed_runs += 1
                detail = result.stderr.strip() or result.stdout.strip()
                warnings.append(
                    f"{'Remote' if remote_only else 'Kenya-wide'} search failed: "
                    f"{detail}"
                )
                output.unlink(missing_ok=True)
                continue

            try:
                _, _, examples = verify_search_file(output)
                verification_errors.extend(
                    examples[: max(0, 3 - len(verification_errors))]
                )
                with output.open(newline="", encoding="utf-8-sig") as source_file:
                    rows = list(csv.DictReader(source_file))
                eligible_rows = [
                    row
                    for row in rows
                    if is_relevant_job(row)
                    and (
                        not remote_only
                        or str(row.get("is_remote") or "").casefold() == "true"
                    )
                ]
                accepted_count += sum(
                    str(row.get("publication_verified") or "").casefold() == "true"
                    and str(row.get("deadline_expired") or "").casefold() != "true"
                    for row in eligible_rows
                )
                discovered.extend(eligible_rows)
            except (OSError, UnicodeError, csv.Error) as error:
                self.send_json(
                    {"error": f"Search results could not be read: {error}"}, 500
                )
                return
            output_files.append(output)

        if failed_runs == len(search_runs):
            self.send_json(
                {
                    "error": "All search runs failed. Check source warnings and retry.",
                    "warnings": "\n".join(warnings),
                },
                502,
            )
            return
        try:
            inserted, updated = upsert_jobs(discovered, DB_PATH)
            current_jobs = filtered_jobs({"period": "72h"})
        except (OSError, sqlite3.Error, ValueError) as error:
            self.send_json({"error": f"Could not save search results: {error}"}, 500)
            return
        self.send_json(
            {
                "files": [output.name for output in output_files],
                "count": len(current_jobs),
                "inserted": inserted,
                "updated": updated,
                "message": (
                    f"Found {len(current_jobs)} eligible jobs within 72 hours; "
                    f"{inserted} new, {updated} updated."
                ),
                "eligible_from_search": accepted_count,
                "verification_errors": verification_errors,
                "warnings": "\n".join(warnings),
            }
        )


def main() -> None:
    port = int(os.environ.get("JOBSPY_WEB_PORT", "8765"))
    if not 1 <= port <= 65535:
        raise ValueError("JOBSPY_WEB_PORT must be between 1 and 65535.")
    address = ("127.0.0.1", port)
    print(f"JobSpy dashboard: http://{address[0]}:{address[1]} (Ctrl+C to stop)")
    refresh_job_matches(DB_PATH)
    with ThreadingHTTPServer(address, DashboardHandler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
