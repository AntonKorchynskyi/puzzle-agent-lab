# How a puzzle becomes playable

**Planned architecture.** Follow “Make a maze where I must collect the key before reaching the exit” through the finished lab. Open the [build plan](build-plan.md) to see when each part arrives.

```mermaid
flowchart TD
    UI[Browser] <--> API[FastAPI and LangGraph]
    API <--> DB[(Local PostgreSQL)]
    API --> D[Deep Agents designer]
    D <-->|A2A task and evidence| R[Reviewer service]
    D -->|MCP search_rules| T[MCP tools]
    R -->|MCP solve_level| T
    T -->|Rule vectors| DB
    T --> S[Python solver]
    API <--> W[Run workspace]
    D --> W
    D & R -->|Model calls| O[OpenAI API]
    T -->|Embeddings| O
```

## Follow run `maze-001`

**Request and retrieval.** FastAPI assigns a run ID and creates its workspace. The designer calls `search_rules` with the user's sentence. The tool embeds the query, ranks the local rule passages by cosine distance, and returns text with stable passage IDs. In this example it returns `door-01`, “The player may enter the door only while holding the key.” The designer puts the passage in its prompt alongside the user's stronger requirement that *every* winning route must collect the key. This is retrieval-augmented generation (RAG). The rulebook is ingested ahead of time by splitting the local Markdown into passages and storing each passage, its source, its embedding, and the embedding model together.

**Plan and first draft.** In `plan.md`, the designer proposes putting the key in the northwest, dividing the board with a wall, and putting the door in the middle. It submits five rows. Python validates the grid and freezes the draft as `v001`. Here `P` is the start, `K` the key, `D` the door, `E` the exit, `#` a wall, and `.` floor. Coordinates start at row 1, column 1 in the upper left.

```text
       v001       v002
       12345      12345
row 1  .K#..      .K#..
row 2  ..#.#      ..#.#
row 3  P.D.E      P.D.E
row 4  ..#..      ..#..
row 5  .....      ..#..
```

**Assignment through A2A.** The designer delegates a named playtest task. Its Deep Agents review delegate is a Python adapter that sends an A2A message to the local reviewer's advertised playtest skill. The assignment includes `run_id=maze-001`, `version=v001`, the draft's SHA-256 digest, its five rows, and the requirement to check. The reviewer owns the task and returns its ID. The designer can wait for that task's completed artifact. [A2A tasks, agent cards, and artifacts](https://a2a-protocol.org/latest/topics/key-concepts/)

In the final graph, the design node yields the frozen draft and its assignment. The playtest node executes that delegation and stores the returned artifact for the next node. This gives the timeline one review per attempt and gives the graph a clear place to choose between revision and human review.

**Function call through MCP.** Inside the assignment, the reviewer invokes the MCP tool `solve_level` with that draft reference. The tool server reads the frozen bytes from the shared workspace, verifies the digest, parses the rows, and calls the local Python solver. The reviewer returns the structured solver result as an A2A artifact with its verdict and explanation. The designer's adapter correlates the task ID and draft reference, records the report, and hands the evidence back to the designer. On `v001` the task completed successfully and the *puzzle* failed review. [MCP server tools](https://modelcontextprotocol.io/docs/learn/server-concepts)

| Evidence for this run | `v001` | `v002` |
| --- | --- | --- |
| Exit reachable? | Yes | Yes |
| Exit reachable without the key? | Yes | No |
| Winning route via the key | ↑ ↑ → ↓ ↓ → → → | ↑ ↑ → ↓ ↓ → → → |
| Counterexample without the key | → ↓ ↓ → → ↑ ↑ → | None |
| Python's routing decision | Revise | Await human review |

The counterexample starts at (3,1), crosses the divider at **(5,3)**, and approaches the exit from (3,4). A test that stopped at the first winning route via the key would have accepted this broken draft.

**Revision.** The designer reads the evidence and changes (5,3) from floor to wall. Python freezes `v002` and requests a fresh review. The key route still works. The solver now exhausts all reachable states without finding a keyless win. Python accepts the evidence only when the report matches the pending draft and both checks pass.

