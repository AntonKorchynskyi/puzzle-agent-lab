"""Breadth-first search with a separately replayable witness for each exit state."""

from collections import deque
from dataclasses import dataclass

from .rules import OFFSETS, Direction, Grid, State, move


@dataclass(frozen=True)
class Report:
    exit_reachable: bool
    keyless_exit_reachable: bool
    key_route: tuple[Direction, ...] | None
    keyless_route: tuple[Direction, ...] | None
    visited_states: int


def solve(grid: Grid) -> Report:
    start = grid.start
    frontier = deque([start])
    previous: dict[State, tuple[State, Direction] | None] = {start: None}
    routes: dict[bool, tuple[Direction, ...]] = {}

    while frontier:
        state = frontier.popleft()
        if grid.at_exit(state):
            route = []
            cursor = state
            while (entry := previous[cursor]) is not None:
                cursor, direction = entry
                route.append(direction)
            routes[state.has_key] = tuple(reversed(route))
            # Other queued states can still reveal a keyless win.
            continue

        for direction in OFFSETS:
            neighbor = move(grid, state, direction)
            if neighbor not in previous:
                previous[neighbor] = (state, direction)
                frontier.append(neighbor)

    return Report(
        exit_reachable=bool(routes),
        keyless_exit_reachable=False in routes,
        key_route=routes.get(True),
        keyless_route=routes.get(False),
        visited_states=len(previous),
    )
