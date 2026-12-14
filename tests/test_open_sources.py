import unittest

from jobscraper.locations import is_usa_job
from jobscraper.open_sources import (
    dailyremote_page_url,
    fourdayweek_jobs_url,
    hirehive_jobs_url,
    jobs_from_dailyremote,
    jobs_from_fourdayweek,
    jobs_from_hirehive,
    jobs_from_jobvite_xml,
    jobs_from_manatal,
    jobs_from_paylocity,
    jobs_from_startup_rss,
    jobs_from_zoho,
    jobvite_feed_url,
    manatal_jobs_url,
    paylocity_job_url,
)
from jobscraper.sources import BY_ID


DAILY_HTML = """
<article class="lst-card js-card" data-id="6033802" data-company-name="Acera">
  <a href="/remote-job/de-fi-trader-6033802">DeFi Trader</a>
  <span>Full Time</span>
  <span class="lst-card__posted" data-posted="5 Days Ago"></span>
  <span class="lst-pill"><span>United States</span></span>
  <span class="lst-pill"><span>$44K – $56K</span></span>
  <p class="lst-card__summary">Trade on-chain markets.</p>
  <a class="lst-tag ">trading</a>
</article>
<article class="lst-card js-card" data-id="2" data-company-name="Hills">
  <a href="/remote-job/analyst-2">Junior Analyst</a>
  <span class="lst-pill"><span>Worldwide</span></span>
</article>
"""

STARTUP_RSS = """<?xml version="1.0"?>
<rss version="2.0"><channel>
  <item>
    <title>Associate Customer Experience Manager at Dexcom</title>
    <link>https://startup.jobs/associate-customer-experience-manager-dexcom-11036997?utm_source=rss</link>
    <guid>https://startup.jobs/associate-customer-experience-manager-dexcom-11036997</guid>
    <pubDate>Sun, 13 Dec 2026 00:00:00 +0000</pubDate>
    <description>Build Voice of the Customer programs.

Remote, U.S. · $85,170 – $110,220 per year</description>
    <category>Management</category>
  </item>
  <item>
    <title>Backend Engineer at Logz.io</title>
    <link>https://startup.jobs/backend-1</link>
    <guid>https://startup.jobs/backend-1</guid>
    <description>Build services.

Remote, Bulgaria</description>
  </item>
</channel></rss>
"""

JOBVITE_XML = """<?xml version="1.0"?>
<result>
  <job>
    <id>ogO4zfwr</id>
    <title>Project Manager</title>
    <category>Professional Services</category>
    <jobtype>Full-Time</jobtype>
    <location>Lakewood, CO, United States</location>
    <date>7/21/2026</date>
    <detail-url><![CDATA[http://app.jobvite.com/CompanyJobs/Job.aspx?c=qKr9VfwZ&j=ogO4zfwr]]></detail-url>
    <description>&lt;p&gt;Own the recording workflow.&lt;/p&gt;</description>
  </job>
  <job>
    <id>noTitle</id>
    <location>Nowhere</location>
  </job>
  <job>
    <id>au</id>
    <title>Architect</title>
    <location>Sydney, Australia</location>
    <detail-url>http://app.jobvite.com/CompanyJobs/Job.aspx?j=au</detail-url>
  </job>
</result>
"""

PAYLOCITY_HTML = """
<script>
window.pageData = {"Jobs":[
  {"JobId":4704225,"JobTitle":"Director, Product Line Management","LocationName":"Plano, TX","IsInternal":false,"IsRemote":false,"PublishedDate":"2026-12-02T15:48:41-06:00","HiringDepartment":"Product","JobLocation":{"City":"Plano","State":"TX","Country":"USA"}},
  {"JobId":9,"JobTitle":"Layout Designer","LocationName":"Hanoi","IsInternal":false,"JobLocation":{"City":"Hanoi","Country":"VNM"}},
  {"JobId":9,"JobTitle":"Layout Designer duplicate","LocationName":"Hanoi","JobLocation":{"Country":"VNM"}}
]};
</script>
"""


