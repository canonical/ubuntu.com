import unittest

from bs4 import BeautifulSoup

from webapp.app import app
from webapp.seo import canonical_url


def canonical_for(path):
    with app.test_request_context(path, base_url="https://ubuntu.com"):
        return canonical_url()


class TestCanonicalUrl(unittest.TestCase):
    def test_homepage_drops_every_query_string(self):
        for query in ("?q=ocatoto", "?ocatoto", "?s=ocatoto", "?page=2"):
            with self.subTest(query=query):
                self.assertEqual(
                    canonical_for("/" + query), "https://ubuntu.com/"
                )

    def test_tracking_params_are_dropped(self):
        self.assertEqual(
            canonical_for("/about?utm_source=x&gh_src=y&_ga=z&q=term"),
            "https://ubuntu.com/about",
        )

    def test_allowlisted_params_are_kept_in_stable_order(self):
        self.assertEqual(
            canonical_for("/blog?utm_source=x&tag=b&page=2&tag=a"),
            "https://ubuntu.com/blog?page=2&tag=b&tag=a",
        )
        self.assertEqual(
            canonical_for("/security/cves?release=noble&q=ssl&limit=20"),
            "https://ubuntu.com/security/cves?limit=20&release=noble",
        )

    def test_numeric_params_reject_free_text(self):
        self.assertEqual(
            canonical_for("/about?page=ocatoto&offset=-1&limit="),
            "https://ubuntu.com/about",
        )

    def test_first_page_canonicalises_to_the_base_url(self):
        for path, expected in (
            ("/blog?page=1", "https://ubuntu.com/blog"),
            ("/engage?page=01", "https://ubuntu.com/engage"),
            (
                "/security/notices?offset=0",
                "https://ubuntu.com/security/notices",
            ),
            (
                "/security/notices?offset=0&limit=20",
                "https://ubuntu.com/security/notices?limit=20",
            ),
            ("/blog?page=2", "https://ubuntu.com/blog?page=2"),
            ("/blog?tag=abc", "https://ubuntu.com/blog?tag=abc"),
            (
                "/security/notices?offset=10",
                "https://ubuntu.com/security/notices?offset=10",
            ),
        ):
            with self.subTest(path=path):
                self.assertEqual(canonical_for(path), expected)

    def test_contact_form_and_careers_filter_variants_use_the_base_url(self):
        for path, expected in (
            (
                "/contact-us/form?product=ubuntu-pro",
                "https://ubuntu.com/contact-us/form",
            ),
            (
                "/server/contact-us?product=server",
                "https://ubuntu.com/server/contact-us",
            ),
            (
                "/careers/all?filter=Support%20Engineering",
                "https://ubuntu.com/careers/all",
            ),
            (
                "/careers/all?filter=Support+Engineering",
                "https://ubuntu.com/careers/all",
            ),
        ):
            with self.subTest(path=path):
                self.assertEqual(canonical_for(path), expected)

    def test_rendered_page_uses_the_canonical(self):
        app.testing = True
        client = app.test_client()

        def rendered_canonical(path):
            html = client.get(path).get_data(as_text=True)
            link = BeautifulSoup(html, "html.parser").select_one(
                'link[rel="canonical"]'
            )
            return link["href"].strip()

        self.assertEqual(
            rendered_canonical("/about?q=ocatoto&utm_source=x"),
            "http://localhost/about",
        )
        self.assertEqual(
            rendered_canonical("/about?page=2"),
            "http://localhost/about?page=2",
        )


if __name__ == "__main__":
    unittest.main()
