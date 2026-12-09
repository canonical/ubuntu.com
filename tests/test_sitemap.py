import unittest
import re
import os
from unittest.mock import patch, MagicMock
import xml.etree.ElementTree as ET
from webapp.app import app
from webapp.views import build_sitemap_tree, remove_unserved_pages


class TestSitemap(unittest.TestCase):
    def setUp(self):
        """
        Set up Flask app for testing
        """

        app.testing = True
        self.client = app.test_client()
        return super().setUp()

    def test_sitemap(self):
        """
        Check that the sitemap tree endpoint returns a valid XML response
        """

        response = self.client.get("/sitemap_tree.xml")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/xml")
        self.assertIn("<urlset", response.data.decode("utf-8"))

    def test_sitemap_parser(self):
        """
        Check that the sitemap parser endpoint returns a valid JSON response
        """

        response = self.client.get("/sitemap_parser")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/json")

    def test_sitemap_sites(self):
        """
        Check that sites in sitemap tree are the same as in the sitemap parser
        """

        def extract_urls(data, urls=None):
            """
            Extract URLs from the sitemap parser data
            """
            if urls is None:
                urls = {}

            self.assertIn("name", data)
            self.assertIn("last_modified", data)
            if "sitemap_exclude" not in data:
                urls[data["name"]] = data["last_modified"]

            if "children" in data:
                for child in data["children"]:
                    extract_urls(child, urls)
            return urls

        xml_response = self.client.get("/sitemap_tree.xml")
        self.assertEqual(xml_response.status_code, 200)
        root = ET.fromstring(xml_response.data.decode("utf-8"))

        xml_urls = set()
        for node in root:
            url = node[0].text
            path = re.sub(r"https://ubuntu.com", "", url)
            xml_urls.add(path)

        self.assertGreater(
            len(xml_urls), 0, "No URLs found in sitemap_tree.xml"
        )

        parser_response = self.client.get("/sitemap_parser")
        self.assertEqual(parser_response.status_code, 200)

        parser_data = parser_response.get_json()
        parser_urls = extract_urls(parser_data)

        self.assertGreater(
            len(parser_urls), 0, "No URLs found in sitemap_parser"
        )
        self.assertEqual(
            len(parser_urls),
            len(xml_urls),
            (
                "Number of URLs in sitemap_tree.xml and "
                "sitemap_parser do not match"
            ),
        )

        for url in parser_urls:
            self.assertIn(
                url, xml_urls, f"URL {url} not found in sitemap_tree.xml"
            )

    def test_unserved_templates_are_not_in_sitemap(self):
        """
        Partials, the test pages and the Developer Diaries article template
        are not served at their own URL, so they are not in the sitemap
        """
        response = self.client.get("/sitemap_tree.xml")
        body = response.data.decode("utf-8")
        for path in (
            "/tests/",
            "/pro/attach/partials/_confirmation",
            "/developer-diaries/article",
        ):
            self.assertNotIn(f"https://ubuntu.com{path}", body)
        self.assertIn("<loc>https://ubuntu.com/developer-diaries</loc>", body)

    def test_remove_unserved_pages(self):
        """
        Nodes of unserved templates are removed with their children
        """

        def node(name, *children):
            return {"name": name, "children": list(children)}

        tree = node(
            "",
            node("/pricing", node("/pricing/_table"), node("/pricing/pro")),
            node("/tests", node("/tests/form")),
            node("/developer-diaries", node("/developer-diaries/article")),
            node("/_partials", node("/_partials/card")),
        )
        self.assertEqual(
            remove_unserved_pages(tree),
            node(
                "",
                node("/pricing", node("/pricing/pro")),
                node("/developer-diaries"),
            ),
        )

    def test_sitemap_post_unauthorized(self):
        """
        Check that unauthorized access to the sitemap post endpoint returns 401
        """
        response = self.client.post(
            "/sitemap_tree.xml",
            headers={"Authorization": "Bearer unauthorized-secret"},
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Unauthorized", response.data)

    def test_sitemap_post_authorized(self):
        """
        Check that authorized access to the sitemap post endpoint returns 200
        """
        os.environ["SITEMAP_SECRET"] = "test-secret"
        response = self.client.post(
            "/sitemap_tree.xml",
            headers={"Authorization": "Bearer test-secret"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Sitemap successfully generated", response.data)

    @patch("webapp.views.generate_sitemap", return_value="")
    @patch("builtins.open")
    @patch("os.getcwd", return_value="/invalid/path")
    def test_create_sitemap_empty(self, mock_getcwd, mock_open, mock_generate):
        """
        Test create_sitemap returns error for empty xml_sitemap
        """
        create_sitemap = build_sitemap_tree().__closure__[0].cell_contents
        result = create_sitemap("/invalid/path/sitemap_tree.xml")
        self.assertEqual(result, ({"error:", "Sitemap is empty"}, 400))

    @patch("webapp.views.generate_sitemap", side_effect=Exception("fail"))
    @patch("builtins.open")
    @patch("os.getcwd", return_value="/invalid/path")
    def test_create_sitemap_exception(
        self, mock_getcwd, mock_open, mock_generate
    ):
        """
        Test create_sitemap returns error for Exception in generate_sitemap
        """
        create_sitemap = build_sitemap_tree().__closure__[0].cell_contents
        result = create_sitemap("/invalid/path/sitemap_tree.xml")
        self.assertIn("Generate_sitemap error", result[0])
        self.assertEqual(result[1], 500)

    @patch("webapp.views.generate_sitemap", return_value="")
    @patch("webapp.views.os.path.exists", return_value=False)
    def test_get_sitemap_returns_503_when_generation_empty(
        self, mock_exists, mock_generate
    ):
        """
        GET /sitemap_tree.xml returns 503 when generate_sitemap produces
        an empty result and no cached file exists.
        """
        response = self.client.get("/sitemap_tree.xml")
        self.assertEqual(response.status_code, 503)
        mock_generate.assert_called_once()

    @patch("webapp.views.generate_sitemap", side_effect=Exception("fail"))
    @patch("webapp.views.os.path.exists", return_value=False)
    def test_get_sitemap_returns_503_when_generation_raises(
        self, mock_exists, mock_generate
    ):
        """
        GET /sitemap_tree.xml returns 503 when generate_sitemap raises
        an exception and no cached file exists.
        """
        response = self.client.get("/sitemap_tree.xml")
        self.assertEqual(response.status_code, 503)
        mock_generate.assert_called_once()

    @patch("webapp.views.session.get")
    def test_robotics_docs_sitemap(self, mock_get):
        """
        Check that /robotics/docs/sitemap.xml rewrites the upstream
        Read the Docs URLs, strips the stylesheet declaration and returns
        a valid XML response.
        """
        upstream_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<?xml-stylesheet type="text/xsl" href="sitemap.xsl"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>"
            "https://canonical-robotics.readthedocs-hosted.com/en/latest/"
            "getting-started.html"
            "</loc></url>"
            "</urlset>"
        )
        mock_response = MagicMock()
        mock_response.text = upstream_xml
        mock_response.raise_for_status.return_value = None
        mock_get.return_value = mock_response

        response = self.client.get("/robotics/docs/sitemap.xml")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "application/xml")

        body = response.data.decode("utf-8")
        self.assertIn(
            "https://ubuntu.com/robotics/docs/getting-started.html", body
        )
        self.assertNotIn("canonical-robotics.readthedocs-hosted.com", body)
        self.assertNotIn("xml-stylesheet", body)

        mock_get.assert_called_once_with(
            "https://canonical-robotics.readthedocs-hosted.com/"
            "en/latest/sitemap.xml",
            timeout=10,
        )


if __name__ == "__main__":
    unittest.main()
