import unittest
from datetime import datetime

from jobscraper.job_sync import job_from_source_row


class JobSyncMapTests(unittest.TestCase):
    def test_maps_source_row_to_upsert_payload(self):
        job = job_from_source_row(
            {
                "source_id": "abc123",
                "public_id": "pub",
                "title": "Zone Business Consultant",
                "company": "Affinity Development Group",
                "skills": '["sales","crm"]',
                "state": "Michigan",
                "location": "Detroit, MI, US",
                "platform": "paylocity",
                "days_ago": 4,
                "url": "https://recruiting.paylocity.com/Recruiting/Jobs/Apply/1621179",
                "description": "Sell software.",
                "raw_description": "{}",
                "posted_at": datetime(2026, 6, 23, 21, 36, 23),
                "job_type": "fulltime",
                "work_model": "onsite",
                "experience_level": "unknown",
                "years_experience": None,
                "clearance_required": "unknown",
                "us_citizen_required": "no",
                "salary_min": 80000,
                "salary_max": 100000,
            }
        )
        self.assertIsNotNone(job)
        self.assertEqual(job["id"], "abc123")
        self.assertEqual(job["skills"], ["sales", "crm"])
        self.assertEqual(job["posted_at"], "2026-06-23 21:36:23")
        self.assertEqual(job["salaryMin"], 80000)
        self.assertEqual(job["platform"], "paylocity")

    def test_skips_rows_missing_company_or_url(self):
        self.assertIsNone(
            job_from_source_row(
                {
                    "source_id": "abc123",
                    "title": "Engineer",
                    "company": "",
                    "url": "https://example.com/job",
                }
            )
        )
        self.assertIsNone(
            job_from_source_row(
                {
                    "source_id": "abc123",
                    "title": "Engineer",
                    "company": "Acme",
                    "url": "",
                }
            )
        )

    def test_falls_back_to_public_id(self):
        job = job_from_source_row(
            {
                "source_id": "",
                "public_id": "pub-1",
                "title": "Engineer",
                "company": "Acme",
                "url": "https://example.com/job",
                "skills": [],
            }
        )
        self.assertEqual(job["id"], "pub-1")
