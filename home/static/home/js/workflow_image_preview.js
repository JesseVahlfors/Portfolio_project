(function () {
  "use strict";

  const currentImage = document.getElementById("workflow-current-image");
  const fallback = document.getElementById("workflow-current-image-fallback");
  if (currentImage && fallback) {
    function showFallback() {
      currentImage.hidden = true;
      fallback.hidden = false;
    }
    currentImage.addEventListener("error", showFallback);
    if (currentImage.complete && currentImage.naturalWidth === 0) {
      showFallback();
    }
  }

  const input = document.querySelector("[data-workflow-upload]");
  const panel = document.getElementById("workflow-selected-image");
  if (!input || !panel) {
    return;
  }
  const image = panel.querySelector("img");
  let url;

  function clearPreview() {
    if (url) {
      URL.revokeObjectURL(url);
      url = undefined;
    }
    image.removeAttribute("src");
    panel.hidden = true;
  }

  input.addEventListener("change", function () {
    clearPreview();
    const file = input.files[0];
    if (file && ["image/jpeg", "image/png", "image/webp"].includes(file.type)) {
      url = URL.createObjectURL(file);
      image.src = url;
      panel.hidden = false;
    }
  });
  image.addEventListener("error", clearPreview);
  window.addEventListener("pagehide", clearPreview);
})();
