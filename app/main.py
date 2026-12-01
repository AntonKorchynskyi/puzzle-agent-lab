import json
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from .game.rules import Direction, Grid, State, move
from .game.solver import Report, solve
from .settings import ROOT, MissingAPIKey, live_model
from .workflow.workspace import Workspace, read_run


WEB = Path(__file__).resolve().parent / "web"
FIXTURES = WEB.parents[1] / "fixtures"
levels = {}
for path in sorted(FIXTURES.glob("*.json")):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    levels[path.stem] = (fixture["name"], Grid(tuple(fixture["rows"])))

app = FastAPI(title="Puzzle Agent Lab")
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


class MoveRequest(BaseModel):
    row: int = Field(ge=0, lt=5, strict=True)
    col: int = Field(ge=0, lt=5, strict=True)
    has_key: StrictBool
    direction: Direction


def get_grid(fixture_id: str) -> Grid:
    if fixture_id not in levels:
        raise HTTPException(404, "Unknown fixture")
    return levels[fixture_id][1]


@app.get("/")
def workbench():
    return FileResponse(WEB / "index.html")


@app.get("/api/fixtures")
def fixtures():
    return [
        {"id": fixture_id, "name": name, "rows": grid.rows, "start": grid.start}
        for fixture_id, (name, grid) in levels.items()
    ]


@app.post("/api/fixtures/{fixture_id}/move")
def play_move(fixture_id: str, request: MoveRequest):
    grid = get_grid(fixture_id)
    state = State(request.row, request.col, request.has_key)
    tile = grid.rows[state.row][state.col]
    if tile == "#" or (tile in "DK" and not state.has_key):
        raise HTTPException(422, "Invalid player state for this tile")
    next_state = move(grid, state, request.direction)
    return {"state": next_state, "moved": next_state != state, "won": grid.at_exit(next_state)}


@app.get("/api/fixtures/{fixture_id}/solve")
def solve_fixture(fixture_id: str) -> Report:
    return solve(get_grid(fixture_id))


class DesignRequest(BaseModel):
    request: str = Field(min_length=1, max_length=4000)
    mode: Literal["live", "scripted"]
    reviewed: bool = False


@app.get("/designer")
def designer_page():
    return FileResponse(WEB / "designer.html")


@app.post("/api/runs", status_code=202)
def start_run(body: DesignRequest, tasks: BackgroundTasks):
    from .agents.designer import run_designer, scripted_model

    if not body.request.strip():
        raise HTTPException(422, "Describe the puzzle you want to design.")
    try:
        model = live_model() if body.mode == "live" else scripted_model(reviewed=body.reviewed, request=body.request.strip())
    except MissingAPIKey as error:
        raise HTTPException(422, str(error)) from error
    run = Workspace(ROOT / "workspaces", body.request.strip(), body.mode, body.reviewed)
    tasks.add_task(run_designer, run, model, reviewed=body.reviewed)
    return {"run_id": run.path.name}


@app.get("/api/runs/{run_id}")
def get_run(run_id: UUID):
    path = ROOT / "workspaces" / run_id.hex
    if not (path / "request.json").is_file():
        raise HTTPException(404, "Run not found.")
    return read_run(path)
