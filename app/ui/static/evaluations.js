(() => {
  const ui = window.sfs;
  const questions = ui.evaluationQuestions();
  const byId = Object.fromEntries(questions.map((item) => [item.id, item]));
  const body = document.getElementById("evaluations-body");
  const loading = document.getElementById("evaluations-loading");
  const error = document.getElementById("evaluations-error");
  const backfill = document.getElementById("backfill-evaluations");
  const backfillStatus = document.getElementById("backfill-status");
  let items = [];
  let requestId = 0;
  let running = false;

  const done = () => items.filter((item) => item.status === "done");
  function share(questionId, choices) {
    const answered = done().filter((item) => item.answers[questionId]);
    if (!answered.length) return null;
    const hits = answered.filter((item) =>
      choices.includes(item.answers[questionId].choice),
    ).length;
    return { hits, total: answered.length };
  }
  function stat(label, value, detail, flag) {
    const tile = ui.element("div", "eval-stat");
    if (flag) tile.dataset.flag = "true";
    tile.append(
      ui.element("dt", "", label),
      ui.element("dd", "", value),
      ui.element("p", "", detail),
    );
    return tile;
  }
  function rate(label, questionId, choices, describe, flag) {
    const result = share(questionId, choices);
    if (!result) return stat(label, "—", "No answers yet");
    return stat(
      label,
      `${Math.round((result.hits / result.total) * 100)}%`,
      `${result.hits} of ${result.total} ${describe}`,
      flag && result.hits > 0,
    );
  }
  function renderStats() {
    const stats = document.getElementById("eval-stats");
    const failed = items.length - done().length;
    stats.replaceChildren(
      stat(
        "Evaluated",
        String(done().length),
        failed ? `${failed} failed` : "closed tickets",
        failed > 0,
      ),
      rate("Resolved", "resolved", ["resolved"], "tickets"),
      rate(
        "Help covers the subject",
        "help_coverage",
        ["covered"],
        "fully covered",
      ),
      rate(
        "Help gaps",
        "help_coverage",
        ["not_covered", "partly"],
        "not or partly covered",
        true,
      ),
      rate(
        "Asked for known info",
        "redundant_request",
        ["yes"],
        "tickets",
        true,
      ),
      rate("User frustrated", "user_frustration", ["yes"], "tickets", true),
    );
  }
  function renderBreakdown() {
    const list = document.getElementById("eval-breakdown");
    list.replaceChildren();
    for (const question of questions) {
      const counts = new Map(
        question.options.map((option) => [option.name, 0]),
      );
      for (const item of done()) {
        const answer = item.answers[question.id];
        if (answer && counts.has(answer.choice))
          counts.set(answer.choice, counts.get(answer.choice) + 1);
      }
      const total = [...counts.values()].reduce((sum, value) => sum + value, 0);
      const row = ui.element("li", "eval-question");
      const heading = ui.element("div", "eval-question-heading");
      heading.append(
        ui.element("strong", "", question.title),
        ui.element("span", "", `${total} answered`),
      );
      const bar = ui.element("div", "eval-bar");
      const legend = ui.element("p", "eval-legend");
      for (const [name, count] of counts) {
        if (!count) continue;
        const flagged = String(question.flag.includes(name));
        const segment = ui.element("span", "eval-segment");
        segment.style.flexGrow = String(count);
        segment.dataset.flag = flagged;
        segment.title = `${ui.choice(name)}: ${count}`;
        bar.append(segment);
        const key = ui.element(
          "span",
          "eval-key",
          `${ui.choice(name)} ${count}`,
        );
        key.dataset.flag = flagged;
        legend.append(key);
      }
      if (!total) legend.append(ui.element("span", "eval-key", "No answers"));
      row.append(heading, bar, legend);
      row.title = question.instructions;
      list.append(row);
    }
  }
  function renderTickets() {
    const list = document.getElementById("eval-tickets");
    list.replaceChildren();
    document.getElementById("eval-empty").hidden = items.length > 0;
    for (const item of items) {
      const link = ui.element("a", "ticket-row");
      link.href = `/staff/evaluations/${encodeURIComponent(item.ticket_id)}`;
      link.dataset.category = item.category;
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
      const flags = [];
      for (const question of questions) {
        const answer = item.answers[question.id];
        if (answer && question.flag.includes(answer.choice))
          flags.push(`${question.title}: ${ui.choice(answer.choice)}`);
      }
      for (const id of ["resolved", "help_coverage"]) {
        const answer = item.answers[id];
        if (!answer) continue;
        const text = ui.element(
          "span",
          byId[id].flag.includes(answer.choice) ? "triage-hint" : "",
          `${byId[id].title}: ${ui.choice(answer.choice)}`,
        );
        meta.append(ui.element("span", "meta-divider", "·"), text);
      }
      copy.append(meta);
      const end = ui.element("div", "ticket-row-end");
      end.append(
        item.status === "done"
          ? ui.badge(
              flags.length ? `${flags.length} to review` : "No flags",
              flags.length ? "review" : "draft",
            )
          : ui.badge("Failed", "error"),
      );
      const time = ui.element(
        "time",
        "ticket-time",
        ui.relative(item.created_at),
      );
      if (item.created_at) time.dateTime = item.created_at;
      time.title = `Evaluated ${ui.date(item.created_at, true)}`;
      end.append(time);
      if (flags.length) link.title = flags.join("\n");
      link.append(
        ui.element(
          "span",
          "avatar",
          // Test tickets start with a [label]; initials come from the words.
          ui.initials((item.title || "").replace(/^\[[^\]]*\]\s*/, "")),
        ),
        copy,
        end,
        ui.icon("chevron"),
      );
      const row = ui.element("li");
      row.append(link);
      list.append(row);
    }
  }
  async function load() {
    const id = ++requestId;
    error.hidden = true;
    loading.hidden = items.length > 0;
    try {
      const payload = await ui.request("/api/evaluations");
      if (id !== requestId) return;
      items = Array.isArray(payload.items) ? payload.items : [];
      renderStats();
      renderBreakdown();
      renderTickets();
      body.hidden = false;
    } catch (err) {
      if (id !== requestId || err.name === "AbortError") return;
      error.querySelector("span").textContent =
        err instanceof Error ? err.message : "Could not load evaluations.";
      error.hidden = false;
    } finally {
      if (id === requestId) loading.hidden = true;
    }
  }
  backfill.addEventListener("click", async () => {
    if (running) return;
    const session = ui.sessionVersion;
    running = true;
    backfill.disabled = true;
    backfillStatus.dataset.error = "false";
    backfillStatus.textContent = "Evaluating closed tickets without a result…";
    try {
      const result = await ui.request("/api/evaluations/backfill?limit=25", {
        method: "POST",
      });
      if (session !== ui.sessionVersion) return;
      const results = Array.isArray(result.items) ? result.items : [];
      const failed = results.filter((item) => item.status !== "done").length;
      backfillStatus.textContent = results.length
        ? `Evaluated ${results.length} ticket${results.length === 1 ? "" : "s"}${failed ? `, ${failed} failed` : ""}.`
        : "Every closed ticket already has an evaluation.";
      await load();
    } catch (err) {
      if (err.name === "AbortError" || session !== ui.sessionVersion) return;
      backfillStatus.textContent =
        err instanceof Error ? err.message : "Could not evaluate tickets.";
      backfillStatus.dataset.error = "true";
    } finally {
      running = false;
      backfill.disabled = false;
    }
  });
  document
    .getElementById("refresh-evaluations")
    .addEventListener("click", load);
  document.getElementById("retry-evaluations").addEventListener("click", load);
  document.addEventListener("sfs-ready", () => {
    load();
    ui.request("/api/tickets")
      .then((payload) =>
        ui.recent(Array.isArray(payload.items) ? payload.items : []),
      )
      .catch(() => {});
  });
  document.addEventListener("sfs-signed-out", () => {
    requestId += 1;
    items = [];
    body.hidden = true;
    backfillStatus.textContent = "";
    error.hidden = true;
  });
})();
