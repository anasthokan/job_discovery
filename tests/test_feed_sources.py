import unittest

from jobscraper.feed_sources import (
    dover_jobs_url,
    jobs_from_dover,
    jobs_from_opentrain,
    jobs_from_techmap_xml,
    jobdatapool_job,
)
from jobscraper.locations import US_SCOPED_PLATFORMS, is_usa_job
from jobscraper.sources import BY_ID


class FeedSourceTests(unittest.TestCase):
    def test_catalog_includes_the_new_sources(self):
        for source_id in ("dover", "jobdatapool", "opentrain", "techmap"):
            self.assertIn(source_id, BY_ID)
        self.assertIn("JobDataPool", US_SCOPED_PLATFORMS)
        self.assertIn("OpenTrain", US_SCOPED_PLATFORMS)
        self.assertIn("Techmap", US_SCOPED_PLATFORMS)
        self.assertNotIn("Dover", US_SCOPED_PLATFORMS)

    def test_dover_keeps_a_us_office_and_drops_sample_jobs(self):
        payload = {
            "results": [
                {
                    "id": "83489951-bb51-406c-bdd8-3e79c43f35c3",
                    "title": "Business Development Representative",
                    "is_published": True,
                    "is_sample": False,
                    "workplace_type": "HYBRID",
                    "locations": [
                        {
                            "location_type": "HYBRID",
                            "is_primary": True,
                            "name": "New York City, NY",
                            "location_option": {
                                "display_name": "New York City, NY",
                                "location_type": "CITY",
                                "city": "New York City",
                                "state": "New York",
                                "country": "US",
                            },
                        }
                    ],
                },
                {
                    "id": "sample",
                    "title": "Sample Job",
                    "is_published": True,
                    "is_sample": True,
                    "locations": [],
                },
            ]
        }
        jobs = jobs_from_dover(payload, company="Rotabull", slug="rotabull")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["location"], "New York City, NY")
        self.assertEqual(jobs[0]["company"], "Rotabull")
        self.assertTrue(jobs[0]["url"].startswith("https://app.dover.com/apply/rotabull/"))
        self.assertTrue(is_usa_job("New York", jobs[0]["location"], allow_bare_remote=False))
        self.assertIn("/jobs?", dover_jobs_url("e41dcb87-b31b-45bf-ac5a-5de949a1446f"))

    def test_dover_international_remote_is_not_a_us_job(self):
        payload = {
            "results": [
                {
                    "id": "job-1",
                    "title": "Engineer",
                    "is_published": True,
                    "is_sample": False,
                    "workplace_type": "REMOTE",
                    "locations": [
                        {
                            "is_primary": True,
                            "name": "International",
                            "location_type": "REMOTE",
                            "location_option": {
                                "display_name": "International",
                                "location_type": "REGION",
                                "country": "US",
                            },
                        }
                    ],
                }
            ]
        }
        jobs = jobs_from_dover(payload, company="HABIT", slug="habit")
        self.assertEqual(jobs[0]["location"], "Remote (International)")
        self.assertFalse(is_usa_job("Remote", jobs[0]["location"], allow_bare_remote=False))

    def test_opentrain_keeps_us_and_drops_other_countries(self):
        payload = {
            "jobs": [
                {
                    "id": "us-1",
                    "title": "Audio Transcriptionist",
                    "company": "OpenTrain AI",
                    "url": "https://www.opentrain.ai/jobs/audio",
                    "remote": True,
                    "countries": ["US", "CA"],
                    "pay": "$15 per hour",
                    "datePosted": "2026-12-01T00:00:00Z",
                    "description": "Transcribe English audio.",
                    "categoryLabel": "Audio & Speech",
                },
                {
                    "id": "in-1",
                    "title": "Hindi Rater",
                    "url": "https://www.opentrain.ai/jobs/hindi",
                    "remote": True,
                    "countries": ["IN"],
                    "description": "Rate Hindi prompts.",
                },
            ]
        }
        jobs = jobs_from_opentrain(payload)
        self.assertEqual([job["id"] for job in jobs], ["opentrain-us-1"])
        self.assertEqual(jobs[0]["location"], "Remote, United States")
        self.assertIn("$15 per hour", jobs[0]["search_text"])
        self.assertTrue(is_usa_job("Remote", jobs[0]["location"], allow_bare_remote=True))

    def test_jobdatapool_filters_country_and_closed_rows(self):
        us = jobdatapool_job(
            {
                "id": "abc",
                "job_title": "Accounts Receivable Consultant",
                "company_name": "CDW",
                "job_location": "Vernon Hills, Illinois, United States",
                "country_code": "US",
                "url": "https://example.com/jobs/abc",
                "job_posted_date": "2026-11-30",
                "listing_closed": "false",
                "skills": "Collections",
            }
        )
        closed = jobdatapool_job(
            {
                "id": "closed",
                "job_title": "Closed Role",
                "company_name": "CDW",
                "country_code": "US",
                "url": "https://example.com/jobs/closed",
                "listing_closed": True,
            }
        )
        abroad = jobdatapool_job(
            {
                "id": "uk",
                "job_title": "London Role",
                "company_name": "Example",
                "job_location": "London, United Kingdom",
                "country_code": "GB",
                "url": "https://example.com/jobs/uk",
            }
        )
        self.assertIsNotNone(us)
        self.assertEqual(us["platform"], "JobDataPool")
        self.assertEqual(us["location"], "Vernon Hills, Illinois, United States")
        self.assertIsNone(closed)
        self.assertIsNone(abroad)

    def test_techmap_rss_keeps_us_items(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>Condition Monitoring Engineer</title>
            <link>https://example.com/ca</link>
            <pubDate>Sat, 15 Mar 2025 00:00:00 GMT</pubDate>
            <city>Kanata</city><state>ON</state><country>Canada</country>
            <company>Nanoprecise</company>
          </item>
          <item>
            <title>Backend Engineer</title>
            <link>https://example.com/us</link>
            <guid>job-22</guid>
            <pubDate>Sat, 15 Mar 2025 00:00:00 GMT</pubDate>
            <description>Build APIs in Python.</description>
            <city>Austin</city><state>TX</state><country>United States</country>
            <company>Example</company>
            <workPlace>Remote</workPlace>
            <skills>Python, SQL</skills>
          </item>
        </channel></rss>"""
        jobs = jobs_from_techmap_xml(xml)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["title"], "Backend Engineer")
        self.assertEqual(jobs[0]["company"], "Example")
        self.assertIn("Austin", jobs[0]["location"])
        self.assertIn("Remote", jobs[0]["location"])
        self.assertIn("Python", jobs[0]["skills"])


if __name__ == "__main__":
    unittest.main()
