/*
  Exposes the height of the sticky site header (.l-sticky-header: primary
  navigation, secondary navigation and announcement bar) as the
  --sticky-header-height custom property on <html>.

  The height varies with the page (secondary navigation or not), the viewport
  and the announcement bar, so sticky elements and anchor targets that have to
  clear the header should use it rather than a hard-coded offset, with a
  fallback for the time before this script runs:

    top: var(--sticky-header-height, 4rem);
*/

const header = document.querySelector(".l-sticky-header");

if (header) {
  const setHeight = () =>
    document.documentElement.style.setProperty(
      "--sticky-header-height",
      `${header.getBoundingClientRect().height}px`,
    );

  setHeight();
  if (window.ResizeObserver) {
    new ResizeObserver(setHeight).observe(header);
  } else {
    window.addEventListener("resize", setHeight);
  }
}
