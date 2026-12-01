const $ = id => document.getElementById(id);
const demo = $("request").value;
const labels = {
  save_plan: "Plan saved", submit_draft: "Draft submitted", solve_level: "Local solver call",
  revise: "Revise the draft", tested_candidate: "Tested candidate", revision_limit: "Revision limit reached",
  failed: "Run failed", running: "Designer running", tool_error: "Tool needs a correction",
};
let liveRequest = demo;
$("mode").onchange = () => {
  const scripted = $("mode").value === "scripted";
  if (scripted) liveRequest = $("request").value;
  $("request").readOnly = scripted;
  $("request").value = scripted ? demo : liveRequest;
  $("hint").textContent = scripted ? "The demo reproduces the bottom-row bypass and its repair."
    : "The live designer sends this request and tool results to OpenAI.";
};

function appendEvent(event) {
  const item = document.createElement("li");
  const details = document.createElement("details");
  const title = labels[event.action] || event.action;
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
  if (event.reason) text("p", event.reason);
  if (event.rows) {
    text("pre", event.rows.join("\n"), "draft");
    text("pre", "SHA-256 " + event.sha256);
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
    details.open = Boolean(event.plan || event.rows);
    item.append(details);
  }
  $("events").append(item);
}

async function inspect(id) {
  $("start").disabled = true;
  try {
    $("events").replaceChildren();
    for (;;) {
      const response = await fetch("/api/runs/" + encodeURIComponent(id));
      if (!response.ok) throw new Error("Unable to load this run.");
      const data = await response.json();
      $("location").textContent = data.request + " · " + data.mode + " · workspaces/" + data.run_id;
      data.events.slice($("events").childElementCount).forEach(appendEvent);
      $("status").textContent = labels[data.status];
      if (data.status !== "running") break;
      await new Promise(resolve => setTimeout(resolve, 500));
    }
  } finally {
    $("start").disabled = false;
  }
}

$("form").onsubmit = async event => {
  event.preventDefault();
  $("start").disabled = true;
  $("error").textContent = "";
  try {
    const response = await fetch("/api/runs", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({ request: $("request").value, mode: $("mode").value }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the puzzle request.");
    history.replaceState(null, "", "?run=" + data.run_id);
    await inspect(data.run_id);
  } catch (error) {
    $("error").textContent = error.message;
  } finally {
    $("start").disabled = false;
  }
};
const existing = new URLSearchParams(location.search).get("run");
if (existing) inspect(existing).catch(error => { $("error").textContent = error.message; });
