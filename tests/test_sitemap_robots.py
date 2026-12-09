# Standard library
import re
import unittest
from pathlib import Path
from unittest import mock
from xml.etree import ElementTree

# Local
from webapp import sitemap_filter
from webapp.app import app, blog_views
from webapp.sitemap_filter import RobotsRules, is_listable, robots_rules
from tests.test_blog_sitemap import FakeResponse, sitemap_urls

ROOT = Path(__file__).parent.parent
SITE = "https://ubuntu.com"
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


class TestRobotsRules(unittest.TestCase):
    def blocked(self, robots, path):
        return RobotsRules(robots).blocked_for_any_group(path)

    def test_disallow_matches_by_prefix(self):
        robots = "User-agent: *\nDisallow: /frame\n"

        self.assertTrue(self.blocked(robots, "/frame"))
        self.assertTrue(self.blocked(robots, "/frame/docs"))
        self.assertFalse(self.blocked(robots, "/about"))

    def test_longest_rule_wins_and_allow_wins_a_tie(self):
        robots = (
            "User-agent: *\n"
            "Disallow: /frame\n"
            "Allow: /frame/docs\n"
            "Disallow: /a\n"
            "Allow: /a\n"
        )

        self.assertFalse(self.blocked(robots, "/frame/docs/page"))
        self.assertTrue(self.blocked(robots, "/frame/other"))
        self.assertFalse(self.blocked(robots, "/a"))

    def test_wildcards_and_end_anchor(self):
        robots = "User-agent: *\nDisallow: /*/thank-you\nDisallow: /x$\n"

        self.assertTrue(self.blocked(robots, "/blog/thank-you-cc"))
        self.assertTrue(self.blocked(robots, "/x"))
        self.assertFalse(self.blocked(robots, "/x/y"))

    def test_each_group_is_checked(self):
        robots = (
            "User-agent: *\n"
            "Disallow: /a\n"
            "User-agent: GPTBot\n"
            "User-agent: ClaudeBot\n"
            "Disallow: /b\n"
        )

        self.assertTrue(self.blocked(robots, "/a"))
        self.assertTrue(self.blocked(robots, "/b"))
        self.assertFalse(self.blocked(robots, "/c"))

    def test_empty_disallow_blocks_nothing(self):
        self.assertFalse(self.blocked("User-agent: *\nDisallow:\n", "/a"))


class TestListablePages(unittest.TestCase):
    def test_partials_and_test_forms_are_not_listable(self):
        for path in (
            "/pro/attach/partials/_confirmation",
            "/tests/_form-generator",
        ):
            with self.subTest(path=path):
                self.assertFalse(is_listable(path))

    def test_redirected_and_login_pages_are_not_listable(self):
        for path in ("/advantage", "/pro/distributor", "/pro/attach"):
            with self.subTest(path=path):
                self.assertFalse(is_listable(path))

    def test_blocked_pages_are_not_listable(self):
        self.assertFalse(is_listable("/contact-us"))
        self.assertFalse(is_listable("/server/contact-us"))

    def test_noindex_pages_are_not_listable(self):
        self.assertFalse(is_listable("/search"))

    def test_normal_pages_are_listable(self):
        for path in ("/", "/pro", "/frame/docs", "/engage/anything"):
            with self.subTest(path=path):
                self.assertTrue(is_listable(path))


class TestSitemapTreeFilter(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()
        patch = mock.patch.object(
            sitemap_filter.directory_parser.app,
            "get_git_last_modified_time",
            return_value=None,
        )
        patch.start()
        self.addCleanup(patch.stop)

    def listed_paths(self, node, paths=None):
        paths = [] if paths is None else paths
        if "sitemap_exclude" not in node:
            paths.append(node["name"] or "/")
        for child in node["children"]:
            self.listed_paths(child, paths)
        return paths

    def test_sitemap_parser_lists_only_listable_pages(self):
        response = self.client.get("/sitemap_parser")

        self.assertEqual(response.status_code, 200)
        paths = self.listed_paths(response.get_json())
        self.assertIn("/pro", paths)
        self.assertEqual([path for path in paths if not is_listable(path)], [])

    def test_generated_sitemap_omits_unlistable_pages(self):
        with app.test_request_context():
            xml = sitemap_filter.generate_sitemap(
                str(ROOT / "templates"), SITE, exclude_paths=["templates"]
            )

        locs = re.findall(r"<loc>(.*?)</loc>", xml)
        self.assertIn(f"{SITE}/pro", locs)
        for unwanted in (
            "/tests/_form-generator",
            "/pro/attach/partials/_confirmation",
            "/pro/attach",
            "/advantage",
            "/contact-us",
        ):
            self.assertNotIn(SITE + unwanted, locs)


class TestAdvertisedSitemapsAreCrawlable(unittest.TestCase):
    """A URL must not be both advertised and blocked by robots.txt"""

    def advertised_sitemaps(self):
        robots = (ROOT / "robots.txt").read_text(encoding="utf-8")
        listed = re.findall(r"^Sitemap:\s*(\S+)", robots, re.M)

        index = ElementTree.fromstring(
            (ROOT / "templates" / "sitemap_index.xml").read_bytes()
        )
        listed += [loc.text for loc in index.iter(f"{SITEMAP_NS}loc")]

        return {url[len(SITE) :] for url in listed}  # noqa: E203

    def test_sitemaps_are_not_blocked(self):
        sitemaps = self.advertised_sitemaps()

        self.assertIn("/engage/sitemap.xml", sitemaps)
        self.assertIn("/frame/docs/page/sitemap.xml", sitemaps)
        self.assertEqual(
            sorted(
                path
                for path in sitemaps
                if robots_rules().blocked_for_any_group(path)
            ),
            [],
        )


class TestBlogSitemapRobots(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()
        self.sitemap = app.view_functions["blog_sitemap"].sitemap
        self.sitemap.clear_cache()
        self.addCleanup(self.sitemap.clear_cache)

    def test_slugs_blocked_by_a_robots_prefix_are_omitted(self):
        slugs = ["thank-you-cc", "searching-in-the-dash", "ordinary-post"]
        patch = mock.patch.object(
            blog_views.api, "request", return_value=FakeResponse(slugs)
        )
        patch.start()
        self.addCleanup(patch.stop)

        response = self.client.get("/blog/sitemap.xml")

        self.assertEqual(
            sitemap_urls(response), [f"{SITE}/blog/ordinary-post"]
        )


if __name__ == "__main__":
    unittest.main()
