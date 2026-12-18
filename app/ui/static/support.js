(() => {
  const body = document.body;
  const dialog = document.getElementById("auth-dialog");
  const sidebar = document.getElementById("sidebar");
  const mobile = window.matchMedia("(max-width: 760px)");
  const isMac = /Mac|iPhone|iPad/.test(navigator.platform);
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  const icon = (name) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    for (const [key, value] of Object.entries({
      viewBox: "0 0 24 24",
      fill: "none",
      stroke: "currentColor",
      "stroke-width": "1.7",
      "stroke-linecap": "round",
      "stroke-linejoin": "round",
      class: "icon",
      "aria-hidden": "true",
    }))
      svg.setAttribute(key, value);
    const path = document.createElementNS(svg.namespaceURI, "path");
    path.setAttribute(
      "d",
      name === "book"
        ? "M12 6v15M3 4c4-1 6 0 9 2 3-2 5-3 9-2v15c-4-1-6 0-9 2-3-2-5-3-9-2Z"
        : "M9 5l7 7-7 7",
    );
    svg.append(path);
    return svg;
  };
  const initials = (value) => {
    const name = String(value || "SF").split("@")[0];
    const parts = name.split(/[\s._-]+/).filter(Boolean);
    return (
      parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2)
    ).toUpperCase();
  };
  const date = (value, withTime = false) => {
    const parsed = new Date(value);
    if (!value || !Number.isFinite(parsed.getTime())) return "Unknown date";
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      year: "numeric",
      ...(withTime ? { hour: "numeric", minute: "2-digit" } : {}),
    }).format(parsed);
  };
  const relative = (value) => {
    const parsed = new Date(value);
    if (!value || !Number.isFinite(parsed.getTime())) return "";
    const minutes = Math.max(
      0,
      Math.floor((Date.now() - parsed.getTime()) / 60000),
    );
    if (minutes < 1) return "Just now";
    if (minutes < 60) return `${minutes}m ago`;
    if (minutes < 1440) return `${Math.floor(minutes / 60)}h ago`;
    if (minutes < 10080) return `${Math.floor(minutes / 1440)}d ago`;
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
    }).format(parsed);
  };
  const category = (value) =>
    ({ bug: "Bug", billing: "Billing", how_it_works: "How it works" })[value] ||
    "Support";
  const badge = (label, state) => {
    const node = element("span", "badge", label);
    node.dataset.state = state || "pending";
    return node;
  };
  const openAuth = () => {
    if (!dialog.open) dialog.showModal();
  };
  const sidebarState = (open) => {
    body.dataset.sidebarOpen = String(open);
    sidebar.inert = !open;
    document.querySelector(".app-main").inert = mobile.matches && open;
    document
      .querySelectorAll("[data-toggle-sidebar]")
      .forEach((button) => button.setAttribute("aria-expanded", String(open)));
  };
  sidebarState(!mobile.matches);
  mobile.addEventListener("change", () => sidebarState(!mobile.matches));
  document.querySelectorAll("[data-toggle-sidebar]").forEach((button) =>
    button.addEventListener("click", () => {
      const opening = body.dataset.sidebarOpen !== "true";
      sidebarState(opening);
      if (!opening) document.querySelector(".sidebar-show").focus();
      else if (mobile.matches) document.querySelector(".sidebar-hide").focus();
    }),
  );
  document.getElementById("sidebar-scrim").addEventListener("click", () => {
    sidebarState(false);
    document.querySelector(".sidebar-show").focus();
  });
  document.addEventListener("keydown", (event) => {
    if (
      event.key === "Escape" &&
      !dialog.open &&
      mobile.matches &&
      body.dataset.sidebarOpen === "true"
    ) {
      sidebarState(false);
      document.querySelector(".sidebar-show").focus();
    }
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      const search = document.getElementById("ticket-search");
      if (search && !document.querySelector("[data-protected]").hidden) {
        event.preventDefault();
        search.focus();
      }
    }
  });
  document
    .querySelectorAll("[data-open-auth]")
    .forEach((button) => button.addEventListener("click", openAuth));
  document.getElementById("account-button").addEventListener("click", openAuth);
  document
    .getElementById("close-auth")
    .addEventListener("click", () => dialog.close());
  dialog.addEventListener("click", (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom
    )
      dialog.close();
  });
  if (document.getElementById("search-shortcut"))
    document.getElementById("search-shortcut").textContent = isMac
      ? "⌘ K"
      : "Ctrl K";
  if (document.getElementById("send-shortcut"))
    document.getElementById("send-shortcut").textContent = isMac
      ? "⌘ Enter"
      : "Ctrl Enter";
  window.sfs = {
    element,
    icon,
    initials,
    date,
    relative,
    category,
    badge,
    openAuth,
    me: null,
    sessionVersion: 0,
    // Evaluation questions as the page template embeds them.
    evaluationQuestions() {
      const node = document.getElementById("evaluation-questions");
      return node ? JSON.parse(node.textContent) : [];
    },
    choice: (value) => String(value || "").replaceAll("_", " "),
    percent: (value) =>
      typeof value === "number" ? `${Math.round(value * 100)}%` : "",
    getToken: async () => window.__sfsToken || "",
    setSession(me) {
      this.sessionVersion += 1;
      this.me = me;
      body.dataset.auth = me ? "signed-in" : "signed-out";
      document.querySelectorAll("[data-protected]").forEach((node) => {
        node.hidden = !me;
      });
      document.querySelectorAll("[data-auth-gate]").forEach((node) => {
        node.hidden = Boolean(me);
      });
      document.querySelectorAll("[data-open-auth]").forEach((node) => {
        node.hidden = Boolean(me);
      });
      const gate = document.getElementById("gate-message");
      if (gate)
        gate.textContent =
          "Sign in with your staff account to see tickets, review context, and reply.";
      document.getElementById("account-name").textContent = me
        ? me.email
        : "Your workspace";
      document.getElementById("account-detail").textContent = me
        ? me.is_staff
          ? "Staff account"
          : "StudyForge account"
        : "Sign in to get started";
      document.getElementById("account-avatar").textContent = me
        ? initials(me.email)
        : "SF";
      document.getElementById("signout").hidden = !me;
      document.getElementById("signin-form").hidden = Boolean(me);
      document.getElementById("auth-title").textContent = me
        ? "You're signed in"
        : "Welcome back";
      document.querySelector(".auth-heading > p").textContent = me
        ? "Your support workspace is ready."
        : "Sign in to your support workspace.";
      document
        .getElementById("account-button")
        .setAttribute("aria-label", me ? `Account: ${me.email}` : "Sign in");
      if (me) dialog.close();
      else {
        document
          .getElementById("recent-tickets")
          .replaceChildren(
            element(
              "p",
              "sidebar-placeholder",
              "Your conversations will appear here.",
            ),
          );
        document.getElementById("nav-count").hidden = true;
        document.dispatchEvent(new CustomEvent("sfs-signed-out"));
      }
    },
    async request(url, options = {}) {
      const version = this.sessionVersion;
      const token = await this.getToken();
      if (!token || !this.me) throw new Error("Please sign in to continue.");
      const response = await fetch(url, {
        ...options,
        headers: { ...options.headers, Authorization: `Bearer ${token}` },
      });
      const payload = await response.json().catch(() => ({}));
      if (version !== this.sessionVersion)
        throw new DOMException("Session changed", "AbortError");
      if (!response.ok)
        throw new Error(
          typeof payload.detail === "string"
            ? payload.detail
            : "Something went wrong. Please try again.",
        );
      return payload;
    },
    recent(items, selectedId) {
      const list = document.getElementById("recent-tickets");
      list.replaceChildren();
      if (!items.length)
        list.append(
          element("p", "sidebar-placeholder", "No recent tickets yet."),
        );
      for (const item of items.slice(0, 12)) {
        const link = element(
          "a",
          "recent-ticket",
          item.title || "Untitled ticket",
        );
        link.href = `/staff/tickets/${encodeURIComponent(item.id)}`;
        link.title = item.title || "Untitled ticket";
        if (item.id === selectedId) link.setAttribute("aria-current", "page");
        list.append(link);
      }
      const count = document.getElementById("nav-count");
      count.textContent = items.length;
      count.hidden = false;
      count.title = "Recently loaded tickets";
    },
  };
  document.dispatchEvent(new CustomEvent("sfs-ui-ready"));
})();
