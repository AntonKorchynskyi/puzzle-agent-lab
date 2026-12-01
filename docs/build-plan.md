# Five steps to a working Puzzle Agent Lab

**Status: Documentation only.** Each step ends with something you can do in the browser. All five use the request “Make a maze where I must collect the key before reaching the exit.” The [architecture walkthrough](architecture.md) gives the exact grids and routes. All commands below are planned until the corresponding step verifies them.

When you say **Build step N**, read `AGENTS.md` and this plan, implement that step, add unit tests, and run its acceptance checks. Update the README with the status and verified commands. At handoff, report what works, how to try it, and which code to read first.

## 1. Play the grid and test what counts as a win

**Learning goal.** See why finding one winning path through the door tells you so little about whether the key is required.

**Scope.** Build a minimal FastAPI page with a fixture picker, movement controls, key indicator, reset, and solver route replay. Validate five rows of five legal tiles and exactly one start, key, door, and exit. Use the same Python move function for manual play and breadth-first search. Record positions and key possession separately. Hand-write `bypass.json` from `v001`, `valid.json` from `v002`, and `unreachable.json` from `v002` by also walling off (3,4) and (4,5).

**Likely files.** `app/main.py`, `app/game/rules.py`, `app/game/solver.py`, `app/web/`, `fixtures/`, `pyproject.toml`, `tests/test_rules.py`, and `tests/test_solver.py`. Read `rules.py` first.

**Prerequisites.** Python and the Step 1 dependencies. The page, tests, and solver must run with `OPENAI_KEY` unset and without a database or model client.

**Try it.** The planned launch command is `python -m uvicorn app.main:app`. Open the local page, choose the bypass fixture, press **Solve**, and replay → ↓ ↓ → → ↑ ↑ →. Reset and play that same route by hand. Switch to the valid fixture and try the route again.

**Acceptance checks**

- [ ] On the bypass fixture, the solver reports a reachable exit and a keyless win. Both the replay and manual route end at the exit with an empty inventory.
- [ ] On the valid fixture, the wall blocks the bottom-row crossing. ↑ ↑ → ↓ ↓ → → → collects the key and wins. The solver reports a reachable exit and no keyless win.
- [ ] On the unreachable fixture, the exit has no accessible neighbor. The report shows an exhausted search, a false reachability result, and no winning route.
- [ ] Unit tests cover malformed grids, bounds, walls, the locked door before and after pickup, revisiting a square with the key, and stable routes on repeated solves. Replaying every returned move through the play rules reproduces its verdict.

## 2. Watch the designer use a tool

**Learning goal.** Follow one model decision into a Python function, then see how its return value affects the next action.

**Scope.** Connect LangChain's OpenAI chat integration to a Deep Agents designer. Enable planning, give it the game rules directly, and scope its file tools to one run workspace. Expose local Python tools to submit a numbered draft and call the Step 1 solver. Save the plan, drafts, and reports. Show the latest tool call, its result, and the next action in the run view. Python enforces an initial draft plus at most two revisions. A passing draft ends here as a tested candidate.

**Likely files.** `app/settings.py`, `app/agents/designer.py`, `app/agents/prompts/designer.md`, `app/workflow/workspace.py`, `app/telemetry.py`, `app/main.py`, `app/web/`, `.gitignore`, and `tests/test_designer.py`. Read `designer.py` first.

**Prerequisites.** Step 1 and an OpenAI API key for a live run. The backend loads a Git-ignored local `.env`, explicitly reads `OPENAI_KEY`, and passes it to the chat client. Set the model with `OPENAI_CHAT_MODEL`. Offline unit tests use a scripted model.

**Try it.** Submit the maze request and expand the first draft's solver call. Read its arguments, report, and the designer's next action alongside the workspace files. Use a scripted run returning `v001` then `v002` to reproduce the bottom-row mistake even if a live model gets it right immediately.

**Acceptance checks**

- [ ] A live run shows the request, plan, immutable draft reference, actual local solver call, evidence, and the resulting next action with one run ID.
- [ ] The scripted run saves two distinct drafts and reports. The second draft closes (5,3). The first remains readable and retains its original digest.
- [ ] Tests cover draft numbering, run isolation, and stopping after the third failing draft. With no API key, fixture play works and the live request form reports the missing setting.

## 3. Retrieve a rule and delegate a playtest

**Learning goal.** Trace how the designer finds a rule, asks another agent for a review, and receives a result produced by a specific tool.

**Scope.** Ingest the local rulebook into PostgreSQL with pgvector. Embed passages and queries through a configurable `OPENAI_EMBEDDING_MODEL` using the explicitly supplied `OPENAI_KEY`. Expose `search_rules` and `solve_level` from a local MCP server. Give the A2A reviewer its own process, prompt, and solver tool. Wire the designer's playtest delegate to the reviewer's A2A skill. Keep the solver implementation from Step 1.

