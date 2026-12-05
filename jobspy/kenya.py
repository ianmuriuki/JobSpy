from __future__ import annotations

import re
import time
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup

from jobspy.model import (
    CompensationInterval,
    JobPost,
    JobType,
    Location,
    Scraper,
    ScraperInput,
)
from jobspy.util import (
    RequestsRotating,
    check_status,
    create_session,
    description_fields,
)

USER_AGENT = "JobSpy/1.5.0 (+https://github.com/speedyapply/JobSpy)"
REQUEST_INTERVAL = 0.5
EXPERIENCE = re.compile(
    r"\b(\d+(?:\.\d+)?)\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b(?!\s+ago\b)"
    r"|\b(\d+(?:\.\d+)?)\s*(\+|plus)?\s*(?:years?|yrs?)\b(?!\s+ago\b)",
    re.IGNORECASE,
)
EXPERIENCE_LABEL = re.compile(
    r"(?:experience(?:\s+length)?|years?\s+of\s+experience)\s*[:\-]?\s*"
    r"([^.;|]{0,80})",
    re.IGNORECASE,
)


class KenyanBoardScraper(Scraper):
    base_url: str

    def _start(self, scraper_input: ScraperInput) -> None:
        self.scraper_input = scraper_input
        self.session = create_session(
            RequestsRotating(scraper_input.proxies),
            scraper_input,
            headers={
                "Accept": "text/html,application/xhtml+xml",
                "User-Agent": USER_AGENT,
            },
        )
        self._robots: dict[str, RobotFileParser] = {}
        self._last_request = 0.0

    def _robots_allow(self, url: str) -> bool:
        target = urlsplit(url)
        base = urlsplit(self.base_url)
        if target.scheme != "https" or target.hostname != base.hostname:
            raise ValueError(f"Refusing unexpected job-board URL: {url}")

        origin = f"{target.scheme}://{target.netloc}"
        parser = self._robots.get(origin)
        if parser is None:
            response = self.session.get(f"{origin}/robots.txt")
            if response.status_code >= 500 or response.status_code not in (
                200,
                404,
                410,
            ):
                raise ValueError(
                    f"Could not check {origin}/robots.txt "
                    f"(status {response.status_code})"
                )
            parser = RobotFileParser(f"{origin}/robots.txt")
            parser.parse(
                response.text.splitlines() if response.status_code == 200 else []
            )
            self._robots[origin] = parser
        return parser.can_fetch("JobSpy", url)

    def _get_soup(self, url: str) -> BeautifulSoup:
        if not self._robots_allow(url):
            raise ValueError(f"robots.txt disallows this listing page: {url}")
        delay = REQUEST_INTERVAL - (time.monotonic() - self._last_request)
        if delay > 0:
            time.sleep(delay)
        response = self.session.get(url, allow_redirects=False)
        self._last_request = time.monotonic()
        check_status(response)
        return BeautifulSoup(response.text, "html.parser")

    def _matches(self, job: JobPost, extra_search_text: str = "") -> bool:
        location = job.location.display_location() if job.location else ""
        searchable = " ".join(
            part
            for part in (
                job.title,
                job.company or "",
                location,
                job.description or "",
                extra_search_text,
            )
            if part
        )
        if self.scraper_input.job_type and self.scraper_input.job_type not in (
            job.job_type or []
        ):
            return False
        return (
            matches_search(self.scraper_input.search_term, searchable)
            and matches_location(self.scraper_input.location, location)
            and (not self.scraper_input.is_remote or job.is_remote is True)
            and within_posting_window(job.date_posted, self.scraper_input.hours_old)
        )


def matches_search(search_term: str | None, text: str) -> bool:
    if not search_term:
        return True
    normalized_text = set(re.findall(r"[a-z0-9]+", text.casefold()))
    for clause in re.split(r"\s+OR\s+", search_term, flags=re.IGNORECASE):
        words = re.findall(r"[a-z0-9]+", clause.casefold())
        if words and all(word in normalized_text for word in words):
            return True
    return False


def matches_location(location: str | None, job_location: str) -> bool:
    if not location or location.strip().casefold() in {
        "kenya",
        "anywhere",
        "anywhere in kenya",
    }:
        return True
    requested = re.sub(r"\bkenya\b", "", location, flags=re.IGNORECASE)
    requested = requested.replace(",", " ").strip().casefold()
    if not requested:
        return True
    return requested in job_location.casefold()


def kenya_location(city: str | None) -> Location:
    city = re.sub(r",?\s*Kenya\s*$", "", city or "", flags=re.IGNORECASE).strip()
    if city.casefold() in {"kenya", "anywhere in kenya"}:
        city = ""
    return Location(country="Kenya", city=city or None)


