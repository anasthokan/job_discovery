import unittest

from jobscraper.search import search_jobs, tokens


JOBS = [
    {
        "title": "Graphic Designer (Photoshop, Canva)",
        "description": "Design social graphics in Photoshop and Canva for a retail brand.",
        "daysAgo": 1,
    },
    {
        "title": "Frontend Developer",
        "description": "Build React interfaces. Photoshop is not required.",
        "daysAgo": 0,
    },
    {
        "title": "Front-End Engineer",
        "description": "<p>React and TypeScript for customer UI.</p>",
        "daysAgo": 3,
    },
    {
        "title": "Java Engineer",
        "description": "Spring services and REST APIs.",
        "daysAgo": 2,
    },
    {
        "title": "JavaScript Developer",
        "description": "Node.js and React.",
        "daysAgo": 4,
    },
]


class SearchJobsTests(unittest.TestCase):
    def test_query_matches_title_and_ranks_it_first(self):
        found = search_jobs(JOBS, query="Photoshop")
        self.assertEqual(found[0]["title"], "Graphic Designer (Photoshop, Canva)")
        self.assertTrue(found[0]["match"]["in_title"])
        self.assertIn("Frontend Developer", [job["title"] for job in found])
        frontend = next(job for job in found if job["title"] == "Frontend Developer")
        self.assertFalse(frontend["match"]["in_title"])
        self.assertTrue(frontend["match"]["in_description"])

    def test_query_requires_every_word(self):
        found = search_jobs(JOBS, query="graphic designer canva")
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])

    def test_title_and_description_are_both_required(self):
        found = search_jobs(
            JOBS,
            title="Graphic Designer",
            description="social graphics",
        )
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])
        missed = search_jobs(JOBS, title="Graphic Designer", description="Spring services")
        self.assertEqual(missed, [])

    def test_description_does_not_use_the_title(self):
        found = search_jobs(JOBS, description="social graphics")
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])
        title_only = search_jobs(
            [{"title": "Figma Designer", "description": "Design systems.", "daysAgo": 1}],
            description="Figma",
        )
        self.assertEqual(title_only, [])

    def test_frontend_hyphen_matches(self):
        found = search_jobs(JOBS, title="frontend")
        self.assertEqual(
            [job["title"] for job in found],
            ["Frontend Developer", "Front-End Engineer"],
        )

    def test_java_does_not_match_javascript(self):
        found = search_jobs(JOBS, query="Java")
        self.assertEqual([job["title"] for job in found], ["Java Engineer"])

    def test_html_in_the_description_is_ignored(self):
        found = search_jobs(JOBS, description="TypeScript")
        self.assertEqual([job["title"] for job in found], ["Front-End Engineer"])

    def test_empty_text_matches_nothing(self):
        self.assertEqual(search_jobs(JOBS, query="  ", title="", description=""), [])
        self.assertEqual(tokens("the and of"), [])


if __name__ == "__main__":
    unittest.main()
