const $ = id => document.getElementById(id);
const demo = $("request").value;
const arrows = { up: "↑", right: "→", down: "↓", left: "←" };
const labels = {
  save_plan: "Plan saved", submit_draft: "Draft submitted", solve_level: "Local solver call",
  revise: "Revise the draft", tested_candidate: "Tested candidate", revision_limit: "Revision limit reached",
  running: "Designer running", tool_error: "Tool needs a correction",
  search_rules: "MCP rule search", review_assignment: "A2A playtest assignment",
  review_tool: "Reviewer MCP solver call", review_artifact: "A2A result artifact",
  awaiting_review: "Awaiting your review", decision: "Human decision", published: "Published",
  rejected: "Rejected", stopped: "Run stopped", resumed: "Run resumed",
};
const callLabels = {
  model: "Model call", embedding: "Embedding call", tool: "Tool call", delegation: "A2A delegation", node: "Graph node",
};
const plural = { model: "model calls", embedding: "embedding calls", tool: "tool calls", delegation: "A2A delegations", node: "graph nodes" };
const number = value => value.toLocaleString("en-US");
// Small API costs keep their significant digits: $0.00000028 rather than $0.000000.
const usd = value => "$" + (value >= 0.01 || value === 0 ? value.toFixed(value ? 4 : 2) : value.toFixed(8).replace(/0+$/, ""));

function duration(ms) {
  if (ms === null || ms === undefined) return "";
  return ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(1) + " s";
}

function describeCall(call) {
  const parts = [callLabels[call.kind] + " · " + call.name, duration(call.elapsed_ms)];
  if (call.billed) {
    const usage = call.usage;
    const tokens = !usage ? "usage not reported" : call.kind === "embedding" ? number(usage.input_tokens || 0) + " input tokens"
      : number(usage.input_tokens || 0) + " in / " + number(usage.output_tokens || 0) + " out tokens";
    parts.push(tokens);
    parts.push(call.cost.complete ? usd(call.cost.usd) : "cost unknown (no " + call.cost.missing + ")");
  } else if (call.kind === "model") parts.push("not billed");
  if (call.task_id) parts.push("task " + call.task_id);
  if (call.status === "paused") parts.push("paused for review");
  if (call.error) parts.push("failed (" + call.error + ")");
  if (call.output && call.output.length) parts.push("→ " + [].concat(call.output).join(", "));
  return parts.filter(Boolean).join(" · ");
}

const usageLabels = {
  input_tokens: "Input tokens", cached_input_tokens: "Cached input tokens", output_tokens: "Output tokens",
  reasoning_tokens: "Reasoning tokens",
};

// A billed call expands to its reported usage and the rate snapshot behind its estimate.
function callNode(call, tag) {
  const node = document.createElement(tag);
  node.className = "call";
  if (!call.billed) {
    node.textContent = describeCall(call);
    return node;
  }
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = describeCall(call);
  const facts = document.createElement("dl");
  const add = (term, value) => {
    const row = document.createElement("div");
    const dt = document.createElement("dt");
    const dd = document.createElement("dd");
    dt.textContent = term;
    dd.textContent = value;
    row.append(dt, dd);
    facts.append(row);
  };
  add("Model", call.model);
  for (const [key, value] of Object.entries(call.usage || {})) add(usageLabels[key] || key, number(value));
  const rates = call.cost.rates;
  const rate = value => "$" + (value < 0.1 ? String(value) : value.toFixed(2));
  const prices = !rates ? "" : call.kind === "embedding" ? rate(rates.input) + " input"
    : rate(rates.input) + " input · " + rate(rates.cached_input) + " cached · " + rate(rates.output) + " output";
  add("Rate snapshot", rates ? prices + " per 1M tokens, as of " + rates.as_of : "No rate for this model");
  add("Estimate", call.cost.complete ? usd(call.cost.usd) : "Incomplete, missing " + call.cost.missing);
  details.append(summary, facts);
  node.append(details);
  return node;
}

