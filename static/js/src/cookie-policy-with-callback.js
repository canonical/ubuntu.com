/*
  Set a unique user_id if the user has accepted cookies.
  If the user has not set their cookie preference, wait for the cookie policy to run first. 
*/

import { v4 as uuidv4 } from "uuid";

// The cookie banner markup comes from the @canonical/cookie-policy package,
// so it can't be tagged in our templates. Watch for it being inserted (and
// re-inserted, since it's recreated each time it's opened) and mark it
// nosnippet so it isn't pulled into search/AI page summaries.
function watchCookieBanner() {
  new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      for (const node of mutation.addedNodes) {
        if (node.nodeType === 1 && node.matches(".cookie-policy")) {
          node.setAttribute("data-nosnippet", "");
        }
      }
    }
  }).observe(document.body, { childList: true });
}

const FALLBACK_MESSAGE_ID = "cookie-policy-fallback-message";
const FALLBACK_MESSAGE =
  "Tracker settings are unavailable because the cookie manager could not load. Your browser or an extension may be blocking it.";

function setupUnavailableFallback() {
  const revokeTriggers = document.querySelectorAll(".js-revoke-cookie-manager");

  revokeTriggers.forEach((trigger) => {
    let message = document.getElementById(FALLBACK_MESSAGE_ID);
    if (!message) {
      message = document.createElement("p");
      message.id = FALLBACK_MESSAGE_ID;
      message.setAttribute("role", "status");
      message.setAttribute("aria-live", "polite");
      message.className = "u-no-margin--bottom";

      const container = trigger.closest("ul, nav") || trigger.parentNode;
      if (container && container.parentNode) {
        container.insertAdjacentElement("afterend", message);
      } else {
        document.body.appendChild(message);
      }
    }

    trigger.setAttribute("aria-describedby", FALLBACK_MESSAGE_ID);

    trigger.addEventListener("click", (event) => {
      event.preventDefault();
      message.textContent = FALLBACK_MESSAGE;
    });
  });
}

const getCookie = (targetCookie) =>
  document.cookie.match(new RegExp("(^| )" + targetCookie + "=([^;]+)"));
let cookieAcceptanceValue = getCookie("_cookies_accepted");
const hasCookiePolicy =
  typeof cpNs !== "undefined" &&
  cpNs !== null &&
  typeof cpNs.cookiePolicy === "function";

if (hasCookiePolicy) {
  if (document.body) {
    watchCookieBanner();
  } else {
    document.addEventListener("DOMContentLoaded", watchCookieBanner);
  }

  if (!cookieAcceptanceValue) {
    cpNs.cookiePolicy(setUserId);
  } else {
    setUserId();
    cpNs.cookiePolicy();
  }
  setUtms();
} else if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", setupUnavailableFallback);
} else {
  setupUnavailableFallback();
}

function setUserId() {
  cookieAcceptanceValue = getCookie("_cookies_accepted");
  if (
    cookieAcceptanceValue?.[2] === "all" ||
    cookieAcceptanceValue?.[2] === "performance"
  ) {
    // Lets inline scripts act on consent given on the current page
    document.dispatchEvent(new Event("analytics-consent"));

    // Check if user doesn't already have a user_id
    if (!getCookie("user_id")) {
      // Generate a universally unique identifier
      const user_id = uuidv4();
      document.cookie = "user_id=" + user_id + ";max-age=31536000;secure;";

      dataLayer.push({
        user_id: user_id,
      });
    }
  }
}

function setUtmCookies(urlParams) {
  const utmMap = {};

  urlParams.forEach((value, key) => {
    if (key.startsWith("utm_")) {
      if (utmMap[key]) {
        // If the key already exists, concatenate the values with a comma
        utmMap[key] += "," + value;
      } else {
        utmMap[key] = value;
      }
    }
  });

  // Build the utm string from the map
  const utmParams = Object.entries(utmMap)
    .map(([key, value]) => (value ? key + ":" + value : key))
    .join("&");

  if (utmParams.length > 0) {
    document.cookie =
      "utms=" + encodeURIComponent(utmParams) + ";max-age=86400;path=/;";
  }
}

function setUtms() {
  let utmCookies = getCookie("utms");
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.size > 0) {
    setUtmCookies(urlParams);
  } else if (utmCookies) {
    const referrer = document.referrer;
    const currentHost = window.location.host;
    if (referrer && !referrer.includes(currentHost)) {
      document.cookie = "utms=;max-age=0;path=/;";
    }
  }
}
