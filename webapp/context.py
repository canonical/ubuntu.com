# Standard library
import copy
import datetime
import calendar
import logging
import json
import numpy
from urllib.parse import parse_qs, urlencode

# Packages
import flask
import requests
import yaml
import dateutil.parser
from slugify import slugify
from canonicalwebteam.flask_base.env import get_flask_env
from canonicalwebteam.http import CachedSession

logger = logging.getLogger(__name__)

api_session = CachedSession(fallback_cache_duration=3600)

# Read secondary-navigation.yaml
with open(
    "secondary-navigation.yaml", encoding="utf-8"
) as secondary_navigation_file:
    nav_sections = yaml.safe_load(secondary_navigation_file.read())

# Read navigation.yaml
with open("navigation.yaml", encoding="utf-8") as navigation_file:
    navigation = yaml.safe_load(navigation_file.read())


# Process data from YAML files
# ===


def releases():
    """
    Read releases as a dictionary from releases.yaml,
    and provide the contents as a dictionary in the global
    template context.
    Exposes them as "releases_yaml".
    """

    with open("releases.yaml", encoding="utf-8") as releases:
        return yaml.safe_load(releases)


def products():
    """
    Read products as a dictionary from products.yaml,
    and provide the contents as a dictionary in the global
    template context.
    Exposes them as "products_yaml".
    """

    with open("products.yaml", encoding="utf-8") as products_file:
        return yaml.safe_load(products_file)


def get_navigation(section):
    """
    Set "navigation_section" as global template variable
    """
    sections = {}
    navigation_sections = copy.deepcopy(navigation)

    if section == "all":
        return navigation_sections

    for section_name, navigation_section in navigation_sections.items():
        if section_name == section:
            sections = navigation_section

    # Infer slug from the last URL path segment
    for link_group in sections.get("primary_links", []):
        for link in link_group.get("links", []):
            if "slug" not in link and link.get("url"):
                link["slug"] = link["url"].rstrip("/").split("/")[-1]

    return {"sections": sections}


def get_secondary_navigation(path):
    """
    Set "nav_sections" and "breadcrumbs" dictionaries
    as global template variables
    """

    breadcrumbs = {}

    sections = copy.deepcopy(nav_sections)

    for nav_section_name, nav_section in sections.items():
        longest_match_path = 0
        child_to_set_active = None

        for child in nav_section["children"]:
            if (
                child["path"] == path and path.startswith(nav_section["path"])
            ) or (path.startswith(child["path"])):
                # look for the closest patch match
                if len(child["path"]) > longest_match_path:
                    longest_match_path = len(child["path"])
                    child_to_set_active = child

                nav_section["active"] = True
                breadcrumbs["section"] = nav_section

                # Include all siblings
                breadcrumbs["children"] = nav_section.get("children", [])

            # Mark the parent nav item active when the current path matches
            # a dropdown sub-item.
            for grandchild in child.get("children", []):
                grandchild_path, _, query_string = grandchild[
                    "path"
                ].partition("?")
                if (
                    (
                        grandchild_path == path
                        and path.startswith(nav_section["path"])
                    )
                    or path.startswith(grandchild_path)
                ) and all(
                    flask.request.args.getlist(key) == values
                    for key, values in parse_qs(query_string).items()
                ):
                    if len(grandchild["path"]) > longest_match_path:
                        longest_match_path = len(grandchild["path"])
                        child_to_set_active = child
                    grandchild["active"] = True

                    nav_section["active"] = True
                    breadcrumbs["section"] = nav_section
                    breadcrumbs["children"] = nav_section.get("children", [])

        # set the child most closely matching the current path as active
        if child_to_set_active:
            child_to_set_active["active"] = True

    return {"nav_sections": sections, "breadcrumbs": breadcrumbs}


# Helper functions
# ===


def current_year():
    return datetime.datetime.now().year


def format_date(datestring):
    try:
        date = dateutil.parser.isoparse(datestring)
    except ValueError:
        # Vulnerability metadata uses day-first dates.
        date = dateutil.parser.parse(datestring, dayfirst=True)
    return date.strftime("%-d %B %Y")


