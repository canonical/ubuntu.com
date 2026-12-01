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

    def test_usn_ids_of_any_length_redirect_permanently(self):
        for notice_id in ("1-1", "127-1", "436-2", "3717-1", "12345-10"):
            for suffix in ("", "/"):
                path = f"/security/notices/{notice_id}{suffix}"
                with self.subTest(path=path):
                    response = self.client.get(path)
                    location = response.headers["Location"]

                    if suffix:
                        # The slash is stripped first, then the USN rule
                        self.assertEqual(response.status_code, 301)
                        self.assertEqual(
                            location, f"/security/notices/{notice_id}"
                        )
                        response = self.client.get(location)
                        location = response.headers["Location"]

                    self.assertEqual(response.status_code, 301)
                    self.assertEqual(
                        location, f"/security/notices/USN-{notice_id}"
                    )

    def test_legacy_usn_prefix_path_still_redirects(self):
        response = self.client.get("/security/notices/usn/USN-127-1")

        self.assertEqual(
            response.headers["Location"], "/security/notices/USN-127-1"
        )
