import unittest

from jobscraper.db import jobs_page_statement, posted_window_seconds
from jobscraper.job_fields import listing_filter_params
from jobscraper.locations import usa_keep_sql


class JobsPageSqlTests(unittest.TestCase):
    def test_posted_window_stops_one_second_before_the_next_day(self):
        self.assertEqual(posted_window_seconds(0), 86399)
        self.assertEqual(posted_window_seconds(30), 31 * 86400 - 1)
        self.assertEqual(posted_window_seconds(-4), 86399)

    def test_dashboard_page_is_limited_in_sql(self):
        sql, params = jobs_page_statement(
            state="All",
            platforms=None,
            days=30,
            limit=10,
            offset=20,
        )
        self.assertIn("LIMIT %s OFFSET %s", sql)
        self.assertNotIn("raw_description", sql)
        self.assertIn("AS description", sql)
        self.assertNotIn("UNION ALL", sql)
        self.assertIn("posted_at >= DATE_SUB", sql)
        self.assertIn("ROW_NUMBER()", sql)
        self.assertEqual(params[-2:], [10, 20])
        self.assertEqual(params[0], posted_window_seconds(30))
        self.assertEqual(sql.count("%s"), len(params))

    def test_usa_keep_places_remote_only_on_us_scoped_boards(self):
        sql, params = usa_keep_sql()
        self.assertIn("platform IN", sql)
        self.assertIn("REGEXP", sql)
        self.assertNotIn("LOCATE(", sql)
        self.assertIn("LinkedIn", params)
        self.assertIn("California", params)
        self.assertNotIn("Remote", params)
        self.assertEqual(sql.count("%s"), len(params))
        self.assertLess(len(params), 160)

    def test_listing_params_normalize_aliases(self):
        chosen = listing_filter_params(work_model="on-site, wfh", job_type="full-time", years=5)
        self.assertEqual(chosen["work_model"], {"onsite", "remote"})
        self.assertEqual(chosen["job_type"], {"fulltime"})
        self.assertEqual(chosen["years"], 5)


if __name__ == "__main__":
    unittest.main()