def modify_query(params):
    query_params = parse_qs(
        flask.request.query_string.decode("utf-8"), keep_blank_values=True
    )
    query_params.update(params)

    return urlencode(query_params, doseq=True)


def months_list(year):
    months = []
    now = datetime.datetime.now()
    for i in range(1, 13):
        date = datetime.date(year, i, 1)
        if date < now.date():
            months.append({"name": date.strftime("%b"), "number": i})
    return months


def month_name(string):
    month = int(string)
    return calendar.month_name[month]


def descending_years(end_year):
    now = datetime.datetime.now()
    return range(now.year, end_year, -1)


def split_list(array, parts):
    return numpy.array_split(array, parts)


def format_to_id(string):
    return slugify(string)


def get_json_feed(url, offset=0, limit=None):
    """
    Get the entries in a JSON feed
    """

    end = limit + offset if limit is not None else None

    try:
        response = api_session.get(url, timeout=10)
        content = json.loads(response.text)
    except (
        json.JSONDecodeError,
        requests.exceptions.RequestException,
    ) as fetch_error:
        logger.warning(
            "Error getting feed from {}: {}".format(url, str(fetch_error))
        )
        return False

    return content[offset:end]


def get_careers_role_counts():
    """
    Return a dict mapping department slug to open-role count,
    fetched from canonical.com/careers/roles.json.
    Results are cached for 1 hour via the shared CachedSession.
    Returns an empty dict on any error so the template degrades
    gracefully.
    """
    try:
        response = api_session.get(
            "https://canonical.com/careers/roles.json", timeout=10
        )
        response.raise_for_status()
        roles = response.json()
        return {dept["slug"]: dept["count"] for dept in roles}
    except (
        requests.exceptions.RequestException,
        ValueError,
        TypeError,
        KeyError,
    ) as e:
        logger.warning("Error fetching careers role counts: {}".format(e))
        return {}


def get_pro_annual_prices() -> dict[str, str]:
    """Public, single-machine USD prices, keyed by Contracts product ID."""
    base_url = get_flask_env(
        "CONTRACTS_API_URL", "https://contracts.canonical.com"
    ).rstrip("/")
    try:
        response = api_session.get(
            f"{base_url}/v1/marketplace/canonical-ua/product-listings",
            timeout=5,
        )
        response.raise_for_status()
        listings = response.json()["productListings"]
        if not isinstance(listings, list):
            raise ValueError("Expected a list of product listings")
    except (requests.RequestException, KeyError, TypeError, ValueError) as e:
        logger.warning("Cannot load annual Ubuntu Pro prices: %s", e)
        return {}

    prices = {}
    seen = set()
    for listing in listings:
        try:
            if (
                listing["status"] != "active"
                or listing["period"] != "yearly"
                or listing["bundleQuantity"] != 1
                or listing["allowanceMetric"] != "units"
                or listing["price"]["currency"] != "USD"
            ):
                continue
            product_id = listing["productID"]
            if product_id in seen:
                prices.pop(product_id, None)
                raise ValueError(f"Duplicate annual price for {product_id}")
            seen.add(product_id)
            cents = listing["price"]["value"]
            if type(cents) is not int or cents < 0:
                raise ValueError(f"Invalid annual price for {product_id}")
            dollars, remainder = divmod(cents, 100)
            prices[product_id] = f"${dollars:,}" + (
                f".{remainder:02}" if remainder else ""
            )
        except (KeyError, TypeError, ValueError) as e:
            logger.warning("Invalid Ubuntu Pro price listing: %s", e)
    return prices


def schedule_banner(start_date: str, end_date: str):
    try:
        end = datetime.datetime.strptime(end_date, "%Y-%m-%d")
        start = datetime.datetime.strptime(start_date, "%Y-%m-%d")
        present = datetime.datetime.now()
        return start <= present < end
    except ValueError:
        return False


def date_has_passed(date_str):
    try:
        date = datetime.strptime(date_str, "%Y-%m-%d")
        present = datetime.now()
        return present > date
    except ValueError:
        return False


def sort_by_key_and_ordered_list(list_to_sort, obj_key, ordered_list):
    return sorted(
        list_to_sort,
        key=lambda item: (
            ordered_list.index(item[obj_key])
            if item[obj_key] in ordered_list
            else len(ordered_list)
        ),
    )
