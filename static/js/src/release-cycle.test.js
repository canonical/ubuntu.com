/* Unit tests for the sticky table header of /about/release-cycle
 * (static/js/src/release-cycle.js).
 *
 * The script wires itself up on DOMContentLoaded, so each test mounts a
 * fixture and loads the script fresh.
 */

function loadScript() {
  jest.isolateModules(() => {
    require("./release-cycle.js");
  });
  document.dispatchEvent(new Event("DOMContentLoaded"));
}

function mockHeaderHeight(height) {
  jest
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function rect() {
      return {
        top: 0,
        bottom: this.classList.contains("l-sticky-header") ? height : 0,
        height: this.classList.contains("l-sticky-header") ? height : 0,
      };
    });
}

describe("release cycle sticky table header", () => {
  beforeEach(() => {
    document.documentElement.removeAttribute("style");
    document.body.innerHTML = `
      <div class="l-sticky-header"></div>
      <table class="release-cycle-table js-sticky-table">
        <thead><tr><th>Version</th></tr></thead>
      </table>`;
  });

  afterEach(() => {
    jest.restoreAllMocks();
    delete window.ResizeObserver;
  });

  it("offsets the sticky table header by the height of the site header", () => {
    mockHeaderHeight(88);
    loadScript();

    expect(
      document.documentElement.style.getPropertyValue(
        "--p-sticky-header-height",
      ),
    ).toBe("88px");
  });

  it("follows the site header when it is resized", () => {
    mockHeaderHeight(88);
    let onResize;
    window.ResizeObserver = jest.fn((callback) => {
      onResize = callback;
      return { observe: jest.fn() };
    });
    loadScript();

    mockHeaderHeight(144);
    onResize();

    expect(
      document.documentElement.style.getPropertyValue(
        "--p-sticky-header-height",
      ),
    ).toBe("144px");
  });

  it("leaves the default offset when there is no site header", () => {
    document.querySelector(".l-sticky-header").remove();
    loadScript();

    expect(
      document.documentElement.style.getPropertyValue(
        "--p-sticky-header-height",
      ),
    ).toBe("");
  });
});
