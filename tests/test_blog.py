# Standard library
import unittest
from unittest import mock

# Packages
import flask

# Local
from webapp.app import app, blog_views

FALLBACK_IMAGE = "94c82a15-blog_fallback_image.png"


def make_article(slug, with_image=True):
    article = {
        "id": 1,
        "slug": slug,
        "title": {"rendered": "A post"},
        "excerpt": {"raw": "Excerpt", "rendered": "<p>Excerpt</p>"},
        "group": {"name": "Cloud and Server", "slug": "cloud-and-server"},
    }
    if with_image:
        article["image"] = {
            "source_url": "https://assets.ubuntu.com/v1/post-image.png"
        }
    else:
        article["image"] = None
    return article


class TestBlogPagesWithoutFeaturedImage(unittest.TestCase):
    def setUp(self):
        app.testing = True
        self.client = app.test_client()

    def _get(self, path, articles, **api_returns):
        metadata = {"total_pages": "1", "total_posts": str(len(articles))}
        patches = [
            mock.patch.object(
                blog_views.api,
                "get_articles",
                return_value=(articles, metadata),
            )
        ]
        for method, value in api_returns.items():
            patches.append(
                mock.patch.object(blog_views.api, method, return_value=value)
            )
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return self.client.get(path)

    def test_tag_page_renders_post_without_image(self):
        articles = [make_article("with-image"), make_article("none", False)]
        response = self._get(
            "/blog/tag/microk8s",
            articles,
            get_tag_by_slug={"id": 5, "name": "microk8s", "slug": "microk8s"},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn("post-image.png", body)
        self.assertIn(FALLBACK_IMAGE, body)

    def test_author_page_renders_post_without_image(self):
        author = {
            "id": 7,
            "name": "An Author",
            "slug": "an-author",
            "description": "About",
            "avatar_urls": {"96": "https://example.com/avatar.png"},
        }
        response = self._get(
            "/blog/author/an-author",
            [make_article("none", False)],
            get_user_by_username=author,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(FALLBACK_IMAGE, response.get_data(as_text=True))

    def test_featured_article_renders_post_without_image(self):
        with app.test_request_context("/blog"):
            html = flask.render_template(
                "blog/featured-article.html",
                featured_articles=[make_article("none", False)],
            )

        self.assertIn(FALLBACK_IMAGE, html)

    def test_retired_tag_returns_404(self):
        response = self._get("/blog/tag/retired", [], get_tag_by_slug={})

        self.assertEqual(response.status_code, 404)

    def test_retired_author_returns_404(self):
        response = self._get(
            "/blog/author/retired", [], get_user_by_username={}
        )

        self.assertEqual(response.status_code, 404)


if __name__ == "__main__":
    unittest.main()
