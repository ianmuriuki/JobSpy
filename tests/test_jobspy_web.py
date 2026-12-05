import csv
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from jobspy_web import (
    board_warnings,
    filtered_jobs,
    has_recent_board_date,
    is_eligible_job,
    verified_posting_time,
    verify_final_listing,
    verify_search_file,
)


class JobEligibilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)

    def test_keeps_verified_tech_role_within_exact_72_hour_window(self) -> None:
        job = {
            "title": "Software Engineer",
            "job_level": "",
            "verified_posted_at": (self.now - timedelta(hours=72)).isoformat(),
            "experience_range": "1-3 years",
        }

        self.assertTrue(is_eligible_job(job, self.now))
        job["verified_posted_at"] = (
            self.now - timedelta(hours=72, seconds=1)
        ).isoformat()
        self.assertFalse(is_eligible_job(job, self.now))

    @patch("jobspy_web.list_tracked_jobs")
    def test_saved_jobs_remain_available_after_the_freshness_window(
        self, list_jobs
    ) -> None:
        list_jobs.return_value = [
            {
                "published_at": (
                    datetime.now(timezone.utc) - timedelta(days=10)
                ).isoformat(),
                "saved": True,
                "deadline": None,
                "category": "software_it",
                "location": "Nairobi",
                "employment_type": "fulltime",
                "match_classification": "strong_match",
                "application_status": "Applied",
                "is_remote": False,
                "title": "Software Developer",
                "company": "Example Ltd",
                "description": "Build software.",
                "source": "fuzu",
            }
        ]

        self.assertEqual(len(filtered_jobs({"period": "72h"})), 0)
        self.assertEqual(len(filtered_jobs({"period": "72h", "saved": "true"})), 1)

    def test_keeps_technical_roles_regardless_of_seniority_or_experience(self) -> None:
        recent = (self.now - timedelta(hours=2)).isoformat()
        jobs = [
            {
                "title": "Three Nutrition Intern",
                "verified_posted_at": recent,
                "experience_range": "",
            },
            {
                "title": "Customer Support & System Training Specialist",
                "verified_posted_at": recent,
                "experience_range": "",
            },
            {
                "title": "Software Sales & Marketing Executive",
                "verified_posted_at": recent,
                "experience_range": "",
            },
            {
                "title": "Senior Support Engineer",
                "verified_posted_at": recent,
                "experience_range": "",
            },
            {
                "title": "IT Support Assistant",
                "verified_posted_at": recent,
                "experience_range": "4+ years",
            },
            {
                "title": "ICT Assistant",
                "verified_posted_at": recent,
                "experience_range": "at least 3 years",
            },
            {"title": "IT Support Assistant", "date_posted": "2026-12-04"},
        ]

        self.assertEqual(
            [is_eligible_job(job, self.now) for job in jobs],
            [True, True, True, True, True, True, True],
        )

    def test_rejects_future_posted_time(self) -> None:
        job = {
            "title": "IT Support Engineer",
            "verified_posted_at": (self.now + timedelta(seconds=1)).isoformat(),
            "experience_range": "",
        }
        self.assertFalse(is_eligible_job(job, self.now))

    def test_accepts_recent_board_date_when_page_timestamp_is_unavailable(self) -> None:
        job = {
            "title": "SYSTEM ADMINISTRATOR",
            "job_level": "",
            "date_posted": "2026-12-02",
            "experience_range": "3 years",
        }

        self.assertTrue(has_recent_board_date(job, self.now))
        self.assertTrue(is_eligible_job(job, self.now))
        job["date_posted"] = "2026-12-01"
        self.assertFalse(has_recent_board_date(job, self.now))
        self.assertFalse(is_eligible_job(job, self.now))
        job["date_posted"] = "2026-11-20"
        self.assertFalse(has_recent_board_date(job, self.now))
        self.assertFalse(is_eligible_job(job, self.now))

    def test_exact_stale_page_timestamp_cannot_be_overridden_by_recent_board_date(
        self,
    ) -> None:
        job = {
            "title": "Software Engineer",
            "verified_posted_at": (
                self.now - timedelta(hours=72, seconds=1)
            ).isoformat(),
            "date_posted": self.now.date().isoformat(),
        }

        self.assertFalse(is_eligible_job(job, self.now))


