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
    def test_query_matches_the_title_only(self):
        found = search_jobs(JOBS, query="Photoshop")
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])
        self.assertTrue(found[0]["match"]["in_title"])
        self.assertFalse(found[0]["match"]["in_description"])

    def test_query_requires_every_word_in_the_title(self):
        found = search_jobs(JOBS, query="graphic designer canva")
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])

    def test_description_text_is_ignored(self):
        found = search_jobs(
            JOBS,
            title="Graphic Designer",
            description="Spring services",
        )
        self.assertEqual([job["title"] for job in found], ["Graphic Designer (Photoshop, Canva)"])
        description_only = search_jobs(JOBS, description="social graphics")
        self.assertEqual(description_only, [])

    def test_words_only_in_the_description_do_not_match(self):
        found = search_jobs(JOBS, query="TypeScript")
        self.assertEqual(found, [])

    def test_frontend_hyphen_matches(self):
        found = search_jobs(JOBS, title="frontend")
        self.assertEqual(
            [job["title"] for job in found],
            ["Frontend Developer", "Front-End Engineer"],
        )

    def test_java_does_not_match_javascript(self):
        found = search_jobs(JOBS, query="Java")
        self.assertEqual([job["title"] for job in found], ["Java Engineer"])

    def test_empty_text_matches_nothing(self):
        self.assertEqual(search_jobs(JOBS, query="  ", title="", description=""), [])
        self.assertEqual(tokens("the and of"), [])


if __name__ == "__main__":
    unittest.main()
