import { sprite } from "./sprites.js";

const $ = (id) => document.getElementById(id);
const arrows = { up: "↑", right: "→", down: "↓", left: "←" };
const arrowKeys = { ArrowUp: "up", ArrowRight: "right", ArrowDown: "down", ArrowLeft: "left" };
const pad = document.querySelectorAll("[data-direction]");
let fixture, player, won, replaying;
let steps = 0;
let generation = 0;
let fixtureSelection = 0;
let pendingMoves = Promise.resolve();
const trail = new Set();

async function json(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error("The local server could not complete the request.");
  return response.json();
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
  fixture.rows.forEach((row, r) => {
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
  map.setAttribute("aria-label", fixture.name + ". Player at row " + (player.row + 1) +
    ", column " + (player.col + 1) + ". Grid rows: " + fixture.rows.join(", "));
  $("moves").textContent = String(steps).padStart(2, "0");
  $("inventory").textContent = player.has_key ? "Collected" : "Empty";
  pad.forEach(button => { button.disabled = won || replaying; });
}

function reset() {
  if (!fixture) return;
  generation++;
  pendingMoves = Promise.resolve();
  player = fixture.start;
  steps = 0;
  won = replaying = false;
  trail.clear();
  $("status").textContent = "Reach the flag to finish.";
  renderBoard();
}

function choose(level) {
  fixtureSelection++;
  fixture = level;
  $("evidence").hidden = true;
  $("routes").replaceChildren();
  $("solve").disabled = false;
  for (const id of ["reachable", "keyless"]) {
    $(id).textContent = "Unchecked";
    $(id).className = "";
  }
  reset();
}

async function step(direction, version) {
  if (generation !== version || won) return;
  const before = player;
  const result = await json(fixture.moveUrl, {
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
  if (!fixture || replaying || won) return;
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

$("solve").onclick = async () => {
  if (!fixture) return;
  const selection = fixtureSelection;
  $("solve").disabled = true;
  try {
    const report = await json(fixture.solveUrl);
    if (selection !== fixtureSelection) return;
    displayCheck("reachable", report.exit_reachable, report.exit_reachable);
    displayCheck("keyless", report.keyless_exit_reachable, !report.keyless_exit_reachable);
    let verdict = "Every winning route collects the key.";
    if (report.keyless_exit_reachable) verdict = "The door can be bypassed.";
    if (!report.exit_reachable) verdict = "Search exhausted. No winning route exists.";
    $("evidence").hidden = false;
    $("verdict").textContent = verdict + " " + report.visited_states + " states visited.";
    $("routes").replaceChildren();
    addRoute("Keyless route", report.keyless_route);
    addRoute("Key route", report.key_route);
  } catch (error) {
    if (selection === fixtureSelection) $("status").textContent = error.message;
  } finally {
    if (selection === fixtureSelection) $("solve").disabled = false;
  }
};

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

async function playApproved(runId) {
  const base = "/api/runs/" + encodeURIComponent(runId);
  const response = await fetch(base + "/level");
  const level = await response.json();
  if (!response.ok) throw new Error(typeof level.detail === "string" ? level.detail : "This run has no approved level.");
  document.querySelector(".picker").hidden = true;
  $("intro").textContent = "Play the draft you approved. Can you reach the exit without the key?";
  $("approved").hidden = false;
  $("approved-version").textContent = "Approved " + level.version;
  $("approved-digest").textContent = "SHA-256 " + level.sha256;
  $("approved-run").href = "/designer?run=" + level.run_id;
  document.title = "Approved " + level.version + " · Puzzle Agent Lab";
  $("map").tabIndex = 0;
  choose({ ...level, id: level.run_id, name: "Approved " + level.version, moveUrl: base + "/move", solveUrl: base + "/solve" });
}

async function init() {
  const runId = new URLSearchParams(location.search).get("run");
  if (runId) return playApproved(runId);
  const levels = (await json("/api/fixtures")).map(level => ({
    ...level, moveUrl: "/api/fixtures/" + level.id + "/move", solveUrl: "/api/fixtures/" + level.id + "/solve",
  }));
  for (const level of levels) {
    const label = document.createElement("label");
    label.className = "choice";
    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "fixture";
    radio.checked = level === levels[0];
    radio.onchange = () => choose(level);
    // A pointer selection returns keyboard play to the board. Radios keep native arrow navigation.
    label.addEventListener("pointerup", () => setTimeout(() => $("map").focus(), 0));
    const name = document.createElement("span");
    name.textContent = level.name;
    label.append(radio, name);
    $("fixtures").append(label);
  }
  $("map").tabIndex = 0;
  choose(levels[0]);
}

init().catch(error => { $("status").textContent = error.message; });
