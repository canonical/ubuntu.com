/**
 * Behaviour of the tables of the /pricing/pro page.
 *
 * The tables of each group (a table per category) share a sticky header whose
 * first heading names the category currently scrolled under it. A category is
 * reached once the middle of its title row has slid under the header.
 *
 * - Swaps the heading as categories scroll under it: the previous one slides
 *   up out of the heading, the new one in from below
 * - Highlights the matching link of the section navigation next to the
 *   tables, and scrolls to a category, tucking its title row under the
 *   header, when its link is clicked
 * - Selects the "What's covered" tab matching the chosen subscription plan
 */

const SWAP_DURATION = 240;

const prefersReducedMotion = () =>
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The index of the last category whose title row has reached the header
 * row, or -1 while none has.
 *
 * @param {number[]} markerMiddles vertical middle of each title row, or
 *   null for a category without one, in the order of the categories
 * @param {number} threshold the bottom edge of the header row
 */
export function findActiveCategory(markerMiddles, threshold) {
  let active = -1;
  markerMiddles.forEach((middle, index) => {
    if (middle !== null && middle <= threshold) {
      active = index;
    }
  });
  return active;
}

function swapLabel(label, title) {
  const current = label.querySelector(
    ".p-pricing-table__label-text:not(.is-leaving)",
  );
  if (!current || current.textContent === title) {
    return;
  }

  const next = document.createElement("span");
  next.className = "p-pricing-table__label-text";
  next.textContent = title;

  if (prefersReducedMotion()) {
    current.replaceWith(next);
    return;
  }

  current.classList.add("is-leaving");
  next.classList.add("is-entering");
  label.appendChild(next);

  const remove = () => current.remove();
  current.addEventListener("animationend", remove, { once: true });
  next.addEventListener(
    "animationend",
    () => next.classList.remove("is-entering"),
    { once: true },
  );
  setTimeout(remove, SWAP_DURATION * 2);
}

class StickyTable {
  constructor(container) {
    this.container = container;
    this.headerCell = container.querySelector("[data-sticky-header]");
    this.label = container.querySelector("[data-sticky-label]");
    this.initialTitle = this.label.textContent.trim();
    this.categories = Array.from(
      container.querySelectorAll("[data-sticky-title]"),
    ).map((category) => {
      const marker = category.querySelector("[data-sticky-marker]");
      const headings = category.dataset.stickyHeadings
        ? JSON.parse(category.dataset.stickyHeadings)
        : null;
      return {
        title: category.dataset.stickyTitle,
        // The first heading of a category with its own headings replaces
        // its title
        label: headings ? headings[0] : category.dataset.stickyTitle,
        headings,
        marker,
        target: marker || category,
      };
    });
    this.tooltips = Array.from(
      container.querySelectorAll("[data-sticky-tooltip]"),
    );
    this.addLabelSizers();
    this.addHeadingVariants();
    // Navigation links of the panel (or section) the tables are in
    const section = container.closest(".p-pricing-section");
    this.links = section
      ? Array.from(section.querySelectorAll(".p-in-page-navigation__link"))
      : [];
    this.active = null;

    this.links.forEach((link) =>
      link.addEventListener("click", (event) => {
        if (
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        ) {
          return;
        }
        const target = document.getElementById(link.hash.slice(1));
        if (!target || !this.container.contains(target)) {
          return;
        }
        event.preventDefault();
        const category = target.closest("[data-sticky-title]");
        const focusTarget =
          category.querySelector('tbody th[scope="row"]') || target;
        focusTarget.setAttribute("tabindex", "-1");
        focusTarget.focus({ preventScroll: true });
        if (window.location.hash !== link.hash) {
          history.pushState(null, "", link.hash);
        }
        this.scrollTo(target);
      }),
    );
  }

  // The header sets where categories are reached, so it must not change
  // height as the title is swapped: a longer title wrapping onto a second
  // line would move the category back out of reach, and swap the title again
  addLabelSizers() {
    const titles = new Set([
      this.initialTitle,
      ...this.categories.map(({ label }) => label),
    ]);
    titles.forEach((title) => {
      const sizer = document.createElement("span");
      sizer.className = "p-pricing-table__label-sizer";
      sizer.setAttribute("aria-hidden", "true");
      sizer.textContent = title;
      this.label.appendChild(sizer);
    });
  }

