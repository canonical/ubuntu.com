/**
 * @jest-environment-options {"url": "https://ubuntu.com/?utm_source=test"}
 */

jest.mock("uuid", () => ({
  v4: jest.fn(() => "test-uuid"),
}));

const FOOTER_FIXTURE = `
  <footer class="is-dark">
    <nav class="p-footer--secondary__nav">
      <ul class="p-inline-list--inline">
        <li class="p-inline-list__item">
          <a href="" class="js-revoke-cookie-manager">Manage your tracker settings</a>
        </li>
      </ul>
    </nav>
  </footer>
`;

function clearCookies() {
  document.cookie.split(";").forEach((cookie) => {
    const name = cookie.split("=")[0].trim();
    if (name) {
      document.cookie = `${name}=;max-age=0;path=/`;
      document.cookie = `${name}=;max-age=0;`;
    }
  });
}

function loadModule() {
  jest.isolateModules(() => {
    require("./cookie-policy-with-callback.js");
  });
}

// jest-environment-jsdom bundles an older whatwg-url without URLSearchParams.prototype.size
const hasUrlSearchParamsSize = new URLSearchParams("?a=1").size === 1;
if (!hasUrlSearchParamsSize) {
  Object.defineProperty(URLSearchParams.prototype, "size", {
    configurable: true,
    get() {
      return Array.from(this.keys()).length;
    },
  });
}

describe("cookie-policy-with-callback", () => {
  beforeEach(() => {
    document.body.innerHTML = FOOTER_FIXTURE;
    clearCookies();
    delete window.cpNs;
    delete window.dataLayer;
  });

  afterEach(() => {
    document.body.innerHTML = "";
    clearCookies();
    delete window.cpNs;
    delete window.dataLayer;
  });

  describe("when cpNs is unavailable (blocked script)", () => {
    it("does not throw and does not run setUserId, setUtms, or analytics", () => {
      document.cookie = "_cookies_accepted=all;path=/";
      window.dataLayer = [];

      expect(() => loadModule()).not.toThrow();

      expect(document.cookie).not.toContain("user_id=");
      expect(document.cookie).not.toContain("utms=");
      expect(window.dataLayer).toEqual([]);
    });

    it("pre-creates an empty live region, prevents default navigation, and populates it on click", () => {
      loadModule();

      const trigger = document.querySelector(".js-revoke-cookie-manager");
      const initialMessages = document.querySelectorAll(
        "#cookie-policy-fallback-message",
      );
      expect(initialMessages).toHaveLength(1);
      expect(initialMessages[0].getAttribute("role")).toBe("status");
      expect(initialMessages[0].getAttribute("aria-live")).toBe("polite");
      expect(initialMessages[0].textContent).toBe("");
      expect(trigger.getAttribute("aria-describedby")).toBe(
        "cookie-policy-fallback-message",
      );

      const firstClick = new MouseEvent("click", {
        bubbles: true,
        cancelable: true,
      });

      trigger.dispatchEvent(firstClick);

      expect(firstClick.defaultPrevented).toBe(true);

      const messages = document.querySelectorAll(
        "#cookie-policy-fallback-message",
      );
      expect(messages).toHaveLength(1);
      expect(messages[0]).toBe(initialMessages[0]);
      expect(messages[0].textContent).toMatch(/unavailable/i);

      const secondClick = new MouseEvent("click", {
        bubbles: true,
        cancelable: true,
      });
      trigger.dispatchEvent(secondClick);

      expect(secondClick.defaultPrevented).toBe(true);
      expect(
        document.querySelectorAll("#cookie-policy-fallback-message"),
      ).toHaveLength(1);
    });
  });

  describe("when cpNs is available", () => {
    it("passes setUserId callback to cpNs.cookiePolicy when consent is unset", () => {
      const cookiePolicy = jest.fn();
      window.cpNs = { cookiePolicy };
      window.dataLayer = [];

      loadModule();

      expect(cookiePolicy).toHaveBeenCalledTimes(1);
      const callback = cookiePolicy.mock.calls[0][0];
      expect(typeof callback).toBe("function");
      expect(document.cookie).toContain("utms=utm_source%3Atest");

      const consentListener = jest.fn();
      document.addEventListener("analytics-consent", consentListener);
      document.cookie = "_cookies_accepted=all;path=/";

      callback();

      expect(consentListener).toHaveBeenCalledTimes(1);
      expect(document.cookie).toContain("user_id=");
      expect(window.dataLayer).toHaveLength(1);
      expect(window.dataLayer[0]).toHaveProperty("user_id");
      document.removeEventListener("analytics-consent", consentListener);
    });

    it("runs setUserId and calls cpNs.cookiePolicy without callback when consent is set", () => {
      const cookiePolicy = jest.fn();
      window.cpNs = { cookiePolicy };
      window.dataLayer = [];
      document.cookie = "_cookies_accepted=performance;path=/";

      loadModule();

      expect(cookiePolicy).toHaveBeenCalledTimes(1);
      expect(cookiePolicy).toHaveBeenCalledWith();
      expect(document.cookie).toContain("user_id=");
      expect(document.cookie).toContain("utms=utm_source%3Atest");
      expect(window.dataLayer).toHaveLength(1);
      expect(window.dataLayer[0]).toHaveProperty("user_id");
    });
  });
});