**Pause, restart, and publish.** The graph reaches its human review node. It calls `interrupt()` with the run ID, version, digest, and report reference. A PostgreSQL checkpointer persists graph state under `thread_id=maze-001`. After an app restart the browser can reopen the run by ID. FastAPI loads the pending interrupt and displays the same `v002` grid and evidence from durable storage. Submitting **Approve** resumes the same thread with `Command(resume=decision)`. The publication node records a pointer to the approved version and digest. Play reads that immutable draft and verifies the digest. It makes zero model calls. [LangGraph interrupts and resume](https://docs.langchain.com/oss/python/langgraph/interrupts)

**Other decisions.** **Request changes** records a note and routes it back to the designer for a new numbered draft and playtest. **Reject** ends the run unpublished. Python grants two revisions total after `v001`, shared by solver failures and human change requests. A passing `v003` can still be approved. If `v003` needs another change, the graph ends with `revision_limit` and its last evidence. A missing or mismatched report cannot authorize human review or publication.

## What the solver proves

Python supplies one movement function to the play API and the solver. A legal move travels one square up, right, down, or left, stays in bounds, and avoids walls. Stepping on the key picks it up permanently. Holding it permits passage through the door. Entering the exit ends play, including when the player has found a way there without the key.

The solver runs breadth-first search from `(start_row, start_column, False)`. It records a predecessor for each distinct `(row, column, has_key)` state and explores neighbors in the order above. Returning to a square with the key can open a move that was blocked on the first visit. Exit states are terminal. Searching the whole board visits at most 50 distinct states and supplies the evidence for both checks.

| Exit states reached | Exit reachable | Keyless exit reachable | Verdict |
| --- | --- | --- | --- |
| None | False | False | Fail. No winning route exists. |
| At least one with `has_key=False` | True | True | Fail. Reconstruct and return the keyless route. |
| Only with `has_key=True` | True | False | Pass. Return a winning route for replay. |

The report includes the two booleans, routes where they exist, and the number of visited states. For an unreachable exit, an exhausted search is the evidence and there is no route to replay.

Every generated level uses this same puzzle contract. The review screen lists these two automatic checks. If the player also asks for a winding corridor or a particular layout, the screen carries that preference beside the grid for human review. A passing solver result certifies only the two properties in the table.

## What each layer owns

| Layer | Framework capability | Decision in this lab's Python code |
| --- | --- | --- |
| FastAPI and browser | HTTP routes, validation, and a small served page | Submit a request, inspect artifacts and events, handle review, validate play moves. |
| OpenAI and LangChain | Chat and embedding clients, tool schemas, model/tool messages and callbacks | Load local `.env`, explicitly read `OPENAI_KEY`, and pass it to both clients. Choose models through `OPENAI_CHAT_MODEL` and `OPENAI_EMBEDDING_MODEL`. Initialize clients only for AI operations so the pages and scripted demos work without a key. |
| Deep Agents | Tool-calling loop, planning tools, workspace backend, and delegation | Enable planning, root the workspace in this run, freeze submitted drafts, and wire the review delegate to A2A. The designer prompt asks for a plan, cited rules, a grid, and an evidence-based revision. [Deep Agents capabilities](https://docs.langchain.com/oss/python/deepagents/overview) |
| A2A reviewer and MCP server | A2A carries assignments and result artifacts. MCP exposes typed tool calls. | The separate reviewer prompt asks for a solver call and a verdict with witnesses. Its tools read the identified draft. Python runs the checks and validates the evidence before routing. |
| LangGraph | State graph, conditional edges, checkpoints, interrupts, and resume | Define the design, playtest, review, and publish nodes. Gate each revision and decision on the current version and remaining budget. |
| PostgreSQL and pgvector | Transactions, durable records, and vector similarity queries | Keep searchable rules, run history, decisions, and graph state in separate tables. Retrieve only passages embedded with the selected model. Re-embed the rulebook when changing models. [pgvector distance operators](https://github.com/pgvector/pgvector) |
| Middleware and local timeline | LangChain hooks around model/tool calls | Record inputs, observable results, errors, timestamps, elapsed time, and draft IDs. Instrument A2A, MCP, and graph transitions too, so the timeline links a delegation to its solver call and next action. |
| Docker Compose | Local service networking and persistent volumes | Run the app/designer, reviewer, MCP tools, and PostgreSQL together. Persist the database, workspaces, and traces across restarts. OpenAI handles chat and embedding requests. Cloud deployment is outside the five steps. |

The timeline shows the plan, tool arguments, returned evidence, and the action taken. For each billed call, record model, reported input/output tokens and available usage categories, plus the rate snapshot used to estimate cost. Embedding calls contribute input tokens. Sum unique call IDs once across nested events. A local solver call costs zero in API fees. When usage or a rate is missing, label the estimate incomplete. Keep credentials out of events.

## Where the evidence lives

| Store | Contents and use |
| --- | --- |
| `workspaces/maze-001/` | `plan.md`, `drafts/v001.json`, `drafts/v002.json`, `reports/v001.json`, and `reports/v002.json`. Each report names the version and SHA-256 of the exact stored draft bytes. The designer can edit its working files. Only Python can create the numbered artifacts, once per version. |
| Rulebook tables | Passage ID, source, text, embedding, and model. Only these passages participate in rule search. |
| Application tables | Runs, draft references and digests, A2A task IDs, ordered timeline events, human decisions with notes, and the published draft reference. These records answer “what happened to this puzzle?” |
| LangGraph checkpoint tables | State snapshots keyed by thread ID, including the current draft reference, revision count, and pending interrupt. The checkpointer supplies the execution position on restart. |

The review endpoint binds a decision to the pending version and digest and serializes decisions per run. A repeat submission reuses the recorded decision. A stale or conflicting decision is refused. The interrupt node only reads before pausing because LangGraph re-enters that node on resume. A retried resume can pick up a recorded decision, and the publication transaction can create only one publication per run. This keeps double-clicks and restarts from publishing a different draft.

## Proposed source tree

These paths describe the intended implementation. To follow one future run in code, start with the graph, then open the prompt and tool used at the node you're inspecting.

```text
app/
  main.py                 FastAPI routes for runs, review, and the latest approved level
  settings.py             Local environment and model selection
  web/                    Browser page, controls, grid, and timeline
  game/
    rules.py              Grid validation and shared move function
    solver.py             Deterministic search and route reconstruction
  agents/
    designer.py           Deep Agents configuration and review delegate
    reviewer.py           Reviewer agent and A2A service
    prompts/              designer.md and reviewer.md
  tools/
    mcp_server.py         search_rules and solve_level adapters
    retrieval.py          Ingestion and pgvector rule search
  workflow/
    graph.py              Routing, review interrupt, and resume
    workspace.py          Run directories, immutable drafts, reports
    publication.py        Decision checks and publication transaction
  storage/                PostgreSQL queries, migrations, checkpointer setup
  telemetry.py            Local events, usage, and cost estimates
rulebook/                 Authored game rules
fixtures/                 valid.json, unreachable.json, bypass.json for demos and tests
tests/                    Unit, protocol, workflow, and browser checks
workspaces/               Local runtime files, excluded from Git
Dockerfile                Python service image
compose.yaml              Local services, networking, and volumes
```
