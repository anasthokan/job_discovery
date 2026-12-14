import unittest
from unittest.mock import patch

from api import filter_jobs, filters, job_board_filters
from jobscraper.db import _collect_listing_filters
from jobscraper.sources import CATALOG, list_job_boards, platform_filter_values, saved_job_boards

SAVED_FILTERS = {
    "states": ["Texas", "remote", "California", "unknown", ""],
    "platforms": ["Greenhouse", "LinkedIn", "Seed"],
    "work_models": ["remote", "onsite", "unknown", "hybrid"],
    "job_types": ["internship", "full-time"],
    "experience_levels": ["Senior Level", "Intern/New Grad"],
    "h1b_sponsorship": ["no", "yes", "unknown"],
    "e_verified": ["false", "true", "unknown"],
    "clearance_required": ["yes"],
    "us_citizen_required": ["no"],
    "years_min": 1,
    "years_max": 8,
}

EMPTY_FILTERS = {
    "states": [],
    "platforms": [],
    "work_models": [],
    "job_types": [],
    "experience_levels": [],
    "h1b_sponsorship": [],
    "e_verified": [],
    "clearance_required": [],
    "us_citizen_required": [],
    "years_min": None,
    "years_max": None,
}


class ListingFilterCollectTests(unittest.TestCase):
    def test_one_pass_keeps_every_saved_column(self):
        found = _collect_listing_filters(
            [
                {
                    "state": "South Dakota",
                    "platform": "JobDataPool",
                    "work_model": "onsite",
                    "job_type": "fulltime",
                    "experience_level": "Senior Level",
                    "h1b_sponsorship": "yes",
                    "e_verified": "true",
                    "clearance_required": "no",
                    "us_citizen_required": "no",
                    "years_experience": 25,
                },
                {
                    "state": "unknown",
                    "platform": "",
                    "work_model": "remote",
                    "job_type": "fulltime",
                    "experience_level": "unknown",
                    "h1b_sponsorship": "no",
                    "e_verified": "false",
                    "clearance_required": "yes",
                    "us_citizen_required": "yes",
                    "years_experience": 3,
                },
            ]
        )
        self.assertEqual(found["state"], ["South Dakota"])
        self.assertEqual(found["platform"], ["JobDataPool"])
        self.assertEqual(found["work_model"], ["onsite", "remote"])
        self.assertEqual(found["job_type"], ["fulltime"])
        self.assertEqual(found["experience_level"], ["Senior Level"])
        self.assertEqual(found["h1b_sponsorship"], ["yes", "no"])
        self.assertEqual(found["years_min"], 3)
        self.assertEqual(found["years_max"], 25)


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

    def test_saved_boards_keep_platforms_that_have_jobs(self):
        rows = saved_job_boards(["Greenhouse", "Nope Board", "linkedin", "Seed"])
        self.assertEqual([row["id"] for row in rows], ["linkedin", "greenhouse", "nope-board"])
        self.assertEqual(rows[-1]["platform"], "Nope Board")
        self.assertEqual(saved_job_boards(["Greenhouse", "Lever"], "lever")[0]["platform"], "Lever")

    @patch("api.listing_filter_values", return_value={"platforms": ["Lever", "Greenhouse"]})
    def test_endpoint_returns_saved_boards_and_a_search(self, _saved):
        full = job_board_filters(q="")
        self.assertEqual(full["count"], 2)
        self.assertEqual(full["query"], "")
        self.assertEqual([row["id"] for row in full["job_boards"]], ["greenhouse", "lever"])
        found = job_board_filters(q="lever")
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["job_boards"][0]["platform"], "Lever")
        self.assertEqual(found["query"], "lever")
        self.assertEqual(job_board_filters(q="indeed")["count"], 0)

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

    def test_same_title_company_and_location_is_listed_once(self):
        jobs = [
            {
                "title": "Instructor",
                "company": "Barry's",
                "platform": "Rippling",
                "state": "California",
                "location": "Los Angeles, CA",
                "daysAgo": 1,
                "description": "short",
            },
            {
                "title": " instructor ",
                "company": "barry's",
                "platform": "Rippling",
                "state": "California",
                "location": "Los Angeles, CA",
                "daysAgo": 2,
                "description": "a longer class description",
            },
            {
                "title": "Instructor",
                "company": "Barry's",
                "platform": "Rippling",
                "state": "New York",
                "location": "New York, NY",
                "daysAgo": 1,
                "description": "other city",
            },
        ]
        picked = filter_jobs(jobs, [], "All", "All", 30)
        self.assertEqual(
            [(job["location"], job["description"]) for job in picked],
            [
                ("Los Angeles, CA", "a longer class description"),
                ("New York, NY", "other city"),
            ],
        )


