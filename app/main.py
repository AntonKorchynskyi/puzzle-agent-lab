import logging
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictBool

from .game.rules import Direction, Grid, State, move
from .game.solver import Report, solve
from .settings import ROOT, MissingAPIKey, live_model


WEB = Path(__file__).resolve().parent / "web"
log = logging.getLogger(__name__)
_runner = None
_runner_lock = Lock()


def get_runner():
    """Connect to PostgreSQL on first use, so the pages load without a database."""
    global _runner
    from .storage.database import DatabaseUnavailable, get_storage
    from .workflow.graph import Runner

    with _runner_lock:
        if _runner is None:
            try:
                runner = Runner(get_storage(), ROOT / "workspaces")
            except DatabaseUnavailable as error:
                raise HTTPException(503, str(error)) from None
            runner.recover()
            _runner = runner
        return _runner


@asynccontextmanager
async def lifespan(app):
    try:
        get_runner()  # Resume decisions recorded before the last shutdown.
    except HTTPException as error:
        log.warning("Designer runs are unavailable: %s", error.detail)
    yield
    global _runner
    from .storage.database import close_storage

    with _runner_lock:
        if _runner is not None:
            _runner.shutdown()
            _runner = None
    close_storage()


app = FastAPI(title="Puzzle Agent Lab", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=WEB), name="assets")


class MoveRequest(BaseModel):
    row: int = Field(ge=0, lt=5, strict=True)
    col: int = Field(ge=0, lt=5, strict=True)
    has_key: StrictBool
    direction: Direction


@app.get("/")
def workbench():
    return FileResponse(WEB / "index.html")


def play(grid: Grid, request: MoveRequest):
    state = State(request.row, request.col, request.has_key)
    tile = grid.rows[state.row][state.col]
    if tile == "#" or (tile in "DK" and not state.has_key):
        raise HTTPException(422, "Invalid player state for this tile")
    next_state = move(grid, state, request.direction)
    return {"state": next_state, "moved": next_state != state, "won": grid.at_exit(next_state)}


class DesignRequest(BaseModel):
    request: str = Field(min_length=1, max_length=4000)
    mode: Literal["live", "scripted"]
    script: Literal["repair", "first-pass", "limit"] = "repair"
    reviewed: bool = False


@app.get("/designer")
def designer_page():
    return FileResponse(WEB / "designer.html")


@app.post("/api/runs", status_code=202)
def start_run(body: DesignRequest):
    request = body.request.strip()
    if not request:
        raise HTTPException(422, "Describe the puzzle you want to design.")
    if body.mode == "live":
        try:
            live_model()  # Report a missing key before creating the run.
        except MissingAPIKey as error:
            raise HTTPException(422, str(error)) from error
    run_id, _ = get_runner().create(request, body.mode, body.script, body.reviewed)
    return {"run_id": run_id}


@app.get("/api/runs/{run_id}")
def get_run(run_id: UUID):
    try:
        return get_runner().view(run_id.hex)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None


class DecisionRequest(BaseModel):
    version: str
    sha256: str
    action: str
    note: str = ""


@app.post("/api/runs/{run_id}/decision")
def decide(run_id: UUID, body: DecisionRequest):
    from pydantic import ValidationError

    from .workflow.publication import ConflictingDecision, Decision, StaleDecision

    try:
        decision = Decision.model_validate(body.model_dump())
    except ValidationError as error:
        raise HTTPException(422, error.errors()[0]["msg"].removeprefix("Value error, ")) from None
    try:
        stored, created = get_runner().decide(run_id.hex, decision)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except (StaleDecision, ConflictingDecision) as error:
        raise HTTPException(409, str(error)) from None
    return {"decision": stored, "duplicate": not created}


@app.post("/api/runs/{run_id}/resume", status_code=202)
def resume(run_id: UUID):
    from .workflow.publication import ConflictingDecision

    try:
        get_runner().resume(run_id.hex)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except ConflictingDecision as error:
        raise HTTPException(409, str(error)) from None
    return {"run_id": run_id.hex}


TAMPERED = "The approved draft no longer matches its published digest."


def published_grid(run_id: UUID) -> tuple[dict, Grid]:
    from .workflow.publication import published_level

    runner = get_runner()
    try:
        level = published_level(runner.records, runner.root / run_id.hex, run_id.hex)
    except LookupError as error:
        raise HTTPException(404, str(error)) from None
    except (ValueError, OSError):
        raise HTTPException(409, TAMPERED) from None
    return level, Grid(level["rows"])


def playable(level: dict) -> dict:
    return {**level, "start": Grid(level["rows"]).start}


@app.get("/api/levels/latest")
def latest():
    """The most recently approved maze, or null before any run has been approved."""
    from .workflow.publication import latest_level

    runner = get_runner()
    try:
        level = latest_level(runner.records, runner.root)
    except (ValueError, OSError):
        raise HTTPException(409, TAMPERED) from None
    return {"level": playable(level) if level else None}


@app.get("/api/runs/{run_id}/level")
def published(run_id: UUID):
    return playable(published_grid(run_id)[0])


@app.post("/api/runs/{run_id}/move")
def play_published(run_id: UUID, request: MoveRequest):
    return play(published_grid(run_id)[1], request)


@app.get("/api/runs/{run_id}/solve")
def solve_published(run_id: UUID) -> Report:
    return solve(published_grid(run_id)[1])
