"""
Flat sitemap of the blog posts this site serves.

Posts are listed as <site_url>/blog/<slug>, using the same WordPress filters
as the article page so that every listed URL is one the site returns 200 for.
"""

# Standard library
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from urllib.parse import quote
from xml.sax.saxutils import escape

# Packages
import flask
from requests.exceptions import RequestException
from werkzeug.exceptions import ServiceUnavailable

# Local
from webapp.sitemap_filter import robots_rules

CACHE_TTL = 6 * 3600
# Largest page size the WordPress REST API accepts
PER_PAGE = 100
MAX_WORKERS = 4


class BlogSitemap:
    def __init__(self, blog_views, site_url):
        self.blog_views = blog_views
        self.site_url = site_url.rstrip("/")
        self._lock = Lock()
        self._posts = []
        self._fetched_at = 0

    def clear_cache(self):
        with self._lock:
            self._posts = []
            self._fetched_at = 0

    def _fetch_page(self, page):
        views = self.blog_views

        return views.api.request(
            "posts",
            {
                "categories": views.category_ids + views.featured_category_ids,
                "tags": views.tag_ids,
                "tags_exclude": views.excluded_tags,
                "status": views.status,
                "per_page": PER_PAGE,
                "page": page,
            },
            embed=False,
            fields=["slug", "modified_gmt"],
        )

    def _fetch_posts(self):
        """Return [(slug, lastmod)] where lastmod is None when unknown"""
        responses = [self._fetch_page(1)]
        total_pages = int(responses[0].headers.get("X-WP-TotalPages", 1))

        if total_pages > 1:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                responses.extend(
                    pool.map(self._fetch_page, range(2, total_pages + 1))
                )

        # A post published while paging shifts later pages, so dedupe
        posts = {}
        for response in responses:
            for post in response.json():
                modified = post.get("modified_gmt")
                # modified_gmt is UTC without a designator, as Yoast emitted
                posts.setdefault(
                    post["slug"], f"{modified}+00:00" if modified else None
                )

        if not posts:
            raise ValueError("WordPress returned no posts")

        return list(posts.items())

    def posts(self):
        with self._lock:
            if self._posts and time.monotonic() - self._fetched_at < CACHE_TTL:
                return self._posts

            try:
                self._posts = self._fetch_posts()
                self._fetched_at = time.monotonic()
            except (RequestException, ValueError, KeyError) as error:
                # Never cache a failure. Serve the last good list if there is
                # one, otherwise tell crawlers to retry rather than publish
                # an empty or partial sitemap.
                flask.current_app.logger.error(
                    "Blog sitemap fetch failed", exc_info=error
                )
                if not self._posts:
                    raise ServiceUnavailable("Blog sitemap unavailable")

            return self._posts

    def view(self):
        rules = robots_rules()
        entries = []
        for slug, lastmod in self.posts():
            path = "/blog/" + quote(slug, safe="%")
            # robots.txt matches by prefix, so a slug such as
            # "thank-you-cc" can be blocked by a rule meant for other pages
            if not rules.blocked_for_any_group(path):
                entries.append((escape(self.site_url + path), lastmod))

        urls = "".join(
            f"  <url><loc>{loc}</loc>"
            + (f"<lastmod>{lastmod}</lastmod>" if lastmod else "")
            + "</url>\n"
            for loc, lastmod in entries
        )
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            f"{urls}"
            "</urlset>\n"
        )

        response = flask.make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response


def build_blog_sitemap(blog_views, site_url):
    sitemap = BlogSitemap(blog_views, site_url)

    def blog_sitemap():
        return sitemap.view()

    blog_sitemap.sitemap = sitemap

    return blog_sitemap