  // The other headings of the header are swapped for those of the categories
  // with their own. Every set stays in its cells, the inactive ones hidden, so
  // the header keeps the height of the tallest set
  addHeadingVariants() {
    // The cells of the sets, by key; the usual headings have none
    this.variants = new Map();
    const sets = this.categories
      .map(({ headings }) => headings)
      .filter(Boolean);
    if (!sets.length) {
      return;
    }

    const cells = Array.from(
      this.headerCell.querySelectorAll(".p-pricing-header__cell"),
    ).slice(1);
    const usual = cells.map((cell) => {
      cell.classList.add("has-variants");
      const variant = document.createElement("span");
      variant.className = "p-pricing-header__variant is-active";
      variant.append(...cell.childNodes);
      cell.appendChild(variant);
      return variant;
    });
    this.variants.set("", usual);

    sets.forEach((headings) => {
      const key = headings.join("\n");
      if (this.variants.has(key)) {
        return;
      }
      this.variants.set(
        key,
        cells.map((cell, index) => {
          const variant = document.createElement("span");
          variant.className = "p-pricing-header__variant";
          variant.setAttribute("aria-hidden", "true");
          variant.textContent = headings[index + 1] || "";
          cell.appendChild(variant);
          return variant;
        }),
      );
    });
  }

  showHeadings(headings) {
    const active = this.variants.get(headings ? headings.join("\n") : "");
    this.variants.forEach((variants) =>
      variants.forEach((variant) =>
        variant.classList.toggle("is-active", variants === active),
      ),
    );
  }

  // Tables of hidden tab panels have no layout
  get isVisible() {
    return this.container.getClientRects().length > 0;
  }

  get stickyTop() {
    return parseFloat(window.getComputedStyle(this.headerCell).top) || 0;
  }

  update() {
    if (!this.isVisible) {
      return;
    }

    const threshold = this.headerCell.getBoundingClientRect().bottom;
    const middles = this.categories.map(({ marker }) => {
      if (!marker) {
        return null;
      }
      const rect = marker.getBoundingClientRect();
      return rect.top + rect.height / 2;
    });
    const active = findActiveCategory(middles, threshold);
    if (active === this.active) {
      return;
    }
    this.active = active;

    swapLabel(
      this.label,
      active < 0 ? this.initialTitle : this.categories[active].label,
    );
    this.showHeadings(active < 0 ? null : this.categories[active].headings);
    const activeId = this.categories[Math.max(active, 0)].target.id;
    this.tooltips.forEach((tooltip) => {
      tooltip.hidden = tooltip.dataset.stickyTooltip !== activeId;
    });
    this.links.forEach((link) => {
      const isActive = link.hash === `#${activeId}`;
      link.classList.toggle("is-active", isActive);
      if (isActive) {
        link.setAttribute("aria-current", "location");
      } else {
        link.removeAttribute("aria-current");
      }
    });
  }

  scrollTo(target) {
    const isMarker = target.hasAttribute("data-sticky-marker");
    const rect = (isMarker ? target : this.container).getBoundingClientRect();
    // Title rows end flush with the bottom of the header, so the first row
    // of the category is fully visible
    const tuck = isMarker
      ? Math.max(
          this.headerCell.getBoundingClientRect().height - rect.height,
          0,
        )
      : 0;
    const top = rect.top + window.scrollY - this.stickyTop - tuck;

    window.scrollTo({
      // Reach the category: its title row is past the middle of the header
      top: Math.ceil(top) + 1,
      behavior: prefersReducedMotion() ? "instant" : "smooth",
    });
  }
}

function linkTabs(section) {
  const links = (section.dataset.linkedTabs || "")
    .split(",")
    .map((pair) => pair.split(":"))
    .filter((pair) => pair.length === 2);

  links.forEach(([planTabId, coverageTabId]) => {
    const planTab = document.getElementById(planTabId);
    const coverageTab = document.getElementById(coverageTabId);
    if (planTab && coverageTab) {
      const sync = () => coverageTab.click();
      planTab.addEventListener("click", sync);
      planTab.addEventListener("focus", sync);
    }
  });
}

