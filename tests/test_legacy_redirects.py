import unittest
from urllib.parse import urlparse

import flask

from webapp.app import app


def location_path(response):
    """Path and query of the Location header (flask-base sends absolute)"""
    parsed = urlparse(response.headers["Location"])
    return parsed.path + (f"?{parsed.query}" if parsed.query else "")


def legacy_hook():
    return next(
        function
        for function in app.after_request_funcs[None]
        if getattr(function, "__name__", "") == "apply_legacy_fallbacks"
    )


class TestLegacyFallbacks(unittest.TestCase):
    """
    nginx sends the retired hosts to /certified, /developer, /blog and
    /tutorials plus the old path, so the paths below are what the app sees.
    These rules apply only to a response that is a 404.
    """

    def setUp(self):
        self.client = app.test_client()

    def fallback(self, path, status=404, method="GET"):
        """
        Run the fallback on a response with the given status, without
        depending on what the page itself does (the blog needs network)
        """
        with app.test_request_context(path, method=method):
            return legacy_hook()(flask.make_response("", status))

    def assert_permanent(self, path, expected):
        response = self.fallback(path)

        self.assertEqual(response.status_code, 301, path)
        self.assertEqual(location_path(response), expected, path)

    def assert_gone(self, path):
        self.assertEqual(self.fallback(path).status_code, 410, path)

    def test_only_a_404_is_changed(self):
        for status in (200, 301, 302, 410, 500):
            for path in ("/developer/api/foo", "/blog/event/aws-summit"):
                with self.subTest(status=status, path=path):
                    response = self.fallback(path, status)

                    self.assertEqual(response.status_code, status)

    def test_only_get_and_head_are_changed(self):
        response = self.fallback("/developer/api/foo", method="POST")

        self.assertEqual(response.status_code, 404)

    def test_head_requests_are_changed_too(self):
        response = self.client.head("/developer/api/foo")

        self.assertEqual(response.status_code, 410)

        response = self.client.head("/certified/catalog/component/x")

        self.assertEqual(response.status_code, 301)
        self.assertEqual(location_path(response), "/certified")

    def test_replacement_responses_get_the_common_headers(self):
        for path in ("/developer/api/foo", "/certified/catalog/component/x"):
            with self.subTest(path=path):
                headers = self.client.get(path).headers

                for name in (
                    "Content-Security-Policy",
                    "Referrer-Policy",
                    "Cross-Origin-Opener-Policy",
                    "Cross-Origin-Resource-Policy",
                ):
                    self.assertIn(name, headers)

    def test_error_pages_name_the_bug_report_link(self):
        for path in ("/no-such-page-xyz", "/developer/api/foo"):
            with self.subTest(path=path):
                body = self.client.get(path).get_data(as_text=True)

                self.assertIn(
                    'aria-label="File a bug on the ubuntu.com GitHub '
                    'repository"',
                    body,
                )

    def test_missing_pages_through_the_app(self):
        for path, status in (
            ("/developer/api/ubuntu-12.04/c/dee", 410),
            ("/certified/catalog/component/046b:ff31", 301),
            ("/tutorials/reload", 410),
            ("/blog/event/aws-summit", 301),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, status)

    def test_redirect_is_only_cached_briefly(self):
        response = self.client.get("/blog/event/aws-summit")

        self.assertEqual(response.cache_control.max_age, 300)

    def test_existing_pages_and_redirects_are_untouched(self):
        for path, status in (
            ("/developer", 302),
            ("/developer/core/get-started", 302),
            ("/certified/hardware/201008-6478", 302),
            ("/certified/catalog/search", 302),
        ):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, status)

    def test_certification_catalogue_falls_back_to_the_hub(self):
        for path in (
            "/certified/catalog/component/046b:ff31",
            "/certified/catalog/component/1028:1fa8/8086:1563",
        ):
            with self.subTest(path=path):
                self.assert_permanent(path, "/certified")

    def test_developer_site_content_is_gone(self):
        for path in (
            "/developer/api/ubuntu-12.04/c/dee",
            "/developer/api/devel/ubuntu-12.04/python/AppIndicator-0.1.html",
            "/developer/2011/08/oil-rush-is-now-available-in-the-store",
            "/developer/zh-cn/platform/sdk",
        ):
            with self.subTest(path=path):
                self.assert_gone(path)

    def test_developer_packaging_has_a_successor(self):
        self.assert_permanent("/developer/packaging/epub", "/project/docs/")

    def test_old_tutorials_app_shell_is_gone(self):
        for path in (
            "/tutorials/bundled/src/codelabs-index.html",
            "/tutorials/bundled/src/codelabs-index",
            "/tutorials/es6-bundled/src/ubuntu-tutorials-app.html",
            "/tutorials/src/codelabs-page.html",
            "/tutorials/reload",
        ):
            with self.subTest(path=path):
                self.assert_gone(path)

    def test_old_codelabs_go_to_their_tutorial(self):
        for path, slug in (
            (
                "/tutorials/bundled/src/codelabs/"
                "tutorial-guidelines/index.html",
                "guidelines",
            ),
            (
                "/tutorials/es6-bundled/src/codelabs/"
                "tutorial-burn-a-dvd-on-macos",
                "burn-a-dvd-on-macos",
            ),
        ):
            with self.subTest(path=path):
                self.assert_permanent(path, f"/tutorials/{slug}")

    def test_old_tutorials_bundles_go_to_the_hub(self):
        for path in (
            "/tutorials/bundled",
            "/tutorials/es6-bundled",
            "/tutorials/bundled/src/codelabs/no-such-codelab",
        ):
            with self.subTest(path=path):
                self.assert_permanent(path, "/tutorials")

    def test_old_tutorials_without_a_successor_go_to_the_hub(self):
        self.assert_permanent("/tutorials/create-first-snap", "/tutorials")
        self.assert_permanent(
            "/tutorials/tutorial-burn-a-dvd-on-ubuntu-1604",
            "/tutorials/burn-a-dvd-on-ubuntu",
        )

    def test_blog_post_types_without_a_successor_go_to_an_archive(self):
        for path, archive in (
            ("/blog/event/aws-summit", "events"),
            ("/blog/webinar/dont-wait-for-mitaka", "webinars"),
            ("/blog/news/ubuntu-at-cebit-2005", "news"),
            ("/blog/topics/news/campaigns", "news"),
            ("/blog/category/webinars/page/2", "webinars"),
            ("/blog/category/white-papers/page/2", "white-papers"),
        ):
            with self.subTest(path=path):
                self.assert_permanent(
                    path, f"/blog/archives?category={archive}"
                )

    def test_blog_posts_under_old_paths_go_straight_to_the_post(self):
        for path, slug in (
            (
                "/blog/news/press-releases/"
                "canonical-hosts-leading-odms-at-ubuntu-hardware-summit",
                "canonical-hosts-leading-odms-at-ubuntu-hardware-summit",
            ),
            ("/blog/resources/factsheet/openstack-primer", "openstack-primer"),
            (
                "/blog/cloud/enterprise-cloud-mergers-and-acquisitions",
                "enterprise-cloud-mergers-and-acquisitions",
            ),
            (
                "/blog/2016/02/22/canonicals-vnf-pil-for-nfv-scale-out-"
                "architectures/embed",
                "canonicals-vnf-pil-for-nfv-scale-out-architectures",
            ),
        ):
            with self.subTest(path=path):
                self.assert_permanent(path, f"/blog/{slug}")

    def test_retired_tags_authors_and_dates_go_to_the_blog(self):
        for path in (
            "/blog/tag/adobe",
            "/blog/tag/snappy-ubuntu-core/page/2",
            "/blog/author/beuno",
            "/blog/authors",
            "/blog/tablet",
            "/blog/09",
            "/blog/the-orange-box",
        ):
            with self.subTest(path=path):
                self.assert_permanent(path, "/blog")

    def test_paged_tag_listings_go_to_the_first_page(self):
        self.assert_permanent("/blog/tag/cloud/page/3", "/blog/tag/cloud")
        self.assert_permanent("/blog/category/news/page/3", "/blog/tag/news")
        self.assert_permanent(
            "/blog/group/internet-of-things/page/2",
            "/blog/tag/internet-of-things",
        )
        self.assert_permanent("/blog/topics/phone/page/2", "/blog/tag/phone")

    def test_query_string_is_kept(self):
        self.assert_permanent(
            "/blog/event/aws-summit?utm_source=x",
            "/blog/archives?category=events&utm_source=x",
        )
