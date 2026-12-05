from __future__ import annotations

import re

import requests
from bs4 import BeautifulSoup

from jobspy.kenya import (
    KenyanBoardScraper,
    extract_experience,
    format_description,
    get_page_text,
    kenya_location,
    parse_job_type,
    parse_posted_date,
    safe_job_url,
)
from jobspy.model import JobPost, ScraperInput

BASE_URL = "https://www.myjobmag.co.ke"
LISTING_PAGES = ("", "/page/2", "/page/3", "/page/4", "/page/5")
MAX_DETAIL_PAGES = 30


class MyJobMag(KenyanBoardScraper):
    base_url = BASE_URL

    def scrape(self, scraper_input: ScraperInput) -> list[JobPost]:
        self._start(scraper_input)
        candidates: list[tuple[str, str]] = []
        seen: set[str] = set()
        pages_loaded = 0
        limit = min(max(scraper_input.results_wanted * 2, 10), MAX_DETAIL_PAGES)

        for path in LISTING_PAGES:
            url = f"{BASE_URL}{path}" if path else f"{BASE_URL}/"
            try:
                soup = self._get_soup(url)
            except (requests.RequestException, ValueError) as error:
                self.warn(f"Could not read MyJobMag {path or 'latest jobs'}: {error}")
                continue
            pages_loaded += 1
            for anchor in soup.select("ul.fj-page li a[href^='/job/']"):
                job_url = safe_job_url(BASE_URL, anchor.get("href"))
                title_and_company = anchor.get_text(" ", strip=True)
                if not job_url or job_url in seen or not title_and_company:
                    continue
                seen.add(job_url)
                candidates.append((job_url, title_and_company))
                if len(candidates) >= limit:
                    break
            if len(candidates) >= limit:
                break

        if pages_loaded == 0:
            self.fail("Could not read any MyJobMag public job listings.")
            return []

        jobs: list[JobPost] = []
        for job_url, title_and_company in candidates:
            try:
                soup = self._get_soup(job_url)
            except (requests.RequestException, ValueError) as error:
                self.warn(f"Could not read MyJobMag job details: {error}")
                continue
            job = self._parse_details(soup, job_url, title_and_company)
            if self._matches(job):
                jobs.append(job)
            if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                break

        start = scraper_input.offset
        return jobs[start : start + scraper_input.results_wanted]

    def _parse_details(
        self, soup: BeautifulSoup, job_url: str, title_and_company: str
    ) -> JobPost:
        heading = soup.find("h1")
        heading_text = heading.get_text(" ", strip=True) if heading else ""
        listing_title, _, listing_company = title_and_company.rpartition(" at ")
        title = listing_title or heading_text.split(" at ", 1)[0] or title_and_company
        company = listing_company or None

        posted_node = soup.select_one(".read-date-sec")
        date_posted = parse_posted_date(
            posted_node.get_text(" ", strip=True) if posted_node else None
        )
        details: dict[str, str] = {}
        for item in soup.select("ul.job-key-info > li"):
            label_node = item.select_one(".jkey-title")
            if label_node:
                label = label_node.get_text(" ", strip=True).rstrip(":").casefold()
                value = item.get_text(" ", strip=True).replace(
                    label_node.get_text(" ", strip=True), "", 1
                )
                details[label] = value.strip(" ,")

        location = details.get("location")
        job_type_text = details.get("job type", "")
        description_node = soup.select_one("li.job-description")
        description_html = str(description_node) if description_node else None
        description = (
            format_description(description_html, self.scraper_input)
            if self.scraper_input.fetch_description and description_html
            else None
        )
        text = get_page_text(soup)
        return JobPost(
            id=f"mj-{job_url.rstrip('/').rsplit('/', 1)[-1]}",
            title=title,
            company=company,
            location=kenya_location(location),
            date_posted=date_posted,
            job_type=parse_job_type(f"{job_type_text} {title}"),
            is_remote=bool(
                re.search(
                    r"\bremote\b|work from home",
                    f"{job_type_text} {location or ''}",
                    re.I,
                )
            ),
            job_url=job_url,
            experience_range=details.get("experience") or extract_experience(text),
            description=description,
        )
