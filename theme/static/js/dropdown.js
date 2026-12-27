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

const contactSlot = document.getElementById("contact-form-slot");
const contactRequestError = document.getElementById("contact-request-error");
const contactSuccess = document.getElementById("contact-success");

function isContactFragment(xhr) {
  return xhr?.getResponseHeader?.("X-Contact-Fragment") === "true";
}

function scrollToContactFeedback(feedback) {
  // Use the page's scroll padding to keep feedback below the sticky header.
  feedback?.scrollIntoView({ block: "start", behavior: "instant" });
}

document.body.addEventListener("htmx:beforeSwap", (event) => {
  const { target, xhr } = event.detail ?? {};
  if (contactSlot && target === contactSlot) {
    const shouldSwap = isContactFragment(xhr);
    event.detail.shouldSwap = shouldSwap;
    if (shouldSwap) {
      event.detail.isError = false;
    }
  }
});

document.body.addEventListener("htmx:beforeRequest", (event) => {
  if (contactSlot && event.detail?.target === contactSlot) {
    document.querySelectorAll("[data-contact-feedback]").forEach((feedback) => {
      if (feedback.dataset.contactPageTitle) {
        document.title = feedback.dataset.contactPageTitle;
      }
      feedback.remove();
    });
    if (contactRequestError) {
      contactRequestError.textContent = "";
    }
    if (contactSuccess) {
      contactSuccess.textContent = "";
    }
    contactSlot.querySelectorAll('[aria-invalid="true"][aria-describedby]').forEach((field) => {
      document.getElementById(field.getAttribute("aria-describedby"))?.remove();
      field.removeAttribute("aria-invalid");
      field.removeAttribute("aria-describedby");
    });
  }
});

document.body.addEventListener("htmx:afterRequest", (event) => {
  const { target, xhr } = event.detail ?? {};
  if (contactRequestError && contactSlot && target === contactSlot && !isContactFragment(xhr)) {
    contactRequestError.textContent = "The form could not confirm what happened. Please check your connection and try again.";
    contactRequestError.focus({ preventScroll: true });
    scrollToContactFeedback(contactRequestError);
  }
});

document.body.addEventListener("htmx:afterSwap", (event) => {
  if (contactSlot && event.detail?.target === contactSlot) {
    const success = contactSlot.querySelector("template[data-contact-success]");
    if (success) {
      if (document.activeElement === document.body) {
        contactSlot.querySelector("#id_name")?.focus({ preventScroll: Boolean(contactSuccess) });
      }
      if (contactSuccess) {
        contactSuccess.textContent = success.content.textContent;
      }
    } else {
      contactSlot.querySelector("[data-contact-feedback]")?.focus({ preventScroll: true });
    }
    const recaptcha = contactSlot.querySelector(".g-recaptcha");

    if (recaptcha && window.grecaptcha?.render) {
      window.grecaptcha.render(recaptcha, { size: recaptcha.dataset.size });
    }
  }
});

document.body.addEventListener("htmx:afterSettle", (event) => {
  if (contactSlot && event.detail?.target === contactSlot) {
    const feedback = contactSuccess?.textContent
      ? contactSuccess
      : contactSlot.querySelector("[data-contact-feedback]");
    // Let HTMX finish its own scroll handling before revealing the feedback.
    requestAnimationFrame(() => scrollToContactFeedback(feedback));
  }
});
