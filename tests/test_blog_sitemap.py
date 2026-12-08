# Standard library
import unittest
from pathlib import Path
from unittest import mock
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

# Packages
from requests.exceptions import ConnectionError

# Local
from webapp import blog_sitemap
from webapp.app import app, blog_views

SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
ROBOTS_TXT = Path(__file__).parent.parent / "robots.txt"


class FakeResponse:
    def __init__(self, slugs, total_pages=1, modified=None):
        self.headers = {"X-WP-TotalPages": str(total_pages)}
        self._slugs = slugs
        self._modified = modified or {}

    def json(self):
        return [{"slug": slug, **self._fields(slug)} for slug in self._slugs]

    def _fields(self, slug):
        if slug in self._modified:
            return {"modified_gmt": self._modified[slug]}
        return {}


def sitemap_urls(response):
    root = ElementTree.fromstring(response.get_data())
    return [loc.text for loc in root.iter(f"{SITEMAP_NS}loc")]


class TestBlogSitemap(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()
        self.sitemap = app.view_functions["blog_sitemap"].sitemap
        self.sitemap.clear_cache()
        self.addCleanup(self.sitemap.clear_cache)

    def _patch_request(self, **kwargs):
        patch = mock.patch.object(blog_views.api, "request", **kwargs)
        request = patch.start()
        self.addCleanup(patch.stop)
        return request

    def test_lists_only_flat_blog_slug_urls(self):
        self._patch_request(
            return_value=FakeResponse(["example-post", "another-post"])
        )

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content_type, "application/xml")
        self.assertEqual(
            sitemap_urls(response),
            [
                "https://ubuntu.com/blog/example-post",
                "https://ubuntu.com/blog/another-post",
            ],
        )
        root = ElementTree.fromstring(response.get_data())
        self.assertEqual(root.tag, f"{SITEMAP_NS}urlset")

    def test_uses_the_filters_of_the_article_page(self):
        request = self._patch_request(return_value=FakeResponse(["a"]))

        self.client.get("/blog/sitemap.xml")

        endpoint, params = request.call_args.args
        self.assertEqual(endpoint, "posts")
        self.assertEqual(
            params["categories"],
            blog_views.category_ids + blog_views.featured_category_ids,
        )
        self.assertEqual(params["tags_exclude"], blog_views.excluded_tags)
        self.assertEqual(params["status"], ["publish"])
        self.assertEqual(
            request.call_args.kwargs["fields"], ["slug", "modified_gmt"]
        )
        self.assertEqual(request.call_args.kwargs["embed"], False)

    def test_fetches_every_page_and_drops_duplicates(self):
        pages = {
            1: FakeResponse(["one", "two"], total_pages=3),
            2: FakeResponse(["two", "three"], total_pages=3),
            3: FakeResponse(["four"], total_pages=3),
        }
        self._patch_request(
            side_effect=lambda endpoint, params, **kwargs: pages[
                params["page"]
            ]
        )

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(
            [url.rsplit("/", 1)[1] for url in sitemap_urls(response)],
            ["one", "two", "three", "four"],
        )

    def test_lastmod_comes_from_modified_gmt_and_is_optional(self):
        request = self._patch_request(
            return_value=FakeResponse(
                ["dated", "undated"],
                modified={"dated": "2026-12-04T15:32:26"},
            )
        )

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(
            request.call_args.kwargs["fields"], ["slug", "modified_gmt"]
        )
        entries = {
            url.find(f"{SITEMAP_NS}loc").text.rsplit("/", 1)[1]: url.find(
                f"{SITEMAP_NS}lastmod"
            )
            for url in ElementTree.fromstring(response.get_data())
        }
        self.assertEqual(entries["dated"].text, "2026-12-04T15:32:26+00:00")
        self.assertIsNone(entries["undated"])

    def test_escapes_slugs(self):
        self._patch_request(return_value=FakeResponse(["a&b", "%e4%b8%ad"]))

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(
            sitemap_urls(response),
            [
                "https://ubuntu.com/blog/a%26b",
                "https://ubuntu.com/blog/%e4%b8%ad",
            ],
        )

    def test_result_is_cached(self):
        request = self._patch_request(return_value=FakeResponse(["a"]))

        self.client.get("/blog/sitemap.xml")
        self.client.get("/blog/sitemap.xml")

        self.assertEqual(request.call_count, 1)

    def test_upstream_failure_returns_503_and_is_not_cached(self):
        request = self._patch_request(side_effect=ConnectionError("down"))

        self.assertEqual(self.client.get("/blog/sitemap.xml").status_code, 503)
        self.assertEqual(self.client.get("/blog/sitemap.xml").status_code, 503)
        self.assertEqual(request.call_count, 2)

    def test_empty_upstream_result_returns_503(self):
        self._patch_request(return_value=FakeResponse([]))

        self.assertEqual(self.client.get("/blog/sitemap.xml").status_code, 503)

    def test_serves_stale_list_when_refresh_fails(self):
        self._patch_request(return_value=FakeResponse(["a"]))
        self.client.get("/blog/sitemap.xml")
        self.sitemap._fetched_at -= blog_sitemap.CACHE_TTL + 1
        self._patch_request(side_effect=ConnectionError("down"))

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(sitemap_urls(response), ["https://ubuntu.com/blog/a"])

    def test_old_yoast_sub_sitemaps_are_gone(self):
        for name in [
            "post-sitemap",
            "post-sitemap2",
            "event-sitemap",
            "webinar-sitemap",
            "category-sitemap",
            "download_type-sitemap",
            "topic-sitemap",
            "group-sitemap",
            "post_tag-sitemap",
            "author-sitemap",
        ]:
            with self.subTest(name=name):
                response = self.client.get(f"/blog/sitemap/{name}.xml")
                self.assertEqual(response.status_code, 404)


class TestBlogSitemapRobots(unittest.TestCase):
    """The sitemap is advertised in robots.txt, so it must be crawlable."""

    def setUp(self):
        self.robots = RobotFileParser()
        self.robots.parse(ROBOTS_TXT.read_text().splitlines())

    def test_sitemap_is_advertised(self):
        self.assertIn(
            "https://ubuntu.com/blog/sitemap.xml", self.robots.site_maps()
        )

    def test_sitemap_and_posts_are_allowed_for_every_group(self):
        for agent in ["*", "GPTBot", "ClaudeBot", "PerplexityBot"]:
            for url in [
                "https://ubuntu.com/blog/sitemap.xml",
                "https://ubuntu.com/blog/example-post",
            ]:
                with self.subTest(agent=agent, url=url):
                    self.assertTrue(self.robots.can_fetch(agent, url))


if __name__ == "__main__":
    unittest.main()
