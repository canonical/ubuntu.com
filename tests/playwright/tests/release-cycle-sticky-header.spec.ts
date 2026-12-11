import { test, expect } from "@playwright/test";

// The sticky site header (primary and secondary navigation) varies in height
// with the page, so the table header of the release cycle page has to follow
// it rather than use a fixed offset
test("the release cycle table header sticks below the site header", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/about/release-cycle");

  const table = page.locator(".release-cycle-table.is-desktop");
  await expect(table).toBeVisible();

  await table.evaluate((element) => {
    const rect = element.getBoundingClientRect();
    window.scrollTo(0, rect.top + window.scrollY + 200);
  });

  const { headerBottom, tableHeaderTop } = await page.evaluate(() => ({
    headerBottom: document
      .querySelector(".l-sticky-header")!
      .getBoundingClientRect().bottom,
    tableHeaderTop: document
      .querySelector(".release-cycle-table.is-desktop thead")!
      .getBoundingClientRect().top,
  }));

  expect(headerBottom).toBeGreaterThan(0);
  expect(tableHeaderTop).toBeGreaterThanOrEqual(headerBottom - 1);
});
