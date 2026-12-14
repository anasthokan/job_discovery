import unittest

from api import filter_jobs, job_board_filters
from jobscraper.sources import CATALOG, list_job_boards, platform_filter_values


class JobBoardCatalogTests(unittest.TestCase):
    def test_dropdown_lists_every_source(self):
        boards = list_job_boards()
        ids = [row["id"] for row in boards]
        self.assertEqual(ids[0], "ezyjobs")
        self.assertEqual(
            ids[:6],
            ["ezyjobs", "linkedin", "indeed", "glassdoor", "ziprecruiter", "greenhouse"],
        )
        self.assertEqual(len(boards), len(CATALOG) + 1)
        for row in CATALOG:
            self.assertIn(row["id"], ids)
        self.assertEqual(len(ids), len(set(ids)))

    def test_search_matches_name_and_id(self):
        greenhouse = list_job_boards("green")
        self.assertEqual([row["id"] for row in greenhouse], ["greenhouse"])
        self.assertEqual(greenhouse[0]["platform"], "Greenhouse")
        self.assertEqual(list_job_boards("ZIP")[0]["name"], "ZipRecruiter")
        self.assertEqual(list_job_boards("ezyjobs platform")[0]["id"], "ezyjobs")
        self.assertEqual(list_job_boards("no-such-board"), [])

    def test_endpoint_returns_the_full_list_and_a_search(self):
        full = job_board_filters(q="")
        self.assertEqual(full["count"], len(CATALOG) + 1)
        self.assertEqual(full["query"], "")
        self.assertEqual(full["job_boards"][0]["name"], "ezyjobs Platform")
        found = job_board_filters(q="lever")
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["job_boards"][0]["platform"], "Lever")
        self.assertEqual(found["query"], "lever")

    def test_platform_query_accepts_ids_and_several_boards(self):
        self.assertIsNone(platform_filter_values(""))
        self.assertIsNone(platform_filter_values("All"))
        self.assertEqual(platform_filter_values("greenhouse"), ["Greenhouse"])
        self.assertEqual(
            platform_filter_values("Greenhouse, linkedin"),
            ["Greenhouse", "LinkedIn"],
        )
        self.assertEqual(platform_filter_values("ezyjobs"), ["ezyjobs Platform"])

    def test_jobs_filter_keeps_each_selected_board(self):
        jobs = [
            {"title": "A", "platform": "Greenhouse", "state": "California", "location": "San Francisco, CA", "daysAgo": 1},
            {"title": "B", "platform": "LinkedIn", "state": "California", "location": "San Francisco, CA", "daysAgo": 1},
            {"title": "C", "platform": "Indeed", "state": "California", "location": "San Francisco, CA", "daysAgo": 1},
        ]
        picked = filter_jobs(jobs, [], "All", "greenhouse,linkedin", 30)
        self.assertEqual([job["platform"] for job in picked], ["Greenhouse", "LinkedIn"])
        self.assertEqual(len(filter_jobs(jobs, [], "All", "All", 30)), 3)


if __name__ == "__main__":
    unittest.main()
