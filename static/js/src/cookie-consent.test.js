jest.mock("uuid", () => ({ v4: () => "test-user-id" }));

const mockCookiePolicy = jest.fn();

const setConsent = (value) => {
  document.cookie = `_cookies_accepted=${value}; path=/`;
};

beforeEach(() => {
  jest.resetModules();
  document.head.innerHTML = "";
  document.cookie = "user_id=; max-age=0; path=/";
  delete window.__usabilla_loaded;
  global.cpNs = { cookiePolicy: mockCookiePolicy };
  global.dataLayer = [];
});

describe.each([
  ["all", true],
  ["performance", true],
  ["functionality.performance", true],
  ["performance.advertising", true],
  ["essential", false],
  ["functionality", false],
  ["advertising", false],
  ["functionality.advertising", false],
  ["unset", false],
])("with _cookies_accepted=%s", (value, allowed) => {
  it(`${allowed ? "sets" : "doesn't set"} the analytics user ID`, () => {
    const onConsent = jest.fn();
    document.addEventListener("analytics-consent", onConsent, { once: true });
    setConsent(value);

    require("./cookie-policy-with-callback");

    document.removeEventListener("analytics-consent", onConsent);
    expect(onConsent).toHaveBeenCalledTimes(allowed ? 1 : 0);
    expect(dataLayer).toHaveLength(allowed ? 1 : 0);
    expect(document.cookie.includes("user_id=")).toBe(allowed);
  });

  it(`${allowed ? "loads" : "doesn't load"} Usabilla`, () => {
    setConsent(value);

    require("./usabilla-loader");

    const script = document.head.querySelector('script[src*="usabilla"]');
    expect(script !== null).toBe(allowed);
  });
});
