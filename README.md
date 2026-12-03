# Puzzle Agent Lab

**Status: All five steps are implemented.** Follow a designer run through rule retrieval and a separate reviewer's playtest, then approve, change, or reject the draft. The play page always shows the latest maze you approved. Each run's timeline shows its calls, durations, token usage, and estimated cost. Start everything with Docker Compose, or run the services one by one as each step below describes. The scripted demos work without an OpenAI key.

## Play a maze

From the repository root in PowerShell, create a virtual environment, install the runtime dependencies, and start FastAPI. These commands were checked with Python 3.14 on Windows.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m uvicorn app.main:app
```

Open [the play page](http://127.0.0.1:8000). It only shows mazes that the AI designer made and you approved, so a fresh install shows **No maze yet** with a link to the level designer.

![The play page before any maze is approved: No maze yet, with a button that opens the level designer.](docs/images/play-empty.png)

[Start the lab database](#start-the-lab-database), run a designer demo, approve its draft, and reload the play page. It shows the most recently approved maze with its version and digest. To play a different maze, generate and approve a new one. It replaces the previous maze here. An older approval stays playable through its run's **Play approved level** link.

Move with the arrow keys or the buttons. If you get stuck, open **Show solution** to see the solver's two checks and replay the winning route.

![The repaired v002 after replaying its key route: Exit reachable Yes, Keyless exit reachable No, and the player at the exit with the key after eight moves.](docs/images/workbench.png)

Read [the movement rules](app/game/rules.py) first, then [the breadth-first solver](app/game/solver.py). The manual controls and replay both use the same move endpoint. The solver calls that same Python movement function and remembers whether each visited position was reached with the key. The three hand-written grids in `fixtures/` are a door bypass, its repair, and an unreachable exit. The scripted demos submit them as drafts, and [the solver tests](tests/test_solver.py) check them.

## Start the lab database

Designer runs keep their workflow checkpoints, review decisions, and publications in PostgreSQL. Rule search uses the same database. Start Docker Desktop and create the database container once. It listens on localhost and keeps its data in a named volume.

```powershell
docker run --name puzzle-step3-pg -d -p 127.0.0.1:55432:5432 -e POSTGRES_DB=puzzle -e POSTGRES_PASSWORD=puzzle-local -v puzzle-step3-data:/var/lib/postgresql/data pgvector/pgvector:pg17
```

On later visits, use `docker start puzzle-step3-pg` if the container has stopped. The app creates its tables on first use. To use another PostgreSQL database with the vector extension, set `LAB_DATABASE_URL` to its connection URL. Without a database, the play page and the designer report that PostgreSQL is unavailable.

## Watch the Step 2 designer

Start the app on port 8001 alongside the original workbench, then open [the designer](http://127.0.0.1:8001/designer).

```powershell
.\.venv\Scripts\python -m uvicorn app.main:app --port 8001
```

Leave **Scripted repair demo** selected and click **Start run**. Expand the first local solver call to see the keyless route through (5,3). Compare the draft rows and the two SHA-256 digests. The second draft seals the crossing and waits for your review.

For a live run, add `OPENAI_KEY` to a local `.env` in the repository root. Optionally set `OPENAI_CHAT_MODEL` (default `gpt-4.1-mini`). Select **Live OpenAI designer**, enter your request, and start the run. Each live run makes billed model calls. Configuration is read when the run starts. The timeline updates while the agent works, and its URL reopens the saved evidence. Under `workspaces/<run_id>/`, read `plan.md`, the numbered JSON files in `drafts/` and `reports/`, and the ordered `events.jsonl`. Both the workspace directory and `.env` are Git-ignored.

Read [the designer](app/agents/designer.py) first. Each design round runs the Deep Agents loop until it freezes the next numbered draft. The scripted chat model supplies repeatable tool choices to the same loop as the OpenAI client. The [workspace code](app/workflow/workspace.py) freezes the actual bytes and refuses to change a numbered file once written.

## Trace a Step 3 review

With `OPENAI_KEY` in your local `.env`, ingest the rulebook. Repeating ingestion refreshes changed passages and removes deleted ones. The default embedding model is `text-embedding-3-small`. Set `OPENAI_EMBEDDING_MODEL` and ingest again to use another model.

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

If the reviewer, the MCP server, or the rule search is unavailable, or a frozen draft no longer matches its digest, the run stops with the reason under **Run stopped**. No report is saved for that draft. Fix the cause and click **Resume run** to continue from the last checkpoint. The three services default to ports 8011 through 8013. To run them elsewhere, set `LAB_MCP_URL` (for example `http://127.0.0.1:8012/mcp`) and `LAB_REVIEWER_URL` in the environment of every service window.

