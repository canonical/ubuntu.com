/* Unit tests for static/js/src/sticky-header.js.
 *
 * The script exposes the height of the sticky site header as a custom
 * property when it is loaded, so each test mounts a fixture and loads the
 * script fresh.
 */

const PROPERTY = "--sticky-header-height";

function loadScript() {
  jest.isolateModules(() => {
    require("./sticky-header.js");
  });
}

function mockHeaderHeight(height) {
  jest
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockImplementation(function rect() {
      const isHeader = this.classList.contains("l-sticky-header");
      return {
        top: 0,
        bottom: isHeader ? height : 0,
        height: isHeader ? height : 0,
      };
    });
}

const getProperty = () =>
  document.documentElement.style.getPropertyValue(PROPERTY);

describe("sticky header height", () => {
  beforeEach(() => {
    document.documentElement.removeAttribute("style");
    document.body.innerHTML = '<div class="l-sticky-header"></div>';
  });

  afterEach(() => {
    jest.restoreAllMocks();
    delete window.ResizeObserver;
  });

  it("exposes the height of the sticky header", () => {
    mockHeaderHeight(88);
    loadScript();

    expect(getProperty()).toBe("88px");
  });

  it("follows the sticky header when it is resized", () => {
    mockHeaderHeight(88);
    let onResize;
    window.ResizeObserver = jest.fn((callback) => {
      onResize = callback;
      return { observe: jest.fn() };
    });
    loadScript();

    mockHeaderHeight(144);
    onResize();

    expect(getProperty()).toBe("144px");
  });

  it("follows the window size where ResizeObserver is not available", () => {
    mockHeaderHeight(88);
    loadScript();

    mockHeaderHeight(64);
    window.dispatchEvent(new Event("resize"));

    expect(getProperty()).toBe("64px");
  });

  it("leaves the property unset when there is no sticky header", () => {
    document.body.innerHTML = "";
    loadScript();

    expect(getProperty()).toBe("");
  });
});
