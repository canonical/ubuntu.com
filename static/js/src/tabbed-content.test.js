test("restores the release-cycle panel on Back and Forward without adding history", async () => {
  document.body.innerHTML = `
    <nav class="js-tabbed-content" data-maintain-hash="true" data-scroll-to-tab>
      <a id="one-tab" href="#one" aria-controls="one">One</a>
      <a id="two-tab" href="#two" aria-controls="two">Two</a>
    </nav>
    <div id="one"></div><div id="two"></div>`;
  window.scrollTo = jest.fn();
  history.replaceState(null, "", "#two");
  require("./tabbed-content");
  document.dispatchEvent(new Event("DOMContentLoaded"));

  const first = document.getElementById("one-tab");
  const second = document.getElementById("two-tab");
  expect(second).toHaveAttribute("aria-selected", "true");
  first.click();
  const length = history.length;
  first.click();
  expect(history.length).toBe(length);

  const traverse = (direction) =>
    new Promise((resolve) => {
      window.addEventListener("hashchange", resolve, { once: true });
      history[direction]();
    });

  await traverse("back");
  expect(window.location.hash).toBe("#two");
  expect(document.getElementById("two")).not.toHaveClass("u-hide");
  await traverse("forward");
  expect(window.location.hash).toBe("#one-tab");
  expect(document.getElementById("one")).not.toHaveClass("u-hide");
  expect(history.length).toBe(length);
});
