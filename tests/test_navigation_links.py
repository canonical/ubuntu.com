import unittest

from bs4 import BeautifulSoup

from webapp.app import app

# Navigation links that used to redirect on every page, mapped to the
# final URL they must point at.
FINAL_NAV_LINKS = {
    "Managed": "https://canonical.com/ceph/support",
    "Consulting": "https://canonical.com/ceph/support",
    "Support": "https://canonical.com/openstack/support",
}
REDIRECTING_NAV_PATHS = (
    "/ceph/managed",
    "/ceph/consulting",
    "/openstack/support",
)


class TestNavigationLinks(unittest.TestCase):
    def setUp(self):
        app.testing = True
        html = app.test_client().get("/about").get_data(as_text=True)
        self.soup = BeautifulSoup(html, "html.parser")
        self.hrefs = [a["href"] for a in self.soup.select("a[href]")]

    def test_footer_links_skip_redirects(self):
        footer = self.soup.select_one("footer")
        for title, href in FINAL_NAV_LINKS.items():
            with self.subTest(title=title):
                self.assertIn(
                    href, [a["href"] for a in footer.select("a[href]")]
                )
        for path in REDIRECTING_NAV_PATHS:
            with self.subTest(path=path):
                self.assertNotIn(path, self.hrefs)

    def test_server_docs_links_end_with_a_slash(self):
        self.assertIn("/server/docs/", self.hrefs)
        self.assertNotIn("/server/docs", self.hrefs)

    def test_footer_links_carry_no_tracking_params(self):
        for href in self.hrefs:
            with self.subTest(href=href):
                self.assertNotRegex(href, r"[?&](_gl|_ga|_gcl_\w+)=")


if __name__ == "__main__":
    unittest.main()