function showUsage(usage) {
  $("usage").hidden = false;
  $("usage-duration").textContent = duration(usage.duration_ms) || "–";
  $("usage-calls").textContent = Object.entries(usage.calls).map(([kind, count]) => count + " " + (
    count === 1 ? plural[kind].replace(/s$/, "") : plural[kind])).join(" · ") || "None yet";
  $("usage-tokens").textContent = usage.billed_calls
    ? number(usage.input_tokens) + " in / " + number(usage.output_tokens) + " out" : "No billed calls";
  $("usage-cost").textContent = usage.complete ? usd(usage.estimated_usd) : "Incomplete";
  $("usage-rates").textContent = usage.complete
    ? "Rates as of " + usage.rates_as_of
    : usage.incomplete_calls + " billed call" + (usage.incomplete_calls === 1 ? " lacks" : "s lack") +
      " usage or a rate. Known part: " + usd(usage.estimated_usd) + ".";
}

const choices = { approve: "Approved", request_changes: "Changes requested", reject: "Rejected" };
const hints = {
  "scripted:repair": "The demo reproduces the bottom-row bypass and its repair.",
  "scripted:first-pass": "The demo's first draft passes its playtest and waits for your review.",
  "scripted:limit": "Every scripted draft fails its playtest, so the run ends at the revision limit.",
  live: "The live designer sends this request and tool results to OpenAI.",
};
let liveRequest = demo;
let current = null;
let inspection = 0;

$("mode").onchange = () => {
  const scripted = $("mode").value !== "live";
  if (scripted && !$("request").readOnly) liveRequest = $("request").value;
  $("request").readOnly = scripted;
  $("request").value = scripted ? demo : liveRequest;
  $("hint").textContent = hints[$("mode").value];
};

function appendEvent(event) {
  if (event.action === "call") {
    $("events").append(callNode(event, "li"));
    return;
  }
  const item = document.createElement("li");
  const details = document.createElement("details");
  const title = event.action === "decision" ? labels.decision + " · " + choices[event.choice] : labels[event.action] || event.action;
  const version = event.version || event.result?.version || "";
  const summary = document.createElement("summary");
  summary.textContent = [title, version].filter(Boolean).join(" · ");
  details.append(summary);
  function text(tag, value, css) {
    const node = document.createElement(tag);
    node.textContent = value;
    if (css) node.className = css;
    details.append(node);
  }
  if (event.plan) text("p", event.plan);
  if (event.passages) {
    text("p", "Query: " + event.query);
    for (const passage of event.passages) {
      text("strong", passage.id + " · " + passage.source);
      text("p", passage.text);
    }
  }
  if (event.rule_ids) text("p", "Rules: " + event.rule_ids.join(", "));
  if (event.verdict) text("p", "Verdict: " + event.verdict + " · " + event.explanation);
  if (event.model_comment) text("p", "Reviewer note: " + event.model_comment);
  if (event.note) text("p", "Note: " + event.note);
  if (event.reason) text("p", event.reason);
  if (event.rows) text("pre", event.rows.join("\n"), "draft");
  if (event.task_id) text("pre", "A2A task " + event.task_id);
  if (event.sha256) text("pre", "SHA-256 " + event.sha256);
  if (event.calls && event.calls.length) {
    const list = document.createElement("ul");
    list.className = "calls";
    for (const call of event.calls) list.append(callNode(call, "li"));
    details.append(list);
  }
  if (event.result) {
    text("pre", "solve_level(" + JSON.stringify(event.arguments) + ")");
    text("p", event.result.visited_states + " states visited. " +
      (event.result.keyless_exit_reachable ? "Keyless route found." :
        event.result.exit_reachable ? "Every win collects the key." : "Exit unreachable."));
    text("pre", JSON.stringify(event.result, null, 2));
  }
  if (details.childElementCount === 1) item.textContent = summary.textContent;
  else {
    details.open = Boolean(event.plan || event.rows || event.note || ["stopped", "revision_limit"].includes(event.action));
    item.append(details);
  }
  $("events").append(item);
}

function check(id, value, good) {
  $(id).textContent = value ? "Yes" : "No";
  $(id).className = good ? "good" : "bad";
}

