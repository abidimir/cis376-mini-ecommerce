// Small progressive enhancements. Every feature also works without JavaScript
// because the server validates each form again.

document.querySelectorAll("form.needs-validation").forEach((form) => {
  form.addEventListener("submit", (event) => {
    // Client-side validation: show each message next to its field.
    if (!form.checkValidity()) {
      event.preventDefault();
      event.stopPropagation();
      form.classList.add("was-validated");
      const firstInvalid = form.querySelector(":invalid");
      if (firstInvalid) firstInvalid.focus();
      return;
    }
    // Stop a double click from sending the same form twice (FR-ORD-06).
    form.querySelectorAll("button[type=submit], button:not([type])").forEach((button) => {
      button.disabled = true;
    });
  });
});
