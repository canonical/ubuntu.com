# Standard library
import html
import json
import math
import os
import re
import requests
import time
import logging
import sentry_sdk
from urllib.parse import (
    quote,
    unquote,
    urlparse,
    urlunparse,
    urlencode,
    parse_qs,
)
from datetime import datetime, date

# Packages
import dateutil
import feedparser
import flask
import jinja2
import nh3
import yaml
from bs4 import BeautifulSoup
from canonicalwebteam.discourse import (
    DiscourseAPI,
    DocParser,
    Docs,
    RateLimitedError,
)
from canonicalwebteam.search.models import get_search_results
from canonicalwebteam.search.views import NoAPIKeyError
from canonicalwebteam.directory_parser import scan_directory
from geolite2 import geolite2
from markupsafe import escape
from requests import Session
from requests.exceptions import HTTPError, RequestException
from werkzeug.exceptions import BadRequest, ServiceUnavailable
from canonicalwebteam.flask_base.env import get_flask_env
from flask.views import View

# Local
from webapp.login import user_info
from webapp.marketo import MarketoAPI
from webapp.utils import format_community_event_time
from webapp.constants import (
    ENGAGE_UI_TRANSLATIONS,
    MARKETO_INJECTION_PATTERNS,
    MARKETO_NON_LEAD_FIELDS,
)

ip_reader = geolite2.reader()
session = Session()

marketo_session = Session()
marketo_api = MarketoAPI(
    get_flask_env("MARKETO_API_URL"),
    get_flask_env("MARKETO_API_CLIENT"),
    get_flask_env("MARKETO_API_SECRET"),
    marketo_session,
)
GITHUB_TOKEN = get_flask_env("GITHUB_TOKEN")


def _build_mirror_list(local=False, country_code=None):
    # Build mirror list
    mirrors = []
    mirror_list = []

    try:
        with open(
            f"{os.getcwd()}/etc/ubuntu-mirrors-rss.xml", encoding="utf-8"
        ) as rss:
            mirrors = feedparser.parse(rss.read()).entries
    except IOError:
        pass

    # get all mirrors
    if not local:
        for mirror in mirrors:
            mirror_list.append(
                {
                    "link": mirror["link"],
                    "bandwidth": mirror["mirror_bandwidth"],
                }
            )
        return mirror_list

    # get local mirrors based on IP location
    if country_code:
        for mirror in mirrors:
            is_local_mirror = mirror["mirror_countrycode"] == country_code
            is_https = mirror["link"].startswith("https")

            if is_local_mirror and is_https:
                mirror_list.append(
                    {
                        "link": mirror["link"],
                        "bandwidth": mirror["mirror_bandwidth"],
                    }
                )

    return mirror_list


def show_template(filename):
    try:
        template_content = flask.render_template(f"templates/{filename}.html")
    except jinja2.exceptions.TemplateNotFound:
        flask.abort(404)

    return (
        template_content,
        {"Access-Control-Allow-Origin": "*"},
    )


def download_server_steps():
    templates = {
        "server": "download/server/manual.html",
        "multipass": "download/server/_multipass.html",
        "choose": "download/server/_choose.html",
    }
    context = {}
    step = flask.request.form.get("next-step") or "server"

    if step not in templates:
        flask.abort(400)

    return flask.render_template(templates[step], **context)


def download_thank_you(category):
    version = flask.request.args.get("version", "")
    architecture = flask.request.args.get("architecture", "").replace(" ", "+")
    lts = flask.request.args.get("lts", "")

    if version and not architecture:
        flask.abort(400)

    return (
        flask.render_template(
            f"download/{category}/thank-you.html",
            version=version,
            architecture=architecture,
            lts=lts,
        ),
        {"Cache-Control": "no-cache"},
    )


def wsl_install_redirect():
    """
    View to redirect to the Ubuntu Pro for WSL GitHub release download.
    Used on 'wsl' page.
    """
    download_url = (
        "https://github.com/canonical/ubuntu-pro-for-wsl/releases/"
        "latest/download/UbuntuProForWSL.msixbundle"
    )
    return flask.redirect(download_url, code=302)


def appliance_install(appliance, device):
    with open("appliances.yaml", encoding="utf-8") as appliances:
        appliances = yaml.safe_load(appliances)

    return flask.render_template(
        f"appliance/{appliance}/{device}.html",
        http_host=flask.request.host,
        appliance=appliances["appliances"][appliance],
    )


def ubuntu_release_meta():
    """
    Returns the ubuntu releases information.
    """
    url_release = "https://changelogs.ubuntu.com/meta-release"
    url_release_dev = "https://changelogs.ubuntu.com/meta-release-development"

    def parse_meta_url(url):
        releases = {}

        meta_data = requests.get(url, timeout=5)
        if not meta_data.ok:
            raise ValueError(
                f"Unable to download meta-release data from {url}"
            )

        for release in meta_data.content.decode("utf-8").split("\n\n"):
            # use the baseloader to prevent it from munging the version
            # from a string to some odd integer value
            # BaseLoader only builds str/list/dict, so it can't construct
            # arbitrary objects.
            release_data = yaml.load(  # nosec B506
                release, Loader=yaml.BaseLoader
            )

            if (
                "Version" not in release_data
                or "Dist" not in release_data
                or "Name" not in release_data
            ):
                continue

            version_id_parts = (
                release_data["Version"].removesuffix(" LTS").split(".")[:2]
            )
            release_data["Version"] = ".".join(version_id_parts)
            release_data["VersionTuple"] = tuple(
                int(part) for part in version_id_parts
            )

            releases[release_data["Dist"]] = release_data

        return releases

    releases = parse_meta_url(url_release)
    releases_dev = parse_meta_url(url_release_dev)
    releases.update(releases_dev)

    return releases


def releasenotes_redirect():
    """
    View to redirect to release notes document URIs.
    We use a different behavior depending on the requested version:
     - Redirect to https://documentation.ubuntu.com/ for 22.04 and all the
       versions later or equal than 24.04
     - Redirect to https://wiki.ubuntu.com/ for versions earlier than 22.04.

    This used to be done in the Apache frontend, but that is going away
    to be replace by the content-cache.

    Old apache redirects: https://pastebin.canonical.com/p/3TXyyNkWkg/
    """

    base_uri = "https://documentation.ubuntu.com/release-notes/"
    version = flask.request.args.get("ver", "")[:5]

    if not version:
        return flask.redirect(base_uri)

    try:
        releases = ubuntu_release_meta()
    except (ValueError, requests.exceptions.Timeout) as e:
        sentry_sdk.capture_exception(e)
        return flask.redirect(base_uri)

    for release in releases.values():
        if version == release["Version"]:
            version_tuple = release["VersionTuple"]
            if version_tuple == (22, 4) or version_tuple >= (24, 4):
                return flask.redirect(f"{base_uri}{version}/")

            release_slug = release["Name"].replace(" ", "")
            return flask.redirect(
                f"https://wiki.ubuntu.com/{release_slug}/ReleaseNotes"
            )

    return flask.redirect(base_uri)


def account_query():
    """
    A JSON endpoint to request login status
    """

    return flask.jsonify(
        {
            "account": user_info(flask.session),
        }
    )


def json_asset_query(file_name):
    """
    A JSON endpoint to request JSON assets from the asset manager
    """
    try:
        response = session.request(
            method="GET",
            url=f"https://assets.ubuntu.com/v1/{file_name}",
        )
        json = response.json()
    except HTTPError:
        sentry_sdk.capture_exception()

    return flask.jsonify(json)


def mirrors_query():
    """
    A JSON endpoint to request list of Ubuntu mirrors
    """
    local = flask.request.args.get("local", default=False)
    country = flask.request.args.get("country_code", default=None)

    if not local or local.lower() != "true":
        local = False
    else:
        local = True

    return (
        flask.jsonify(_build_mirror_list(local, country)),
        {"Cache-Control": "private"},
    )