Read [the A2A reviewer](app/agents/reviewer.py) alongside [the MCP tool server](app/tools/mcp_server.py). The reviewer delegates the proof to the deterministic Python solver. Its live model can explain the evidence. Python decides the verdict. The local reviewer keeps its A2A tasks in memory. Completed evidence is saved in the run workspace and the `lab.reviews` table.

## Decide what ships in Step 4

Run the scripted repair demo on any of the designer ports above. When `v002` passes its playtest, the run pauses under **Human review**. The panel shows the grid, both solver checks, the winning route, your request, the digest, and how many revisions remain. Note the run ID and digest, stop the app with Ctrl+C, start it again, and reopen the same URL. The run is still waiting on the same `v002`. Reopening it makes no model calls.

![The paused run after a restart. The Human review panel shows v002, both solver checks, the winning route, the digest, and the Approve, Request changes and Reject buttons.](docs/images/human-review.png)

- **Approve** publishes exactly that version and digest. Click **Play approved level** to play it. The play page at `/` also switches to it as the latest approved maze. Both read the stored bytes and check the digest first.
- **Request changes** needs a note. The note goes to the designer, uses one revision, and the new draft needs its own playtest and approval. In the scripted demo, `v003` is the third and last draft, so another change request ends the run with **Revision limit reached**.
- **Reject** ends the run unpublished.

Choose **Scripted revision-limit demo** to watch three failing drafts end the run. A run can publish at most one draft, a repeated decision is reused, and a decision for a draft that is not awaiting review is refused.

Read [the graph](app/workflow/graph.py), starting with `after_playtest` and `after_review`. LangGraph checkpoints the state after every node in the `graph` schema, keyed by run ID. [Decisions and publication](app/workflow/publication.py) live in the `lab` schema, next to the run, draft, and review records. If the app stops between recording a decision and finishing publication, it applies that decision on the next start.

### Run the checks

Run the unit tests from the repository root. Without a database, the workflow tests are skipped.

```powershell
.\.venv\Scripts\python -m unittest discover -s tests -v
```

Offline tests drive design rounds through the real A2A reviewer and MCP server in process. To include the PostgreSQL workflow tests and the end-to-end service check, start the database and the Step 3 services, ingest the rules, then set these variables in the test terminal before running the same suite. The service check makes one billed embedding request. It runs the reviewed repair, approves `v002`, plays its digest, and rejects a wrong digest.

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

The browser checks target port 8000 by default and need the app's database, because they publish scripted runs to play. To include the reviewed trace, point them at the Step 3 app with its services running. This makes one billed embedding request.

```powershell
$env:LAB_URL = 'http://127.0.0.1:8011'
$env:LAB_REVIEW_SERVICES = '1'
```

## Run the whole lab with Docker Compose

Step 5 packages the app and designer, the A2A reviewer, the MCP tools, and PostgreSQL with pgvector. Start Docker Desktop. From a fresh checkout, optionally create a `.env` file in the repository root containing `OPENAI_KEY=` followed by your key. Without a key, the scripted demos work and their approved mazes are playable, while rule search and live runs report the missing setting. Start the stack from the repository root.

```powershell
docker compose up --build -d
```