def parse_posted_date(value: str | None, today: date | None = None) -> date | None:
    if not value:
        return None
    today = today or datetime.now(timezone.utc).date()
    text = " ".join(value.split()).strip()
    lowered = text.casefold()
    if any(term in lowered for term in ("today", "just now", "hour ago", "hours ago")):
        return today
    if "yesterday" in lowered:
        return today - timedelta(days=1)

    relative = re.search(r"\b(\d+)\s+(day|week|month)s?\s+ago\b", lowered)
    if relative:
        amount = int(relative.group(1))
        unit = relative.group(2)
        days = amount * {"day": 1, "week": 7, "month": 30}[unit]
        return today - timedelta(days=days)

    date_match = re.search(
        r"\b(?:\d{4}-\d{2}-\d{2}|[A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4}|"
        r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b",
        text,
    )
    date_text = date_match.group(0) if date_match else text
    date_text = re.sub(r"^(?:posted|date posted)\s*:?\s*", "", date_text, flags=re.I)
    for date_format in (
        "%Y-%m-%d",
        "%b %d, %Y",
        "%B %d, %Y",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d",
        "%d %b",
    ):
        try:
            parsed = datetime.strptime(date_text, date_format).date()
        except ValueError:
            continue
        if "%Y" not in date_format:
            parsed = parsed.replace(year=today.year)
        return parsed
    return None


def within_posting_window(posted: date | None, hours_old: int | None) -> bool:
    if not hours_old:
        return True
    if posted is None:
        return False
    max_days = max((hours_old - 1) // 24, 0)
    age_days = (datetime.now(timezone.utc).date() - posted).days
    return 0 <= age_days <= max_days


def extract_experience(text: str) -> str | None:
    labeled = EXPERIENCE_LABEL.search(text)
    source = labeled.group(1) if labeled else text
    match = EXPERIENCE.search(source)
    if match is None and labeled is not None:
        match = EXPERIENCE.search(text)
    if match is None:
        return None
    return match.group(0)


def extract_experience_level(text: str) -> str | None:
    match = re.search(
        r"Experience Level\s*:\s*([^.;|]{1,60})",
        text,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def parse_job_type(text: str) -> list[JobType] | None:
    lowered = text.casefold()
    if re.search(r"\bintern(?:ship)?s?\b", lowered):
        return [JobType.INTERNSHIP]
    if "full time" in lowered or "full-time" in lowered:
        return [JobType.FULL_TIME]
    if "part time" in lowered or "part-time" in lowered:
        return [JobType.PART_TIME]
    if "contract" in lowered:
        return [JobType.CONTRACT]
    if "temporary" in lowered:
        return [JobType.TEMPORARY]
    return None


def parse_salary(text: str) -> dict[str, object]:
    currency = "KES" if re.search(r"\b(?:ksh|kes)\b", text, re.I) else None
    numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", text)
    amounts = [float(number.replace(",", "")) for number in numbers]
    lowered = text.casefold()
    interval = next(
        (
            candidate
            for term, candidate in (
                ("hour", CompensationInterval.HOURLY),
                ("day", CompensationInterval.DAILY),
                ("week", CompensationInterval.WEEKLY),
                ("month", CompensationInterval.MONTHLY),
                ("year", CompensationInterval.YEARLY),
                ("annual", CompensationInterval.YEARLY),
            )
            if term in lowered
        ),
        None,
    )
    if not amounts:
        return {
            "interval": interval,
            "min_amount": None,
            "max_amount": None,
            "currency": currency,
        }
    return {
        "interval": interval,
        "min_amount": amounts[0],
        "max_amount": amounts[1] if len(amounts) > 1 else amounts[0],
        "currency": currency,
    }


def description_from_soup(
    soup: BeautifulSoup, scraper_input: ScraperInput, selector: str
) -> str | None:
    node = soup.select_one(selector)
    if node is None:
        return None
    value = description_fields(str(node), scraper_input.description_format)[
        "description"
    ]
    return value if isinstance(value, str) else None


def format_description(html: str, scraper_input: ScraperInput) -> str | None:
    value = description_fields(html, scraper_input.description_format)["description"]
    return value if isinstance(value, str) else None


def safe_job_url(base_url: str, href: str | None) -> str | None:
    if not href:
        return None
    url = urljoin(base_url, href)
    if urlsplit(url).hostname != urlsplit(base_url).hostname:
        return None
    return url


def next_page_url(soup: BeautifulSoup, current_url: str) -> str | None:
    current = urlsplit(current_url)
    try:
        current_page = int(parse_qs(current.query).get("page", ["1"])[0])
    except ValueError:
        return None

    candidates: list[tuple[int, str]] = []
    for anchor in soup.select("a[href]"):
        url = safe_job_url(current_url, anchor.get("href"))
        if not url:
            continue
        target = urlsplit(url)
        if target.path != current.path:
            continue
        page_value = parse_qs(target.query).get("page", [None])[0]
        if page_value is None:
            continue
        try:
            page_number = int(page_value)
        except ValueError:
            continue
        if page_number > current_page:
            candidates.append((page_number, url))
    return min(candidates)[1] if candidates else None


def get_page_text(soup: BeautifulSoup) -> str:
    return soup.get_text(" ", strip=True)
