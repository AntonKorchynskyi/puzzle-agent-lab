import { sprite } from "./sprites.js";

const $ = (id) => document.getElementById(id);
const arrows = { up: "↑", right: "→", down: "↓", left: "←" };
const arrowKeys = { ArrowUp: "up", ArrowRight: "right", ArrowDown: "down", ArrowLeft: "left" };
const pad = document.querySelectorAll("[data-direction]");
let level, player, won, replaying, solving;
let steps = 0;
let generation = 0;
let pendingMoves = Promise.resolve();
const trail = new Set();

async function json(url, options) {
  const response = await fetch(url, options);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : "The local server could not complete the request.");
  }
  return body;
}

function coordinate(label) {
  const cell = document.createElement("span");
  cell.className = "coordinate";
  cell.textContent = label;
  return cell;
}

function renderBoard() {
  const map = $("map");
  map.replaceChildren(coordinate(""));
  for (let col = 1; col <= 5; col++) map.append(coordinate(col));
  level.rows.forEach((row, r) => {
    map.append(coordinate(r + 1));
    [...row].forEach((tile, c) => {
      const cell = document.createElement("span");
      cell.className = "tile" + ((r + c) % 2 ? " alt" : "");
      const occupied = r === player.row && c === player.col;
      if (tile === "#") cell.classList.add("wall");
      if (occupied) cell.append(sprite("P"));
      else if (tile === "D" || tile === "E" || (tile === "K" && !player.has_key)) cell.append(sprite(tile));
      else if (trail.has(r * 5 + c)) cell.classList.add("trail");
      map.append(cell);
    });
  });
  map.setAttribute("aria-label", level.name + ". Player at row " + (player.row + 1) +
    ", column " + (player.col + 1) + ". Grid rows: " + level.rows.join(", "));
  $("moves").textContent = String(steps).padStart(2, "0");
  $("inventory").textContent = player.has_key ? "Collected" : "Empty";
  pad.forEach(button => { button.disabled = won || replaying; });
}

function reset() {
  if (!level) return;
  generation++;
  pendingMoves = Promise.resolve();
  player = level.start;
  steps = 0;
  won = replaying = false;
  trail.clear();
  $("status").textContent = "Reach the flag to finish.";
  renderBoard();
}

async function step(direction, version) {
  if (generation !== version || won) return;
  const before = player;
  const result = await json(level.moveUrl, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...player, direction }),
  });
  if (generation !== version) return;
  player = result.state;
  won = result.won;
  if (result.moved) {
    steps++;
    if (replaying) trail.add(before.row * 5 + before.col);
  }
  let message = "Row " + (player.row + 1) + ", column " + (player.col + 1) + ".";
  if (!result.moved) message = "That move is blocked.";
  if (!before.has_key && player.has_key) message = "Key collected. The door is unlocked.";
  if (won) message = player.has_key ? "Exit reached with the key." : "Exit reached without the key.";
  $("status").textContent = message;
  renderBoard();
}

function manualMove(direction) {
  if (!level || replaying || won) return;
  $("map").scrollIntoView({ block: "nearest" });
  const version = generation;
  pendingMoves = pendingMoves.then(() => step(direction, version)).catch(error => {
    if (generation === version) $("status").textContent = error.message;
  });
}

async function replay(route) {
  reset();
  $("map").scrollIntoView({ block: "nearest" });
  const version = generation;
  replaying = true;
  renderBoard();
  try {
    for (const direction of route) {
      await new Promise(resolve => setTimeout(resolve, 240));
      if (generation !== version) return;
      await step(direction, version);
    }
  } catch (error) {
    if (generation === version) $("status").textContent = error.message;
  } finally {
    if (generation === version) {
      replaying = false;
      renderBoard();
    }
  }
}

function displayCheck(id, value, good) {
  $(id).textContent = value ? "Yes" : "No";
  $(id).className = good ? "good" : "bad";
}

