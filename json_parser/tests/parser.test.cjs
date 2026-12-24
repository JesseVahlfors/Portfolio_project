const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const path = require("node:path");
const { test } = require("node:test");
const { runInNewContext } = require("node:vm");

const script = readFileSync(path.join(__dirname, "../static/json_parser/js/parser.js"), "utf8");

test("renders a parse error, then clears its styling and status on success", async () => {
  const diagnostic = "Invalid JSON at line 2, column 2. Expected a quoted key or a valid JSON value.";
  const classes = new Set(["demo-output", "hidden"]);
  const output = {
    classList: {
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      toggle: (name, enabled) => enabled ? classes.add(name) : classes.delete(name),
    },
  };
  const status = {};
  const result = {};
  let submit;
  const elements = {
    "json-form": {
      addEventListener(event, listener) {
        assert.equal(event, "submit");
        submit = listener;
      },
    },
    "parse-output": output,
    "parse-status": status,
    "json-file": { files: [] },
    "json-input": { value: "{\n privateKeyword\n}" },
  };
  let response = { status: "error", message: diagnostic };
  runInNewContext(script, {
    document: {
      getElementById: id => elements[id],
      querySelector: selector => selector === "#result code" ? result : null,
      addEventListener() {},
    },
    window: {},
    csrfToken: "synthetic-token",
    FormData,
    fetch: async () => ({ text: async () => JSON.stringify(response) }),
  });
  const event = { preventDefault() {} };

  await submit(event);
  assert.equal(classes.has("hidden"), false);
  assert.equal(classes.has("demo-error"), true);
  assert.equal(status.textContent, diagnostic);
  assert.equal(result.textContent, diagnostic);

  elements["json-input"].value = '{"example":true}';
  response = { status: "success", data: { example: true } };
  await submit(event);
  assert.equal(classes.has("hidden"), false);
  assert.equal(classes.has("demo-error"), false);
  assert.equal(status.textContent, "JSON parsed successfully.");
  assert.equal(result.textContent, JSON.stringify(response.data, null, 2));
});
