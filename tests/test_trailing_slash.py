import unittest

from webapp.app import app


class TestTrailingSlashRedirect(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_trailing_slash_redirects_permanently(self):
        response = self.client.get("/blog/")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers["Location"], "/blog")

    def test_nested_path_and_query_string_are_kept(self):
        response = self.client.get("/security/notices/?page=2&q=a%26b")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response.headers["Location"],
            "/security/notices?page=2&q=a%26b",
        )

    def test_repeated_trailing_slashes_collapse_in_one_redirect(self):
        response = self.client.get("/blog//")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.headers["Location"], "/blog")

    def test_root_is_not_redirected(self):
        response = self.client.get("/")

        self.assertNotIn(response.status_code, (301, 302))