Open [the lab](http://127.0.0.1:8000). Only the app is published, on localhost port 8000. Set `LAB_PORT` before starting to use another port. With a key, ingest the rulebook once per embedding model.

```powershell
docker compose exec app python -m app.tools.retrieval
```

The database and run workspaces live in the `database` and `workspaces` volumes, so stopping and starting the stack keeps every run. `docker compose down` removes the containers and keeps the volumes. `docker compose down -v` deletes the volumes and every run with them.

### Read the timeline

Each run's timeline lists its events in order. Gray lines are calls: model, embedding, tool, A2A delegation, and graph node. Each shows its duration. Billed calls also show the reported input and output tokens and an estimated cost. The summary above the timeline adds up the duration, calls, tokens, and estimated cost. A call that appears in several places, such as the reviewer's model call inside its A2A artifact, counts once.

![A live reviewed run: 8.3 seconds, 14,450 input and 395 output tokens, an estimated $0.00345, and an expanded model call showing its tokens, rate snapshot and estimate.](docs/images/timeline-usage.png)

Costs use the rate snapshot in [app/rates.json](app/rates.json), currently `gpt-4.1-mini` and `text-embedding-3-small` in USD per million tokens. Scripted model calls are not billed. Local tools cost nothing. A billed call without reported usage, or with a model missing from the rate file, marks the estimate **Incomplete**. Edit the rate file when prices change. The trace records no prompts, headers, or keys. Read [the telemetry code](app/telemetry.py) to see where each record comes from.

Compare the demos in the designer:

- **Scripted first-pass demo**: `v001` passes its playtest and waits for review.
- **Scripted repair demo**: the failing `v001` report and its keyless route stay in the timeline beside the passing `v002`.
- **Live OpenAI designer**: billed model calls show their tokens and cost. Expand a call's line to compare its token counts with the rate snapshot.

### Restart while a run waits for review

Start the scripted repair demo and wait for **Human review · v002**. Stop and start the stack, keeping the volumes, then reload the run's URL. It is still waiting on the same `v002`. Approve it and play it.

```powershell
docker compose stop
docker compose start
```

### Check the running stack

Run the unit and integration tests inside the app container, against the stack's database and services. The service check makes one billed embedding request and needs the ingested rulebook.

```powershell
docker compose exec -e PUZZLE_TEST_DATABASE_URL=postgresql://postgres:puzzle-local@db:5432/puzzle -e PUZZLE_TEST_SERVICE_URL=http://localhost:8000 app python -m unittest discover -s tests
```

Run the end-to-end and browser checks from the host with the setup from [Play a maze](#play-a-maze) and Playwright from the checks above. `LAB_E2E_REVIEWED=1` sends the demos through rule search and the reviewer, and `LAB_E2E_LIVE=1` adds a billed live run. Both need a key.

```powershell
$env:LAB_E2E_URL = 'http://127.0.0.1:8000'
$env:LAB_E2E_REVIEWED = '1'
.\.venv\Scripts\python -m unittest discover -s tests/e2e -v
$env:LAB_URL = 'http://127.0.0.1:8000'
$env:LAB_REVIEW_SERVICES = '1'
$env:BROWSER_CHANNEL = 'msedge'
.\.venv\Scripts\python -m unittest discover -s tests/browser -v
```

## What the lab does

“Make a maze where I must collect the key before reaching the exit.”

Puzzle Agent Lab turns that request into a playable 5×5 puzzle. The interesting part is what happens when the designer gets it almost right. In the example below, the door works and the key opens it, but a player can walk around the door along the bottom row. A separate reviewer plays the level with a Python solver and sends back the eight moves that prove it. The designer changes one square. You get to play the tested version after you approve it.

### What you'll see

| On screen | What to look for in the example |
| --- | --- |
| Request and plan | Submit the sentence above. Open the designer's plan and the game rule it retrieved about collecting the key. |
| Run timeline | Select draft `v001` and replay the reviewer's bypass (→ ↓ ↓ → → ↑ ↑ →). Compare it with `v002`, where a wall closes the gap. |
| Review | Inspect the new grid and both solver checks. Approve, request changes with a note, or reject. You can close the app during this pause and resume the same run. |
| Play | Move one square at a time, collect the key, walk through the door, and reach the exit. The play page shows the latest maze you approved and identifies its version. |

## Where it runs

The browser talks to FastAPI on your computer. The designer, reviewer, solver, rule search, PostgreSQL database, draft files, and timeline all run or live locally. Docker Compose brings up the services together. During an AI run, prompts and tool results included in model calls go to OpenAI, as do texts sent for embeddings. Embeddings let the lab find a relevant rule even when the request uses different words.

The backend reads `OPENAI_KEY` explicitly for live model calls and rule embeddings.

## Five-step roadmap

| Step | What you'll be able to try |
| --- | --- |
| 1. Play and solve | Move through a maze with the same rules the solver uses. Replay the solver's winning route and see why it proves every win needs the key. |
| 2. Watch the designer | Follow a Deep Agents designer from plan to draft, local solver call, result, and next action. Read the files it leaves in the run workspace. |
| 3. Follow a review | Trace a retrieved rule, an A2A assignment to a separate reviewer, and its MCP solver call back to the same draft. |
| 4. Decide what ships | Resume a paused LangGraph run, make a review decision, and play the exact approved draft. See what happens when the two revisions run out. |
| 5. Run the whole lab | Start the local stack with Compose and inspect draft history, timings, token usage, and estimated cost from one timeline. |

The full-stack command is `docker compose up --build -d`. See [Run the whole lab with Docker Compose](#run-the-whole-lab-with-docker-compose).

Read the [architecture walkthrough](docs/architecture.md) to follow the bottom-row bypass from request to publication. Use the [five-step build plan](docs/build-plan.md) for the files, demos, and acceptance checks for each step.