function showReview(data) {
  const review = data.review;
  const report = review.report;
  $("review").hidden = false;
  $("review-title").textContent = "Human review · " + review.version;
  $("review-grid").textContent = review.rows.join("\n");
  check("review-reachable", report.exit_reachable, report.exit_reachable);
  check("review-keyless", report.keyless_exit_reachable, !report.keyless_exit_reachable);
  $("review-route").textContent = "Winning route with the key: " + report.key_route.map(d => arrows[d]).join(" ");
  $("review-request").textContent = data.request;
  $("review-digest").textContent = "SHA-256 " + review.sha256;
  $("budget").textContent = {
    0: "No revisions remain. Requesting changes ends the run unpublished.",
    1: "Requesting changes uses the last remaining revision.",
  }[data.revisions_left] ?? "Requesting changes uses one of " + data.revisions_left + " remaining revisions.";
  current = data;
}

function showOutcome(data) {
  const text = {
    published: data.publication && "Published " + data.publication.version + ". Play reads exactly the approved bytes.",
    rejected: "Rejected. The run ended unpublished.",
    revision_limit: "Revision limit reached. " + (data.reason || "") + " The run ended unpublished.",
    stopped: "The run stopped before finishing. Fix the cause shown in the timeline, then resume it.",
  }[data.status];
  $("outcome").hidden = !text;
  $("outcome-text").textContent = text || "";
  $("play").hidden = data.status !== "published";
  $("play").href = "/?run=" + data.run_id;
  $("resume").hidden = data.status !== "stopped";
}

async function inspect(id) {
  const generation = ++inspection;
  $("start").disabled = true;
  $("review").hidden = true;
  $("outcome").hidden = true;
  $("usage").hidden = true;
  try {
    $("events").replaceChildren();
    for (let first = true; generation === inspection; first = false) {
      const response = await fetch("/api/runs/" + encodeURIComponent(id));
      const data = await response.json();
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Unable to load this run.");
      if (generation !== inspection) return;
      if (first) {
        $("mode").value = data.mode === "live" ? "live" : "scripted:" + data.script;
        $("mode").onchange();
        $("request").value = data.request;
        $("reviewed").checked = data.reviewed;
      }
      $("location").textContent = [data.request, data.mode, data.reviewed && "reviewed", "workspaces/" + data.run_id]
        .filter(Boolean).join(" · ");
      data.events.slice($("events").childElementCount).forEach(appendEvent);
      $("status").textContent = labels[data.status] || data.status;
      showUsage(data.usage);
      if (data.status === "awaiting_review") showReview(data);
      showOutcome(data);
      if (data.status !== "running") break;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
  } finally {
    if (generation === inspection) $("start").disabled = false;
  }
}

async function post(url, body) {
  const response = await fetch(url, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "The request was not accepted.");
  return data;
}

$("form").onsubmit = async event => {
  event.preventDefault();
  $("start").disabled = true;
  $("error").textContent = "";
  const [mode, script] = $("mode").value.split(":");
  try {
    const data = await post("/api/runs", {
      request: $("request").value, mode, script: script || "repair", reviewed: $("reviewed").checked,
    });
    history.replaceState(null, "", "?run=" + data.run_id);
    await inspect(data.run_id);
  } catch (error) {
    $("error").textContent = error.message;
  } finally {
    $("start").disabled = false;
  }
};

$("decision").onsubmit = async event => {
  event.preventDefault();
  const buttons = $("decision").querySelectorAll("button");
  buttons.forEach(button => { button.disabled = true; });
  $("decision-error").textContent = "";
  try {
    await post("/api/runs/" + current.run_id + "/decision", {
      version: current.review.version, sha256: current.review.sha256,
      action: event.submitter.value, note: $("note").value,
    });
    $("note").value = "";
    await inspect(current.run_id);
  } catch (error) {
    $("decision-error").textContent = error.message;
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
};

$("resume").onclick = async () => {
  const id = new URLSearchParams(location.search).get("run");
  $("resume").disabled = true;
  try {
    await post("/api/runs/" + encodeURIComponent(id) + "/resume", {});
    await inspect(id);
  } catch (error) {
    $("outcome-text").textContent = error.message;
  } finally {
    $("resume").disabled = false;
  }
};

const existing = new URLSearchParams(location.search).get("run");
if (existing) inspect(existing).catch(error => { $("error").textContent = error.message; });
