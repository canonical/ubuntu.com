import json
import unittest

from bs4 import BeautifulSoup

from webapp.app import app

ORIGIN = "https://ubuntu.com"


def json_ld_objects(path):
    app.testing = True
    html = app.test_client().get(path).get_data(as_text=True)
    soup = BeautifulSoup(html, "html.parser")
    return [
        json.loads(script.string)
        for script in soup.select('script[type="application/ld+json"]')
    ]


class TestWebSiteJsonLd(unittest.TestCase):
    def test_homepage_has_website_linked_to_organization(self):
        objects = json_ld_objects("/")
        websites = [o for o in objects if o.get("@type") == "WebSite"]
        organizations = [
            o for o in objects if o.get("@type") == "Organization"
        ]
        self.assertEqual(len(websites), 1)
        website = websites[0]
        self.assertEqual(website["url"], ORIGIN + "/")
        self.assertTrue(website["name"])
        self.assertTrue(website["alternateName"])
        organization_ids = {o["@id"] for o in organizations}
        self.assertIn(website["publisher"]["@id"], organization_ids)

    def test_inner_pages_have_no_website_object(self):
        objects = json_ld_objects("/about")
        self.assertFalse([o for o in objects if o.get("@type") == "WebSite"])


if __name__ == "__main__":
    unittest.main()