class DashboardFilterTests(unittest.TestCase):
    @patch("api.listing_filter_values", return_value=SAVED_FILTERS)
    def test_menus_use_values_saved_on_jobs(self, _saved):
        payload = filters()
        menus = {row["id"]: row for row in payload["filters"]}
        self.assertEqual(
            [row["id"] for row in payload["filters"]],
            [
                "location",
                "job_boards",
                "work_model",
                "job_type",
                "experience_level",
                "h1b_sponsorship",
                "e_verified",
                "clearance_required",
                "years",
            ],
        )
        self.assertEqual(
            [row["value"] for row in menus["location"]["options"]],
            ["Remote", "California", "Texas"],
        )
        self.assertEqual(menus["location"]["all"]["value"], "All")
        self.assertEqual(menus["location"]["country"]["label"], "United States")
        self.assertEqual(
            [row["label"] for row in menus["work_model"]["options"]],
            ["Onsite", "Hybrid", "Remote anywhere in the US"],
        )
        self.assertEqual(
            [row["label"] for row in menus["job_type"]["options"]],
            ["Full-time", "Internship"],
        )
        self.assertEqual(
            [row["value"] for row in menus["experience_level"]["options"]],
            ["Intern/New Grad", "Senior Level"],
        )
        self.assertEqual(menus["h1b_sponsorship"]["options"][0]["label"], "Yes (offers H-1B)")
        self.assertEqual([row["value"] for row in menus["clearance_required"]["options"]], ["yes"])
        self.assertEqual(menus["e_verified"]["options"][0]["value"], "true")
        self.assertEqual(menus["years"]["max"], 8)
        self.assertEqual(menus["years"]["open_to_all"]["label"], "Open to all")
        self.assertTrue(menus["years"]["open_to_all"]["omit"])
        self.assertEqual(
            [row["value"] for row in menus["job_boards"]["options"]],
            ["linkedin", "greenhouse"],
        )
        self.assertEqual(payload["states"], ["All", "Remote", "California", "Texas"])
        self.assertNotIn("Alabama", payload["states"])
        self.assertEqual(payload["platforms"], ["All", "LinkedIn", "Greenhouse"])

    @patch(
        "api.listing_filter_values",
        return_value={
            "state": ["Texas", "remote", "California"],
            "platform": ["Greenhouse", "LinkedIn"],
            "work_model": ["remote", "onsite", "hybrid"],
            "job_type": ["internship", "fulltime"],
            "experience_level": ["Senior Level", "Intern/New Grad"],
            "h1b_sponsorship": ["no", "yes"],
            "e_verified": ["false", "true"],
            "clearance_required": ["yes"],
            "us_citizen_required": ["no"],
            "years_min": 1,
            "years_max": 8,
        },
    )
    def test_menus_read_the_saved_column_names(self, _saved):
        payload = filters()
        menus = {row["id"]: row for row in payload["filters"]}
        self.assertEqual(
            [row["value"] for row in menus["location"]["options"]],
            ["Remote", "California", "Texas"],
        )
        self.assertEqual(
            [row["value"] for row in menus["job_boards"]["options"]],
            ["linkedin", "greenhouse"],
        )
        self.assertEqual(payload["platforms"], ["All", "LinkedIn", "Greenhouse"])
        self.assertEqual(
            [row["value"] for row in menus["work_model"]["options"]],
            ["onsite", "hybrid", "remote"],
        )

    @patch("api.listing_filter_values", return_value=EMPTY_FILTERS)
    def test_empty_database_does_not_invent_options(self, _saved):
        payload = filters()
        menus = {row["id"]: row for row in payload["filters"]}
        self.assertEqual(menus["location"]["options"], [])
        self.assertEqual(menus["work_model"]["options"], [])
        self.assertEqual(menus["job_type"]["options"], [])
        self.assertEqual(menus["job_boards"]["options"], [])
        self.assertEqual(menus["years"]["max"], 0)
        self.assertEqual(payload["states"], ["All"])
        self.assertEqual(payload["platforms"], ["All"])
        self.assertEqual(payload["h1b_sponsorship"], [])
        self.assertEqual(payload["e_verified"], [])


if __name__ == "__main__":
    unittest.main()