function addRoute(label, route) {
  if (!route) return;
  const row = document.createElement("div");
  row.className = "route";
  const name = document.createElement("div");
  name.className = "route-name";
  name.textContent = label;
  const actions = document.createElement("div");
  actions.className = "route-actions";
  const moves = document.createElement("span");
  moves.className = "arrows";
  moves.textContent = route.map(direction => arrows[direction]).join(" ");
  moves.setAttribute("aria-label", route.join(", "));
  const button = document.createElement("button");
  button.className = "replay";
  button.textContent = "Replay";
  button.setAttribute("aria-label", "Replay " + label.toLowerCase());
  button.onclick = () => replay(route);
  actions.append(moves, button);
  row.append(name, actions);
  $("routes").append(row);
}

async function solveLevel() {
  solving = true;
  $("verdict").textContent = "Searching every reachable position…";
  try {
    const report = await json(level.solveUrl);
    displayCheck("reachable", report.exit_reachable, report.exit_reachable);
    displayCheck("keyless", report.keyless_exit_reachable, !report.keyless_exit_reachable);
    let verdict = "Every winning route collects the key.";
    if (report.keyless_exit_reachable) verdict = "The door can be bypassed.";
    if (!report.exit_reachable) verdict = "Search exhausted. No winning route exists.";
    $("verdict").textContent = verdict + " " + report.visited_states + " states visited.";
    $("routes").replaceChildren();
    addRoute("Keyless route", report.keyless_route);
    addRoute("Key route", report.key_route);
  } catch (error) {
    // Opening the solution again retries the search.
    solving = false;
    $("verdict").textContent = error.message;
  }
}

$("solution").addEventListener("toggle", () => {
  const open = $("solution").open;
  $("solution-label").textContent = open ? "Hide solution" : "Show solution";
  if (open && !solving) solveLevel();
});

pad.forEach(button => { button.onclick = () => manualMove(button.dataset.direction); });
document.addEventListener("keydown", event => {
  if (!arrowKeys[event.key] || event.altKey || event.ctrlKey || event.metaKey ||
      $("instructions").open || event.target.matches("input")) return;
  event.preventDefault();
  manualMove(arrowKeys[event.key]);
});
$("reset").onclick = reset;
$("help").onclick = () => $("instructions").showModal();
document.querySelectorAll("[data-icon]").forEach(item => item.prepend(sprite(item.dataset.icon)));

function play(approved, intro) {
  const base = "/api/runs/" + encodeURIComponent(approved.run_id);
  $("intro").textContent = intro;
  $("approved").hidden = false;
  $("approved-version").textContent = "Approved " + approved.version;
  $("approved-digest").textContent = "SHA-256 " + approved.sha256;
  $("approved-run").href = "/designer?run=" + approved.run_id;
  document.title = "Approved " + approved.version + " · Puzzle Agent Lab";
  level = { ...approved, name: "Approved " + approved.version, moveUrl: base + "/move", solveUrl: base + "/solve" };
  $("layout").hidden = false;
  $("map").tabIndex = 0;
  reset();
}

function showEmpty(title, text) {
  $("intro").textContent = "Play the mazes the AI designer creates.";
  $("empty-title").textContent = title;
  if (text) $("empty-text").textContent = text;
  $("empty").hidden = false;
}

async function init() {
  const runId = new URLSearchParams(location.search).get("run");
  if (runId) {
    const approved = await json("/api/runs/" + encodeURIComponent(runId) + "/level");
    return play(approved, "Play the draft you approved in this run. Collect the key, pass the door and reach the exit.");
  }
  const { level: latest } = await json("/api/levels/latest");
  if (!latest) return showEmpty("No maze yet");
  play(latest, "Play the latest maze the AI designed and you approved. Collect the key, pass the door and reach the exit.");
}

init().catch(error => showEmpty("No maze to play", error.message));
