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

CACHE_TTL = 3600
# Largest page size the WordPress REST API accepts
PER_PAGE = 100
MAX_WORKERS = 4


class BlogSitemap:
    def __init__(self, blog_views, site_url):
        self.blog_views = blog_views
        self.site_url = site_url.rstrip("/")
        self._lock = Lock()
        self._slugs = []
        self._fetched_at = 0

    def clear_cache(self):
        with self._lock:
            self._slugs = []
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
            fields=["slug"],
        )

    def _fetch_slugs(self):
        first_page = self._fetch_page(1)
        total_pages = int(first_page.headers.get("X-WP-TotalPages", 1))
        slugs = [post["slug"] for post in first_page.json()]

        if total_pages > 1:
            with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
                for response in pool.map(
                    self._fetch_page, range(2, total_pages + 1)
                ):
                    slugs.extend(post["slug"] for post in response.json())

        # A post published while paging shifts later pages, so dedupe
        slugs = list(dict.fromkeys(slugs))

        if not slugs:
            raise ValueError("WordPress returned no posts")

        return slugs

    def slugs(self):
        with self._lock:
            if self._slugs and time.monotonic() - self._fetched_at < CACHE_TTL:
                return self._slugs

            try:
                self._slugs = self._fetch_slugs()
                self._fetched_at = time.monotonic()
            except (RequestException, ValueError, KeyError) as error:
                # Never cache a failure. Serve the last good list if there is
                # one, otherwise tell crawlers to retry rather than publish
                # an empty or partial sitemap.
                flask.current_app.logger.error(
                    "Blog sitemap fetch failed", exc_info=error
                )
                if not self._slugs:
                    raise ServiceUnavailable("Blog sitemap unavailable")

            return self._slugs

    def view(self):
        urls = "".join(
            "  <url><loc>"
            f"{escape(self.site_url + '/blog/' + quote(slug, safe='%'))}"
            "</loc></url>\n"
            for slug in self.slugs()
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
