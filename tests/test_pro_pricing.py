from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
from requests.exceptions import Timeout

from webapp.app import app


def listing(product_id, cents, **overrides):
    return {
        "productID": product_id,
        "price": {"currency": "USD", "value": cents},
        "status": "active",
        "period": "yearly",
        "allowanceMetric": "units",
        "bundleQuantity": 1,
        **overrides,
    }


@patch("webapp.handlers.get_careers_role_counts", return_value={})
@patch("webapp.context.api_session.get")
class TestProPricing(TestCase):
    def page(self):
        response = app.test_client().get("/pricing/pro")
        self.assertEqual(response.status_code, 200)
        return BeautifulSoup(response.data, "html.parser")

    def test_selects_current_single_machine_usd_rates(self, get, _careers):
        sku = "uai-advanced-physical"
        get.return_value.json.return_value = {
            "productListings": [
                listing("uai-essential-physical", 22200),
                listing(sku, 123456),
                listing(sku, 100, status="inactive"),
                listing(sku, 200, period="none"),
                listing(sku, 300, period="monthly"),
                listing(sku, 400, bundleQuantity=10),
                listing(sku, 500, price={"value": 500, "currency": "EUR"}),
                listing("uai-standard-physical", 67000),
                listing("uio-advanced-physical", 234500),
            ]
        }
        page = self.page()
        get.assert_called_once()
        plan = page.select_one("#subscription_plans-1-tab .p-pricing-plan")
        self.assertEqual(
            [
                cell.get_text(strip=True)
                for cell in plan.select(".p-heading--2")
            ],
            ["$222", "$1,234.56"],
        )
        support = page.select_one("#pro-addon-support").find_parent("table")
        self.assertIn(
            "Ubuntu Pro (Infra-only) 24/7: $1,234.56 Weekday: $670",
            support.get_text(" ", strip=True),
        )
        self.assertIn("24/7: $2,345", support.get_text(" ", strip=True))

    def test_outage_preserves_free_and_unlisted_prices(self, get, _careers):
        get.side_effect = Timeout()
        with self.assertLogs("webapp.context", level="WARNING"):
            page = self.page()
        self.assertEqual(
            page.select_one(
                "#subscription_plans-1-tab .p-heading--2"
            ).get_text(strip=True),
            "Price unavailable",
        )
        self.assertEqual(
            page.select_one(
                "#subscription_plans-3-tab .p-heading--2"
            ).get_text(strip=True),
            "$0",
        )
        self.assertIn("$3,625", page.get_text())

    def test_ambiguous_price_does_not_hide_other_plans(self, get, _careers):
        get.return_value.json.return_value = {
            "productListings": [
                listing("uai-essential-physical", 25000),
                listing("uai-essential-physical", 26000),
                listing("uai-advanced-physical", 110000),
            ]
        }
        with self.assertLogs("webapp.context", level="WARNING"):
            page = self.page()
        plan = page.select_one("#subscription_plans-1-tab .p-pricing-plan")
        self.assertEqual(
            [
                cell.get_text(strip=True)
                for cell in plan.select(".p-heading--2")
            ],
            ["Price unavailable", "$1,100"],
        )