**Likely files.** `rulebook/game.md`, `app/tools/retrieval.py`, `app/tools/mcp_server.py`, `app/agents/reviewer.py`, `app/agents/prompts/reviewer.md`, `app/agents/designer.py`, `app/storage/`, and `tests/test_review_protocols.py`. Read the reviewer's handler alongside `mcp_server.py`.

**Prerequisites.** Step 2, a local PostgreSQL instance with the vector extension, a shared run workspace, and the live embedding/chat credentials. The step documents how to start its services individually and ingest the rules.

**Try it.** Ingest the rulebook, submit the maze request, and inspect `door-01` in the search result. Open the A2A playtest assignment for `v001`, follow it to the reviewer's MCP solver call, then open the artifact received by the designer. The scripted designer can supply `v001` for a repeatable demo through the real local protocols.

**Acceptance checks**

- [ ] Searching with the example request returns the door passage with its source and ID. Re-ingestion preserves one current copy per passage/model and excludes obsolete passages from search.
- [ ] The trace joins the retrieved rule, A2A task ID, MCP call, evidence, and designer response. The draft digest matches at every hop.
- [ ] The reviewer returns the keyless route for `v001` and the passing report for `v002`. A wrong digest or unavailable tool yields a visible error and cannot produce a passing review. Unit and local service integration tests cover the round trip.

## 4. Pause for a person and publish the approved draft

**Learning goal.** See how a long-running workflow remembers exactly where it stopped and which version a person's decision applies to.

**Scope.** Build the outer LangGraph with explicit design, playtest, revise, human review, publish, and terminal branches. Persist checkpoints in PostgreSQL, separate from application decisions and searchable passages. Bind every decision to a run, draft version, and digest. Persist workspace files across restarts and serve the approved bytes in the play view.

**Likely files.** `app/workflow/graph.py`, `app/workflow/publication.py`, `app/storage/`, `app/main.py`, `app/web/`, and `tests/test_review_workflow.py`. Start with the conditional edges in `graph.py`.

**Prerequisites.** Step 3 with durable local database and workspace storage. Use scripted designer responses to force each branch through the real graph.

**Try it.** Run the `v001` bypass and `v002` repair. While `v002` awaits review, record its run ID and digest, restart the app, and reopen that run. Approve and play it. In separate runs use **Request changes** with a note and **Reject**. Force three consecutive failures to see the limit.

**Acceptance checks**

- [ ] Restart restores the pending `v002` interrupt, plan, reports, and revision count. Reopening the run incurs zero new model calls. Approve makes exactly that digest playable.
- [ ] Request changes delivers the note to the designer and uses one remaining revision. The new draft needs its own solver result and approval. Reject ends the run unpublished.
- [ ] A failing initial draft plus two failing revisions ends in `revision_limit`. A passing third draft can be approved. Asking for another change on that draft ends the run unpublished.
- [ ] Tests cover stale decisions, duplicate approval, and a restart between recording a decision and finishing publication. A run produces at most one publication, and play always identifies the version the human approved.

## 5. Start the local lab and read the whole timeline

**Learning goal.** Reconstruct what happened, how long it took, and what the API calls cost from a fresh checkout.

**Scope.** Finish the timeline and middleware across model, embedding, delegation, tool, and graph boundaries. Package the FastAPI app, reviewer, MCP tools, and PostgreSQL/pgvector with Docker Compose. Persist database and workspace data in local volumes. Document configuration, rule ingestion, fixture play, and the live and repeatable demos.

**Likely files.** `Dockerfile`, `compose.yaml`, `app/telemetry.py`, `app/web/`, `tests/test_telemetry.py`, `tests/e2e/`, and `README.md`. Read one run in the timeline, then open `telemetry.py` to see where its events originate.

**Prerequisites.** Step 4, Docker with Compose, and an OpenAI key for live generation and ingestion. Prepare deterministic model responses for a first-pass success and for the `v001` to `v002` repair.

**Try it.** From a fresh checkout, follow the README, starting with the planned `docker compose up --build`. Ingest the rules and run the maze request. Compare a first-pass success to the repeatable repair. Expand a billed call and compare its token counts and rate snapshot to the displayed estimate.

**Acceptance checks**

- [ ] Execute the documented setup, startup, ingestion, play, and demo commands from a fresh checkout. Verify fixture play with no key and a live end-to-end run with a key. Mark commands verified in the README only after they work.
- [ ] Both demo runs show ordered calls, observable results, duration, draft history, solver routes, review decision, and the published version. The repaired run preserves the failing report alongside the passing one.
- [ ] The local trace shows model and embedding usage and estimated cost. Unit tests cover unique-call totals, zero-cost local tools, and incomplete usage or rates. Credentials stay out of the trace.
- [ ] Stop and restart Compose while a run awaits review, retaining volumes. Resume the same run, approve it, and play the approved version. Run the unit, integration, and browser checks against the completed stack.
