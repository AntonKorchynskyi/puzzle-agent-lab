# Puzzle Agent Lab

**Status: Steps 1 through 3 are implemented.** Play the fixtures, follow a designer run, or trace a retrieved rule through a separate reviewer's playtest. Fixture play and the direct scripted demo work offline.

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

## Trace a Step 3 review

Install the updated dependencies using the setup above. Start Docker Desktop and create the lab database once. The container listens on localhost and keeps its data in a named volume.

```powershell
docker run --name puzzle-step3-pg -d -p 127.0.0.1:55432:5432 -e POSTGRES_DB=puzzle -e POSTGRES_PASSWORD=puzzle-local -v puzzle-step3-data:/var/lib/postgresql/data pgvector/pgvector:pg17
```

On later visits, use `docker start puzzle-step3-pg` if the container has stopped. With `OPENAI_KEY` in your local `.env`, ingest the rulebook. Repeating ingestion refreshes changed passages and removes deleted ones. The default embedding model is `text-embedding-3-small`. Set `OPENAI_EMBEDDING_MODEL` and ingest again to use another model. To use an existing local pgvector database, set `LAB_DATABASE_URL` to its PostgreSQL connection URL.

```powershell
.\.venv\Scripts\python -m app.tools.retrieval
```

From the repository root, run each command in its own PowerShell window.

```powershell
.\.venv\Scripts\python -m uvicorn app.tools.mcp_server:app --port 8012
.\.venv\Scripts\python -m uvicorn app.agents.reviewer:app --port 8013
.\.venv\Scripts\python -m uvicorn app.main:app --port 8011
```

Open the [Step 3 designer](http://127.0.0.1:8011/designer). Choose **Scripted repair demo**, check **Retrieve rules and delegate review**, and start the run. This demo makes a billed query embedding and uses scripted design decisions. Expand **MCP rule search** to see the passage IDs, sources, and text. Follow `v001` from the A2A assignment to the reviewer's MCP call and its returned artifact. The task ID connects the result to the designer's revision. Compare the digest with the submitted draft. Repeat with **Live OpenAI designer** for generated drafts and a reviewer note. Reopening a run's URL restores its designer and review options.

![The reviewed demo's timeline. The MCP rule search lists door-01 first, and the v001 assignment, A2A artifact, and revise decision share one task ID and SHA-256 digest.](docs/images/review-trace.png)

If the reviewer, the MCP server, or the rule search is unavailable, or a frozen draft no longer matches its digest, the run stops with the reason under **Run failed**. No report is saved for that draft. The three services default to ports 8011 through 8013. To run them elsewhere, set `LAB_MCP_URL` (for example `http://127.0.0.1:8012/mcp`) and `LAB_REVIEWER_URL` in the environment of every service window.

Read [the A2A reviewer](app/agents/reviewer.py) alongside [the MCP tool server](app/tools/mcp_server.py). The reviewer delegates the proof to the deterministic Python solver. Its live model can explain the evidence. Python decides the verdict. The local reviewer keeps its A2A tasks in memory for this step. Completed evidence is saved in the run workspace.

### Run the checks

The unit tests use Python's standard library. Run them from the repository root.

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

Offline tests also drive the scripted designer through the real A2A reviewer and MCP server in process. To include the PostgreSQL and end-to-end protocol checks, start and ingest the services above, then set the following variables in the test terminal before running the same suite. The protocol check makes one billed embedding request. It exercises both draft versions and a rejected digest.

```powershell
$env:PUZZLE_TEST_DATABASE_URL = 'postgresql://postgres:puzzle-local@127.0.0.1:55432/puzzle'
$env:PUZZLE_TEST_SERVICE_URL = 'http://127.0.0.1:8011'
```

For the browser checks, leave the app running and open another PowerShell window. These commands use the installed Microsoft Edge browser.

```powershell
.\.venv\Scripts\python -m pip install playwright==1.65.2
$env:BROWSER_CHANNEL = 'msedge'
.\.venv\Scripts\python -m unittest discover -s tests/browser -v
```

The browser checks target port 8000 by default. To include the reviewed trace, point them at the Step 3 app with its services running. This makes one billed embedding request.

```powershell
$env:LAB_URL = 'http://127.0.0.1:8011'
$env:LAB_REVIEW_SERVICES = '1'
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

The backend reads `OPENAI_KEY` explicitly for live model calls and rule embeddings.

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
