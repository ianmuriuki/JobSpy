import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from jobspy.matching import (
    CATEGORY_QUERIES,
    build_category_query,
    classify_job,
    is_discovery_relevant,
)
from jobspy.tracking import (
    dashboard_stats,
    list_jobs,
    refresh_job_matches,
    update_job,
    upsert_jobs,
)


class JobMatchingTests(unittest.TestCase):
    def test_category_rules_cover_the_configured_work_types(self) -> None:
        examples = {
            "Software Developer": "software_it",
            "Computer Repair Technician": "technical_support",
            "WiFi Installation Technician": "networking",
            "Field Enumerator": "field_data",
            "Data Entry Clerk": "data_entry",
            "Office Assistant": "administration",
            "Call Centre Agent": "customer_service",
            "Sales Representative": "sales_retail",
            "Operations Associate": "operations",
            "Warehouse Assistant": "logistics",
            "Delivery Rider": "delivery",
            "Freelance Writer": "freelance_remote",
            "Graduate Trainee": "internships",
            "General Worker": "entry_level",
        }

        for title, expected in examples.items():
            with self.subTest(title=title):
                self.assertEqual(classify_job({"title": title})["category"], expected)

    def test_description_skills_drive_match_and_classification(self) -> None:
        strong = classify_job(
            {
                "title": "Application Developer",
                "description": (
                    "Build web applications, APIs, backend services and SQL databases."
                ),
            }
        )
        title_only = classify_job({"title": "Software Developer", "description": ""})
        title_with_generic_description = classify_job(
            {
                "title": "Software Developer",
                "description": "Work schedule is 40 hours per week.",
            }
        )
        learnable = classify_job(
            {
                "title": "Warehouse Assistant",
                "description": "Training provided; help with inventory and packing.",
            }
        )

        self.assertEqual(strong["match_classification"], "strong_match")
        self.assertIn("software_and_apis", strong["matched_skills"])
        self.assertEqual(title_only["match_classification"], "reasonable_match")
        self.assertEqual(
            title_with_generic_description["match_classification"], "reasonable_match"
        )
        self.assertEqual(learnable["match_classification"], "learnable")

    def test_generic_application_mentions_do_not_create_it_matches(self) -> None:
        result = classify_job(
            {
                "title": "Talent Acquisition Coordinator",
                "description": (
                    "Review candidate applications and coordinate interviews."
                ),
            }
        )

        self.assertNotEqual(result["category"], "software_it")
        self.assertNotIn("software_and_apis", result["matched_skills"])

    def test_description_category_matching_ignores_boilerplate_terms(self) -> None:
        evaluator = {
            "title": "Evaluator – Qualitative",
            "description": (
                "Design survey methods and data collection tools. Analyse findings "
                "and present reports. Python experience is an advantage."
            ),
        }
        unrelated = {
            "title": "Talent Acquisition Coordinator",
            "description": (
                "Review candidate applications and coordinate interviews. "
                "Contact us about our courier services."
            ),
        }

        self.assertEqual(classify_job(evaluator)["category"], "field_data")
        self.assertTrue(is_discovery_relevant(evaluator))
        self.assertFalse(is_discovery_relevant(unrelated))

    def test_mandatory_qualification_and_expired_deadline_are_not_suitable(
        self,
    ) -> None:
        qualified = classify_job(
            {
                "title": "Data Entry Clerk",
                "description": "A bachelor's degree is required; data entry is useful.",
            }
        )
        preferred = classify_job(
            {
                "title": "Data Entry Clerk",
                "description": (
                    "A bachelor's degree is preferred; two years of experience "
                    "required. Data entry skills are useful."
                ),
            }
        )
        expired = classify_job(
            {
                "title": "Data Entry Clerk",
                "description": "Apply before 01/01/2020. Data entry experience preferred.",
            }
        )

        self.assertEqual(qualified["match_classification"], "not_suitable")
        self.assertNotEqual(preferred["match_classification"], "not_suitable")
        self.assertEqual(expired["deadline"], "2020-01-01")
        self.assertTrue(expired["deadline_expired"])

    def test_category_query_covers_selected_categories_and_extra_keywords(self) -> None:
        query = build_category_query(
            ["field_data", "customer_service", "technical_support"], "Kisumu Python"
        )
        all_categories_query = build_category_query(
            list(CATEGORY_QUERIES), "remote applicants based in Kenya"
        )

        self.assertIn('"field agent"', query)
        self.assertIn('"customer service"', query)
        self.assertIn("helpdesk", query)
        self.assertIn("Kisumu Python", query)
        self.assertLessEqual(len(query), 1000)
        self.assertIn("remote applicants based in Kenya", all_categories_query)
        self.assertLessEqual(len(all_categories_query), 1000)
        self.assertEqual(len(CATEGORY_QUERIES), 14)

    def test_false_remote_value_is_not_treated_as_truthy(self) -> None:
        result = classify_job(
            {
                "title": "Software Developer",
                "description": "Build APIs and web applications.",
                "is_remote": "False",
            }
        )

        self.assertFalse(result["is_remote"])


