describe("pricing table interactions", () => {
  let serverTab;
  let desktopTab;
  let serverPanel;
  let desktopPanel;
  let tooltip;
  let hovered;
  let pushState;

  beforeAll(() => {
    document.body.innerHTML = `
      <div class="p-pricing-tabs"><div role="tablist">
        <button id="server-tab" role="tab" aria-selected="true"></button>
        <button id="desktop-tab" role="tab" aria-selected="false"></button>
      </div></div>
      <div role="tabpanel" aria-labelledby="server-tab">
        <div data-sticky-tables>
          <div data-sticky-header><span data-sticky-label>Server</span></div>
          <section id="security-server" data-sticky-title="Security"></section>
        </div>
      </div>
      <div role="tabpanel" aria-labelledby="desktop-tab" hidden>
        <div data-sticky-tables>
          <div data-sticky-header><span data-sticky-label>Desktop</span></div>
          <section data-sticky-title="Security">
            <table><tbody><tr id="fleet-management-desktop" data-sticky-marker></tr></tbody></table>
          </section>
        </div>
      </div>
      <button class="p-pricing-tooltip"><span class="p-tooltip__message">Info</span></button>
    `;
    serverTab = document.getElementById("server-tab");
    desktopTab = document.getElementById("desktop-tab");
    serverPanel = document.querySelector('[aria-labelledby="server-tab"]');
    desktopPanel = serverPanel.nextElementSibling;
    tooltip = document.querySelector(".p-pricing-tooltip");
    const matches = tooltip.matches.bind(tooltip);
    tooltip.matches = (selector) =>
      selector === ":hover" ? hovered : matches(selector);
    [serverTab, desktopTab].forEach((tab, index) => {
      const select = () => {
        serverTab.setAttribute("aria-selected", index === 0);
        desktopTab.setAttribute("aria-selected", index === 1);
        serverPanel.hidden = index !== 0;
        desktopPanel.hidden = index !== 1;
      };
      tab.addEventListener("click", select);
      tab.addEventListener("focus", select);
    });
    window.matchMedia = jest.fn(() => ({ matches: true }));
    window.scrollTo = jest.fn();
    window.requestAnimationFrame = jest.fn();
    Object.defineProperty(document, "readyState", {
      configurable: true,
      value: "loading",
    });
    history.replaceState(null, "", "#fleet-management-desktop");
    pushState = jest.spyOn(history, "pushState");
    require("./pricing-sticky-tables");
  });

  afterAll(() => {
    pushState.mockRestore();
    delete document.readyState;
    history.replaceState(null, "", window.location.pathname);
  });

  test("opens the owning tab for an initial category fragment", () => {
    window.dispatchEvent(new Event("load"));
    expect(desktopPanel.hidden).toBe(false);
    expect(serverPanel.hidden).toBe(true);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(pushState).not.toHaveBeenCalled();
    expect(desktopTab.tabIndex).toBe(0);
    expect(serverTab.tabIndex).toBe(-1);
    serverTab.focus();
    expect(serverTab.tabIndex).toBe(0);
    expect(desktopTab.tabIndex).toBe(-1);
  });

  test("follows history fragments without adding history entries", () => {
    window.scrollTo.mockClear();
    history.replaceState(null, "", "#security-server");
    window.dispatchEvent(new Event("hashchange"));
    expect(serverPanel.hidden).toBe(false);
    expect(desktopPanel.hidden).toBe(true);
    expect(window.scrollTo).toHaveBeenCalledTimes(1);
    expect(pushState).not.toHaveBeenCalled();

    history.replaceState(null, "", "#fleet-management-desktop");
    window.dispatchEvent(new Event("hashchange"));
    expect(desktopPanel.hidden).toBe(false);
    expect(window.scrollTo).toHaveBeenCalledTimes(2);
    expect(pushState).not.toHaveBeenCalled();
  });

  test("reveals the right panel on Back and Forward", async () => {
    history.replaceState(null, "", "#security-server");
    history.pushState(null, "", "#fleet-management-desktop");
    pushState.mockClear();

    const traverse = (direction) =>
      new Promise((resolve) => {
        window.addEventListener("hashchange", resolve, { once: true });
        history[direction]();
      });

    await traverse("back");
    expect(serverPanel.hidden).toBe(false);
    await traverse("forward");
    expect(desktopPanel.hidden).toBe(false);
    expect(pushState).not.toHaveBeenCalled();
  });

  test("ignores unrelated and malformed fragments", () => {
    window.scrollTo.mockClear();
    history.replaceState(null, "", "#desktop-tab");
    window.dispatchEvent(new Event("hashchange"));
    history.replaceState(null, "", "#%invalid");
    window.dispatchEvent(new Event("hashchange"));
    expect(window.scrollTo).not.toHaveBeenCalled();
  });

  test("dismisses a focused tooltip until focus and hover both end", () => {
    hovered = true;
    tooltip.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip).toHaveClass("is-dismissed");
    expect(document.activeElement).toBe(tooltip);

    tooltip.blur();
    expect(tooltip).toHaveClass("is-dismissed");
    hovered = false;
    tooltip.dispatchEvent(new MouseEvent("mouseleave"));
    expect(tooltip).not.toHaveClass("is-dismissed");
  });

  test("dismisses a hovered tooltip and resets when the pointer leaves", () => {
    hovered = true;
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    expect(tooltip).toHaveClass("is-dismissed");
    hovered = false;
    tooltip.dispatchEvent(new MouseEvent("mouseleave"));
    expect(tooltip).not.toHaveClass("is-dismissed");
  });

  test("keeps a focused tooltip dismissed after the pointer leaves", () => {
    hovered = true;
    tooltip.focus();
    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
    hovered = false;
    tooltip.dispatchEvent(new MouseEvent("mouseleave"));
    expect(tooltip).toHaveClass("is-dismissed");
    tooltip.blur();
    expect(tooltip).not.toHaveClass("is-dismissed");
  });
});