class FinalListingVerificationTests(unittest.TestCase):
    def test_accepts_timezone_aware_json_ld_posting_date(self) -> None:
        html = """
        <script type="application/ld+json">
        {"@type":"JobPosting","datePosted":"2026-12-04T10:00:00+03:00"}
        </script>
        """

        self.assertEqual(
            verified_posting_time(html),
            datetime(2026, 12, 4, 7, tzinfo=timezone.utc),
        )

    def test_rejects_date_only_json_ld_posting_date(self) -> None:
        html = """
        <script type="application/ld+json">
        {"@type":"JobPosting","datePosted":"2026-12-04"}
        </script>
        """

        self.assertIsNone(verified_posting_time(html))

    @patch("jobspy_web._get_public_page")
    def test_verifies_the_direct_application_page_not_board_date(
        self, get_page
    ) -> None:
        now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
        board = SimpleNamespace(
            url="https://www.fuzu.com/kenya/jobs/example",
            text='<a href="https://careers.example.com/job/1">Apply now</a>',
        )
        application = SimpleNamespace(
            url="https://careers.example.com/job/1",
            text=(
                '<script type="application/ld+json">'
                '{"@type":"JobPosting",'
                '"datePosted":"2026-12-04T10:00:00+03:00"}'
                "</script>"
            ),
        )
        get_page.side_effect = [board, application]

        verified, url, error = verify_final_listing(
            {
                "site": "fuzu",
                "job_url": "https://www.fuzu.com/kenya/jobs/example",
                "date_posted": "2026-12-04",
            },
            now,
        )

        self.assertEqual(verified, "2026-12-04T07:00:00+00:00")
        self.assertEqual(url, "https://careers.example.com/job/1")
        self.assertIsNone(error)
        self.assertEqual(get_page.call_count, 2)

    @patch("jobspy_web._get_public_page")
    def test_rejects_stale_final_page_even_when_board_date_is_today(
        self, get_page
    ) -> None:
        now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
        board = SimpleNamespace(
            url="https://www.fuzu.com/kenya/jobs/example",
            text='<a href="https://careers.example.com/job/1">Apply now</a>',
        )
        application = SimpleNamespace(
            url="https://careers.example.com/job/1",
            text=(
                '<script type="application/ld+json">'
                '{"@type":"JobPosting","datePosted":"2026-11-26T10:00:00Z"}'
                "</script>"
            ),
        )
        get_page.side_effect = [board, application]

        verified, url, error = verify_final_listing(
            {
                "site": "fuzu",
                "job_url": "https://www.fuzu.com/kenya/jobs/example",
                "date_posted": "2026-12-04",
            },
            now,
        )

        self.assertIsNone(verified)
        self.assertIsNone(url)
        self.assertEqual(error, "The final listing is outside the last 72 hours.")

    @patch("jobspy_web._get_public_page")
    def test_accepts_a_board_listing_when_apply_is_internal(self, get_page) -> None:
        now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
        listing = SimpleNamespace(
            url="https://www.brightermonday.co.ke/listings/software-engineer",
            text=(
                '<a href="/account/apply">Log In and Apply</a>'
                '<script type="application/ld+json">'
                '{"@type":"JobPosting",'
                '"datePosted":"2026-12-04T10:00:00+03:00"}'
                "</script>"
            ),
        )
        get_page.return_value = listing

        verified, url, error = verify_final_listing(
            {
                "site": "brighter_monday",
                "job_url": listing.url,
            },
            now,
        )

        self.assertEqual(verified, "2026-12-04T07:00:00+00:00")
        self.assertEqual(url, listing.url)
        self.assertIsNone(error)
        get_page.assert_called_once_with(listing.url)

    @patch("jobspy_web._get_public_page")
    def test_follows_external_careers_page_from_aggregator(self, get_page) -> None:
        now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
        listing = SimpleNamespace(
            url="https://www.myjobmag.co.ke/job/example",
            text='<a href="https://company.example/career">Company Careers page</a>',
        )
        application = SimpleNamespace(
            url="https://company.example/career",
            text=(
                '<script type="application/ld+json">'
                '{"@type":"JobPosting",'
                '"datePosted":"2026-12-04T10:00:00Z"}'
                "</script>"
            ),
        )
        get_page.side_effect = [listing, application]

        verified, url, error = verify_final_listing(
            {
                "site": "myjobmag",
                "job_url": listing.url,
            },
            now,
        )

        self.assertEqual(verified, "2026-12-04T10:00:00+00:00")
        self.assertEqual(url, application.url)
        self.assertIsNone(error)
        self.assertEqual(get_page.call_count, 2)

    @patch("jobspy_web.verify_final_listing")
    def test_persists_verified_application_url_and_timestamp(
        self, verify_listing
    ) -> None:
        verify_listing.side_effect = [
            ("2026-12-04T07:00:00+00:00", "https://careers.example.com/1", None),
            (None, None, "The final listing is outside the last 72 hours."),
        ]
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "results.csv"
            with path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(output, fieldnames=["title", "job_url"])
                writer.writeheader()
                writer.writerows(
                    [
                        {
                            "title": "Software Engineer",
                            "job_url": "https://example.com/1",
                        },
                        {
                            "title": "IT Support Engineer",
                            "job_url": "https://example.com/2",
                        },
                        {
                            "title": "Private Chef",
                            "job_url": "https://example.com/3",
                        },
                    ]
                )

            verified, excluded, examples = verify_search_file(path)

            with path.open(newline="", encoding="utf-8") as source:
                rows = list(csv.DictReader(source))

        self.assertEqual((verified, excluded), (1, 2))
        self.assertEqual(len(examples), 2)
        self.assertEqual(rows[0]["verified_posted_at"], "2026-12-04T07:00:00+00:00")
        self.assertEqual(
            rows[0]["final_application_url"], "https://careers.example.com/1"
        )
        self.assertEqual(
            rows[1]["verification_error"],
            "The final listing is outside the last 72 hours.",
        )
        self.assertEqual(
            rows[2]["verification_error"],
            "No supported job category matched.",
        )
        self.assertEqual(verify_listing.call_count, 2)

    @patch("jobspy_web.verify_final_listing")
    def test_keeps_recent_board_listing_without_page_timestamp(
        self, verify_listing
    ) -> None:
        verify_listing.return_value = (
            None,
            None,
            "The final listing has no timezone-aware JobPosting date.",
        )
        with TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "results.csv"
            with path.open("w", newline="", encoding="utf-8") as output:
                writer = csv.DictWriter(
                    output,
                    fieldnames=["title", "job_url", "date_posted"],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "title": "SYSTEM ADMINISTRATOR",
                        "job_url": "https://jobs.example.com/1",
                        "date_posted": datetime.now(timezone.utc).date().isoformat(),
                    }
                )

            accepted, excluded, examples = verify_search_file(path)

            with path.open(newline="", encoding="utf-8") as source:
                row = next(csv.DictReader(source))

        self.assertEqual((accepted, excluded), (1, 0))
        self.assertEqual(examples, [])
        self.assertEqual(row["posting_date_source"], "job_board")
        self.assertEqual(row["final_application_url"], "https://jobs.example.com/1")


class CliOutputTests(unittest.TestCase):
    def test_only_board_warnings_are_shown_as_search_warnings(self) -> None:
        stderr = (
            "WARNING: jobspy.fuzu: Could not read the listing page.\n"
            "UserWarning: Pandas requires a newer bottleneck version.\n"
            "saved 5 jobs to results.csv\n"
        )

        self.assertEqual(
            board_warnings(stderr),
            "WARNING: jobspy.fuzu: Could not read the listing page.",
        )

    def test_success_output_without_board_warnings_returns_empty_string(self) -> None:
        self.assertEqual(board_warnings("saved 5 jobs to results.csv\n"), "")


if __name__ == "__main__":
    unittest.main()
