const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/js/dropdown.js"), "utf8");
const message = "Thanks! Your message was sent. I’ll get back to you.";

test("announces each success through the same status and recovers after errors", () => {
  const listeners = new Map();
  const body = { addEventListener: (event, listener) => listeners.set(event, listener) };
  const status = { textContent: "" };
  const error = {
    dataset: {},
    removed: false,
    remove() { this.removed = true; },
    focus() { document.activeElement = this; },
  };
  const requestError = { textContent: "", focus: error.focus };
  const name = { focus: error.focus };
  let successResponse = false;
  const slot = {
    querySelector: (selector) => ({
      "template[data-contact-success]": successResponse ? { content: { textContent: message } } : null,
      "[data-contact-feedback]": successResponse ? null : error,
      "#id_name": name,
    })[selector],
    querySelectorAll: () => [],
  };
  const document = {
    body,
    activeElement: body,
    getElementById: (id) => ({
      "contact-form-slot": slot,
      "contact-success": status,
      "contact-request-error": requestError,
    })[id],
    querySelectorAll: () => [error],
  };
  const dispatch = (phase, fragment = true) => listeners.get(`htmx:${phase}`)({
    detail: { target: slot, xhr: { getResponseHeader: () => fragment ? "true" : null } },
  });
  runInNewContext(script, { document });

  for (let attempt = 0; attempt < 2; attempt++) {
    dispatch("beforeRequest");
    assert.equal(status.textContent, "");
    successResponse = true;
    document.activeElement = body;
    dispatch("afterSwap");
    assert.equal(status.textContent, message);
    assert.equal(document.activeElement, name);
  }

  dispatch("beforeRequest");
  successResponse = false;
  dispatch("afterSwap");
  assert.equal(status.textContent, "");
  assert.equal(document.activeElement, error);

  error.removed = false;
  dispatch("beforeRequest");
  assert.equal(error.removed, true);
  dispatch("afterRequest", false);
  assert.match(requestError.textContent, /could not confirm/);
  assert.equal(document.activeElement, requestError);
  assert.equal(status.textContent, "");

  dispatch("beforeRequest");
  assert.equal(requestError.textContent, "");
  successResponse = true;
  document.activeElement = body;
  dispatch("afterSwap");
  assert.equal(status.textContent, message);
  assert.equal(document.activeElement, name);
});
