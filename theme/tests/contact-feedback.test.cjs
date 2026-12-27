const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/js/dropdown.js"), "utf8");
const message = "Thanks! Your message was sent. I’ll get back to you.";

function setup({ hasStatus = true } = {}) {
  const listeners = new Map();
  const body = { addEventListener: (event, listener) => listeners.set(event, listener) };
  const revealed = [];
  function scrollIntoView() { revealed.push(this); }
  const status = { textContent: "", scrollIntoView };
  const error = {
    dataset: {},
    removed: false,
    remove() { this.removed = true; },
    focus() { document.activeElement = this; },
    scrollIntoView,
  };
  const requestError = { textContent: "", focus: error.focus, scrollIntoView };
  const name = { focus: error.focus };
  const inlineError = { removed: false, remove: error.remove };
  const attributes = new Map([["aria-invalid", "true"], ["aria-describedby", "id_name_error"]]);
  const field = {
    getAttribute: (attribute) => attributes.get(attribute),
    removeAttribute: (attribute) => attributes.delete(attribute),
  };
  let successResponse = false;
  const slot = {
    querySelector: (selector) => ({
      "template[data-contact-success]": successResponse ? { content: { textContent: message } } : null,
      "[data-contact-feedback]": successResponse ? null : error,
      "#id_name": name,
    })[selector],
    querySelectorAll: () => attributes.has("aria-invalid") ? [field] : [],
  };
  const document = {
    body,
    activeElement: body,
    getElementById: (id) => ({
      "contact-form-slot": slot,
      "contact-success": hasStatus ? status : null,
      "contact-request-error": requestError,
      "id_name_error": inlineError,
    })[id],
    querySelectorAll: () => [error],
  };
  const dispatch = (phase, fragment = true) => listeners.get(`htmx:${phase}`)({
    detail: { target: slot, xhr: { getResponseHeader: () => fragment ? "true" : null } },
  });
  runInNewContext(script, { document, requestAnimationFrame: (callback) => callback() });
  return {
    body, document, dispatch, status, error, requestError, name, inlineError, attributes, revealed,
    setSuccess: (value) => { successResponse = value; },
  };
}

test("announces each success through the same status and recovers after errors", () => {
  const { body, document, dispatch, status, error, requestError, name, setSuccess } = setup();

  for (let attempt = 0; attempt < 2; attempt++) {
    dispatch("beforeRequest");
    assert.equal(status.textContent, "");
    setSuccess(true);
    document.activeElement = body;
    dispatch("afterSwap");
    assert.equal(status.textContent, message);
    assert.equal(document.activeElement, name);
  }

  dispatch("beforeRequest");
  setSuccess(false);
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
  setSuccess(true);
  document.activeElement = body;
  dispatch("afterSwap");
  assert.equal(status.textContent, message);
  assert.equal(document.activeElement, name);
});

test("clears the inline error and its field attributes on retry", () => {
  const { dispatch, inlineError, attributes } = setup();

  dispatch("beforeRequest");

  assert.equal(inlineError.removed, true);
  assert.equal(attributes.has("aria-invalid"), false);
  assert.equal(attributes.has("aria-describedby"), false);
});

test("reveals success while preserving existing focus", () => {
  const { document, dispatch, requestError, status, revealed, setSuccess } = setup();
  document.activeElement = requestError;
  setSuccess(true);

  dispatch("afterSwap");
  dispatch("afterSettle");

  assert.equal(document.activeElement, requestError);
  assert.equal(status.textContent, message);
  assert.deepEqual(revealed, [status]);
});

test("reports fragment and request errors when the success status is missing", () => {
  const { body, document, dispatch, error, requestError, name, revealed, setSuccess } = setup({
    hasStatus: false,
  });

  dispatch("beforeRequest");
  dispatch("afterSwap");
  dispatch("afterSettle");
  assert.equal(document.activeElement, error);
  dispatch("beforeRequest");
  dispatch("afterRequest", false);
  assert.match(requestError.textContent, /could not confirm/);
  assert.equal(document.activeElement, requestError);
  assert.deepEqual(revealed, [error, requestError]);

  dispatch("beforeRequest");
  document.activeElement = body;
  setSuccess(true);
  dispatch("afterSwap");
  dispatch("afterSettle");
  assert.equal(document.activeElement, name);
  assert.equal(requestError.textContent, "");
});
