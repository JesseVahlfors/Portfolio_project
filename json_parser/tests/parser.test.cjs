const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/json_parser/js/parser.js"), "utf8");

test("keeps the previous error visible during a delayed retry and replaces it on success", async () => {
  const diagnostic = "Invalid JSON at line 2, column 2. Expected a quoted key or a valid JSON value.";
  const classes = new Set(["demo-output", "hidden"]);
  const attributes = new Map();
  const output = {
    getAttribute: name => attributes.get(name),
    setAttribute: (name, value) => attributes.set(name, value),
    removeAttribute: name => attributes.delete(name),
    classList: {
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
    },
  };
  const status = {};
  const result = {};
  const heading = {};
  let submit;
  const elements = {
    "json-form": {
      addEventListener(event, listener) {
        assert.equal(event, "submit");
        submit = listener;
      },
    },
    "parse-output": output,
    "parse-output-heading": heading,
    "parse-status": status,
    "json-file": { files: [] },
    "json-input": { value: "{\n privateKeyword\n}" },
  };
  let response = { status: "error", message: diagnostic };
  let releaseRetry;
  const retryResponse = new Promise(resolve => { releaseRetry = resolve; });
  runInNewContext(script, {
    document: {
      getElementById: id => elements[id],
      querySelector: selector => selector === "#result code" ? result : null,
      addEventListener() {},
    },
    window: {},
    csrfToken: "synthetic-token",
    FormData,
    fetch: async () => response ? { text: async () => JSON.stringify(response) } : retryResponse,
  });
  const event = { preventDefault() {} };

  await submit(event);
  assert.equal(classes.has("hidden"), false);
  assert.equal(classes.has("demo-error"), true);
  assert.equal(status.textContent, diagnostic);
  assert.equal(result.textContent, diagnostic);

  elements["json-input"].value = '{"example":true}';
  response = null;
  const retry = submit(event);
  assert.equal(classes.has("hidden"), false);
  assert.equal(classes.has("demo-error"), true);
  assert.equal(result.textContent, diagnostic);
  assert.equal(attributes.get("aria-busy"), "true");
  assert.equal(heading.textContent, "Parsing… Last result");
  assert.equal(status.textContent, "Parsing JSON...");

  const data = { example: true };
  releaseRetry({ text: async () => JSON.stringify({ status: "success", data }) });
  await retry;
  assert.equal(classes.has("hidden"), false);
  assert.equal(classes.has("demo-error"), false);
  assert.equal(attributes.has("aria-busy"), false);
  assert.equal(heading.textContent, "Result");
  assert.equal(status.textContent, "JSON parsed successfully.");
  assert.equal(result.textContent, JSON.stringify(data, null, 2));
});