class JobTrackingTests(unittest.TestCase):
    def test_deduplicates_sources_and_preserves_tracking_state_and_dates(self) -> None:
        first_seen = "2026-12-04T10:00:00+00:00"
        checked_again = "2026-12-04T11:00:00+00:00"
        base_job = {
            "job_url": "https://fuzu.com/jobs/example?utm_source=search",
            "site": "fuzu",
            "title": "Customer Support Agent",
            "company": "Example Ltd",
            "location": "Nairobi, Kenya",
            "date_posted": "2026-12-04",
            "verified_posted_at": datetime.now(timezone.utc).isoformat(),
            "publication_verified": "true",
            "posting_date_source": "application_page",
            "final_application_url": "https://example.com/careers/support",
            "category": "customer_service",
            "category_label": "Customer service & call centre",
            "match_score": 80,
            "match_classification": "strong_match",
            "match_explanation": "Description aligns with customer communication.",
        }
        duplicate = {
            **base_job,
            "job_url": "https://linkedin.com/jobs/view/123",
            "site": "linkedin",
        }

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            with patch("jobspy.tracking._now", side_effect=[first_seen, checked_again]):
                self.assertEqual(upsert_jobs([base_job], path), (1, 0))
                initial = list_jobs(path)[0]
                update_job(
                    initial["job_key"],
                    application_status="Applied",
                    saved=True,
                    path=path,
                )
                self.assertEqual(upsert_jobs([duplicate], path), (0, 1))

            job = list_jobs(path)[0]
            stats = dashboard_stats(path)
            visible_count = len(list_jobs(path))

        self.assertEqual(visible_count, 1)
        self.assertEqual(job["first_discovered_at"], first_seen)
        self.assertEqual(job["last_checked_at"], checked_again)
        self.assertEqual(job["application_status"], "Applied")
        self.assertTrue(job["saved"])
        self.assertEqual(job["sources"], ["fuzu", "linkedin"])
        self.assertEqual(job["original_url"], base_job["job_url"])
        self.assertEqual(job["application_url"], base_job["final_application_url"])
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["saved"], 1)

    def test_unverified_publication_is_tracked_but_hidden_from_fresh_jobs(self) -> None:
        job = {
            "job_url": "https://example.com/jobs/undated",
            "site": "fuzu",
            "title": "Office Assistant",
            "publication_verified": "false",
            "posting_date_source": "unverified",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            upsert_jobs([job], path)

            visible = list_jobs(path)
            stats = dashboard_stats(path)

        self.assertEqual(visible, [])
        self.assertEqual(stats["unverified"], 1)

    def test_refreshing_matches_preserves_application_tracking(self) -> None:
        job = {
            "job_url": "https://example.com/jobs/talent",
            "site": "myjobmag",
            "title": "Talent Acquisition Coordinator",
            "company": "Example Ltd",
            "location": "Nairobi, Kenya",
            "date_posted": "2026-12-04",
            "verified_posted_at": datetime.now(timezone.utc).isoformat(),
            "publication_verified": "true",
            "description": ("Review candidate applications and coordinate interviews."),
            "category": "software_it",
            "category_label": "Software & IT",
            "match_score": 90,
            "match_classification": "strong_match",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "jobs.sqlite3"
            upsert_jobs([job], path)
            tracked = list_jobs(path)[0]
            update_job(
                tracked["job_key"],
                application_status="Applied",
                saved=True,
                path=path,
            )

            self.assertEqual(refresh_job_matches(path), 1)
            refreshed = list_jobs(path)[0]

        self.assertNotEqual(refreshed["category"], "software_it")
        self.assertEqual(refreshed["application_status"], "Applied")
        self.assertTrue(refreshed["saved"])


if __name__ == "__main__":
    unittest.main()
