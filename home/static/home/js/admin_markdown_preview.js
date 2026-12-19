(function () {
  "use strict";

  function getCsrfToken(form) {
    const input = form
      ? form.querySelector('input[name="csrfmiddlewaretoken"]')
      : null;
    return input ? input.value : "";
  }

  function utf8ByteLength(text) {
    return new TextEncoder().encode(text).length;
  }

  function wirePreviewField(textarea) {
    const fieldName = textarea.dataset.markdownPreviewField;
    const previewUrl = textarea.dataset.markdownPreviewUrl;
    const maxBytes = parseInt(textarea.dataset.markdownMaxBytes || "102400", 10);
    if (!fieldName || !previewUrl) {
      return;
    }

    const form = textarea.closest("form");
    const controls = document.createElement("div");
    controls.className = "markdown-preview-controls";

    const button = document.createElement("button");
    button.type = "button";
    button.className = "button markdown-preview-button";
    button.textContent = "Preview Markdown";

    const status = document.createElement("span");
    status.className = "markdown-preview-status";
    status.setAttribute("role", "status");
    status.setAttribute("aria-live", "polite");

    controls.appendChild(button);
    controls.appendChild(status);
    textarea.insertAdjacentElement("afterend", controls);

    let output = document.querySelector(
      `[data-markdown-preview-output="${CSS.escape(fieldName)}"]`
    );
    if (!output) {
      output = document.createElement("div");
      output.className = "markdown-preview-panel markdown-content";
      output.dataset.markdownPreviewOutput = fieldName;
      controls.insertAdjacentElement("afterend", output);
    }

    button.addEventListener("click", async function () {
      const value = textarea.value || "";
      const byteSize = utf8ByteLength(value);
      if (byteSize > maxBytes) {
        status.textContent = `Markdown exceeds the ${maxBytes.toLocaleString()} UTF-8 byte (100 KiB) limit (${byteSize.toLocaleString()} bytes).`;
        status.classList.add("markdown-preview-error");
        return;
      }

      button.disabled = true;
      status.classList.remove("markdown-preview-error");
      status.textContent = "Rendering preview…";

      try {
        const response = await fetch(previewUrl, {
          method: "POST",
          credentials: "same-origin",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": getCsrfToken(form),
          },
          body: JSON.stringify({ markdown: value }),
        });
        const data = await response.json().catch(function () {
          return {};
        });
        if (!response.ok) {
          status.textContent =
            data.error || `Preview failed (HTTP ${response.status}).`;
          status.classList.add("markdown-preview-error");
          return;
        }
        output.innerHTML =
          data.html || '<p class="markdown-preview-empty">No content yet.</p>';
        const label = document.getElementById(output.dataset.markdownPreviewLabel);
        if (label) {
          label.textContent = "Unsaved Markdown preview";
        }
        status.textContent = "Preview updated (unsaved changes).";
      } catch (_err) {
        status.textContent = "Could not load preview. Please try again.";
        status.classList.add("markdown-preview-error");
      } finally {
        button.disabled = false;
      }
    });
  }

  document.addEventListener("DOMContentLoaded", function () {
    const fields = document.querySelectorAll(
      "textarea[data-markdown-preview-url]"
    );
    fields.forEach(wirePreviewField);
  });
})();
