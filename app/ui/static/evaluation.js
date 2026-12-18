(() => {
  const ui = window.sfs;
  const ticketId = JSON.parse(document.getElementById("ticket-id").textContent);
  const questions = ui.evaluationQuestions();
  const cards = document.getElementById("eval-cards");
  const loading = document.getElementById("evaluation-loading");
  const error = document.getElementById("evaluation-error");
  const failed = document.getElementById("evaluation-failed");
  const empty = document.getElementById("evaluation-empty");
  const rerun = document.getElementById("rerun-evaluation");
  const rerunStatus = document.getElementById("rerun-status");
  let ticket = null;
  let requestId = 0;
  let running = false;

  function card(question, answer) {
    const item = ui.element("li", "eval-card");
    const flagged = question.flag.includes(answer.choice);
    item.dataset.flag = String(flagged);
    const heading = ui.element("div", "eval-card-heading");
    const confidence = ui.percent(answer.confidence);
    heading.append(
      ui.element("h2", "", question.title),
      ui.element(
        "strong",
        "eval-choice",
        `${ui.choice(answer.choice)}${confidence ? ` · ${confidence}` : ""}`,
      ),
    );
    item.append(
      heading,
      ui.element("p", "eval-instructions", question.instructions),
    );
    const options = ui.element("dl", "eval-options");
    const probabilities = answer.probabilities || {};
    for (const option of question.options) {
      const value = probabilities[option.name];
      const row = ui.element("div", "eval-option");
      row.dataset.chosen = String(option.name === answer.choice);
      row.title = option.description;
      const meter = ui.element("span", "eval-meter");
      const fill = ui.element("span", "eval-meter-fill");
      fill.style.width = `${Math.round((typeof value === "number" ? value : 0) * 100)}%`;
      meter.append(fill);
      const label = ui.element("dt");
      label.append(
        ui.element("span", "eval-option-name", ui.choice(option.name)),
        ui.element("span", "eval-option-description", option.description),
      );
      const amount = ui.element("dd");
      amount.append(meter, ui.element("span", "", ui.percent(value) || "—"));
      row.append(label, amount);
      options.append(row);
    }
    item.append(options);
    const evidence = Array.isArray(answer.evidence) ? answer.evidence : [];
    if (evidence.length) {
      const quotes = ui.element("ul", "eval-quotes");
      for (const span of evidence) {
        const quote = ui.element("li");
        quote.append(
          ui.element("blockquote", "", span.text),
          ui.element(
            "span",
            "eval-source",
            (span.sources || []).join(", ") +
              (typeof span.score === "number"
                ? ` · ${ui.percent(span.score)} relevant`
                : ""),
          ),
        );
        quotes.append(quote);
      }
      item.append(quotes);
    }
    return item;
  }
  function render() {
    const evaluation = ticket.evaluation;
    document.title = `Evaluation · ${ticket.title || "Ticket"} · StudyForge Support`;
    document.getElementById("evaluation-title").textContent =
      ticket.title || "Untitled ticket";
    const parts = [
      ui.category(ticket.category),
      ticket.status === "closed" ? "Closed" : "Open",
    ];
    if (evaluation)
      parts.push(
        `${evaluation.model} · ${evaluation.question_set_version}`,
        `Evaluated ${ui.date(evaluation.created_at, true)}`,
      );
    if (evaluation?.input_tokens)
      parts.push(`${evaluation.input_tokens.toLocaleString()} input tokens`);
    document.getElementById("evaluation-meta").textContent = parts.join(" · ");
    rerun.hidden = ticket.status !== "closed";
    rerun.disabled = running;
    cards.replaceChildren();
    failed.hidden = true;
    empty.hidden = Boolean(evaluation);
    document.getElementById("evaluation-empty-copy").textContent =
      ticket.status === "closed"
        ? "This ticket has no evaluation for the current question set. Use Evaluate again to run one."
        : "Tickets are evaluated when they close.";
    if (!evaluation) return;
    if (evaluation.status !== "done") {
      failed.textContent = evaluation.error || "Evaluation failed.";
      failed.hidden = false;
      return;
    }
    for (const question of questions) {
      const answer = (evaluation.answers || {})[question.id];
      if (answer) cards.append(card(question, answer));
    }
  }
  async function load() {
    const id = ++requestId;
    error.hidden = true;
    loading.hidden = Boolean(ticket);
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
        err instanceof Error ? err.message : "Could not load this evaluation.";
      error.hidden = false;
    } finally {
      if (id === requestId) loading.hidden = true;
    }
  }
  rerun.addEventListener("click", async () => {
    if (!ticket || running) return;
    const session = ui.sessionVersion;
    running = true;
    rerun.disabled = true;
    rerunStatus.dataset.error = "false";
    rerunStatus.textContent = "Evaluating…";
    try {
      const result = await ui.request(
        `/api/tickets/${encodeURIComponent(ticketId)}/evaluate`,
        { method: "POST" },
      );
      if (session !== ui.sessionVersion || !ticket) return;
      ticket = { ...ticket, evaluation: result };
      rerunStatus.textContent = "";
    } catch (err) {
      if (err.name === "AbortError" || session !== ui.sessionVersion) return;
      rerunStatus.textContent =
        err instanceof Error ? err.message : "Could not evaluate the ticket.";
      rerunStatus.dataset.error = "true";
    } finally {
      running = false;
      if (ticket) render();
    }
  });
  document.getElementById("retry-evaluation").addEventListener("click", load);
  document.addEventListener("sfs-ready", () => {
    load();
    ui.request("/api/tickets")
      .then((payload) =>
        ui.recent(Array.isArray(payload.items) ? payload.items : [], ticketId),
      )
      .catch(() => {});
  });
  document.addEventListener("sfs-signed-out", () => {
    requestId += 1;
    ticket = null;
    cards.replaceChildren();
    failed.hidden = true;
    empty.hidden = true;
    rerun.hidden = true;
    rerunStatus.textContent = "";
    document.getElementById("evaluation-title").textContent =
      "Loading evaluation…";
    document.getElementById("evaluation-meta").textContent = "";
  });
})();
