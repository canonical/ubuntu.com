(function () {
  const keys = {
    left: "ArrowLeft",
    right: "ArrowRight",
  };

  const direction = {
    ArrowLeft: -1,
    ArrowRight: 1,
  };

  // IE11 doesn't support event.code, but event.keyCode is
  // deprecated in most modern browsers, so we should support
  // both for the time being.
  const IEKeys = {
    left: 37,
    right: 39,
  };

  const IEDirection = {
    37: direction["ArrowLeft"],
    39: direction["ArrowRight"],
  };

  /**
      Determine which tab to show when an arrow key is pressed
      @param {KeyboardEvent} event
      @param {Array} tabs an array of tabs within a container
    */
  const switchTabOnArrowPress = (event, tabs) => {
    let compatibleKeys = IEKeys;
    let compatibleDirection = IEDirection;
    let pressed = event.keyCode;

    if (event.code) {
      compatibleKeys = keys;
      compatibleDirection = direction;
      pressed = event.code;
    }

    if (compatibleDirection[pressed]) {
      const target = event.target;
      if (target.index !== undefined) {
        if (tabs[target.index + compatibleDirection[pressed]]) {
          tabs[target.index + compatibleDirection[pressed]].focus();
        } else if (pressed === compatibleKeys.left) {
          tabs[tabs.length - 1].focus();
        } else if (pressed === compatibleKeys.right) {
          tabs[0].focus();
        }
      }
    }
  };

  /**
      Attaches a number of events that each trigger
      the reveal of the chosen tab content
      @param {Array} tabs an array of tabs within a container
      @param {Boolean} persistURLHash whether to add the tab ID to the URL
    */
  const attachEvents = (tabs, persistURLHash) => {
    tabs.forEach(function (tab, index) {
      tab.addEventListener("keyup", function (e) {
        let compatibleKeys = IEKeys;
        let key = e.keyCode;

        if (e.code) {
          compatibleKeys = keys;
          key = e.code;
        }

        if (key === compatibleKeys.left || key === compatibleKeys.right) {
          switchTabOnArrowPress(e, tabs);
        }
      });

      tab.addEventListener("click", (e) => {
        e.preventDefault();

        if (persistURLHash) {
          // if we're adding the ID of the tab to the URL
          // this prevents the page attempting to jump to
          // the section with that ID
          handleHashChange(tab.id);
        }

        setActiveTab(tab, tabs);
      });

      tab.addEventListener("focus", () => {
        setActiveTab(tab, tabs);
      });

      tab.index = index;
    });
  };

  /**
      Cycles through an array of tab elements and ensures
      only the target tab and its content are selected
      @param {HTMLElement} tab the tab whose content will be shown
      @param {Array} tabs an array of tabs within a container
    */
  const setActiveTab = (tab, tabs) => {
    tabs.forEach((tabElement) => {
      const tabContent = document.querySelectorAll(
        "#" + tabElement.getAttribute("aria-controls"),
      );
      tabContent.forEach((content) => {
        if (tabElement === tab) {
          tabElement.setAttribute("aria-selected", true);
          tabElement.classList.add("is-active");
          content.classList.remove("u-hide");
          if (triggerReload) {
            window.dispatchEvent(new Event("resize"));
          }
        } else {
          tabElement.setAttribute("aria-selected", false);
          tabElement.classList.remove("is-active");
          content.classList.add("u-hide");
        }
      });
    });
  };

  /**
    Makes the Tab key move through each tab followed by the links in
    its panel (tab 1 > panel 1 links > tab 2 > panel 2 links > ...)
    @param {Array} tabs an array of tabs within a container
  */
  const attachSequentialTabOrder = (tabs) => {
    const focusableSelector =
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

    const getPanel = (tab) =>
      document.getElementById(tab.getAttribute("aria-controls"));

    const getFocusables = (panel) =>
      panel ? [].slice.call(panel.querySelectorAll(focusableSelector)) : [];

    tabs.forEach((tab, index) => {
      const panel = getPanel(tab);
      const prevTab = tabs[index - 1];
      const nextTab = tabs[index + 1];

      tab.addEventListener("keydown", (e) => {
        if (e.key !== "Tab") return;

        if (!e.shiftKey) {
          const focusables = getFocusables(panel);
          if (focusables.length) {
            e.preventDefault();
            focusables[0].focus();
          }
        } else if (prevTab) {
          e.preventDefault();
          setActiveTab(prevTab, tabs);
          const prevFocusables = getFocusables(getPanel(prevTab));
          (prevFocusables[prevFocusables.length - 1] || prevTab).focus();
        }
      });

      if (!panel) return;

      panel.addEventListener("keydown", (e) => {
        if (e.key !== "Tab") return;

        const focusables = getFocusables(panel);
        const isFirst = e.target === focusables[0];
        const isLast = e.target === focusables[focusables.length - 1];

        if (!e.shiftKey && isLast && nextTab) {
          e.preventDefault();
          nextTab.focus();
        } else if (e.shiftKey && isFirst) {
          e.preventDefault();
          tab.focus();
        }
      });
    });
  };

  /**
    Scrolls to the tabs below the sticky header. The page is only as tall as
    the selected tab once the tabs are initialised, so the position the
    browser scrolled to for the hash is out of date.
    @param {HTMLElement} tabContainer the element containing the tabs
  */
  const scrollToTabs = (tabContainer) => {
    const scroll = () => {
      const header = document.querySelector(".l-sticky-header");
      const offset = header ? header.getBoundingClientRect().height : 0;
      window.scrollTo(
        0,
        tabContainer.getBoundingClientRect().top + window.scrollY - offset,
      );
    };

    scroll();
    // Images and fonts loading shift the layout, and the browser scrolls to
    // the hash again once the page has loaded
    if (document.readyState !== "complete") {
      window.addEventListener("load", () => requestAnimationFrame(scroll), {
        once: true,
      });
    }
  };

  /**
    Attaches events to tab links within a given parent element,
    and sets the active tab if the current hash matches the id
    of an element controlled by a tab link
    @param {String} selector class name of the element
    containing the tabs we want to attach events to
  */
  const initTabs = (selector) => {
    const tabContainers = [].slice.call(document.querySelectorAll(selector));

    tabContainers.forEach((tabContainer) => {
      // if the tab container has this data attribute, the id of the tab
      // is added to the URL, and a particular tab can be directly linked
      const persistURLHash =
        "true" === tabContainer.getAttribute("data-maintain-hash");
      const tabs = [].slice.call(
        tabContainer.querySelectorAll("[aria-controls]"),
      );

      attachEvents(tabs, persistURLHash);

      if (tabContainer.getAttribute("data-tab-order") === "sequential") {
        attachSequentialTabOrder(tabs);
      }

      const selectFromHash = () => {
        const currentHash = window.location.hash;
        // The hash is either the id of the content a tab controls, as linked
        // to from other pages, or the id of the tab itself, as added to the
        // URL when a tab is selected
        let hashId = currentHash.slice(1);
        try {
          hashId = decodeURIComponent(hashId);
        } catch {
          // Keep the hash as it is
        }
        const activeTab = currentHash
          ? tabs.find(
              (tab) =>
                tab.id === hashId ||
                tab.getAttribute("href") === currentHash ||
                tab.getAttribute("aria-controls") === hashId,
            )
          : tabs[0];
        if (activeTab) {
          setActiveTab(activeTab, tabs);
          if (currentHash && tabContainer.hasAttribute("data-scroll-to-tab")) {
            scrollToTabs(tabContainer);
          }
        }
        return activeTab;
      };

      if (persistURLHash) {
        if (tabContainer.hasAttribute("data-scroll-to-tab")) {
          window.addEventListener("hashchange", selectFromHash);
        }
        if (selectFromHash()) return;
      }

      setActiveTab(tabs[0], tabs);
    });
  };

  /**
    Check to see if a given script has been loaded on the page.
  
    If a chart is on a tab that isn't visible, it isn't built,
    because its width depends on a parent element's width, which
    is zero when the tab is not visible.
   
    Charts aren't responsive and need to be redrawn if the window
    is resized, so they listen for that event and trigger the redraw
    when it fires.
   
    @param {String} scriptName name of the script to check exists
    on the page
  */
  const isScriptIncluded = (scriptName) => {
    const scripts = document.scripts;

    for (let i = 0; i < scripts.length; i++) {
      if (scripts[i].src.includes(scriptName)) {
        return true;
      }
    }

    return false;
  };
  const targetScript = "release-chart-manager.js";
  const triggerReload = isScriptIncluded(targetScript);

  document.addEventListener("DOMContentLoaded", () => {
    initTabs(".js-tabbed-content");
  });

  document.addEventListener("click", (e) => {
    if (e.target.classList.contains("js-tab")) {
      const tabContainer = e.target.closest(".js-tabs");
      const tabs = [].slice.call(
        tabContainer.querySelectorAll("[aria-controls]"),
      );

      if (tabs) {
        setActiveTab(e.target, tabs);
      }
    }
  });
})();

(function () {
  // Toggles show board based on selection on small screens

  const boards = document.querySelectorAll(`[role=tabpanel]`);
  const dropdownSelect = document.getElementById("boardSelect");
  const maintainHash = dropdownSelect?.getAttribute("data-maintain-hash");

  dropdownSelect?.addEventListener("change", () => {
    selectBoard();
  });

  function selectBoard() {
    boards.forEach((board) => {
      const targetValue = dropdownSelect.value;
      if (board.id === targetValue) {
        if (maintainHash) {
          // Remove '-tab' from the hash
          const cleanHash = targetValue.endsWith("-tab")
            ? targetValue.slice(0, -4)
            : targetValue;
          handleHashChange(cleanHash);
        }
        board.classList.remove("u-hide");
        board.focus();
      } else {
        board.classList.add("u-hide");
      }
    });
  }
})();

const handleHashChange = (hash) => {
  const url = new URL(window.location.href);
  url.hash = hash;
  if (url.hash !== window.location.hash) {
    history.pushState({}, "", url);
  }
};
