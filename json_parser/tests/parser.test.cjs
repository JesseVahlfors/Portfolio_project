const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/json_parser/js/parser.js"), "utf8");

function element(initialClasses = []) {
  const classes = new Set(initialClasses);
  const attributes = new Map();
  const listeners = new Map();
  return {
    addEventListener(event, listener) {
      if (!listeners.has(event)) listeners.set(event, []);
      listeners.get(event).push(listener);
    },
    dispatch(event) {
      return Promise.all(listeners.get(event)?.map(listener => listener({ preventDefault() {} })) ?? []);
    },
    getAttribute: name => attributes.get(name),
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: name => attributes.delete(name),
    classList: {
      contains: name => classes.has(name),
      remove: name => classes.delete(name),
      toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
    },
  };
}

function loadParser(fetch) {
  const form = element();
  const output = element(["demo-output", "hidden"]);
  const status = {};
  const result = {};
  const heading = {};
  const paste = { hidden: false };
  const warning = element(["hidden"]);
  const filename = {};
  const clear = element();
  const text = { value: "{\n privateKeyword\n}" };
  const file = {
    ...element(),
    files: [],
    set value(value) {
      assert.equal(value, "");
      this.files = [];
    },
  };
  const elements = {
    "json-form": form,
    "parse-output": output,
    "parse-output-heading": heading,
    "parse-status": status,
    "json-file": file,
    "json-input": text,
    "paste-json": paste,
    "input-warning": warning,
    "file-name-display": filename,
    "clear-button": clear,
    "json-dropdown": element(),
  };
  const documentEvents = element();
  runInNewContext(script, {
    document: {
      getElementById: id => elements[id],
      querySelector: selector => selector === "#result code" ? result : null,
      addEventListener: documentEvents.addEventListener,
    },
    window: {},
    csrfToken: "synthetic-token",
    FormData,
    fetch,
  });
  documentEvents.dispatch("DOMContentLoaded");
  return { form, output, status, result, heading, file, text, paste, warning, filename, clear };
}

for (const reset of ["clear button", "empty picker change"]) {
  test(`hides the paste group on selection and restores it on ${reset}`, async () => {
    const { file, paste, warning, filename, clear } = loadParser();

    file.files = [{ name: "example.json" }];
    await file.dispatch("change");
    // The page puts both the paste label and textarea inside this wrapper.
    assert.equal(paste.hidden, true);
    assert.equal(warning.classList.contains("hidden"), false);
    assert.equal(filename.textContent, "example.json");
    assert.equal(file.getAttribute("aria-describedby"), "file-name-display input-warning");

    if (reset === "clear button") {
      await clear.dispatch("click");
    } else {
      file.files = [];
      await file.dispatch("change");
    }

    assert.equal(file.files.length, 0);
    assert.equal(paste.hidden, false);
    assert.equal(warning.classList.contains("hidden"), true);
    assert.equal(filename.textContent, "No file selected");
    assert.equal(file.getAttribute("aria-describedby"), "file-name-display");
  });
}

function jsonResponse(payload) {
  return { text: async () => JSON.stringify(payload) };
}

test("sends one request while pending and recovers after fetch rejects", async t => {
  const firstRequest = Promise.withResolvers();
  const data = { example: true };
  const fetch = t.mock.fn(() => Promise.resolve(jsonResponse({ status: "success", data })));
  fetch.mock.mockImplementationOnce(() => firstRequest.promise);
  const { form, output, status, result, text } = loadParser(fetch);

  const submission = form.dispatch("submit");
  assert.equal(output.getAttribute("aria-busy"), "true");
  const duplicate = form.dispatch("submit");
  assert.equal(fetch.mock.callCount(), 1);

  firstRequest.reject(new Error("Network unavailable"));
  await Promise.all([submission, duplicate]);
  assert.equal(output.getAttribute("aria-busy"), undefined);
  assert.equal(output.classList.contains("hidden"), false);
  assert.equal(output.classList.contains("demo-error"), true);
  assert.match(status.textContent, /Network unavailable/);
  assert.equal(result.textContent, status.textContent);

  text.value = '{"example":true}';
  await form.dispatch("submit");
  assert.equal(fetch.mock.callCount(), 2);
  assert.equal(output.getAttribute("aria-busy"), undefined);
  assert.equal(output.classList.contains("demo-error"), false);
  assert.equal(status.textContent, "JSON parsed successfully.");
  assert.equal(result.textContent, JSON.stringify(data, null, 2));
});

test("keeps the previous error visible during a delayed retry and replaces it on success", async () => {
  const diagnostic = "Invalid JSON at line 2, column 2. Expected a quoted key or a valid JSON value.";
  let response = { status: "error", message: diagnostic };
  const retryResponse = Promise.withResolvers();
  const { form, output, status, result, heading, text } = loadParser(
    async () => response ? jsonResponse(response) : retryResponse.promise,
  );

  await form.dispatch("submit");
  assert.equal(output.classList.contains("hidden"), false);
  assert.equal(output.classList.contains("demo-error"), true);
  assert.equal(status.textContent, diagnostic);
  assert.equal(result.textContent, diagnostic);

  text.value = '{"example":true}';
  response = null;
  const retry = form.dispatch("submit");
  assert.equal(output.classList.contains("hidden"), false);
  assert.equal(output.classList.contains("demo-error"), true);
  assert.equal(result.textContent, diagnostic);
  assert.equal(output.getAttribute("aria-busy"), "true");
  assert.equal(heading.textContent, "Parsing… Last result");
  assert.equal(status.textContent, "Parsing JSON...");

  const data = { example: true };
  retryResponse.resolve(jsonResponse({ status: "success", data }));
  await retry;
  assert.equal(output.classList.contains("hidden"), false);
  assert.equal(output.classList.contains("demo-error"), false);
  assert.equal(output.getAttribute("aria-busy"), undefined);
  assert.equal(heading.textContent, "Result");
  assert.equal(status.textContent, "JSON parsed successfully.");
  assert.equal(result.textContent, JSON.stringify(data, null, 2));
});
