const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/js/reading-contents.js"), "utf8");

function openDesktopPage(scrollHeight, headingPositions) {
  const links = headingPositions.map((_, index) => {
    const attributes = new Map([["href", `#section-${index + 1}`]]);
    return {
      getAttribute: name => attributes.get(name),
      setAttribute: (name, value) => attributes.set(name, value),
      removeAttribute: name => attributes.delete(name),
    };
  });
  const listeners = new Map();
  const window = {
    scrollY: 0,
    matchMedia: () => ({ matches: true }),
    addEventListener: (event, listener) => listeners.set(event, listener),
  };
  const body = {};
  const sidebar = {
    querySelectorAll: () => links,
    closest: () => ({ querySelector: () => body }),
  };
  let nextFrame;

  runInNewContext(script, {
    window,
    document: {
      documentElement: { scrollHeight, clientHeight: 900 },
      querySelector: () => sidebar,
      getElementById: id => ({
        getBoundingClientRect: () => ({
          top: headingPositions[Number(id.split("-").at(-1)) - 1] - window.scrollY,
        }),
      }),
    },
    getComputedStyle: () => ({ scrollPaddingTop: "92px" }),
    ResizeObserver: class {
      observe() {}
    },
    requestAnimationFrame: callback => {
      nextFrame = callback;
      return 1;
    },
  });
  nextFrame();

  return {
    currentLinks: () => links
      .filter(link => link.getAttribute("aria-current") === "location")
      .map(link => link.getAttribute("href")),
    scrollTo: position => {
      window.scrollY = position;
      listeners.get("scroll")();
      nextFrame();
    },
  };
}

test("initially leaves contents unselected when the page fits the viewport", () => {
  const page = openDesktopPage(900, [325, 500]);
  assert.deepEqual(page.currentLinks(), []);
});

test("selects the final section in a one-pixel scroll range only after scrolling", () => {
  const page = openDesktopPage(901, [325, 500]);
  assert.deepEqual(page.currentLinks(), []);

  page.scrollTo(1);
  assert.deepEqual(page.currentLinks(), ["#section-2"]);
});

test("tracks the reading line and selects the last section at the bottom", () => {
  const page = openDesktopPage(1_500, [325, 950]);
  assert.deepEqual(page.currentLinks(), []);

  page.scrollTo(300);
  assert.deepEqual(page.currentLinks(), ["#section-1"]);

  page.scrollTo(600);
  assert.deepEqual(page.currentLinks(), ["#section-2"]);

  page.scrollTo(0);
  assert.deepEqual(page.currentLinks(), []);
});
