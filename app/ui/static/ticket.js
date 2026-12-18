(() => {
  const ui = window.sfs;
  const ticketId = JSON.parse(document.getElementById("ticket-id").textContent);
  const reply = document.getElementById("reply-body");
  const send = document.getElementById("send-reply");
  const form = document.getElementById("reply-form");
  const closeButton = document.getElementById("close-ticket");
  const postStatus = document.getElementById("post-status");
  const error = document.getElementById("ticket-error");
  const workspace = document.getElementById("ticket-workspace");
  let ticket = null;
  let posting = false;
  let closing = false;
  let replyVersion = 0;
  let requestId = 0;
  const setText = (id, value) => {
    document.getElementById(id).textContent = value;
  };

  function updateComposer() {
    reply.style.height = "auto";
    reply.style.height = `${Math.min(240, Math.max(54, reply.scrollHeight))}px`;
    send.disabled = posting || closing || !reply.value.trim();
    closeButton.disabled = posting || closing;
  }
  reply.addEventListener("input", () => {
    replyVersion += 1;
    updateComposer();
  });
  function showSnapshot(context, latestSnapshot) {
    const body = document.getElementById("snapshot-body");
    const notice = document.getElementById("snapshot-notice");
    body.replaceChildren();
    notice.hidden = true;
    const original = context && !context.snapshot_missing && context.snapshot;
    const snapshot = original || latestSnapshot;
    if (!snapshot) {
      setText(
        "snapshot-asof",
        "No account snapshot was available when this ticket was created.",
      );
      return;
    }
    setText(
      "snapshot-asof",
      `${original ? "At ticket creation" : "Latest account data"} · ${snapshot.updated_at ? ui.date(snapshot.updated_at, true) : "Date unknown"}`,
    );
    const notices = original
      ? []
      : [
          "Added after ticket creation. The original copilot did not have this account snapshot.",
        ];
    const current =
      snapshot.spend_is_current === true &&
      /^\d{4}-(0[1-9]|1[0-2])$/.test(snapshot.period_key || "");
    const entries = [
      ["Subscription", snapshot.subscription_status || "Not recorded"],
      ["Billing", snapshot.billing_status || "Not recorded"],
      ["Included credits", snapshot.included_credits ?? "Not recorded"],
      [
        current ? `Spend (${snapshot.period_key})` : "Period spend",
        current ? snapshot.spent_credits : "Not recorded",
      ],
      [
        "Pay as you go",
        snapshot.pay_as_you_go_enabled === true
          ? "On"
          : snapshot.pay_as_you_go_enabled === false
            ? "Off"
            : "Not recorded",
      ],
      [
        "Period ends",
        snapshot.current_period_end
          ? ui.date(snapshot.current_period_end)
          : "Not recorded",
      ],
      [
        "Cancels at period end",
        snapshot.cancel_at_period_end === true
          ? "Yes"
          : snapshot.cancel_at_period_end === false
            ? "No"
            : "Not recorded",
      ],
    ];
    for (const [label, value] of entries) {
      const row = ui.element("div", "fact-row");
      row.append(
        ui.element("dt", "", label),
        ui.element("dd", "", String(value ?? "Not recorded")),
      );
      body.append(row);
    }
    if (!current) {
      notices.push(
        `Spend was not recorded for ${original ? "the ticket's" : "the"} current period. Last recorded: ${snapshot.spent_credits ?? "unknown"} credits${snapshot.period_key ? ` in ${snapshot.period_key}` : ", period unknown"}.`,
      );
    }
    if (notices.length) {
      notice.textContent = notices.join(" ");
      notice.hidden = false;
    }
  }
  function showArticles(titles) {
    const list = document.getElementById("article-list");
    list.replaceChildren();
    const names = Array.isArray(titles) ? titles : [];
    if (!names.length)
      list.append(ui.element("li", "", "No help articles retrieved."));
    for (const title of names) {
      const row = ui.element("li");
      row.append(ui.icon("book"), ui.element("span", "", title));
      list.append(row);
    }
  }
  function showBillingEvidence(context) {
    const panel = document.getElementById("billing-evidence");
    const periods = document.getElementById("billing-periods");
    const review = document.getElementById("billing-review");
    const evidence = context.billing_evidence;
    const checks = context.billing_review || [];
    panel.hidden = !evidence && !checks.length;
    periods.replaceChildren();
    review.replaceChildren();
    setText(
      "billing-asof",
      evidence?.status === "available"
        ? `At ticket creation · ${ui.date(evidence.as_of, true)}`
        : "Billing evidence was unavailable at ticket creation.",
    );
    const money = new Intl.NumberFormat("en-US", {
      style: "currency",
      currency: "USD",
    });
    const statuses = {
      none: "No charge recorded",
      outstanding: "Outstanding",
      in_progress: "Collection in progress",
      collected: "Collected",
    };
    for (const period of evidence?.periods || []) {
      const row = ui.element("div", "fact-row");
      row.append(
        ui.element("dt", "", period.period_key),
        ui.element(
          "dd",
          "",
          `${period.overage_credits.toLocaleString()} pay-as-you-go credits · ${money.format(period.accrued_cents / 100)} accrued · ${money.format(period.collected_cents / 100)} collected · ${statuses[period.collection_status]}`,
        ),
      );
      periods.append(row);
    }
    for (const check of checks) review.append(ui.element("li", "", check));
  }
  function showGraph(progress) {
    const steps = document.getElementById("graph-steps");
    steps.replaceChildren();
    const label = document.getElementById("graph-label");
    label.textContent = progress.label || "Pending";
    label.dataset.state = progress.state || "pending";
    for (const step of progress.steps || []) {
      const row = ui.element("li", "graph-step");
      row.dataset.state = step.status;
      row.append(ui.element("span", "", step.label));
      if (step.detail)
        row.append(ui.element("p", "graph-step-detail", step.detail));
      steps.append(row);
    }
    setText(
      "langsmith",
      progress.langsmith_run_id ? `Trace ${progress.langsmith_run_id}` : "",
    );
  }
  function renderThread(messages) {
    const list = document.getElementById("thread");
    list.replaceChildren();
    const items = Array.isArray(messages) ? messages : [];
    document.getElementById("thread-empty").hidden = items.length > 0;
    for (const message of items) {
      const staff = message.author_type === "staff";
      const author = staff
        ? "Support team"
        : message.author_type === "system"
          ? "System"
          : ticket.user_email || "StudyForge user";
      const row = ui.element("li", "message");
      row.dataset.author = message.author_type;
      const content = ui.element("div", "message-content");
      const heading = ui.element("div", "message-heading");
      const time = ui.element("time", "", ui.relative(message.created_at));
      if (message.created_at) time.dateTime = message.created_at;
      time.title = ui.date(message.created_at, true);
      heading.append(ui.element("strong", "", author), time);
      content.append(
        heading,
        ui.element("p", "message-body", message.body || ""),
      );
      row.append(
        ui.element("span", "avatar", staff ? "SF" : ui.initials(author)),
        content,
      );
      list.append(row);
    }
  }
  function showTriage(triage, filed) {
    const row = document.getElementById("detail-triage-row");
    const value = document.getElementById("detail-triage");
    value.replaceChildren();
    row.hidden = !triage || !triage.category;
    if (row.hidden) return;
    const label =
      triage.category === filed
        ? `Agrees · ${triage.confidence} confidence`
        : `Looks like ${ui.category(triage.category)} · ${triage.confidence} confidence`;
    value.append(
      ui.element("span", triage.category === filed ? "" : "triage-hint", label),
    );
    if (triage.draft_category && triage.draft_category !== filed)
      value.append(
        ui.element(
          "p",
          "snapshot-asof",
          `Draft written as ${ui.category(triage.draft_category)}.`,
        ),
      );
    if (triage.reason)
      value.append(ui.element("p", "snapshot-asof", triage.reason));
  }
  // Questions in the order staff read them, with the answers worth a look.
  const evaluationQuestions = [
    ["resolved", "Resolved", ["not_resolved", "unclear"]],
    ["correct_category", "Real category", []],
    ["title_quality", "Title", ["inaccurate", "not_neutral"]],
    ["draft_addresses_problem", "Draft fits the problem", ["partly", "no"]],
    [
      "draft_problem",
      "Draft problem",
      ["wrong_fact", "promise", "account_data", "off_topic"],
    ],
    ["draft_usage", "Draft used", []],
    ["redundant_request", "Asked for known info", ["yes"]],
    ["billing_amounts_match", "Amounts match evidence", ["mismatch"]],
    ["user_frustration", "User frustrated", ["yes"]],
    ["help_could_answer", "Help could answer", ["yes"]],
  ];
  let evaluating = false;
  function showEvaluation() {
    const panel = document.getElementById("evaluation");
    const list = document.getElementById("evaluation-answers");
    const problem = document.getElementById("evaluation-error");
    const button = document.getElementById("run-evaluation");
    list.replaceChildren();
    problem.hidden = true;
    panel.hidden = ticket.status !== "closed";
    if (panel.hidden) return;
    const evaluation = ticket.evaluation;
    button.textContent = evaluation ? "Evaluate again" : "Evaluate";
    button.disabled = evaluating;
    if (!evaluation) {
      setText("evaluation-asof", "Not evaluated yet.");
      return;
    }
    setText(
      "evaluation-asof",
      `${evaluation.model} · ${evaluation.question_set_version} · ${ui.date(evaluation.created_at, true)}`,
    );
    if (evaluation.status !== "done") {
      problem.textContent = evaluation.error || "Evaluation failed.";
      problem.hidden = false;
      return;
    }
    const answers = evaluation.answers || {};
    for (const [id, title, flagged] of evaluationQuestions) {
      const answer = answers[id];
      if (!answer) continue;
      const item = ui.element("li");
      const row = ui.element("div", "evaluation-answer");
      row.dataset.flag = String(flagged.includes(answer.choice));
      const confidence =
        typeof answer.confidence === "number"
          ? ` · ${Math.round(answer.confidence * 100)}%`
          : "";
      row.append(
        ui.element("span", "", title),
        ui.element(
          "strong",
          "",
          `${answer.choice.replaceAll("_", " ")}${confidence}`,
        ),
      );
      item.append(row);
      for (const span of answer.evidence || [])
        item.append(
          ui.element(
            "p",
            "graph-step-detail",
            `“${span.text}” · ${(span.sources || []).join(", ")}`,
          ),
        );
      list.append(item);
    }
  }
  document
    .getElementById("run-evaluation")
    .addEventListener("click", async () => {
      if (!ticket || evaluating) return;
      const session = ui.sessionVersion;
      const status = document.getElementById("evaluation-status");
      evaluating = true;
      showEvaluation();
      status.textContent = "Evaluating…";
      status.dataset.error = "false";
      try {
        const result = await ui.request(
          "/api/tickets/" + encodeURIComponent(ticketId) + "/evaluate",
          { method: "POST" },
        );
        if (session !== ui.sessionVersion || !ticket) return;
        ticket = { ...ticket, evaluation: result };
        status.textContent = "";
      } catch (err) {
        if (err.name === "AbortError" || session !== ui.sessionVersion) return;
        status.textContent =
          err instanceof Error ? err.message : "Could not evaluate the ticket.";
        status.dataset.error = "true";
      } finally {
        if (session === ui.sessionVersion) {
          evaluating = false;
          if (ticket) showEvaluation();
        }
      }
    });
  function render() {
    const isClosed = ticket.status === "closed";
    document.title = `${ticket.title || "Conversation"} · StudyForge Support`;
    setText("ticket-title", ticket.title || "Conversation");
    setText("ticket-status", isClosed ? "Closed" : "Open");
    document.getElementById("ticket-status").dataset.state = ticket.status;
    setText("ticket-category", ui.category(ticket.category));
    setText("ticket-person", ticket.user_email || "StudyForge user");
    setText(
      "ticket-created",
      ticket.created_at ? `Opened ${ui.relative(ticket.created_at)}` : "",
    );
    setText("detail-category", ui.category(ticket.category));
    showTriage((ticket.staff_context || {}).triage, ticket.category);
    setText(
      "detail-created",
      ticket.created_at ? ui.date(ticket.created_at) : "Not recorded",
    );
    setText("detail-status", isClosed ? "Closed" : "Open");
    setText("composer-recipient", `Reply to ${ticket.user_email || "user"}`);
    const source = document.getElementById("ticket-source");
    source.hidden = true;
    if (ticket.url) {
      try {
        const url = new URL(ticket.url);
        if (["https:", "http:"].includes(url.protocol)) {
          source.href = url.href;
          source.textContent = url.hostname + url.pathname;
          source.hidden = false;
        }
      } catch {
        /* Invalid legacy URLs are not navigation targets. */
      }
    }
    renderThread(ticket.messages);
    const context = ticket.staff_context || {};
    showSnapshot(context, ticket.latest_account_snapshot);
    showBillingEvidence(context);
    showArticles(context.article_titles);
    showGraph(ticket.progress || {});
    showEvaluation();
    const draft = document.getElementById("draft");
    draft.hidden = isClosed || !ticket.suggested_reply;
    setText("draft-copy", ticket.suggested_reply || "");
    closeButton.hidden = isClosed;
    form.hidden = isClosed;
    document.getElementById("reply-hint").hidden = isClosed;
    workspace.hidden = false;
    updateComposer();
  }
  async function load() {
    const id = ++requestId;
    error.hidden = true;
    const refresh = document.getElementById("refresh-ticket");
    refresh.disabled = true;
    refresh.classList.add("is-loading");
    document.getElementById("ticket-loading").hidden = Boolean(ticket);
    try {
      const payload = await ui.request(
        `/api/tickets/${encodeURIComponent(ticketId)}`,
      );
      if (id !== requestId) return;
      ticket = payload;
      render();
    } catch (err) {
      if (id !== requestId || err.name === "AbortError") return;
      error.querySelector("span").textContent =
        err instanceof Error
          ? err.message
          : "Could not load this conversation.";
      error.hidden = false;
    } finally {
      if (id === requestId) {
        refresh.disabled = false;
        refresh.classList.remove("is-loading");
        document.getElementById("ticket-loading").hidden = true;
      }
    }
  }
  document.getElementById("use-draft").addEventListener("click", () => {
    if (
      reply.value.trim() &&
      !window.confirm("Replace your unsent reply with the suggested draft?")
    )
      return;
    reply.value = ticket.suggested_reply || "";
    replyVersion += 1;
    updateComposer();
    reply.focus();
  });
  const details = document.getElementById("toggle-details");
  document.body.dataset.detailsOpen = String(
    !window.matchMedia("(max-width: 1000px)").matches,
  );
  details.setAttribute("aria-expanded", document.body.dataset.detailsOpen);
  details.addEventListener("click", () => {
    const open = document.body.dataset.detailsOpen !== "true";
    document.body.dataset.detailsOpen = String(open);
    details.setAttribute("aria-expanded", String(open));
    if (open && window.matchMedia("(max-width: 1000px)").matches)
      document
        .getElementById("ticket-details")
        .scrollIntoView({ behavior: "smooth", block: "start" });
  });
  document.getElementById("refresh-ticket").addEventListener("click", load);
  document.getElementById("retry-ticket").addEventListener("click", load);
  document.addEventListener("sfs-ready", () => {
    load();
    ui.request("/api/tickets")
      .then((payload) =>
        ui.recent(Array.isArray(payload.items) ? payload.items : [], ticketId),
      )
      .catch((err) => {
        if (err.name !== "AbortError" && ui.me) {
          document
            .getElementById("recent-tickets")
            .replaceChildren(
              ui.element(
                "p",
                "sidebar-placeholder",
                "Recent tickets are unavailable.",
              ),
            );
        }
      });
  });
  document.addEventListener("sfs-signed-out", () => {
    requestId += 1;
    ticket = null;
    posting = false;
    closing = false;
    closeButton.hidden = true;
    reply.value = "";
    replyVersion += 1;
    workspace.hidden = true;
    document.getElementById("thread").replaceChildren();
    document.getElementById("snapshot-body").replaceChildren();
    document.getElementById("detail-triage").replaceChildren();
    document.getElementById("detail-triage-row").hidden = true;
    document.getElementById("article-list").replaceChildren();
    setText("draft-copy", "");
    document.getElementById("graph-steps").replaceChildren();
    document.getElementById("evaluation-answers").replaceChildren();
    document.getElementById("evaluation").hidden = true;
    setText("evaluation-status", "");
    for (const id of [
      "ticket-title",
      "ticket-status",
      "ticket-category",
      "ticket-person",
      "ticket-created",
      "detail-category",
      "detail-created",
      "detail-status",
      "composer-recipient",
      "snapshot-asof",
      "snapshot-notice",
      "graph-label",
      "langsmith",
    ])
      setText(id, "");
    document.getElementById("ticket-source").removeAttribute("href");
    setText("ticket-source", "");
    document.getElementById("draft").hidden = true;
    postStatus.textContent = "";
    error.hidden = true;
    document.title = "Conversation · StudyForge Support";
    updateComposer();
  });
  closeButton.addEventListener("click", async () => {
    if (!ticket || ticket.status === "closed" || posting || closing) return;
    if (
      reply.value.trim() &&
      !window.confirm("Close this ticket with an unsent reply?")
    )
      return;
    const session = ui.sessionVersion;
    closing = true;
    postStatus.textContent = "Closing ticket…";
    postStatus.dataset.error = "false";
    updateComposer();
    try {
      const result = await ui.request(
        "/api/tickets/" + encodeURIComponent(ticketId) + "/close",
        { method: "POST" },
      );
      if (session !== ui.sessionVersion) return;
      ticket = { ...ticket, ...result };
      render();
      postStatus.textContent = "Ticket closed.";
      await load();
    } catch (err) {
      if (err.name === "AbortError" || session !== ui.sessionVersion) return;
      postStatus.textContent =
        err instanceof Error ? err.message : "Could not close the ticket.";
      postStatus.dataset.error = "true";
    } finally {
      if (session === ui.sessionVersion) {
        closing = false;
        updateComposer();
      }
    }
  });
  reply.addEventListener("keydown", (event) => {
    if (
      (event.metaKey || event.ctrlKey) &&
      event.key === "Enter" &&
      !send.disabled
    ) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const body = reply.value.trim();
    if (!body || !ticket || ticket.status === "closed" || posting || closing)
      return;
    const version = replyVersion;
    const session = ui.sessionVersion;
    posting = true;
    postStatus.textContent = "Sending…";
    postStatus.dataset.error = "false";
    updateComposer();
    try {
      const result = await ui.request(
        `/api/tickets/${encodeURIComponent(ticketId)}/messages`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body }),
        },
      );
      if (version === replyVersion) reply.value = "";
      if (
        ticket &&
        !(ticket.messages || []).some((message) => message.id === result.id)
      ) {
        ticket.messages = [
          ...(ticket.messages || []),
          {
            id: result.id,
            author_type: "staff",
            body,
            created_at: new Date().toISOString(),
          },
        ];
        renderThread(ticket.messages);
      }
      postStatus.textContent = "Reply sent.";
    } catch (err) {
      if (err.name === "AbortError" || session !== ui.sessionVersion) return;
      postStatus.textContent =
        err instanceof Error
          ? err.message
          : "Reply could not be sent. Your draft is still here.";
      postStatus.dataset.error = "true";
      await load();
    } finally {
      if (session === ui.sessionVersion) {
        posting = false;
        updateComposer();
      }
    }
  });
})();