class OpenSourceTests(unittest.TestCase):
    def test_catalog_includes_the_new_sources(self):
        for source_id in (
            "fourdayweek",
            "startupjobs",
            "dailyremote",
            "manatal",
            "hirehive",
            "jobvite",
            "paylocity",
            "zoho",
        ):
            self.assertIn(source_id, BY_ID)

    def test_public_urls(self):
        self.assertIn("country=United+States", fourdayweek_jobs_url(1))
        self.assertIn("q=nurse", fourdayweek_jobs_url(2, "nurse"))
        self.assertEqual(dailyremote_page_url(2), "https://dailyremote.com/remote-jobs?page=2")
        self.assertIn("country__icontains=United+States", manatal_jobs_url("manatal-76", 1))
        self.assertIn("countries=US", hirehive_jobs_url("redo", 1))
        self.assertEqual(
            jobvite_feed_url("qKr9VfwZ"),
            "https://app.jobvite.com/CompanyJobs/Xml.aspx?c=qKr9VfwZ",
        )
        self.assertTrue(
            paylocity_job_url("recruiting.paylocity.com", "Zhone-Technologies-Inc", 4704225).endswith(
                "/Recruiting/Jobs/Details/4704225/Zhone-Technologies-Inc"
            )
        )

    def test_fourdayweek_maps_us_pay_in_cents(self):
        jobs = jobs_from_fourdayweek(
            {
                "data": [
                    {
                        "id": "job-1",
                        "title": "Stress Supervisor",
                        "url": "https://4dayweek.io/job/stress-supervisor",
                        "work_arrangement": "onsite",
                        "salary_min": 8000000,
                        "salary_max": 12000000,
                        "salary_period": "year",
                        "locations": [
                            {"city": "Poway", "state": "California", "country": "United States", "is_primary": True}
                        ],
                        "skills": [{"name": "Structural Analysis"}],
                        "company": {"name": "General Atomics"},
                        "posted_at": "2026-12-12T13:02:54Z",
                        "description": "Review airframe stress.",
                    }
                ]
            }
        )
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["platform"], "4 Day Week")
        self.assertEqual(jobs[0]["company"], "General Atomics")
        self.assertEqual(jobs[0]["location"], "Poway, California, United States")
        self.assertEqual(jobs[0]["raw"]["salaryMin"], 80000)
        self.assertEqual(jobs[0]["raw"]["salaryMax"], 120000)
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))

    def test_startup_jobs_split_company_and_keep_us_remote(self):
        jobs = jobs_from_startup_rss(STARTUP_RSS)
        self.assertEqual(jobs[0]["company"], "Dexcom")
        self.assertEqual(jobs[0]["title"], "Associate Customer Experience Manager")
        self.assertEqual(jobs[0]["location"], "Remote, United States")
        self.assertNotIn("utm_source", jobs[0]["url"])
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))
        self.assertFalse(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))

    def test_dailyremote_reads_cards(self):
        jobs = jobs_from_dailyremote(DAILY_HTML)
        self.assertEqual(len(jobs), 2)
        us = jobs[0]
        self.assertEqual(us["company"], "Acera")
        self.assertEqual(us["location"], "Remote, United States")
        self.assertIn("$44K", us["search_text"])
        self.assertTrue(us["url"].startswith("https://dailyremote.com/remote-job/"))
        self.assertTrue(is_usa_job("", us["location"], allow_bare_remote=False))
        self.assertFalse(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))

    def test_manatal_and_hirehive_keep_us_locations(self):
        manatal = jobs_from_manatal(
            {
                "items": [
                    {
                        "id": "324a6547-405f-4fff-af4e-79db3e0dfee2",
                        "status": "published",
                        "visibility": "public",
                        "currency": "USD",
                        "is_hide_salary": False,
                        "minimum_salary": "90000.00",
                        "maximum_salary": "120000.00",
                        "payment_frequency": "year",
                        "location": {"city": "New York", "state": "New York", "country": "United States"},
                        "translations": [
                            {"language_code": "en", "name": "Systems Engineer", "description": "<p>Run the cloud.</p>"}
                        ],
                    }
                ]
            },
            slug="manatal-76",
            company="Manatal",
        )
        self.assertEqual(manatal[0]["location"], "New York, New York, United States")
        self.assertIn("manatal-76.careers-page.com/jobs/", manatal[0]["url"])
        self.assertTrue(is_usa_job("", manatal[0]["location"], allow_bare_remote=False))

        hirehive = jobs_from_hirehive(
            {
                "items": [
                    {
                        "id": "job_nkspT2",
                        "title": "Brand Designer",
                        "location": "Draper, UT",
                        "state_code": "UT",
                        "country": {"name": "United States", "code": "US"},
                        "hosted_url": "https://redo.hirehive.com/brand-designer-draper-ut-nkspT2",
                        "description": {"text": "Own the brand."},
                        "type": {"name": "Full Time"},
                        "category": {"name": "Design"},
                        "published_date": "2026-11-03T02:32:06.973Z",
                    }
                ]
            },
            slug="redo",
            company="Redo",
        )
        self.assertEqual(hirehive[0]["company"], "Redo")
        self.assertIn("United States", hirehive[0]["location"])
        self.assertIn("Draper", hirehive[0]["location"])
        self.assertTrue(is_usa_job("", hirehive[0]["location"], allow_bare_remote=False))

    def test_jobvite_upgrades_https_and_parses_the_date(self):
        jobs = jobs_from_jobvite_xml(JOBVITE_XML, company_id="qKr9VfwZ", company="Nutanix")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["company"], "Nutanix")
        self.assertTrue(jobs[0]["url"].startswith("https://app.jobvite.com/"))
        self.assertEqual(jobs[0]["posted_at"], "2026-07-21")
        self.assertIn("recording workflow", jobs[0]["search_text"])
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))
        self.assertFalse(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))

    def test_paylocity_reads_page_data_and_dedupes(self):
        jobs = jobs_from_paylocity(
            PAYLOCITY_HTML,
            host="recruiting.paylocity.com",
            slug="Zhone-Technologies-Inc",
            company="Zhone Technologies",
        )
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0]["location"], "Plano, TX, United States")
        self.assertIn("/Recruiting/Jobs/Details/4704225/", jobs[0]["url"])
        self.assertTrue(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))
        self.assertFalse(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))

    def test_zoho_reads_the_public_list(self):
        jobs = jobs_from_zoho(
            {
                "data": [
                    {
                        "id": "193",
                        "Posting_Title": "Technical Support Engineers",
                        "Job_Type": "Full time",
                        "Country1": "India",
                        "City": "Chennai",
                        "$url": "https://careers.zohocorp.com/jobs/Careers/193/Technical-Support-Engineers",
                        "Publish": True,
                        "Job_Description": "Answer customer calls.",
                    },
                    {
                        "id": "44",
                        "Posting_Title": "Recruiter",
                        "City": "Austin",
                        "Country1": "United States",
                        "Remote_Job": "Yes",
                        "Publish": True,
                        "$url": "https://example.zohorecruit.com/jobs/Careers/44/Recruiter",
                    },
                ]
            },
            host="careers.zohocorp.com",
            company="Zoho",
        )
        self.assertEqual(jobs[0]["platform"], "Zoho Recruit")
        self.assertFalse(is_usa_job("", jobs[0]["location"], allow_bare_remote=False))
        self.assertIn("United States", jobs[1]["location"])
        self.assertIn("Remote", jobs[1]["location"])
        self.assertTrue(is_usa_job("", jobs[1]["location"], allow_bare_remote=False))


if __name__ == "__main__":
    unittest.main()
