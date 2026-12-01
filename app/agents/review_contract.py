"""Data shared by the designer's A2A adapter and the independent reviewer."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field, StrictBool

from app.game.rules import Direction
from app.settings import setting


def reviewer_url():
    return setting("LAB_REVIEWER_URL", "http://127.0.0.1:8013")


class DraftReference(BaseModel):
    run_id: str = Field(min_length=1)
    version: str = Field(pattern=r"^v\d{3}$")
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")

    def reference(self):
        return self.model_dump(include=set(DraftReference.model_fields))


class Assignment(DraftReference):
    rule_ids: list[str] = Field(min_length=1)
    request: str = Field(min_length=1)
    reviewer_mode: Literal["scripted", "live"] = "scripted"


Route = Annotated[list[Direction], Field(min_length=1)]


class SolverEvidence(DraftReference):
    exit_reachable: StrictBool
    keyless_exit_reachable: StrictBool
    key_route: Route | None
    keyless_route: Route | None
    visited_states: int = Field(gt=0, strict=True)

    def assess(self, expected_reference):
        if self.reference() != expected_reference:
            raise ValueError("Solver evidence has a different draft reference.")
        if self.keyless_exit_reachable != bool(self.keyless_route) or (
            self.exit_reachable != bool(self.key_route or self.keyless_route)
        ):
            raise ValueError("Solver reachability and route witnesses disagree.")
        if self.keyless_route:
            return "fail", f"The exit can be reached without the key: {' '.join(self.keyless_route)}."
        if self.key_route:
            return "pass", f"Only a route with the key reaches the exit: {' '.join(self.key_route)}."
        return "fail", f"The exit is unreachable. The solver exhausted {self.visited_states} states."
