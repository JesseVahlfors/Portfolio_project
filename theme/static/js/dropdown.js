const mobileNavigation = document.getElementById("mobile-navigation");

if (mobileNavigation) {
  const menuToggle = mobileNavigation.querySelector("summary");

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && mobileNavigation.open) {
      const restoreFocus = mobileNavigation.contains(document.activeElement);
      mobileNavigation.open = false;
      if (restoreFocus) {
        menuToggle.focus();
      }
    }
  });

  document.addEventListener("click", (event) => {
    if (!mobileNavigation.contains(event.target) || event.target.closest("nav a")) {
      mobileNavigation.open = false;
    }
  });
}

// Allow HTMX to display contact form error responses (400/500/etc.)
// by swapping the returned form HTML into the contact form container.

document.body.addEventListener("htmx:beforeSwap", (event) => {
  const target = event.detail.target;

  if (target?.id === "contact-form-slot" && event.detail.xhr.status >= 400) {
    event.detail.shouldSwap = true;
    event.detail.isError = false;
  }
});

// Re-render reCAPTCHA after HTMX replaces the contact form.
document.body.addEventListener("htmx:afterSwap", (event) => {
  if (event.detail.target?.id === "contact-form-slot") {
    const recaptcha = event.detail.target.querySelector(".g-recaptcha");

    if (recaptcha && window.grecaptcha) {
      grecaptcha.render(recaptcha);
    }
  }
});
