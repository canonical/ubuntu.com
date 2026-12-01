import os
import unittest
from unittest.mock import patch

from webapp.app import app

ROBOTS_TXT = os.path.join(os.path.dirname(__file__), "..", "robots.txt")


class TestSearchNoindex(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()

    def get_robots_tag(self, path, flask_env="production"):
        env = {"FLASK_ENV": flask_env, "SEARCH_API_KEY": "test"}
        with patch.dict(os.environ, env):
            return self.client.get(path).headers.get("X-Robots-Tag")

    def test_search_is_noindex(self):
        # The search library only adds the header when a query is given.
        for path in ("/search", "/search?q=", "/search?q=ocatoto"):
            with self.subTest(path=path), patch(
                "canonicalwebteam.search.views.get_search_results",
                return_value={},
            ):
                self.assertEqual(self.get_robots_tag(path), "noindex")

    def test_other_pages_are_not_noindex(self):
        self.assertIsNone(self.get_robots_tag("/about"))

    def test_non_production_keeps_stricter_none(self):
        self.assertEqual(self.get_robots_tag("/search", "staging"), "none")

    def test_search_is_not_disallowed_in_robots_txt(self):
        # A disallowed URL is never fetched, so the header would go unseen.
        with open(ROBOTS_TXT, encoding="utf-8") as robots:
            rules = [
                line.split(":", 1)[1].strip()
                for line in robots
                if line.lower().startswith("disallow:")
            ]
        self.assertNotIn("/search", rules)
        self.assertNotIn("/search*", rules)


if __name__ == "__main__":
    unittest.main()
