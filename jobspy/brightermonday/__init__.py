from __future__ import annotations

import re

import requests
from bs4 import Tag

from jobspy.kenya import (
    KenyanBoardScraper,
    extract_experience,
    extract_experience_level,
    format_description,
    get_page_text,
    kenya_location,
    next_page_url,
    parse_job_type,
    parse_posted_date,
    parse_salary,
    safe_job_url,
)
from jobspy.model import JobPost, ScraperInput

BASE_URL = "https://www.brightermonday.co.ke"
CATEGORY_PATHS = (
    "/jobs/engineering-technology",
    "/jobs/software-data",
    "/jobs/customer-service-support",
    "/jobs/admin-office",
    "/jobs/research-teaching-training",
)
MAX_PAGES_PER_CATEGORY = 5


class BrighterMonday(KenyanBoardScraper):
    base_url = BASE_URL

    def scrape(self, scraper_input: ScraperInput) -> list[JobPost]:
        self._start(scraper_input)
        jobs: list[JobPost] = []
        seen: set[str] = set()
        pages_loaded = 0

        for path in CATEGORY_PATHS:
            url = f"{BASE_URL}{path}"
            for _ in range(MAX_PAGES_PER_CATEGORY):
                try:
                    soup = self._get_soup(url)
                except (requests.RequestException, ValueError) as error:
                    self.warn(f"Could not read BrighterMonday {url}: {error}")
                    break
                pages_loaded += 1

                for article in soup.select("article"):
                    job = self._parse_card(article)
                    if job is None or job.job_url in seen:
                        continue
                    seen.add(job.job_url)
                    if not self._matches(job):
                        continue
                    if self.scraper_input.fetch_description:
                        self._add_details(job)
                    jobs.append(job)
                    if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                        break
                if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                    break
                url = next_page_url(soup, url)
                if url is None:
                    break
            if len(jobs) >= scraper_input.offset + scraper_input.results_wanted:
                break

        if pages_loaded == 0:
            self.fail("Could not read any BrighterMonday public job listings.")
        start = scraper_input.offset
        return jobs[start : start + scraper_input.results_wanted]

    def _parse_card(self, article: Tag) -> JobPost | None:
        title_node = article.select_one("h3")
        link_node = article.find("a", href=re.compile(r"/listings/"))
        if title_node is None or link_node is None:
            return None
        job_url = safe_job_url(BASE_URL, link_node.get("href"))
        title = title_node.get_text(" ", strip=True)
        if not job_url or not title:
            return None

        company_node = title_node.find_next("p")
        company = company_node.get_text(" ", strip=True) if company_node else None
        posted_node = article.find(string=re.compile(r"\bposted\b", re.I))
        date_posted = parse_posted_date(str(posted_node) if posted_node else None)
        summary_node = article.select_one("p.line-clamp-3")
        summary = summary_node.get_text(" ", strip=True) if summary_node else None

        footer = article.find(
            "div",
            class_=lambda value: bool(
                value and "flex-wrap" in value and "items-end" in value
            ),
        )
        values = (
            [node.get_text(" ", strip=True) for node in footer.select("span")]
            if footer
            else []
        )
        values = [value for value in values if value]
        location = values[0] if values else None
        job_type = next(
            (
                value
                for value in values
                if re.search(r"full|part|contract|intern", value, re.I)
            ),
            "",
        )
        salary = next(
            (value for value in values if re.search(r"\b(?:ksh|kes)\b", value, re.I)),
            "",
        )
        description = (
            format_description(str(summary_node), self.scraper_input)
            if summary_node
            else None
        )

        return JobPost(
            id=f"bm-{job_url.rsplit('/', 1)[-1]}",
            title=title,
            company=company,
            location=kenya_location(location),
            date_posted=date_posted,
            job_type=parse_job_type(f"{job_type} {title}"),
            is_remote=bool(
                re.search(
                    r"\bremote\b|work from home",
                    f"{location or ''} {summary or ''}",
                    re.I,
                )
            ),
            job_url=job_url,
            experience_range=extract_experience(summary or ""),
            **parse_salary(salary),
            description=description,
        )

    def _add_details(self, job: JobPost) -> None:
        try:
            soup = self._get_soup(job.job_url)
        except (requests.RequestException, ValueError) as error:
            self.warn(f"Could not read BrighterMonday job details: {error}")
            return

        text = get_page_text(soup)
        job.experience_range = extract_experience(text) or job.experience_range
        job.job_level = extract_experience_level(text)
        description_heading = soup.find(
            lambda node: (
                isinstance(node, Tag)
                and node.name in ("h2", "h3")
                and "job descriptions" in node.get_text(" ", strip=True).casefold()
            )
        )
        if description_heading:
            content = description_heading.find_next_sibling()
            if content:
                job.description = format_description(str(content), self.scraper_input)