// Sticky elements stay below the sticky header, which varies in height with
// the screen size and announcement bar
function trackStickyHeader() {
  const header = document.querySelector(".l-sticky-header");
  if (!header) {
    return;
  }

  const setHeight = () =>
    document.documentElement.style.setProperty(
      "--p-sticky-header-height",
      `${header.getBoundingClientRect().height}px`,
    );
  setHeight();
  if (window.ResizeObserver) {
    new ResizeObserver(setHeight).observe(header);
  }
}

// Sticky tabs: the elements below them stay below
function trackStickyTabs() {
  document.querySelectorAll(".p-pricing-tabs--sticky").forEach((tabs) => {
    const list = tabs.querySelector('[role="tablist"]');
    if (!list) {
      return;
    }

    const setHeight = () =>
      tabs.style.setProperty(
        "--p-pricing-tabs-height",
        `${list.getBoundingClientRect().height}px`,
      );
    setHeight();
    if (window.ResizeObserver) {
      new ResizeObserver(setHeight).observe(list);
    }
  });
}

function dismissibleTooltips() {
  const tooltips = document.querySelectorAll(".p-pricing-tooltip");
  tooltips.forEach((tooltip) => {
    const reset = () => {
      if (document.activeElement !== tooltip && !tooltip.matches(":hover")) {
        tooltip.classList.remove("is-dismissed");
      }
    };
    tooltip.addEventListener("mouseleave", reset);
    tooltip.addEventListener("blur", reset);
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      tooltips.forEach((tooltip) => {
        if (document.activeElement === tooltip || tooltip.matches(":hover")) {
          tooltip.classList.add("is-dismissed");
        }
      });
    }
  });
}

function init() {
  document
    .querySelectorAll('.p-pricing-tabs [role="tablist"]')
    .forEach((list) => {
      const tabs = list.querySelectorAll('[role="tab"]');
      const syncTabStops = () => {
        tabs.forEach((tab) => {
          tab.tabIndex = tab.getAttribute("aria-selected") === "true" ? 0 : -1;
        });
      };
      // Vanilla activates tabs on focus and click (including linked-tab clicks).
      list.addEventListener("focusin", syncTabStops);
      list.addEventListener("click", syncTabStops);
      syncTabStops();
    });
  trackStickyHeader();
  trackStickyTabs();
  dismissibleTooltips();
  const tables = Array.from(
    document.querySelectorAll("[data-sticky-tables]"),
  ).map((table) => new StickyTable(table));

  const navigateToFragment = () => {
    let id;
    try {
      id = decodeURIComponent(window.location.hash.slice(1));
    } catch {
      return;
    }
    const target = document.getElementById(id);
    if (
      !target ||
      !target.matches("[data-sticky-title], [data-sticky-marker]")
    ) {
      return;
    }
    const table = tables.find(({ container }) => container.contains(target));
    if (!table) {
      return;
    }
    const panel = target.closest('[role="tabpanel"]');
    const tab =
      panel && document.getElementById(panel.getAttribute("aria-labelledby"));
    if (tab && panel.hidden) {
      tab.click();
    }
    table.scrollTo(target);
  };

  window.addEventListener("hashchange", navigateToFragment);
  if (document.readyState === "complete") {
    navigateToFragment();
  } else {
    window.addEventListener("load", navigateToFragment, { once: true });
  }

  let frame = 0;
  const schedule = () => {
    if (frame) {
      return;
    }
    frame = requestAnimationFrame(() => {
      frame = 0;
      tables.forEach((table) => table.update());
    });
  };

  window.addEventListener("scroll", schedule, { passive: true });
  window.addEventListener("resize", schedule);
  // Switching tabs changes which tables are visible
  document.addEventListener("click", schedule);
  document.querySelectorAll('[role="tab"]').forEach((tab) => {
    tab.addEventListener("focus", schedule);
  });
  schedule();

  document.querySelectorAll("[data-linked-tabs]").forEach(linkTabs);
}

if (document.querySelector("[data-sticky-tables]")) {
  init();
}
