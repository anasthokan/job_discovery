import unittest

from jobscraper.ats_boards import (
    ATS_USER_AGENT,
    gem_jobs_url,
    homerun_feed_url,
    join_company_from_html,
    join_jobs_body,
    jobs_from_gem,
    jobs_from_homerun_xml,
    jobs_from_join,
    jobs_from_rippling,
    rippling_jobs_url,
)
from jobscraper.agent_reach import (
    bamboohr_description,
    bamboohr_detail_url,
    rippling_description_from_html,
    workday_description,
    workday_detail_url,
)
from jobscraper.locations import is_usa_job
from jobscraper.sources import BY_ID


HOMERUN_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title type="text">Thoughtly</title>
  <entry>
    <title type="text">Senior Software Engineer, Product</title>
    <link rel="alternate" type="text/html" href="https://thoughtly.homerun.co/senior-software-engineer-product" />
    <id>job_thoughtly_1</id>
    <description type="html">&lt;p&gt;Build agentic AI products in New York.&lt;/p&gt;</description>
    <department><name>Engineering</name></department>
    <location><name>New York</name></location>
    <type><name>Full-time</name></type>
    <updated>2026-12-01 09:00:00</updated>
  </entry>
  <entry>
    <title type="text">Office Manager</title>
    <link rel="alternate" type="text/html" href="https://thoughtly.homerun.co/office-manager" />
    <id>job_thoughtly_nl</id>
    <location><name>Amsterdam</name></location>
  </entry>