def mirror_check():
    """
    An endpoint that checks if a file exists on a given mirror.
    Returns:
      - 200 with {"available": true} if the file exists
      - 400 with {"available": false} if file was not found or url was invalid
    """
    mirror_url = flask.request.args.get("mirror_url", default=None)

    if not mirror_url:
        return flask.jsonify({"available": False}), 400

    parsed = urlparse(mirror_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return flask.jsonify({"available": False}), 400

    try:
        response = session.head(mirror_url, timeout=5, allow_redirects=True)
        available = response.status_code == 200
    except Exception:
        available = False

    return flask.jsonify({"available": available})


def build_tutorials_index(session, tutorials_docs):
    def tutorials_index():
        page = flask.request.args.get("page", default=1, type=int)
        topic = flask.request.args.get("topic", default=None, type=str)
        sort = flask.request.args.get("sort", default=None, type=str)
        query = flask.request.args.get("q", default=None, type=str)
        posts_per_page = 15

        """
        Get search results from Google Custom Search
        """

        # Web tribe websites custom search ID
        search_engine_id = "adb2397a224a1fe55"

        # API key should always be provided as an environment variable
        search_api_key = get_flask_env("SEARCH_API_KEY")

        if query and not search_api_key:
            raise NoAPIKeyError("Unable to search: No API key provided")

        results = None

        if query:
            results = get_search_results(
                session=session,
                api_key=search_api_key,
                search_engine_id=search_engine_id,
                siteSearch="ubuntu.com/tutorials",
                query=query,
                site_restricted_search=False,
            )

        tutorials_docs.parser.parse()
        tutorials_docs.parser.parse_topic(tutorials_docs.parser.index_topic)

        if not topic:
            tutorials = tutorials_docs.parser.tutorials
        else:
            tutorials = [
                doc
                for doc in tutorials_docs.parser.tutorials
                if topic.lower() in doc["categories"]
            ]

        # Create list of topics
        topics_list = {}
        for item in tutorials_docs.parser.tutorials:
            if "categories" in item:
                for cat in item["categories"].split(", "):
                    cat_value = cat
                    cat = cat.strip().capitalize()
                    if cat == "Ua":
                        cat = "Ubuntu advantage"
                        cat_value = "ua"
                    if cat == "Iot":
                        cat = "IoT"
                    if cat == "Aws":
                        cat = "AWS"
                    if cat not in topics_list.keys():
                        topics_list[cat] = cat_value

        if query:
            temp_metadata = []
            if results.get("entries"):
                for result in results["entries"]:
                    start = result["link"].find("tutorials/")
                    end = len(result["link"])
                    identifier = result["link"][start:end]
                    if start != -1:
                        for doc in tutorials:
                            if identifier in doc["link"]:
                                temp_metadata.append(doc)
            tutorials = temp_metadata

        if sort == "difficulty-desc":
            tutorials = sorted(
                tutorials, key=lambda k: k["difficulty"], reverse=True
            )

        if sort == "difficulty-asc" or not sort:
            tutorials = sorted(
                tutorials, key=lambda k: k["difficulty"], reverse=False
            )

        total_results = len(tutorials)
        total_pages = math.ceil(total_results / posts_per_page)

        return flask.render_template(
            "tutorials/index.html",
            forum_url=tutorials_docs.parser.api.base_url,
            tutorials=tutorials,
            page=page,
            topic=topic.lower() if topic else topic,
            topics_list=dict(
                sorted(topics_list.items(), key=lambda key: key[0])
            ),
            sort=sort,
            query=query,
            posts_per_page=posts_per_page,
            total_results=total_results,
            total_pages=total_pages,
        )

    return tutorials_index


def build_engage_index(engage_docs):
    def engage_index():
        page = flask.request.args.get("page", default=1, type=int)
        preview = flask.request.args.get("preview")
        language = flask.request.args.get("language", default="en", type=str)
        language_filter = None if language == "all" else language
        resource = flask.request.args.get("resource", default=None, type=str)
        tags = flask.request.args.getlist("tag")
        if len(tags) == 1:
            tag = tags[0]
        elif len(tags) > 1:
            tag = tags
        else:
            tag = None
        limit = 14  # adjust as needed
        offset = (page - 1) * limit

        # Only show active items unless previewing. When resource and
        # language are both selected, scan active resource results and apply
        # the language filter before paginating because get_index supports
        # only two key/value filters (+ tag_value).
        key, value = "type", resource
        second_key, second_value = "language", language_filter
        filter_active_in_query = False
        filter_language_before_pagination = False
        if preview is None:
            if resource and language_filter:
                key, value = "active", "true"
                second_key, second_value = "type", resource
                filter_active_in_query = True
                filter_language_before_pagination = True
            elif not resource:
                key, value = "active", "true"
                filter_active_in_query = True
            elif not language_filter:
                second_key, second_value = "active", "true"
                filter_active_in_query = True

        if filter_language_before_pagination:
            active_items = []
            scan_limit = 100
            scan_offset = 0
            scan_total = None
            while scan_total is None or scan_offset < scan_total:
                (
                    batch,
                    count,
                    active_count,
                    scan_total,
                ) = engage_docs.get_index(
                    scan_limit,
                    scan_offset,
                    tag_value=tag,
                    key=key,
                    value=value,
                    second_key=second_key,
                    second_value=second_value,
                )
                active_items.extend(batch)
                scan_offset += scan_limit

            metadata = [
                item
                for item in active_items
                if str(item.get("language", "")).strip().lower()
                == language_filter.lower()
            ]
            current_total = len(metadata)
            end_offset = offset + limit
            metadata = metadata[offset:end_offset]
        elif tag or resource or language_filter or filter_active_in_query:
            (
                metadata,
                count,
                active_count,
                current_total,
            ) = engage_docs.get_index(
                limit,
                offset,
                tag_value=tag,
                key=key,
                value=value,
                second_key=second_key,
                second_value=second_value,
            )
        else:
            (
                metadata,
                count,
                active_count,
                current_total,
            ) = engage_docs.get_index(
                limit, offset, key="is_static", value=None
            )

        if (
            preview is None
            and not filter_active_in_query
            and not filter_language_before_pagination
        ):
            metadata = [
                item
                for item in metadata
                if str(item.get("active", "")).strip().lower() == "true"
            ]

        # Fixed so that engage page authors don't create random resource types
        resource_types = [
            "Blog",
            "Case Study",
            "Webinar",
            "Whitepaper",
            "Form",
            "Event",
            "Roadshow",
            "Guide",
        ]
        tags_list = engage_docs.get_engage_pages_tags()
        tags_list = sorted(set(tags_list), key=str.lower)
        total_pages = math.ceil(current_total / limit)

        return flask.render_template(
            "engage/index.html",
            forum_url=engage_docs.api.base_url,
            metadata=metadata,
            page=page,
            preview=preview,
            language=language,
            resource=resource,
            resource_types=sorted(resource_types),
            tags=tags_list,
            posts_per_page=limit,
            total_pages=total_pages,
            current_page=page,
        )

    return engage_index


def build_engage_page_resources(engage_docs):
    """
    JSON endpoint returning up to 3 engage page resources,
    optionally filtered by ?tag= and/or ?resource= query params.
    Serves cached data with 15 minute expiry.

    tag: is one of the tags defined in Discourse, e.g. "aws", "openstack"
    resource: is the resource type, e.g. "Webinar", "Whitepaper", "Case Study"
    """

    def engage_page_resources():
        page_tags = flask.request.args.getlist("tag")
        if len(page_tags) == 1:
            tag = page_tags[0]
        elif len(page_tags) > 1:
            tag = page_tags
        else:
            tag = None
        resource = flask.request.args.get("resource", default=None, type=str)

        if tag or resource:
            metadata, *_ = engage_docs.get_index(
                limit=3,
                tag_value=tag,
                key="type",
                value=resource,
            )
        else:
            metadata, *_ = engage_docs.get_index(
                limit=3, key="is_static", value=None
            )

        response = flask.jsonify(metadata)
        response.headers["Cache-Control"] = "public, max-age=900"
        return response

    return engage_page_resources


def build_engage_page(engage_pages):
    def engage_page(language, page):
        if language:
            path = f"/engage/{language}/{page}"
        else:
            path = f"/engage/{page}"
        metadata = engage_pages.get_engage_page(path)
        if not metadata:
            flask.abort(404)
        else:
            related_pages_metadata = []
            if "related_urls" in metadata:
                if metadata["related_urls"].strip() != "":
                    related_urls = metadata["related_urls"].split(",")
                    # Only show maximum of 3 related pages
                    for url in related_urls[:3]:
                        try:
                            page_metadata = engage_pages.get_engage_page(
                                url.strip()
                            )
                        except (
                            RateLimitedError,
                            ServiceUnavailable,
                            HTTPError,
                        ):
                            # Related pages are best-effort; skip when
                            # Discourse is unavailable rather than fail
                            # the whole page.
                            continue
                        if page_metadata is not None:
                            related_pages_metadata.append(page_metadata)

            # Generate translated UI strings for template
            lang_raw = (metadata.get("language") or "en").strip()
            lang_base = lang_raw.split("-")[0].lower()
            translations = ENGAGE_UI_TRANSLATIONS["additional_resources"]
            additional_resources_text = translations.get(
                lang_base, translations["en"]
            )

            return flask.render_template(
                "engage/base.html",
                forum_url=engage_pages.api.base_url,
                metadata=metadata,
                language=metadata["language"],
                resource=metadata["type"],
                related_pages_metadata=related_pages_metadata,
                additional_resources_text=additional_resources_text,
            )

    return engage_page


def match_tags(tags_1, tags_2):
    for tag_1 in tags_1:
        for tag_2 in tags_2:
            if tag_1.strip().lower() == tag_2.strip().lower():
                return True
            else:
                continue

    return False


def engage_thank_you(engage_pages):
    """
    Renders an engage pages thank-you page
    i.e. whitepapers, pdfs

    If there is no current topic it can't render the page
    e.g. accessing directly

    @parameters: language (optional) and page path name
    e.g. /cloud-init-whitepaper
    @returns: a function that renders a template
    """

    def render_template(language, page):
        if language:
            path = f"/engage/{language}/{page}"
        else:
            path = f"/engage/{page}"

        metadata = engage_pages.get_engage_page(path)
        if not metadata:
            flask.abort(404)

        # Stop potential spamming of /engage/<engage-page>/thank-you
        has_resource_url = bool(metadata.get("resource_url", ""))
        has_form = bool(metadata.get("form_id", ""))
        is_contact_form_only = metadata.get("contact_form_only") == "true"
        if not (has_resource_url or has_form or is_contact_form_only):
            return flask.abort(404)

        language = metadata["language"]
        if language and language != "en":
            template_language = f"engage/shared/_{language}_thank-you.html"
        else:
            template_language = "engage/thank-you.html"

        try:
            form_details = flask.session["form_details"]
        except KeyError:
            form_details = None

        return flask.render_template(
            template_language,
            request_url=flask.request.referrer,
            metadata=metadata,
            resource_name=metadata.get("type", ""),
            resource_url=metadata.get("resource_url", ""),
            form_details=form_details,
        )

    return render_template


def unlisted_engage_page(slug):
    """
    Renders an engage page that is separate from the
    discourse implementation
    """
    try:
        return flask.render_template(f"engage/unlisted/{slug}.html")
    except jinja2.exceptions.TemplateNotFound:
        return flask.abort(404)


def build_engage_pages_sitemap(engage_pages):
    """
    Create sitemaps for each engage page
    """

    def ep_sitemap():
        links = []
        (
            metadata,
            count,
            active_count,
            current_total,
        ) = engage_pages.get_index()

        if len(metadata) == 0:
            flask.abort(404)

        for page in metadata:
            links.append(
                {
                    "url": f'https://ubuntu.com{page["path"]}',
                    "last_updated": page["updated"].strftime(
                        "%Y-%m-%dT%H:%M:%SZ"
                    ),
                }
            )

        xml_sitemap = flask.render_template("sitemap.xml", links=links)

        response = flask.make_response(xml_sitemap)
        response.headers["Content-Type"] = "application/xml"
        response.headers["Cache-Control"] = "public, max-age=43200"

        return response

    return ep_sitemap


def build_engage_pages_metadata(engage_pages):
    """
    Retrieve a all engage pages metadata as a single JSON structure.
    The data is cached and refreshed once per day.
    """
    _cache = {"data": None, "last_update_date": None}

    def get_metadata():
        today = datetime.now().replace(
            hour=0, minute=0, second=0, microsecond=0
        )

        if _cache["last_update_date"] != today or _cache["data"] is None:
            all_pages = []
            limit = 100
            offset = 0
            current_total = 1

            while offset < current_total:
                pages_list, total_count, active_count, current_total = (
                    engage_pages.get_index(limit=limit, offset=offset)
                )

                for page in pages_list:
                    if "path" in page and page["path"]:
                        sanitized_page = {
                            "topic_name": str(page.get("topic_name", "")),
                            "path": str(page.get("path", "")),
                            "form_id": str(page.get("form_id", "")),
                            "webinar_code": str(page.get("webinar_code", "")),
                            "resource_url": str(page.get("resource_url", "")),
                            "author": str(
                                page.get("author", "")
                            ),  # Author doesn't exist yet
                            "active": str(page.get("active", "")),
                            "tags": str(page.get("tags", "")),
                            "type": str(page.get("type", "")),
                        }
                        all_pages.append(sanitized_page)

                offset += limit

            all_pages_metadata = {
                "total_count": total_count,
                "pages": all_pages,
            }

            _cache["data"] = all_pages_metadata
            _cache["last_update_date"] = today

        response = flask.jsonify(_cache["data"])
        response.headers["Cache-Control"] = "public, max-age=86400"

        return response

    return get_metadata


def openstack_install():
    """
    OpenStack install docs
    Instructions for OpenStack installation pulled from Discourse
    """
    discourse_api = DiscourseAPI(
        base_url="https://discourse.ubuntu.com/",
        session=session,
        cache=None,
    )
    openstack_install_parser = DocParser(
        api=discourse_api,
        index_topic_id=23346,
        url_prefix="/openstack/install",
    )
    openstack_install_docs = Docs(
        parser=openstack_install_parser,
        document_template="/openstack/install.html",
        url_prefix="/openstack/install",
        blueprint_name="openstack-install-docs",
    )

    singlenode_topic = openstack_install_docs.parser.api.get_topic(35230)
    singlenode_topic_soup = BeautifulSoup(
        singlenode_topic["post_stream"]["posts"][0]["cooked"],
        features="html.parser",
    )
    singlenode_content = openstack_install_parser._process_topic_soup(
        singlenode_topic_soup
    )
    openstack_install_docs.parser._replace_lightbox(singlenode_topic_soup)

    multinode_topic = openstack_install_docs.parser.api.get_topic(35727)
    multinode_topic_soup = BeautifulSoup(
        multinode_topic["post_stream"]["posts"][0]["cooked"],
        features="html.parser",
    )
    multinode_content = openstack_install_docs.parser._process_topic_soup(
        multinode_topic_soup
    )
    openstack_install_docs.parser._replace_lightbox(multinode_topic_soup)

    return flask.render_template(
        "openstack/install.html",
        single_node=str(singlenode_content),
        multi_node=str(multinode_content),
    )


def german_why_openstack():
    return flask.render_template("engage/de_why-openstack.html")


def french_why_openstack():
    return flask.render_template("engage/fr_why-openstack.html")


def spanish_why_openstack():
    return flask.render_template("engage/es_why-openstack.html")


def build_tutorials_query(tutorials_docs):
    def tutorials_query():
        topic = flask.request.args.get("topic", default="", type=str)

        tutorials_docs.parser.parse()
        tutorials_docs.parser.parse_topic(tutorials_docs.parser.index_topic)

        tutorials = [
            doc
            for doc in tutorials_docs.parser.tutorials
            if topic in doc.get("categories", [])
        ]

        tutorials = sorted(
            tutorials,
            key=lambda k: k.get("difficulty", 1),
            reverse=True,
        )

        return flask.jsonify(tutorials)

    return tutorials_query


# Blog
# ===
class BlogView(flask.views.View):
    def __init__(self, blog_views):
        self.blog_views = blog_views


class BlogRedirects(BlogView):
    def dispatch_request(self, slug):
        slug = quote(slug, safe="/:?&")
        context = self.blog_views.get_article(slug)

        if "article" not in context:
            return flask.abort(404)

        # Set blog notice date
        blog_notice = {}
        created_at, updated_at = dateutil.parser.parse(
            context["article"]["date_gmt"]
        ), dateutil.parser.parse(context["article"]["modified_gmt"])

        date_now = datetime.now()

        created_at_difference = dateutil.relativedelta.relativedelta(
            date_now, created_at
        ).years

        updated_at_difference = dateutil.relativedelta.relativedelta(
            date_now, updated_at
        ).years

        # Check if date was published or updated over a year
        if created_at_difference >= 1 and updated_at_difference >= 1:
            #  Decide whether to show updated or published date difference
            if (
                updated_at
                > dateutil.relativedelta.relativedelta(days=+1) + created_at
            ):
                blog_notice["updated"] = True
                blog_notice["difference_in_years"] = updated_at_difference
            else:
                blog_notice["updated"] = False
                blog_notice["difference_in_years"] = created_at_difference

        context["blog_notice"] = blog_notice

        return flask.render_template("blog/article.html", **context)


class BlogCustomTopic(BlogView):
    def dispatch_request(self, slug):
        page_param = flask.request.args.get("page", default=1, type=int)
        context = self.blog_views.get_topic(slug, page_param)

        return flask.render_template(f"blog/topics/{slug}.html", **context)


class BlogSitemapIndex(BlogView):
    def dispatch_request(self):
        response = session.get(
            "https://admin.insights.ubuntu.com/sitemap_index.xml"
        )

        xml = response.text.replace(
            "https://admin.insights.ubuntu.com/",
            "https://ubuntu.com/blog/sitemap/",
        )
        xml = re.sub(r"<\?xml-stylesheet.*\?>", "", xml)

        response = flask.make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response


class BlogSitemapPage(BlogView):
    def dispatch_request(self, slug):
        response = session.get(f"https://admin.insights.ubuntu.com/{slug}.xml")

        if response.status_code == 404:
            return flask.abort(404)

        xml = response.text.replace(
            "https://admin.insights.ubuntu.com/", "https://ubuntu.com/blog/"
        )
        xml = re.sub(r"<\?xml-stylesheet.*\?>", "", xml)

        response = flask.make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response


class RoboticsDocsSitemapIndex(View):
    def dispatch_request(self):
        try:
            response = session.get(
                "https://canonical-robotics.readthedocs-hosted.com/"
                "en/latest/sitemap.xml",
                timeout=10,
            )
            response.raise_for_status()
        except RequestException:
            return flask.abort(502)

        xml = response.text.replace(
            "https://canonical-robotics.readthedocs-hosted.com/en/latest/",
            "https://ubuntu.com/robotics/docs/",
        )
        xml = re.sub(r"<\?xml-stylesheet.*\?>", "", xml)

        response = flask.make_response(xml)
        response.headers["Content-Type"] = "application/xml"
        return response


def sitemap_index():
    xml_sitemap = flask.render_template("sitemap_index.xml")
    response = flask.make_response(xml_sitemap)

    response.headers["Content-Type"] = "application/xml"
    return response


def shorten_acquisition_url(acquisition_url):
    """
    Shorten the acquisition URL sent when submitting forms
    """

    if len(acquisition_url) > 255:
        url_without_params = acquisition_url.split("?")[0]
        url_params_string = acquisition_url.split("?")[1]
        url_params_list = url_params_string.split("&")
        url_params_to_remove = []

        # Check for and remove fbclid and gclid parameters
        for param in url_params_list:
            if param.startswith("fbclid") or param.startswith("gclid"):
                url_params_to_remove.append(param)

        for param in url_params_to_remove:
            url_params_list.remove(param)

        new_acquisition_url = (
            url_without_params + "?" + "&".join(url_params_list)
        )

        # If the URL is still too long, remove all parameters
        if len(new_acquisition_url) > 255:
            return new_acquisition_url.split("?")[0]

        return new_acquisition_url
    return acquisition_url


def enrich_acquisition_url(acquisition_url, utm_dict, approved_utms):
    """
    Function to append UTM parameters from cookie session (if present)
    to acquisition URL.
    """
    parsed_url = urlparse(acquisition_url)

    # Build utm query parameters
    utm_params = {}
    for k, v in utm_dict.items():
        if k in approved_utms:
            utm_params[k] = v

    # Parse existing query parameters
    existing_params = {}
    if parsed_url.query:
        existing_params = dict(
            parse_qs(parsed_url.query, keep_blank_values=True)
        )
        # Flatten lists in params
        existing_params = {
            k: v[0] if isinstance(v, list) else v
            for k, v in existing_params.items()
        }

    # Merge UTM params
    existing_params.update(utm_params)

    # Build new query string
    query_string = urlencode(existing_params)

    # Reconstruct URL (fragment stays at the end)
    enriched_url = urlunparse(
        (
            parsed_url.scheme,
            parsed_url.netloc,
            parsed_url.path,
            parsed_url.params,
            query_string,
            parsed_url.fragment,
        )
    )

    return enriched_url


def find_injection_attempt(form_fields):
    """
    Checks user-typed fields for injection signatures and explicitly
    skips fields in MARKETO_NON_LEAD_FIELDS
    """
    for field, value in form_fields.items():
        # Non user-typed fields are skipped to avoid false positives
        if field in MARKETO_NON_LEAD_FIELDS:
            continue

        # User-typed fields that contain HTML are considered injection attempts
        if nh3.is_html(value):
            return field, "html-injection"
        lowered = value.lower()

        # Check against known Marketo injection patterns
        for pattern in MARKETO_INJECTION_PATTERNS:
            if pattern in lowered:
                return field, pattern
    return None


# Cache Marketo form field definitions to avoid fetching them from the
# Marketo asset API on every submission. Keyed by form id, each entry stores
# a (expiry_timestamp, required_fields) tuple.
_marketo_required_fields_cache = {}
_MARKETO_REQUIRED_FIELDS_TTL = 6 * 60 * 60  # 6 hours


def get_marketo_required_fields(form_id):
    """Return a ``{field_id: label}`` dict of a Marketo form's required
    fields.
    """
    cache_key = str(form_id)
    cached = _marketo_required_fields_cache.get(cache_key)
    if cached and cached[0] > time.time():
        return cached[1]

    try:
        data = marketo_api.get_form_fields(form_id).json()
    except Exception as error:
        marketo_sentry_report(
            "Failed to fetch Marketo form field definitions",
            exception=error,
            form_id=form_id,
        )
        return cached[1] if cached else {}

    required_fields = {}
    for field in data.get("result", []):
        if field.get("required"):
            field_id = field.get("id")
            if field_id:
                label = field.get("label") or field_id
                # Marketo labels end with a colon
                required_fields[field_id] = label.rstrip(": ").strip()

    _marketo_required_fields_cache[cache_key] = (
        time.time() + _MARKETO_REQUIRED_FIELDS_TTL,
        required_fields,
    )
    return required_fields


def marketo_submit():
    form_fields = {}
    for key in flask.request.form:
        # Skip keys that start with '_radio_' to avoid marketo errors
        if key.startswith("_radio_"):
            continue
        values = flask.request.form.getlist(key)
        value = ", ".join(values)
        if value:
            form_fields[key] = value
            if "utm_content" in form_fields:
                form_fields["utmcontent"] = form_fields.pop("utm_content")

    # Check honeypot values are not set
    # There is logically difference between None and empty string here.
    # 1. The first if check, we are working with a form that contains honeypots
    # 2. The second that checks for empty string is actually testing if the
    # honeypots have been triggered

    honeypot_name = flask.request.form.get("name")
    honeypot_website = flask.request.form.get("website")

    if honeypot_name is not None and honeypot_website is not None:
        if honeypot_name != "" or honeypot_website != "":
            raise BadRequest("Unexpected honeypot fields (name, website)")
        else:
            form_fields.pop("website", None)
            form_fields.pop("name", None)

    referrer = (
        flask.request.referrer
        if flask.request.referrer
        else "https://ubuntu.com"
    )

    # Drop submissions that look like script/command injection probes
    # instead of forwarding them to Marketo.
    if find_injection_attempt(form_fields):
        flask.flash(
            "There was an issue submitting the form.",
            "contact-form-fail",
        )
        return flask.redirect(f"{referrer}#contact-form-fail")

    form_fields.pop("thankyoumessage", None)
    return_url = form_fields.pop("returnURL", None)

    encode_lead_comments = (
        form_fields.pop("Encode_Comments_from_lead__c", "yes") == "yes"
    )
    if encode_lead_comments and "Comments_from_lead__c" in form_fields:
        encoded_comment = html.escape(form_fields["Comments_from_lead__c"])
        form_fields["Comments_from_lead__c"] = encoded_comment

    visitor_data = {
        "userAgentString": flask.request.headers.get("User-Agent"),
    }

    client_ip = flask.request.headers.get(
        "X-Real-IP", flask.request.remote_addr
    )

    if client_ip and ":" not in client_ip:
        visitor_data["leadClientIpAddress"] = client_ip

    enrichment_fields = {}

    # Enrichment data for global enrichment form (id:4198)
    if "email" in form_fields:
        enrichment_fields = {
            "email": form_fields["email"],
        }

    if "acquisition_url" in form_fields:
        shortened_url = shorten_acquisition_url(form_fields["acquisition_url"])
        form_fields["acquisition_url"] = shortened_url
        enrichment_fields["acquisition_url"] = shortened_url
    else:
        shortened_url = shorten_acquisition_url(referrer)
        enrichment_fields["acquisition_url"] = shortened_url

    if "preferredLanguage" in form_fields:
        enrichment_fields["preferredLanguage"] = form_fields[
            "preferredLanguage"
        ]
        form_fields.pop("preferredLanguage")

    if "country" in form_fields:
        enrichment_fields["country"] = form_fields["country"]
        form_fields.pop("country")
    else:
        try:
            ip_location = ip_reader.get(client_ip)
            if ip_location and "country" in ip_location:
                enrichment_fields["country"] = ip_location["country"][
                    "iso_code"
                ]
        except Exception:
            logging.warning("GeoIP lookup failed", exc_info=True)

    user_id = flask.request.cookies.get("user_id") or flask.request.form.get(
        "user_id"
    )
    if user_id:
        enrichment_fields["Google_Analytics_User_ID__c"] = user_id
        form_fields.pop("user_id", None)

    consent_info = flask.request.cookies.get(
        "consent_info"
    ) or flask.request.form.get("consent_info")
    if consent_info:
        enrichment_fields["Google_Consent_Mode__c"] = consent_info
        form_fields.pop("consent_info", None)

    original_form_id = form_fields.get("formid", 4198)
    enrichment_fields["original_form_id"] = original_form_id

    # Only attach UTM values when the user has consented to
    # non-essential cookies (functionality, performance, or all)
    # Check consent values from cross-domain form submissions
    cookie_consent = (
        flask.request.cookies.get("_cookies_accepted")
        or flask.request.form.get("_cookies_accepted")
        or "unset"
    )
    form_fields.pop("_cookies_accepted", None)
    non_essential_consent = cookie_consent in {
        "functionality",
        "performance",
        "all",
    }

    utm_keys = {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_content",
        "utm_term",
        "utmcontent",
    }

    encoded_utms = flask.request.cookies.get("utms") or flask.request.form.get(
        "utms"
    )
    approved_utms = [
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_content",
        "utm_term",
    ]
    utm_dict = {}
    if encoded_utms:
        form_fields.pop("utms", None)
        utms = unquote(encoded_utms)
        utm_dict = dict(i.split(":", 1) for i in utms.split("&"))
    else:
        # No utms cookie (e.g. cross-domain post): use hidden utm_* inputs
        for k in approved_utms:
            form_key = "utmcontent" if k == "utm_content" else k
            if form_fields.get(form_key):
                utm_dict[k] = form_fields[form_key]

    if utm_dict and non_essential_consent:
        for k, v in utm_dict.items():
            if k in approved_utms:
                if k == "utm_content":
                    k = "utmcontent"
                enrichment_fields[k] = v

        # Append utm values in acquisition url
        acquisition_url = enrichment_fields.get("acquisition_url")
        if acquisition_url:
            enriched_acquisition_url = enrich_acquisition_url(
                acquisition_url, utm_dict, approved_utms
            )
            enrichment_fields["acquisition_url"] = enriched_acquisition_url

    if not non_essential_consent:
        # Strip utm_* keys from form_fields (e.g. hidden inputs)
        for key in utm_keys:
            form_fields.pop(key, None)

        # Strip utm_* keys from enrichment_fields
        for key in utm_keys:
            enrichment_fields.pop(key, None)

        # Strip utm_* query params from acquisition_url
        for target in (form_fields, enrichment_fields):
            acq_url = target.get("acquisition_url")
            if acq_url:
                parsed = urlparse(acq_url)
                params = parse_qs(parsed.query, keep_blank_values=True)
                cleaned = {
                    k: v for k, v in params.items() if not k.startswith("utm_")
                }
                target["acquisition_url"] = urlunparse(
                    parsed._replace(query=urlencode(cleaned, doseq=True))
                )

    if "formid" not in form_fields:
        flask.flash(
            "There was a problem submitting your form.",
            "contact-form-fail",
        )
        marketo_sentry_report(
            "Marketo form ID missing",
            enrichment_fields=enrichment_fields,
            form_fields=form_fields,
        )
        return flask.redirect(f"{referrer}#contact-form-fail")

    payload = {
        "formId": form_fields.pop("formid"),
        "input": [
            {
                "leadFormFields": form_fields,
                "visitorData": visitor_data,
                "cookie": flask.request.args.get("mkt", None),
            }
        ],
    }

    enriched_payload = {
        "formId": "4198",
        "input": [{"leadFormFields": enrichment_fields}],
    }

    try:
        # Send form data
        r = marketo_api.submit_form(payload)
        data = r.json()

        if "errors" in data and data["errors"][0]["code"] == "609":
            marketo_sentry_report(
                "Marketo form ID does not exist",
                payload=payload,
                response=data,
                enrichment_fields=enrichment_fields,
            )
            return flask.render_template(
                "/400.html",
                error_msg="Please ensure the form exists and try again.",
            )

        if not data.get("result"):
            marketo_sentry_report(
                "Marketo form API Issue",
                payload=payload,
                response=data,
                enrichment_fields=enrichment_fields,
            )

            return (
                flask.jsonify(
                    {"error": "There was an issue submitting the form."}
                ),
                400,
            )

    except Exception as error:
        marketo_sentry_report(
            "Marketo form submission failed",
            exception=error,
            payload=payload,
            enrichment_fields=enrichment_fields,
        )

        return (
            flask.jsonify(
                {"error": "There was an issue submitting the form."}
            ),
            400,
        )

    # Send enrichment data
    enrichment_error = None
    enrichment_submission = {"success": False}
    try:
        enrichment_submission = marketo_api.submit_form(
            enriched_payload
        ).json()
    except Exception as error:
        enrichment_error = error

    # Skipped payload means Marketo rejected the submission
    # API-level success does not mean the submission was successful
    # https://experienceleague.adobe.com/en/docs/marketo-developer/marketo/rest/error-codes#error-types
    payload_status = data["result"][0]["status"]
    payload_succeeded = data["success"] is True and payload_status != "skipped"
    enrichment_succeeded = enrichment_submission["success"] is True

    # Verify that both payload and enrichment submissions went through
    if payload_succeeded is True and enrichment_succeeded is True:
        flask.flash(
            "Your form was submitted successfully.", "contact-form-success"
        )

        if return_url:
            # Personalize thank-you page
            flask.session["form_details"] = {
                "name": flask.request.form.get("firstName"),
                "email": flask.request.form.get("email"),
            }

            if return_url.startswith("http://") or return_url.startswith(
                "https://"
            ):
                return flask.redirect(return_url)

            if referrer:
                parsed_return_url = urlparse(return_url)
                parsed_referrer = urlparse(referrer)

                return flask.redirect(
                    f"{parsed_referrer.scheme}://{parsed_referrer.netloc}"
                    f"{parsed_return_url.path}#{parsed_return_url.fragment}"
                )

            return flask.redirect(return_url)
    else:

        # Both payload and enrichment submissions failed
        if enrichment_succeeded is False and payload_succeeded is False:
            sentry_message = (
                f"Marketo form {payload['formId']} and "
                "enrichment payload failed to submit"
            )
            flash_message = (
                "There was an issue submitting the form contact details "
                "and payload."
            )

        # Payload submission failed only
        elif payload_succeeded is False:
            sentry_message = (
                f"Marketo form {payload['formId']} payload failed to submit"
            )
            flash_message = "There was an issue submitting the form payload."

        # Enrichment submission failed only
        elif enrichment_succeeded is False:
            sentry_message = (
                f"Marketo form {payload['formId']} enrichment payload failed"
            )
            flash_message = (
                "There was an issue submitting the form contact details."
            )

        # API reported failure for another reason.
        else:
            sentry_message = (
                f"Marketo form {payload['formId']} submission failed"
            )
            flash_message = "There was an issue submitting the form."

        marketo_sentry_report(
            sentry_message,
            exception=enrichment_error,
            payload=payload,
            response=data,
            enriched_payload=enriched_payload,
            enrichment_response=enrichment_submission,
        )

        flask.flash(flash_message, "contact-form-fail")

        if return_url:
            # Remove anchor from url
            parsed_return_url = urlparse(return_url)
            parsed_referrer = urlparse(referrer)
            return flask.redirect(
                f"{parsed_referrer.scheme}://{parsed_referrer.netloc}"
                f"{parsed_return_url.path}#contact-form-fail"
            )
        return flask.redirect("/#contact-form-fail")

    if referrer:
        return flask.redirect(
            f"/thank-you?{urlencode({'referrer': referrer})}"
        )

    return flask.redirect("/thank-you")


def marketo_sentry_report(message, exception=None, **extras):
    """
    Report a Marketo event to Sentry, attaching any keyword arguments as extra
    context (e.g. payload=payload, response=data).

    Pass the exception to preserve its traceback, even when reporting after
    the ``except`` block. Otherwise capture the message directly.
    """
    with sentry_sdk.new_scope() as scope:
        for key, value in extras.items():
            scope.set_extra(key, value)

        if exception is not None:
            scope.set_extra("message", message)
            sentry_sdk.capture_exception(exception)
        else:
            sentry_sdk.capture_message(message, level="error")

        sentry_sdk.flush(timeout=2)


def thank_you():
    return flask.render_template(
        "thank-you.html", referrer=flask.request.args.get("referrer")
    )


def get_user_country_by_tz():
    """
    Get user country by timezone using ISO 3166 country codes.
    We store the country codes and timezones as static JSON files in the
    static/files directory.

    Eventually we plan to merge this function with the one below, once we
    are confident that takeovers won't be broken.
    """
    APP_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    timezone = flask.request.args.get("tz")

    with open(
        os.path.join(APP_ROOT, "static/files/timezones.json"),
        "r",
        encoding="utf-8",
    ) as file:
        timezones = json.load(file)

    with open(
        os.path.join(APP_ROOT, "static/files/countries.json"),
        "r",
        encoding="utf-8",
    ) as file:
        countries = json.load(file)

    # Fallback to GB if timezone is invalid
    try:
        country_tz = timezones[timezone]
    except KeyError:
        country_tz = timezones["Europe/London"]

    # Check timezone of country alias if country code not found
    try:
        _country = country_tz["c"][0]
        country = countries[_country]
    except KeyError:
        try:
            alias = country_tz["a"]
            alias_tz = timezones[alias]
            _country = alias_tz["c"][0]
            country = countries[_country]
        except KeyError:
            country = "United Kingdom"
            _country = "GB"

    return flask.jsonify(
        {
            "country": country,
            "country_code": _country,
        }
    )


def subscription_centre():
    sfdcLeadId = flask.request.args.get("id")
    return_url = flask.request.form.get("returnURL")

    if sfdcLeadId is None:
        return flask.redirect("/blog")

    if flask.request.method == "POST":
        if not return_url:
            subscription_centre_submit(sfdcLeadId, False)
            return flask.redirect(
                f"{flask.request.path}?id={sfdcLeadId}#updated"
            )
        else:
            subscription_centre_submit(sfdcLeadId, True)
            return flask.redirect(f"/{return_url}")

    with open("subscriptions.yaml", encoding="utf-8") as subscriptions:
        subscriptions = yaml.safe_load(subscriptions)

    try:
        response = marketo_api.request(
            "GET",
            "/rest/v1/leads.json",
            {
                "filterType": "sfdcLeadId",
                "filterValues": sfdcLeadId,
                "fields": "prototype_interests,canonicalUpdatesOptIn",
            },
        )
        data = response.json()
    except HTTPError:
        sentry_sdk.capture_exception()

    return flask.render_template(
        "subscription-centre/index.html",
        categories=subscriptions,
        interests=data["result"][0]["prototype_interests"],
        updatesOptIn=data["result"][0]["canonicalUpdatesOptIn"],
    )


def subscription_centre_submit(sfdcLeadId, unsubscribe):
    updatesOptIn = flask.request.form.get("generalUpdates") or False
    tagListArray = flask.request.form.getlist("tags")
    tagListString = ",".join(tagListArray)

    payload = {
        "lookupField": "sfdcLeadId",
        "input": [
            {
                "sfdcLeadId": sfdcLeadId,
                "prototype_interests": tagListString,
                "canonicalUpdatesOptIn": updatesOptIn,
                "unsubscribed": unsubscribe,
            }
        ],
    }

    try:
        response = marketo_api.request(
            "POST", "/rest/v1/leads.json", json=payload
        )
        return response
    except HTTPError:
        sentry_sdk.capture_exception()


def navigation_nojs():
    return flask.render_template("templates/navigation/navigation-nojs.html")


def process_active_vulnerabilities(security_vulnerabilities):
    """
    Takes a list of security vulnerabilities and filters out the ones where
    the 'Display until' date is in the past.
    """

    def security_index():
        try:
            vulnerabilities_metadata = (
                security_vulnerabilities.get_category_index_metadata(
                    "vulnerabilities"
                )
            )
            vulnerability_topics_array = (
                security_vulnerabilities.get_topics_in_category()
            )

            # Convert array of topic objects to dict for quick lookup
            vulnerability_topics = {
                str(topic["id"]): topic["slug"]
                for topic in vulnerability_topics_array
            }
            current_date = datetime.now()

            # Filter out vulnerabilities that should not be displayed
            filtered_vulnerabilities = [
                {
                    **vulnerability,
                    "slug": vulnerability_topics.get(str(vulnerability["id"])),
                }
                for vulnerability in vulnerabilities_metadata
                if vulnerability.get("display-until")
                and datetime.strptime(
                    vulnerability["display-until"], "%d/%m/%Y"
                )
                > current_date
            ]
            return flask.render_template(
                "security/index.html",
                active_vulnerabilities=filtered_vulnerabilities,
            )
        except (HTTPError, TypeError) as e:
            sentry_sdk.capture_message(
                f"Error processing vulnerabilities: {e}"
            )
            return flask.render_template(
                "security/index.html",
                active_vulnerabilities=[],
            )

    return security_index


def build_vulnerabilities_list(security_vulnerabilities, path=None):
    def vulnerabilities_list():
        try:
            template_path = "security/vulnerabilities/view-all.html"
            topics_array = security_vulnerabilities.get_topics_in_category()
            # Convert array of topic objects to dict for quick lookup
            topics = {
                str(topic["id"]): topic["slug"] for topic in topics_array
            }
            vulnerabilities = (
                security_vulnerabilities.get_category_index_metadata(
                    "vulnerabilities"
                )
            )
            for vuln in vulnerabilities:
                # Add slug
                vuln_id = str(vuln["id"])
                if vuln_id in topics:
                    vuln["slug"] = topics[vuln_id]
                # Add year
                dt = datetime.strptime(vuln["published"], "%d/%m/%Y")
                vuln["year"] = dt.year

            # Make sure they are in order of published date
            vulnerabilities.sort(
                key=lambda item: datetime.strptime(
                    item["published"], "%d/%m/%Y"
                ),
                reverse=True,
            )

            # If not /view-all we only need the most recent 3 years
            if path != "/view-all":
                template_path = "security/vulnerabilities/index.html"
                unique_years = {v["year"] for v in vulnerabilities}
                sorted_years = sorted(unique_years, reverse=True)
                top_years = sorted_years[:3]
                vulnerabilities = [
                    v for v in vulnerabilities if v["year"] in top_years
                ]

            return flask.render_template(
                template_path,
                topics=topics,
                vulnerabilities=vulnerabilities,
            )
        except HTTPError as e:
            sentry_sdk.capture_message(f"Error fetching vulnerabilities: {e}")

    return vulnerabilities_list


def build_vulnerabilities(security_vulnerabilities):
    def vulnerability(path):
        try:
            document = security_vulnerabilities.get_topic(path)
            metadata_table = (
                security_vulnerabilities.get_category_index_metadata(
                    "vulnerabilities"
                )
            )

            for item in metadata_table:
                if str(item["id"]) == str(document["topic_id"]):
                    document_metadata = item
                    break

            return flask.render_template(
                "security/vulnerabilities/vulnerability-detailed.html",
                metadata=document_metadata,
                document=document,
            )
        except HTTPError as e:
            sentry_sdk.capture_message(f"Error fetching vulnerabilities: {e}")

    return vulnerability


# Templates that the directory parser finds but that are not pages at their
# own URL, so they are left out of sitemap_tree.xml, with what is below them.
SITEMAP_UNSERVED_PATHS = (
    # Only routed in development and testing (see webapp/app.py).
    "/tests",
    # The template of each article, served at /developer-diaries/<slug>.
    "/developer-diaries/article",
)


def is_served_page(path):
    """Whether the site serves the template found at this path.

    Templatefinder never serves a path with a part starting with "_", as
    those are partials.
    """
    if any(part.startswith("_") for part in path.split("/")):
        return False
    return not any(
        path == unserved or path.startswith(unserved + "/")
        for unserved in SITEMAP_UNSERVED_PATHS
    )


def remove_unserved_pages(node):
    """Remove the nodes of templates that are not served from the tree."""
    node["children"] = [
        remove_unserved_pages(child)
        for child in node.get("children", [])
        if is_served_page(child.get("name") or "")
    ]
    return node


def scan_site_pages(directory_path, exclude_paths=None):
    """The directory parser's tree of pages, without unserved templates."""
    return remove_unserved_pages(scan_directory(directory_path, exclude_paths))


def generate_sitemap(directory_path, base_url, exclude_paths=None):
    """Like directory_parser.generate_sitemap, without unserved templates."""
    return flask.render_template(
        "sitemap_template.xml",
        tree=scan_site_pages(directory_path, exclude_paths),
        base_url=base_url,
    )


def build_sitemap_tree(exclude_paths=None):
    def create_sitemap(sitemap_path):
        directory_path = os.getcwd() + "/templates"
        base_url = "https://ubuntu.com"
        try:
            xml_sitemap = generate_sitemap(
                directory_path, base_url, exclude_paths=exclude_paths
            )
            if xml_sitemap:
                with open(sitemap_path, "w", encoding="utf-8") as f:
                    f.write(xml_sitemap)
                logging.info(f"Sitemap saved to {sitemap_path}")

                return xml_sitemap
            else:
                logging.warning("Sitemap is empty")
                return {"error:", "Sitemap is empty"}, 400

        except Exception as e:
            logging.error(f"Error generating sitemap: {e}")
            return f"Generate_sitemap error: {e}", 500

    def serve_sitemap():
        """
        Generate and serve the sitemap_tree.xml file.
        This sitemap tracks changes in the template files and is generated
        dynamically on every new push to main.
        """
        sitemap_path = os.getcwd() + "/templates/sitemap_tree.xml"
        # Validate the secret if its a POST request
        if flask.request.method == "POST":
            expected_secret = get_flask_env("SITEMAP_SECRET")
            provided_secret = flask.request.headers.get(
                "Authorization", ""
            ).replace("Bearer ", "")
            if provided_secret != expected_secret:
                logging.warning("Invalid secret provided")
                return {"error": "Unauthorized"}, 401

            xml_sitemap = create_sitemap(sitemap_path)
            return {
                "message": (
                    f"Sitemap successfully generated at {sitemap_path}"
                )
            }, 200

        # Generate sitemap if it doesn't exist
        if not os.path.exists(sitemap_path):
            create_sitemap(sitemap_path)

        # If still missing (generation failed), return an error
        if not os.path.exists(sitemap_path):
            return {"error": "Sitemap not available"}, 503

        # Serve the existing sitemap
        with open(sitemap_path, "r", encoding="utf-8") as f:
            xml_sitemap = f.read()

        response = flask.make_response(xml_sitemap)
        response.headers["Content-Type"] = "application/xml"
        return response

    return serve_sitemap


def process_local_communities(local_communities):
    def display_local_communities():
        # get_category_index_metadata returns None when Discourse
        # errors and nothing was fetched before
        metadata_table = (
            local_communities.get_category_index_metadata("locos") or []
        )

        # Group communities by continent
        valid_continents = [
            "africa",
            "asia",
            "europe",
            "north america",
            "south america",
            "oceania",
        ]
        communities_by_continent = {}
        for community in metadata_table:
            continent = community.get("continent")
            if continent and continent.lower() in valid_continents:
                if continent not in communities_by_continent:
                    communities_by_continent[continent] = []
                communities_by_continent[continent].append(community)
        communities_by_continent = dict(
            sorted(communities_by_continent.items())
        )

        # Extract lat/lon from coordinates string for each community
        map_markers = []
        for community in metadata_table:
            community["lat"] = None
            community["lon"] = None

            if "coordinates" in community and community["coordinates"]:
                try:
                    # Replace Unicode minus sign (−) with ASCII hyphen (-)
                    coordinates = community["coordinates"].replace("−", "-")
                    lat_str, lon_str = coordinates.split(",")
                    lat = float(lat_str.strip())
                    lon = float(lon_str.strip())
                    if not (
                        math.isfinite(lat)
                        and math.isfinite(lon)
                        and -90 <= lat <= 90
                        and -180 <= lon <= 180
                    ):
                        raise ValueError("coordinates out of range")
                    community["lat"] = lat
                    community["lon"] = lon

                    map_markers.append(
                        {
                            "lat": lat,
                            "lon": lon,
                            "name": community.get("name", ""),
                        }
                    )
                except (ValueError, AttributeError) as e:
                    logging.error(
                        f"Error parsing coordinates "
                        f"'{community['coordinates']}': {e}"
                    )

        return flask.render_template(
            "community/circles.html",
            communities_by_continent=communities_by_continent,
            map_markers=map_markers,
        )

    return display_local_communities


def process_community_events(community_events):
    def display_community_events():
        featured_events = community_events.get_featured_events()

        filtered_events = []
        for event in featured_events:
            full_event = community_events.parser.api.get_topic(
                event["post"]["topic"]["id"]
            )
            parsed_event = community_events.parser.parse_topic(full_event)

            if len(parsed_event["sections"]) > 0:
                event["description"] = parsed_event["sections"][0]["content"]
                format_community_event_time(event)
                filtered_events.append(event)

        # Get all events
        events = community_events.get_events()

        for event in events:
            format_community_event_time(event)

        events.sort(key=lambda x: x.get("starts_at", ""))

        return flask.render_template(
            "community/events.html",
            featured_events=filtered_events[:2],  # Limit to 2 featured events
            events=events,
        )

    return display_community_events


def community_landing_page(
    community_events, local_communities, ubuntu_weekly_newsletter
):
    def _fetch_events_to_display():
        featured_events = community_events.get_featured_events()
        events_to_display = []

        # If there are less than 4 featured events,
        # fill the rest with regular events
        if len(featured_events) < 4:
            events_data = community_events.get_events()
            needed_events = 4 - len(featured_events)
            events_to_display.extend(featured_events)

            featured_event_ids = {event.get("id") for event in featured_events}
            regular_events = [
                event
                for event in events_data
                if event.get("id") not in featured_event_ids
            ]

            events_to_display.extend(regular_events[:needed_events])
            events_to_display.sort(key=lambda x: x.get("starts_at", ""))
        else:
            events_to_display = featured_events[:4]

        for event in events_to_display:
            format_community_event_time(event)

        return events_to_display

    def display_community_landing_page():
        try:
            events_to_display = _fetch_events_to_display()
        except (
            RateLimitedError,
            ServiceUnavailable,
            RequestException,
            ValueError,
        ):
            # Events are decorative on this page; the DiscourseAPI wraps
            # some upstream failures in ValueError and raises
            # RateLimitedError on 429, so degrade to an empty list
            # rather than failing the whole page
            events_to_display = []

        # Both fallbacks below cover Discourse erroring before a first
        # successful fetch: get_category_index_metadata returns None
        # and get_topics_in_category returns {}
        communities_data = (
            local_communities.get_category_index_metadata("locos") or []
        )
        newsletter_data = (
            ubuntu_weekly_newsletter.get_topics_in_category() or []
        )

        return flask.render_template(
            "community/index.html",
            featured_events=events_to_display,
            communities=communities_data,
            newsletters=newsletter_data[:3],  # Limit to 3 newsletters
        )

    return display_community_landing_page


def build_ubuntu_weekly_newsletter(ubuntu_weekly_newsletter):
    def display_ubuntu_weekly_newsletter(path=None):
        """
        Display the Ubuntu Weekly Newsletter.
        """
        newsletter_list = ubuntu_weekly_newsletter.get_topics_in_category()

        # Clean up newsletter titles and filter out non UWN issues
        filtered_newsletters = []
        for newsletter in newsletter_list:
            if newsletter.get("title", "").startswith(
                "Ubuntu Weekly Newsletter Issue"
            ):
                modified_newsletter = {
                    **newsletter,
                    "title": newsletter["title"]
                    .replace("Ubuntu Weekly Newsletter", "UWN", 1)
                    .strip(),
                }
                filtered_newsletters.append(modified_newsletter)

        # Handle the landing page
        if path is None:
            path = "/"

        # Handle pages from different categories
        # We hardcode the topic ID as the path e.g. /t/12345
        if path.startswith("t/"):
            topic_id = path.split("t/")[1]
            target_page = ubuntu_weekly_newsletter.get_topic_by_id(topic_id)
        else:
            target_page = ubuntu_weekly_newsletter.get_topic(path)

        return flask.render_template(
            "community/uwn.html",
            newsletters_list=filtered_newsletters[
                :20
            ],  # Limit to 20 newsletters
            newsletter_data=target_page,
        )

    return display_ubuntu_weekly_newsletter


# Topic filters on /developer-diaries: an article matches a topic
# when it has any of the topic's Discourse tags
DEVELOPER_DIARIES_TOPICS = [
    {"name": "Snaps", "slug": "snaps", "tags": ["snap", "snapcraft"]},
    {
        "name": "Containers",
        "slug": "containers",
        "tags": ["rock", "rockcraft", "container", "chisel"],
    },
    {"name": "AI", "slug": "ai", "tags": ["ai"]},
    {
        "name": "Devpacks and toolchains",
        "slug": "devpacks-and-toolchains",
        "tags": ["foundations"],
    },
    {
        "name": "Local development",
        "slug": "local-development",
        "tags": ["multipass", "lxd", "workshop"],
    },
]


# Tag names capitalize() gets wrong
DEVELOPER_DIARIES_TAG_NAMES = {"ai": "AI", "lxd": "LXD"}


def _developer_diaries_tag_names(tags):
    return [
        DEVELOPER_DIARIES_TAG_NAMES.get(tag, tag.capitalize()) for tag in tags
    ]


def build_developer_diaries_index(developer_diaries):
    def developer_diaries_index():
        page = max(flask.request.args.get("page", default=1, type=int), 1)
        selected_topics = flask.request.args.getlist("topic")
        tags = [
            tag
            for topic in DEVELOPER_DIARIES_TOPICS
            if topic["slug"] in selected_topics
            for tag in topic["tags"]
        ]
        limit = 12

        articles, total = developer_diaries.get_index(
            limit=limit, offset=(page - 1) * limit, tags=tags
        )

        # vf_card joins the author into raw HTML, so it needs a plain
        # str with the user-chosen name already escaped: unescaped
        # would allow injection, a Markup would escape the card itself
        for article in articles:
            article["tag_names"] = _developer_diaries_tag_names(
                article["tags"]
            )
            if article["author"]:
                article["author_name"] = str(escape(article["author"]["name"]))

        return flask.render_template(
            "developer-diaries/index.html",
            articles=articles,
            topics=DEVELOPER_DIARIES_TOPICS,
            selected_topics=selected_topics,
            current_page=page,
            total_pages=math.ceil(total / limit),
        )

    return developer_diaries_index


def build_developer_diaries_article(developer_diaries):
    def developer_diaries_article(slug):
        article = developer_diaries.get_article(slug)

        if not article:
            flask.abort(404)

        article["tag_names"] = _developer_diaries_tag_names(article["tags"])

        return flask.render_template(
            "developer-diaries/article.html", article=article
        )

    return developer_diaries_article


# TODO: remove this after CI check is added to target repo
def _load_json(raw: bytes):
    return json.loads(raw.decode("utf-8"))


def build_github_data_access():
    """Return a JSON file fetcher with ETag caching for GitHub-hosted data."""
    _cache = {}

    def _gh_get_file_bytes(path: str) -> bytes:
        key = f"main:{path}"
        etag = _cache.get(key, {}).get("etag")

        headers = {
            "Authorization": f"token {GITHUB_TOKEN}",
            "Accept": "application/vnd.github.raw",
            "User-Agent": "flask-site/gh-fetch",
        }
        if etag:
            headers["If-None-Match"] = etag

        url = (
            "https://api.github.com/repos/canonical/product-architecture/"
            f"contents/{path}?ref=main"
        )
        response = requests.get(url, headers=headers, timeout=30)

        if response.status_code == 304 and key in _cache:
            return _cache[key]["data"]

        try:
            response.raise_for_status()
        except HTTPError:
            sentry_sdk.capture_exception()

            # If stale data, use it as a fallback
            if key in _cache:
                return _cache[key]["data"]

            raise

        data = response.content
        _cache[key] = {
            "etag": response.headers.get("ETag"),
            "data": data,
            "ts": time.time(),
        }

        return data

    def get_json_files(file_paths: list[str]) -> dict[str, object]:
        """Fetch and parse product JSON files"""
        parsed_files = {}

        for file_path in file_paths:
            file_bytes = _gh_get_file_bytes(file_path)

            # Derive clean name from path
            # e.g. "products-data/25.10/products.json" -> "products"
            base_name = file_path.split("/")[-1].replace(".json", "")

            parsed_files[base_name] = _load_json(file_bytes)

        return parsed_files

    return get_json_files


def build_release_cycle_view():
    get_combined_products = build_github_data_access()

    def format_date(value):
        """Convert YYYY-MM-DD or {date:..., notes:...} to a normalized dict."""
        raw = None
        formatted = None
        notes = None
        is_past = False

        if isinstance(value, dict):
            # A real date
            if "date" in value:
                raw = value["date"]
                try:
                    dt = datetime.strptime(raw, "%Y-%m-%d").date()
                    formatted = dt.strftime("%b %Y")  # Dec 2025
                    is_past = dt <= date.today()
                except ValueError:
                    formatted = raw

            # Notes only
            elif "notes" in value:
                notes = value["notes"]
                raw = notes

        else:
            raw = value
            try:
                dt = datetime.strptime(raw, "%Y-%m-%d").date()
                formatted = dt.strftime("%b %Y")
                is_past = dt <= date.today()
            except ValueError:
                formatted = raw
            except Exception as e:
                logging.error(
                    f"Unexpected error in format_date: {e}", exc_info=True
                )
                formatted = raw

        return {
            "raw": raw,
            "date": formatted,
            "notes": notes,
            "is_past": is_past,
        }

    def version_is_expired(version):
        """
        A version is expired if all lifecycle phases are in the past.
        """
        lifecycle_fields = ["supported", "pro_supported", "legacy_supported"]

        for field in lifecycle_fields:
            data = version.get(field)

            raw = data.get("raw")
            notes = data.get("notes")
            is_past = data.get("is_past")

            # If there's at least one future date, version is active
            if raw and not notes:
                if not is_past:
                    return False
                else:
                    continue

            # If there are notes, considered expired unless special exception
            if notes:
                normalized = notes.lower().strip()

                # If notes contain "until", keep version visible
                if "until" in normalized:
                    return False

                continue

            # Raw date or notes are always expected per data source
            continue

        return True

    def build_ui_products(
        raw_products: dict[str, object],
    ) -> dict[str, object]:
        """
        Take raw GitHub JSON and return a shaped structure:
        - products sorted by name
        - deployment.slug added
        - versions shaped + expired versions removed
        """
        ui_products: dict[str, object] = {}

        for key, product in sorted(
            raw_products.items(),
            key=lambda item: str(item[1].get("product", "")).lower(),
        ):
            product_name = product.get("product", "")
            deployments = []

            for deployment in product.get("deployment", []):
                name = deployment.get("name", "")
                slug = name.lower()

                raw_versions = deployment.get("versions", [])
                shaped_versions = [shape_version(v) for v in raw_versions]
                visible_versions = [
                    v
                    for v in shaped_versions
                    if not version_is_expired(v)
                    and (
                        v["release_date"]["raw"] is None
                        or v["release_date"]["is_past"]
                    )
                ]

                deployments.append(
                    {
                        "name": name,
                        "slug": slug,
                        "versions": visible_versions,
                    }
                )

            ui_products[key] = {
                "product": product_name,
                "deployment": deployments,
            }

        return ui_products

    def get_deployment(data, product_key, release_identifier):
        """Return the deployment dict matching release_name, or None."""

        product = data.get(product_key, {})
        for deployment in product.get("deployment", []):
            if (
                deployment.get("name") == release_identifier
                or deployment.get("slug") == release_identifier
            ):
                return deployment
        return None

    def shape_version(version_dict):
        """Normalize keys and format dates for a single version dict."""

        compat_list = version_dict.get("compatible-ubuntu-lts", [])
        has_compatible_components = any(
            item.get("compatible-components") for item in compat_list
        )

        return {
            "release": version_dict.get("release"),
            "architecture": version_dict.get("architecture", []),
            "supported": format_date(version_dict.get("supported")),
            "pro_supported": format_date(version_dict.get("pro-supported")),
            "legacy_supported": format_date(
                version_dict.get("legacy-supported")
            ),
            "release_date": format_date(version_dict.get("release-date")),
            "upgrade_path": version_dict.get("upgrade-path", []),
            "compatible_ubuntu_lts": version_dict.get(
                "compatible-ubuntu-lts", []
            ),
            "has_compatible_components": has_compatible_components,
            "compliance": version_dict.get("compliance", []),
        }

    def build_compliance_options(raw_products):
        """Build filter options from the available compliance frameworks."""
        frameworks = set()
        for product in raw_products.values():
            for deployment in product.get("deployment", []):
                for version in deployment.get("versions", []):
                    for entry in version.get("compliance", []):
                        framework = entry.get("framework")
                        if framework:
                            frameworks.add(framework)
        return [{"value": "None", "label": "None"}] + [
            {"value": framework, "label": framework}
            for framework in sorted(frameworks)
        ]

    def version_has_no_compliance(version):
        """Return whether the version has no achieved compliance entries."""
        entries = version.get("compliance", [])
        return not any(entry.get("status") != "None" for entry in entries)

    def filter_versions_by_compliance(versions, selected_frameworks):
        """Filter versions by selected compliance frameworks."""
        if not selected_frameworks:
            return versions

        selected = set(selected_frameworks)
        wants_none = "None" in selected
        real_frameworks = selected - {"None"}

        filtered = []
        for version in versions:
            version_frameworks = {
                entry.get("framework")
                for entry in version.get("compliance", [])
            }
            if real_frameworks and (version_frameworks & real_frameworks):
                filtered.append(version)
            elif wants_none and version_has_no_compliance(version):
                filtered.append(version)
        return filtered

    def display_github_data():
        product = flask.request.args.get("product", type=str, default="ubuntu")
        release_name = flask.request.args.get(
            "release", type=str, default="ubuntu"
        )
        version = flask.request.args.get("version", type=str, default="all")
        selected_compliance = flask.request.args.getlist("compliance")

        raw_files = get_combined_products(
            ["products-data/25.10/products.json"]
        )
        raw_products = raw_files.get("products", {})

        products_data = build_ui_products(raw_products)
        compliance_options = build_compliance_options(raw_products)

        versions = []
        selected_version = None
        deployment = None

        if product and release_name:
            deployment = get_deployment(products_data, product, release_name)
            if deployment:
                versions = filter_versions_by_compliance(
                    deployment.get("versions", []), selected_compliance
                )

            if version and version != "all":
                # Look up the selected version among visible ones
                selected_version = next(
                    (
                        v
                        for v in versions
                        if str(v.get("release")) == str(version)
                    ),
                    None,
                )
                # If not found (expired or invalid), fall back to "all"
                if selected_version is None:
                    version = "all"

        show_release_notice = bool(product) and not deployment

        return flask.render_template(
            "about/release-cycle.html",
            products_data=products_data,
            product=product,
            version=version,
            release_name=release_name,
            versions=versions,
            selected_version=selected_version,
            deployment=deployment,
            show_release_notice=show_release_notice,
            compliance_options=compliance_options,
            selected_compliance=selected_compliance,
            now=datetime.utcnow(),
        )

    return display_github_data


def append_utms_cookie_to_canonical_links(response):
    """
    Append utms cookie parameter to all canonical.com links in HTML responses
    """
    if response.mimetype == "text/html" and response.is_sequence:
        cookie_value = flask.request.cookies.get("utms")

        if cookie_value:
            # Decode the URI encoded cookie value
            cookie_value = unquote(cookie_value)
            data = response.get_data(as_text=True)

            # Find all href attributes pointing to canonical.com
            pattern = r'href=(["\'])([^"\']*canonical\.com[^"\']*)\1'

            def add_cookie_to_url(match):
                quote_char = match.group(1)
                url = match.group(2)

                # Parse URL to properly handle fragments (hash)
                parsed = urlparse(url)

                # Only rewrite HTTP/HTTPS URLs
                if parsed.scheme not in ("http", "https"):
                    return match.group(0)

                # Extract hostname, ignoring any potential userinfo part
                host = parsed.netloc.split("@", 1)[-1]
                if not (
                    host == "canonical.com" or host.endswith(".canonical.com")
                ):
                    return match.group(0)

                # Build new query string with cookie value (no leading "?")
                if parsed.query:
                    new_query = f"{parsed.query}&{cookie_value}"
                else:
                    new_query = cookie_value

                # Reconstruct URL with updated query string
                new_url = urlunparse(
                    (
                        parsed.scheme,
                        parsed.netloc,
                        parsed.path,
                        parsed.params,
                        new_query,
                        parsed.fragment,
                    )
                )

                # HTML-escape the URL to prevent XSS from cookie injection
                escaped_url = html.escape(new_url, quote=True)
                escaped_url = escaped_url.replace("&amp;", "&")

                return f"href={quote_char}{escaped_url}{quote_char}"

            data = re.sub(pattern, add_cookie_to_url, data)
            response.set_data(data)

    return response


def google_ads_verification():
    """
    Serve the Google Ads account-access verification token from the domain
    root. Google fetches /Google-Ads.txt directly and does not reliably
    follow redirects, so this is served in place via a dedicated route.
    Keep the backing file blank when there is no active access request to
    avoid publishing an outdated instruction.
    """
    return flask.send_from_directory(
        flask.current_app.static_folder, "files/Google-Ads.txt"
    )
