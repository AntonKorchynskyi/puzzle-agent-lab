# Puzzle Agent Lab

**Status: Steps 1 and 2 are implemented.** Play the fixtures or watch the designer submit, test, and revise a maze. Fixture play and the scripted designer work offline.

## Play Step 1

From the repository root in PowerShell, create a virtual environment, install the runtime dependencies, and start FastAPI. These commands were checked with Python 3.14 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app
```

Open [the local workbench](http://127.0.0.1:8000). Choose **Door bypass**, click **Solve puzzle**, then replay the **keyless route**. Press **Reset** and try the same eight moves yourself: → ↓ ↓ → → ↑ ↑ →. Now choose **Key required**. The wall at row 5, column 3 blocks the crossing, but ↑ ↑ → ↓ ↓ → → → still wins with the key. In **Unreachable exit**, the search visits 20 states and finds no winning route.

![The solver's keyless route crossing the bottom row, with the player at the exit after eight moves and the inventory still empty.](docs/images/workbench.png)

Read [the movement rules](app/game/rules.py) first, then [the breadth-first solver](app/game/solver.py). The manual controls and replay both use the same move endpoint. The solver calls that same Python movement function and remembers whether each visited position was reached with the key.

## Watch the Step 2 designer

Open **Level designer** from the workbench. Leave **Scripted repair demo** selected and click **Start run**. Expand the first local solver call to see the keyless route through (5,3). Compare the draft rows and the two SHA-256 digests. The second draft seals the crossing and earns **Tested candidate**.

For a live run, add `OPENAI_KEY` to a local `.env` in the repository root. Optionally set `OPENAI_CHAT_MODEL` (default `gpt-4.1-mini`). Select **Live OpenAI designer**, enter your request, and start the run. Each live run makes billed model calls. Configuration is read when the run starts. To use a second port alongside the original workbench, run:

```powershell
.\.venv\Scripts\python -m uvicorn app.main:app --port 8001
```

Open [the designer on port 8001](http://127.0.0.1:8001/designer). The timeline updates while the agent works. Its URL reopens the saved evidence. Under `workspaces/<run_id>/`, read `plan.md`, the numbered JSON files in `drafts/` and `reports/`, and the ordered `events.jsonl`. Both the workspace directory and `.env` are Git-ignored. Let the server finish an active run before stopping it.

Read [the designer loop](app/agents/designer.py) first. The scripted chat model supplies repeatable tool choices to the same Deep Agents loop as the OpenAI client. The [workspace code](app/workflow/workspace.py) freezes the actual bytes, runs the solver against them, and enforces the two-revision limit.

### Run the checks

The unit tests use Python's standard library. Run them from the repository root.

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

For the browser checks, leave the app running and open another PowerShell window. These commands use the installed Microsoft Edge browser.

```powershell
.\.venv\Scripts\python -m pip install playwright==1.65.2
$env:BROWSER_CHANNEL = 'msedge'
.\.venv\Scripts\python -m unittest discover -s tests/browser -v
```

## Where the project is headed

“Make a maze where I must collect the key before reaching the exit.”

Puzzle Agent Lab will turn that request into a playable 5×5 puzzle. The interesting part is what happens when the designer gets it almost right. In the example below, the door works and the key opens it, but a player can walk around the door along the bottom row. A separate reviewer plays the level with a Python solver and sends back the eight moves that prove it. The designer changes one square. You get to play the tested version after you approve it.

### What you'll see in later steps

| On screen | What to look for in the example |
| --- | --- |
| Request and plan | Submit the sentence above. Open the designer's plan and the game rule it retrieved about collecting the key. |
| Run timeline | Select draft `v001` and replay the reviewer's bypass (→ ↓ ↓ → → ↑ ↑ →). Compare it with `v002`, where a wall closes the gap. |
| Review | Inspect the new grid and both solver checks. Approve, request changes with a note, or reject. You can close the app during this pause and resume the same run. |
| Play | Move one square at a time, collect the key, walk through the door, and reach the exit. The play view identifies the version you approved. |

## Where it runs

The browser talks to FastAPI on your computer. The designer, reviewer, solver, rule search, PostgreSQL database, draft files, and timeline all run or live locally. Docker Compose will bring up the services together. During an AI run, prompts and tool results included in model calls go to OpenAI, as do texts sent for embeddings. Embeddings let the lab find a relevant rule even when the request uses different words.

The backend reads `OPENAI_KEY` explicitly for live model calls. Rule embeddings arrive in Step 3.

## Five-step roadmap

| Step | What you'll be able to try |
| --- | --- |
| 1. Play and solve | Play three hand-written fixtures. Replay a winning route, inspect an unreachable exit, and follow a route that wins without the key. |
| 2. Watch the designer | Follow a Deep Agents designer from plan to draft, local solver call, result, and next action. Read the files it leaves in the run workspace. |
| 3. Follow a review | Trace a retrieved rule, an A2A assignment to a separate reviewer, and its MCP solver call back to the same draft. |
| 4. Decide what ships | Resume a paused LangGraph run, make a review decision, and play the exact approved draft. See what happens when the two revisions run out. |
| 5. Run the whole lab | Start the local stack with Compose and inspect draft history, timings, token usage, and estimated cost from one timeline. |

The planned full-stack command in Step 5 is `docker compose up --build`. It awaits implementation and verification.

Read the [architecture walkthrough](docs/architecture.md) to follow the bottom-row bypass from request to publication. Use the [five-step build plan](docs/build-plan.md) for the files, demos, and acceptance checks for each step.