</feed>
"""


class AtsBoardTests(unittest.TestCase):
    def test_catalog_includes_the_new_sources(self):
        for source_id in ("homerun", "rippling", "gem", "join", "workday"):
            self.assertIn(source_id, BY_ID)

    def test_public_urls_use_the_working_feeds(self):
        self.assertEqual(homerun_feed_url("thoughtly"), "https://feed.homerun.co/thoughtly")
        self.assertIn("/api/v2/board/rippling/jobs?", rippling_jobs_url("rippling"))
        self.assertIn("groupJobsByLocation=true", rippling_jobs_url("rippling"))
        self.assertEqual(gem_jobs_url("groq"), "https://api.gem.com/job_board/v0/groq/job_posts/")
        self.assertIn('"companyId": 120089', join_jobs_body(120089, 1))
        self.assertNotIn("scrapy", ATS_USER_AGENT.lower())

    def test_homerun_reads_the_atom_feed(self):
        jobs = jobs_from_homerun_xml(HOMERUN_XML, slug="thoughtly", company="Thoughtly")
        self.assertEqual(len(jobs), 2)
        us = jobs[0]
        self.assertEqual(us["platform"], "Homerun")
        self.assertEqual(us["location"], "New York")
        self.assertIn("Engineering", us["skills"])
        self.assertTrue(us["url"].startswith("https://thoughtly.homerun.co/"))
        self.assertTrue(is_usa_job("New York", us["location"], allow_bare_remote=False))
        self.assertFalse(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))

    def test_rippling_keeps_us_offices_and_dedupes_ids(self):
        payload = {
            "items": [
                {
                    "id": "84d388b6-7656-434c-8862-0312eb6b97ac",
                    "name": "Business Operations Manager",
                    "url": "https://ats.rippling.com/rippling/jobs/84d388b6-7656-434c-8862-0312eb6b97ac",
                    "department": {"name": "Bizops"},
                    "locations": [
                        {
                            "name": "San Francisco, CA",
                            "country": "United States",
                            "countryCode": "US",
                            "workplaceType": "ON_SITE",
                        },
                        {
                            "name": "Toronto",
                            "country": "Canada",
                            "countryCode": "CA",
                            "workplaceType": "ON_SITE",
                        },
                    ],
                },
                {
                    "id": "84d388b6-7656-434c-8862-0312eb6b97ac",
                    "name": "Business Operations Manager",
                    "url": "https://ats.rippling.com/rippling/jobs/84d388b6-7656-434c-8862-0312eb6b97ac",
                    "locations": [{"name": "New York, NY", "countryCode": "US"}],
                },
            ]
        }
        jobs = jobs_from_rippling(payload, slug="rippling", company="Rippling")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "Rippling")
        self.assertIn("San Francisco", jobs[0]["location"])
        self.assertNotIn("Toronto", jobs[0]["location"])
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))

    def test_rippling_page_keeps_the_role_description(self):
        page = (
            '<html><script id="__NEXT_DATA__" type="application/json">'
            '{"props":{"pageProps":{"apiData":{"jobPost":{"description":{'
            '"role":"<p>Read studies and write the report for the referring physician. '
            'The role is remote and covers weekday shifts across the imaging schedule.</p>",'
            '"company":"<p>SimonMed Imaging is a radiology practice with clinics in several states.</p>"'
            "}}}}}}</script></html>"
        )
        text = rippling_description_from_html(page)
        self.assertIn("Read studies and write the report", text)
        self.assertIn("SimonMed Imaging is a radiology practice", text)
        self.assertNotIn("<p>", text)

    def test_workday_detail_url_points_at_the_job_json(self):
        url = (
            "https://intel.wd1.myworkdayjobs.com/External/job/US-Oregon-Hillsboro/"
            "XMLNAME-3DIC-Defect-Metrology_JR0289571-1"
        )
        self.assertEqual(
            workday_detail_url(url),
            "https://intel.wd1.myworkdayjobs.com/wday/cxs/intel/External/job/"
            "US-Oregon-Hillsboro/XMLNAME-3DIC-Defect-Metrology_JR0289571-1",
        )
        text = workday_description(
            {
                "jobPostingInfo": {
                    "jobDescription": (
                        "<p>Diagnose defects across the 3DIC process and write the yield report "
                        "for the Hillsboro metrology team. The role covers weekday production support.</p>"
                    )
                }
            }
        )
        self.assertIn("Diagnose defects across the 3DIC process", text)
        self.assertNotIn("<p>", text)

    def test_bamboohr_detail_keeps_the_opening_description(self):
        self.assertEqual(
            bamboohr_detail_url("https://flyio.bamboohr.com/careers/60"),
            "https://flyio.bamboohr.com/careers/60/detail",
        )
        text = bamboohr_description(
            {
                "result": {
                    "jobOpening": {
                        "description": (
                            "<p>Support the CEO across scheduling, travel, and the operating cadence. "
                            "The assistant keeps the leadership week organized and follows through on open items.</p>"
                        )
                    }
                }
            }
        )
        self.assertIn("Support the CEO across scheduling", text)
        self.assertNotIn("<p>", text)

    def test_gem_maps_remote_us_roles(self):
        jobs = jobs_from_gem(
            [
                {
                    "id": "job-1",
                    "title": "Principal Mojo Libraries Engineer",
                    "absolute_url": "https://jobs.gem.com/modular/4606150005",
                    "location": {"name": "United States - Remote"},
                    "offices": [{"name": "United States / Canada", "location": {"name": "United States - Remote"}}],
                    "departments": [{"name": "Mojo"}],
                    "employment_type": "full_time",
                    "location_type": "remote",
                    "first_published_at": "2025-09-05T22:59:09.000Z",
                    "content_plain": "Build Mojo libraries.",
                    "content": "<p>Build Mojo libraries.</p>",
                }
            ],
            slug="modular",
            company="Modular",
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "Gem")
        self.assertIn("United States", jobs[0]["location"])
        self.assertIn("Remote", jobs[0]["location"])
        self.assertNotIn("Canada", jobs[0]["location"])
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))

    def test_join_reads_company_id_and_graphql_jobs(self):
        html = (
            '<meta property="og:title" content="Jobs at Allocator One Group | JOIN">'
            '{"company":{"id":120089,"name":"Allocator One Group"}}'
            '<a href="/companies/allocator">'
        )
        company = join_company_from_html(html, slug="allocator")
        self.assertEqual(company["id"], 120089)
        self.assertEqual(company["name"], "Allocator One Group")
        payload = {
            "data": {
                "publicJobs": {
                    "items": [
                        {
                            "id": 11,
                            "idParam": "11-tax-manager",
                            "title": "Tax Manager",
                            "createdAt": "2026-12-01T00:00:00Z",
                            "closedAt": None,
                            "status": "ONLINE",
                            "descriptionHtml": "<p>Own tax operations in New York.</p>",
                            "workplaceType": "HYBRID",
                            "city": {"cityName": "New York", "countryName": "United States"},
                            "country": {"name": "United States"},
                        },
                        {
                            "id": 12,
                            "idParam": "12-closed",
                            "title": "Closed Role",
                            "status": "OFFLINE",
                            "city": {"cityName": "New York", "countryName": "United States"},
                        },
                    ],
                    "pageInfo": {"page": 1, "pageCount": 1, "rowCount": 1},
                }
            }
        }
        jobs = jobs_from_join(payload, slug="allocator", company="Allocator One Group")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "Join.com")
        self.assertEqual(jobs[0]["location"], "New York, United States")
        self.assertTrue(jobs[0]["url"].endswith("/companies/allocator/11-tax-manager"))
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))


if __name__ == "__main__":
    unittest.main()
