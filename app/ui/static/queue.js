(() => {
  const ui = window.sfs;
  const search = document.getElementById("ticket-search");
  const list = document.getElementById("queue");
  const empty = document.getElementById("queue-empty");
  const loading = document.getElementById("queue-loading");
  const error = document.getElementById("queue-error");
  const refresh = document.getElementById("refresh-queue");
  const tabs = [...document.querySelectorAll("[data-filter]")];
  let tickets = [];
  let filter = "all";
  let requestId = 0;

  function render() {
    const query = search.value.trim().toLowerCase();
    const visible = tickets.filter(
      (item) =>
        (filter === "all" || item.status === filter) &&
        [item.title, item.user_email, ui.category(item.category), item.id].some(
          (value) =>
            String(value || "")
              .toLowerCase()
              .includes(query),
        ),
    );
    list.replaceChildren();
    for (const item of visible) {
      const row = ui.element("a", "ticket-row");
      row.href = `/staff/tickets/${encodeURIComponent(item.id)}`;
      row.dataset.category = item.category;
      const copy = ui.element("div", "ticket-row-copy");
      copy.append(
        ui.element(
          "strong",
          "ticket-row-title",
          item.title || "Untitled ticket",
        ),
      );
      const meta = ui.element("div", "ticket-row-meta");
      meta.append(ui.element("span", "", ui.category(item.category)));
      const triage = item.triage || {};
      if (triage.category && triage.category !== item.category) {
        const hint = ui.element(
          "span",
          "triage-hint",
          `Looks like ${ui.category(triage.category)}`,
        );
        hint.title = `Filed as ${ui.category(item.category)}; triage suggests ${ui.category(triage.category)} (${triage.confidence} confidence)`;
        meta.append(ui.element("span", "meta-divider", "·"), hint);
      }
      meta.append(
        ui.element("span", "meta-divider", "·"),
        ui.element("span", "email", item.user_email || "StudyForge user"),
        ui.element("span", "meta-divider", "·"),
        ui.element("span", "", item.status === "closed" ? "Closed" : "Open"),
      );
      copy.append(meta);
      const end = ui.element("div", "ticket-row-end");
      const progress = item.progress || {};
      end.append(ui.badge(progress.label || "Pending", progress.state));
      const time = ui.element(
        "time",
        "ticket-time",
        ui.relative(item.created_at),
      );
      if (item.created_at) time.dateTime = item.created_at;
      time.title = ui.date(item.created_at, true);
      end.append(time);
      row.append(
        ui.element("span", "avatar", ui.initials(item.user_email)),
        copy,
        end,
        ui.icon("chevron"),
      );
      const li = ui.element("li");
      li.append(row);
      list.append(li);
    }
    for (const state of ["all", "open", "closed"])
      document.getElementById(`count-${state}`).textContent =
        state === "all"
          ? tickets.length
          : tickets.filter((item) => item.status === state).length;
    empty.hidden = visible.length > 0;
    const filtered = Boolean(query) || filter !== "all";
    document.getElementById("empty-title").textContent = filtered
      ? "No matching conversations"
      : "You're all caught up";
    document.getElementById("empty-description").textContent = filtered
      ? "Try another search or a different status."
      : "New support tickets will appear here.";
    document.getElementById("clear-filters").hidden = !filtered;
    document.getElementById("queue-status").textContent =
      `${visible.length} of ${tickets.length} recent tickets`;
    ui.recent(tickets);
  }

  function selectFilter(value, focus = false) {
    filter = value;
    for (const tab of tabs) {
      const selected = tab.dataset.filter === filter;
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected) {
        document
          .getElementById("queue-panel")
          .setAttribute("aria-labelledby", tab.id);
        if (focus) tab.focus();
      }
    }
    render();
  }
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => selectFilter(tab.dataset.filter));
    tab.addEventListener("keydown", (event) => {
      let next;
      if (event.key === "ArrowRight") next = (index + 1) % tabs.length;
      if (event.key === "ArrowLeft")
        next = (index + tabs.length - 1) % tabs.length;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = tabs.length - 1;
      if (next !== undefined) {
        event.preventDefault();
        selectFilter(tabs[next].dataset.filter, true);
      }
    });
  });
  search.addEventListener("input", render);
  document.getElementById("clear-filters").addEventListener("click", () => {
    search.value = "";
    selectFilter("all");
    search.focus();
  });

  async function load() {
    const id = ++requestId;
    error.hidden = true;
    refresh.disabled = true;
    refresh.classList.add("is-loading");
    loading.hidden = tickets.length > 0;
    empty.hidden = true;
    document.getElementById("queue-panel").setAttribute("aria-busy", "true");
    try {
      const payload = await ui.request("/api/tickets");
      if (id !== requestId) return;
      tickets = Array.isArray(payload.items) ? payload.items : [];
      render();
      document.getElementById("refresh-time").textContent =
        `Updated ${new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" }).format(new Date())}`;
    } catch (err) {
      if (id !== requestId || err.name === "AbortError") return;
      error.querySelector("span").textContent =
        err instanceof Error ? err.message : "Could not load tickets.";
      error.hidden = false;
      document.getElementById("queue-status").textContent = tickets.length
        ? "Showing previously loaded tickets"
        : "Tickets could not be loaded";
    } finally {
      if (id === requestId) {
        refresh.disabled = false;
        refresh.classList.remove("is-loading");
        loading.hidden = true;
        document
          .getElementById("queue-panel")
          .setAttribute("aria-busy", "false");
      }
    }
  }
  refresh.addEventListener("click", load);
  document.getElementById("retry-queue").addEventListener("click", load);
  document.addEventListener("sfs-ready", load);
  document.addEventListener("sfs-signed-out", () => {
    requestId += 1;
    tickets = [];
    search.value = "";
    list.replaceChildren();
    error.hidden = true;
    empty.hidden = true;
    loading.hidden = true;
    refresh.disabled = false;
    refresh.classList.remove("is-loading");
    document.getElementById("refresh-time").textContent = "";
  });
})();
