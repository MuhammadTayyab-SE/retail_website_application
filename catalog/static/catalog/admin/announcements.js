(() => {
  "use strict";
  const dialog = document.querySelector(".news-dialog");
  if (!dialog?.showModal) return;
  const title = dialog.querySelector("#news-dialog-title");
  const status = dialog.querySelector(".news-dialog-status");
  const content = dialog.querySelector(".news-dialog-content");
  let editorUrl;
  let trigger;
  let loading;
  let saving = false;

  function showEditor(html) {
    const doc = new DOMParser().parseFromString(html, "text/html");
    const form = doc.querySelector("#homepagenews_form");
    const heading = doc.querySelector("[data-news-editor-title]");
    if (!form || !heading) return false;
    title.textContent = heading.textContent;
    content.replaceChildren(form);
    (form.querySelector('[aria-invalid="true"]') || form.querySelector('[name="text"]'))?.focus();
    return true;
  }

  document.querySelectorAll("[data-announcement-editor]").forEach(link => {
    link.addEventListener("click", async event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      trigger = link;
      editorUrl = link.href;
      loading = new AbortController();
      status.textContent = "Loading announcement…";
      dialog.showModal();
      try {
        const response = await fetch(editorUrl, { signal: loading.signal });
        if (!response.ok || response.redirected || !showEditor(await response.text())) {
          window.location.assign(response.redirected ? response.url : editorUrl);
        } else {
          status.textContent = "";
        }
      } catch (error) {
        if (error.name !== "AbortError") window.location.assign(editorUrl);
      }
    });
  });

  dialog.addEventListener("click", event => {
    if (event.target.closest("[data-close-announcement], [data-cancel-announcement]")) {
      event.preventDefault();
      if (!saving) dialog.close();
    }
  });
  dialog.addEventListener("cancel", event => {
    if (saving) event.preventDefault();
  });
  dialog.addEventListener("close", () => {
    loading?.abort();
    content.replaceChildren();
    status.textContent = "";
    trigger?.focus();
  });
  dialog.addEventListener("submit", async event => {
    event.preventDefault();
    if (saving) return;
    saving = true;
    const payload = new FormData(event.target, event.submitter);
    dialog.setAttribute("aria-busy", "true");
    status.textContent = "Saving announcement…";
    try {
      const response = await fetch(editorUrl, { method: "POST", body: payload });
      if (response.redirected) {
        window.location.assign(response.url);
      } else if (response.ok && showEditor(await response.text())) {
        status.textContent = "Check the highlighted fields.";
      } else {
        status.textContent = "The announcement could not be saved. Try again.";
      }
    } catch {
      status.textContent = "The announcement could not be saved. Check your connection and try again.";
    } finally {
      saving = false;
      dialog.removeAttribute("aria-busy");
    }
  });

  document.querySelectorAll("[data-announcement-status]").forEach(form => {
    form.addEventListener("submit", event => {
      if (form.getAttribute("aria-busy") === "true") {
        event.preventDefault();
        return;
      }
      form.setAttribute("aria-busy", "true");
      form.querySelector("button").disabled = true;
    });
  });
})();
