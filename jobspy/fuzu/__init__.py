from __future__ import annotations

import re

import requests
from bs4 import Tag

from jobspy.kenya import (
    KenyanBoardScraper,
    extract_experience,
    format_description,
    get_page_text,
    kenya_location,
    next_page_url,
    parse_job_type,
    parse_posted_date,
    safe_job_url,
)
from jobspy.model import JobPost, ScraperInput

BASE_URL = "https://www.fuzu.com"
LISTING_URL = f"{BASE_URL}/kenya/job"
MAX_LISTING_PAGES = 3


class Fuzu(KenyanBoardScraper):
    base_url = BASE_URL

    def scrape(self, scraper_input: ScraperInput) -> list[JobPost]:
        self._start(scraper_input)
        jobs: list[JobPost] = []
        seen: set[str] = set()
        url: str | None = LISTING_URL
        pages_loaded = 0
        for page_index in range(MAX_LISTING_PAGES):
            try:
                soup = self._get_soup(url)
            except (requests.RequestException, ValueError) as error:
                if page_index == 0:
                    self.fail(f"Could not read Fuzu Kenya job listings: {error}")
                else:
                    self.warn(f"Could not read Fuzu Kenya page {url}: {error}")
                break
            pages_loaded += 1

            for card in soup.select("div.b2c-card"):
                job = self._parse_card(card)
                if job is None or job.job_url in seen:
                    continue
                seen.add(job.job_url)
                if scraper_input.fetch_description:
                    self._add_details(job)
                if self._matches(job, card.get_text(" ", strip=True)):
                    jobs.append(job)
                if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                    break
            if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                break
            next_url = next_page_url(soup, url)
            if next_url is None:
                break
            url = next_url

        if pages_loaded == 0:
            return []

        start = scraper_input.offset
        return jobs[start : start + scraper_input.results_wanted]

    def _parse_card(self, card: Tag) -> JobPost | None:
        title_node = card.find("h2")
        link_node = card.find("a", href=re.compile(r"^/kenya/jobs/"))
        if title_node is None or link_node is None:
            return None
        job_url = safe_job_url(BASE_URL, link_node.get("href"))
        title = title_node.get_text(" ", strip=True)
        if not job_url or not title:
            return None

        company_node = card.find("a", href=re.compile(r"/kenya/company/"))
        if company_node is None:
            company_node = next(
                (
                    node
                    for node in card.find_all("div", recursive=False)
                    if node.get_text(" ", strip=True) and node.find("h2") is None
                ),
                None,
            )
        company = company_node.get_text(" ", strip=True) if company_node else None
        city_node = card.find("a", href=re.compile(r"^/kenya/job/"))
        city = city_node.get_text(" ", strip=True) if city_node else None
        date_node = card.find(string=re.compile(r"\bposted\s*:", re.I))
        date_posted = parse_posted_date(str(date_node) if date_node else None)
        text = card.get_text(" ", strip=True)
        level_node = card.find("a", href=re.compile(r"/kenya/job/(?:basic|entry)"))
        job_level = level_node.get_text(" ", strip=True) if level_node else None

        return JobPost(
            id=f"fz-{job_url.rstrip('/').rsplit('/', 1)[-1]}",
            title=title,
            company=company,
            location=kenya_location(city or "Kenya"),
            date_posted=date_posted,
            job_type=parse_job_type(text),
            is_remote=bool(re.search(r"\bremote\b|work from home", text, re.I)),
            job_url=job_url,
            job_level=job_level,
            experience_range=extract_experience(text),
        )

    def _add_details(self, job: JobPost) -> None:
        try:
            soup = self._get_soup(job.job_url)
        except (requests.RequestException, ValueError) as error:
            self.warn(f"Could not read Fuzu job details: {error}")
            return

        text = get_page_text(soup)
        job.experience_range = extract_experience(text) or job.experience_range
        level_node = soup.find("a", href=re.compile(r"/kenya/job/(?:basic|entry)"))
        if level_node:
            job.job_level = level_node.get_text(" ", strip=True)
        description_heading = soup.find(
            lambda node: (
                isinstance(node, Tag)
                and node.name in ("h3", "h4", "h5", "h6")
                and node.get_text(" ", strip=True).casefold() == "description"
            )
        )
        if description_heading:
            description = description_heading.find_next_sibling()
            if description:
                job.description = format_description(
                    str(description), self.scraper_input
                )
