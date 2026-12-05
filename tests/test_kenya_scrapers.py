import unittest
from datetime import date, datetime, timedelta, timezone

from bs4 import BeautifulSoup

from jobspy.brightermonday import BrighterMonday
from jobspy.fuzu import Fuzu
from jobspy.kenya import (
    extract_experience,
    matches_search,
    next_page_url,
    parse_job_type,
    parse_posted_date,
    parse_salary,
    within_posting_window,
)
from jobspy.model import CompensationInterval, JobPost, JobType, ScraperInput, Site
from jobspy.myjobmag import MyJobMag


class KenyaScraperTests(unittest.TestCase):
    def test_default_sites_exclude_kenyan_boards(self) -> None:
        defaults = ScraperInput().site_name

        self.assertNotIn(Site.BRIGHTER_MONDAY, defaults)
        self.assertNotIn(Site.FUZU, defaults)
        self.assertNotIn(Site.MYJOBMAG, defaults)

    def test_parses_dates_embedded_in_board_metadata(self) -> None:
        today = date(2026, 12, 3)

        self.assertEqual(
            parse_posted_date("Nov 26, 2026 Posted: Not specified", today),
            date(2026, 11, 26),
        )
        self.assertEqual(
            parse_posted_date("Posted: 2 Dec 2026", today),
            date(2026, 12, 2),
        )
        self.assertEqual(
            parse_posted_date("Posted 2 days ago", today), date(2026, 12, 1)
        )

    def test_does_not_infer_salary_period_from_an_amount(self) -> None:
        salary = parse_salary("KSh 50,000 - 70,000")

        self.assertEqual(salary["currency"], "KES")
        self.assertEqual(salary["min_amount"], 50000)
        self.assertEqual(salary["max_amount"], 70000)
        self.assertIsNone(salary["interval"])
        self.assertEqual(
            parse_salary("KES 50,000 per month")["interval"],
            CompensationInterval.MONTHLY,
        )

    def test_search_terms_support_or_clauses_and_experience_ranges(self) -> None:
        self.assertTrue(
            matches_search('"IT support" OR helpdesk', "IT Support Assistant")
        )
        self.assertTrue(
            matches_search('"IT support" OR helpdesk', "Helpdesk Technician")
        )
        self.assertFalse(matches_search('"IT support" OR helpdesk', "Data Analyst"))
        self.assertEqual(
            extract_experience("Requires 1-3 years of experience"), "1-3 years"
        )
        self.assertIsNone(extract_experience("Confidential 4 years ago"))

    def test_internship_filter_requires_an_internship_job_type(self) -> None:
        scraper = BrighterMonday()
        scraper._start(ScraperInput(job_type=JobType.INTERNSHIP))
        internship = JobPost(
            job_url="https://example.com/intern",
            title="ICT Intern",
            job_type=parse_job_type("Full-time ICT Intern"),
        )
        regular_role = JobPost(
            job_url="https://example.com/support",
            title="IT Support Assistant",
            job_type=[JobType.FULL_TIME],
        )

        self.assertEqual(internship.job_type, [JobType.INTERNSHIP])
        self.assertTrue(scraper._matches(internship))
        self.assertFalse(scraper._matches(regular_role))
        self.assertIsNone(parse_job_type("International Support Officer"))

    def test_pagination_uses_the_next_same_path_page(self) -> None:
        soup = BeautifulSoup(
            """
            <a href="/jobs/software-data?page=13">13</a>
            <a href="/jobs/software-data?page=2">2</a>
            <a href="https://other.example/jobs?page=2">2</a>
            """,
            "html.parser",
        )

        self.assertEqual(
            next_page_url(soup, "https://www.brightermonday.co.ke/jobs/software-data"),
            "https://www.brightermonday.co.ke/jobs/software-data?page=2",
        )

    def test_posting_window_excludes_dates_that_could_exceed_72_hours(self) -> None:
        today = datetime.now(timezone.utc).date()

        self.assertTrue(within_posting_window(today - timedelta(days=2), 72))
        self.assertFalse(within_posting_window(today - timedelta(days=3), 72))
        self.assertFalse(within_posting_window(today + timedelta(days=1), 72))

    def test_brighter_monday_card_fields(self) -> None:
        scraper = BrighterMonday()
        scraper._start(ScraperInput(fetch_description=True))
        article = BeautifulSoup(
            """
            <article>
              <a href="/listings/it-support-assistant-123"><h3>IT Support Assistant</h3></a>
              <p>Acme Kenya</p>
              <span>Posted 2 days ago</span>
              <p class="line-clamp-3">Requires 1-3 years experience.</p>
              <div class="flex flex-wrap items-end">
                <span>Nairobi</span><span>Full-time</span><span>KSh 50,000</span>
              </div>
            </article>
            """,
            "html.parser",
        ).article
        assert article is not None

        job = scraper._parse_card(article)
        assert job is not None
        self.assertEqual(job.title, "IT Support Assistant")
        self.assertEqual(job.company, "Acme Kenya")
        self.assertTrue(job.location is not None)
        assert job.location is not None
        self.assertEqual(job.location.display_location(), "Nairobi, Kenya")
        self.assertEqual(job.experience_range, "1-3 years")
        self.assertIsNone(job.interval)
        self.assertEqual(
            job.date_posted, datetime.now(timezone.utc).date() - timedelta(days=2)
        )

    def test_fuzu_listing_card_fields(self) -> None:
        scraper = Fuzu()
        scraper._start(ScraperInput())
        card = BeautifulSoup(
            """
            <div class="b2c-card">
              <a href="/kenya/jobs/it-support-assistant"><h2>IT Support Assistant</h2></a>
              <a href="/kenya/company/acme">Acme Kenya</a>
              <a href="/kenya/job/nairobi">Nairobi</a>
              <span>Posted: 2 Dec 2026</span>
              <span>Full-time</span>
            </div>
            """,
            "html.parser",
        ).div
        assert card is not None

        job = scraper._parse_card(card)
        assert job is not None
        self.assertEqual(job.company, "Acme Kenya")
        self.assertTrue(job.location is not None)
        assert job.location is not None
        self.assertEqual(job.location.display_location(), "Nairobi, Kenya")
        self.assertEqual(job.job_type, [JobType.FULL_TIME])
        self.assertEqual(job.date_posted, date(2026, 12, 2))
        self.assertEqual(parse_job_type("Data Internship"), [JobType.INTERNSHIP])

    def test_myjobmag_detail_fields_and_remote_classification(self) -> None:
        scraper = MyJobMag()
        scraper._start(ScraperInput(fetch_description=True))
        soup = BeautifulSoup(
            """
            <h1>IT Support Assistant at Acme Kenya</h1>
            <div class="read-date-sec">Nov 26, 2026 Posted: Not specified</div>
            <ul class="job-key-info">
              <li><span class="jkey-title">Location:</span> Nairobi</li>
              <li><span class="jkey-title">Experience:</span> 1 year</li>
              <li><span class="jkey-title">Job Type:</span> Full Time, Onsite</li>
            </ul>
            <ul><li class="job-description"><p>Provide IT support.</p></li></ul>
            """,
            "html.parser",
        )

        job = scraper._parse_details(
            soup,
            "https://www.myjobmag.co.ke/job/it-support-assistant",
            "IT Support Assistant at Acme Kenya",
        )

        self.assertEqual(job.title, "IT Support Assistant")
        self.assertEqual(job.company, "Acme Kenya")
        self.assertEqual(job.date_posted, date(2026, 11, 26))
        self.assertEqual(job.experience_range, "1 year")
        self.assertFalse(job.is_remote)
        self.assertIn("Provide IT support", job.description or "")


if __name__ == "__main__":
    unittest.main()
