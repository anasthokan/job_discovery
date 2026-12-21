import unittest

from jobscraper.candidates import normalize_profile
from jobscraper.recommend import (
    recommend_by_text,
    recommend_jobs,
    recommend_lookup_tokens,
    recommend_saved_profile,
)


JOBS = [
    {
        "title": "Frontend Developer",
        "description": "Build React and TypeScript interfaces with CSS.",
        "skills": ["React", "TypeScript", "CSS"],
        "daysAgo": 4,
    },
    {
        "title": "Front-End Engineer",
        "description": "UI work in React.",
        "skills": ["React"],
        "daysAgo": 1,
    },
    {
        "title": "UI Engineer",
        "description": "<p>React, TypeScript, and CSS for design systems.</p>",
        "skills": ["React"],
        "daysAgo": 2,
    },
    {
        "title": "Backend Engineer",
        "description": "Python and FastAPI services for internal APIs.",
        "skills": ["Python", "FastAPI"],
        "daysAgo": 0,
    },
]


class RecommendByTextTests(unittest.TestCase):
    def test_title_and_description_rank_frontend_above_other_roles(self):
        ranked, skills = recommend_by_text(
            JOBS,
            job_title="Frontend Developer",
            description="React, TypeScript, CSS, responsive interfaces",
        )
        titles = [job["title"] for job in ranked]
        self.assertEqual(titles[0], "Frontend Developer")
        self.assertIn("Front-End Engineer", titles)
        self.assertIn("UI Engineer", titles)
        self.assertNotIn("Backend Engineer", titles)
        self.assertGreater(ranked[0]["match"]["score"], ranked[1]["match"]["score"])
        self.assertTrue(ranked[0]["match"]["title_match"])
        ui = next(job for job in ranked if job["title"] == "UI Engineer")
        self.assertFalse(ui["match"]["title_match"])
        self.assertLess(ui["match"]["score"], ranked[0]["match"]["score"])
        self.assertIn("React", skills)
        self.assertIn("React", ranked[0]["match"]["matched_skills"])

    def test_title_only_keeps_role_variants(self):
        ranked, _skills = recommend_by_text(JOBS, job_title="Frontend Developer")
        titles = [job["title"] for job in ranked]
        self.assertEqual(titles, ["Front-End Engineer", "Frontend Developer"])
        self.assertTrue(all(job["match"]["title_match"] for job in ranked))
        self.assertTrue(all(job["match"]["score"] == 100 for job in ranked))

    def test_description_only_uses_skills_in_the_posting(self):
        ranked, skills = recommend_by_text(JOBS, description="Python and FastAPI")
        self.assertEqual([job["title"] for job in ranked], ["Backend Engineer"])
        self.assertEqual(skills, ["Python", "FastAPI"])
        self.assertFalse(ranked[0]["match"]["title_match"])

    def test_empty_text_returns_nothing(self):
        self.assertEqual(recommend_by_text(JOBS, job_title="  ", description=""), ([], []))

    def test_java_does_not_match_javascript(self):
        listings = [
            {"title": "JavaScript Developer", "description": "React and Node.js", "skills": ["JavaScript"], "daysAgo": 1},
            {"title": "Java Engineer", "description": "Spring services", "skills": ["Java"], "daysAgo": 2},
        ]
        ranked, _skills = recommend_by_text(listings, description="Java")
        self.assertEqual([job["title"] for job in ranked], ["Java Engineer"])

    def test_uncapped_limit_returns_every_related_listing(self):
        listings = [
            {
                "title": f"Frontend Developer {index}",
                "description": "React and TypeScript",
                "skills": ["React"],
                "daysAgo": index,
            }
            for index in range(120)
        ]
        ranked, _skills = recommend_by_text(listings, job_title="Frontend Developer", limit=None)
        self.assertEqual(len(ranked), 120)
        capped, _skills = recommend_by_text(listings, job_title="Frontend Developer", limit=100)
        self.assertEqual(len(capped), 100)

    def test_saved_titles_and_summary_keep_every_matching_role(self):
        listings = JOBS + [
            {
                "title": "Full-Stack Developer",
                "description": "React, Node, and CSS.",
                "skills": ["React"],
                "daysAgo": 3,
                "id": "full-stack",
            }
        ]
        ranked, skills = recommend_saved_profile(
            listings,
            job_titles="Frontend Developer, Full stack developer",
            summary="React, TypeScript, CSS",
        )
        titles = [job["title"] for job in ranked]
        self.assertIn("Frontend Developer", titles)
        self.assertIn("Full-Stack Developer", titles)
        self.assertNotIn("Backend Engineer", titles)
        self.assertIn("React", skills)
        self.assertEqual(recommend_saved_profile(listings, job_titles="  ", summary=""), ([], []))

    def test_skill_ranking_is_unchanged(self):
        ranked = recommend_jobs(JOBS, ["Python", "FastAPI"])
        self.assertEqual([job["title"] for job in ranked], ["Backend Engineer"])
        self.assertNotIn("title_match", ranked[0]["match"])

    def test_lookup_tokens_keep_fullstack_as_one_title_needle(self):
        titles, skills = recommend_lookup_tokens("Full Stack Developer", "")
        self.assertEqual(titles, ["fullstack"])
        self.assertEqual(skills, [])

    def test_dashboard_target_roles_fill_saved_titles(self):
        profile = normalize_profile({"targetRoles": "Full Stack Developer"})
        self.assertEqual(profile["target_job_titles"], "Full Stack Developer")


if __name__ == "__main__":
    unittest.main()
