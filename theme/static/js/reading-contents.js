(() => {
  const sidebar = document.querySelector("[data-reading-sidebar]");
  const desktop = window.matchMedia("(width > 1020px)");
  const root = document.documentElement;
  const sections = Array.from(sidebar.querySelectorAll("a"), (link) => ({
    link,
    heading: document.getElementById(link.getAttribute("href").slice(1)),
  }));
  let current;
  let frame;

  function updateCurrentSection() {
    frame = undefined;
    let active;
    if (desktop.matches) {
      // Match the reading line used by the sticky header's fragment offset.
      const readingLine = parseFloat(getComputedStyle(root).scrollPaddingTop) + 1;
      for (const { link, heading } of sections) {
        if (heading.getBoundingClientRect().top > readingLine) break;
        active = link;
      }

      // At the document end the final heading may never reach the reading line.
      const scrollRange = root.scrollHeight - root.clientHeight;
      const { scrollY } = window;
      if (scrollRange > 0 && scrollY > 0 && scrollRange - scrollY <= 1) {
        active = sections.at(-1).link;
      }
    }

    if (active !== current) {
      current?.removeAttribute("aria-current");
      active?.setAttribute("aria-current", "location");
      current = active;
    }
  }

  function scheduleUpdate() {
    frame ??= requestAnimationFrame(updateCurrentSection);
  }

  window.addEventListener("scroll", scheduleUpdate, { passive: true });
  window.addEventListener("resize", scheduleUpdate);
  const readingBody = sidebar.closest(".reading-layout").querySelector(".reading-body");
  new ResizeObserver(scheduleUpdate).observe(readingBody);
  scheduleUpdate();
})();
