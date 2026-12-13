import unittest
from urllib.parse import urlparse

from webapp.app import app


def location_path(response):
    """Path and query of the Location header (flask-base sends absolute)"""
    parsed = urlparse(response.headers["Location"])
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


class TestTrailingSlashRedirect(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_trailing_slash_redirects_permanently(self):
        response = self.client.get("/blog/")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(location_path(response), "/blog")

    def test_nested_path_and_query_string_are_kept(self):
        response = self.client.get("/security/notices/?page=2&q=ubuntu")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            location_path(response), "/security/notices?page=2&q=ubuntu"
        )

    def test_root_is_not_redirected(self):
        response = self.client.get("/")

        self.assertNotIn(response.status_code, (301, 302))

    def test_usn_ids_of_any_length_redirect_permanently(self):
        for notice_id in ("1-1", "127-1", "436-2", "3717-1", "12345-10"):
            for suffix in ("", "/"):
                path = f"/security/notices/{notice_id}{suffix}"
                with self.subTest(path=path):
                    response = self.client.get(path)

                    if suffix:
                        # The slash is stripped first, then the USN rule
                        self.assertEqual(response.status_code, 301)
                        self.assertEqual(
                            location_path(response),
                            f"/security/notices/{notice_id}",
                        )
                        response = self.client.get(location_path(response))

                    self.assertEqual(response.status_code, 301)
                    self.assertEqual(
                        location_path(response),
                        f"/security/notices/USN-{notice_id}",
                    )

    def test_legacy_usn_prefix_path_still_redirects(self):
        response = self.client.get("/security/notices/usn/USN-127-1")

        self.assertEqual(
            location_path(response), "/security/notices/USN-127-1"
        )
