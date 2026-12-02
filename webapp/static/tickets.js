(() => {
  "use strict";
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  document.querySelectorAll("button[data-act]").forEach((b) => {
    b.addEventListener("click", async () => {
      const row = b.closest("tr");
      row.querySelectorAll("button").forEach((x) => (x.disabled = true));
      const r = await fetch(`/api/tickets/${b.dataset.id}/${b.dataset.act}`, {
        method: "POST", headers: { "X-CSRFToken": csrf }, credentials: "same-origin",
      });
      if (r.ok) location.reload();
      else row.querySelectorAll("button").forEach((x) => (x.disabled = false));
    });
  });
})();
