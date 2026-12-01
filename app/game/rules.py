"""Game coordinates are zero-based. The browser labels them from one."""

from dataclasses import dataclass
from typing import Literal


Direction = Literal["up", "right", "down", "left"]
OFFSETS: dict[Direction, tuple[int, int]] = {
    "up": (-1, 0),
    "right": (0, 1),
    "down": (1, 0),
    "left": (0, -1),
}


@dataclass(frozen=True)
class State:
    row: int
    col: int
    has_key: bool


@dataclass(frozen=True)
class Grid:
    rows: tuple[str, ...]

    def __post_init__(self):
        if len(self.rows) != 5 or any(
            not isinstance(row, str) or len(row) != 5 for row in self.rows
        ):
            raise ValueError("A grid must have five rows of five tiles.")
        tiles = "".join(self.rows)
        if set(tiles) - set(".#PKDE"):
            raise ValueError("Unknown tile. Use only . # P K D E.")
        for marker in "PKDE":
            if tiles.count(marker) != 1:
                raise ValueError(f"The grid must contain exactly one {marker}.")

    @property
    def start(self) -> State:
        for index, row in enumerate(self.rows):
            if "P" in row:
                return State(index, row.index("P"), False)
        raise ValueError("Missing start tile.")

    def at_exit(self, state: State) -> bool:
        return self.rows[state.row][state.col] == "E"


def move(grid: Grid, state: State, direction: Direction) -> State:
    """Return the current state for a blocked move or after reaching the exit."""
    if grid.at_exit(state):
        return state
    dr, dc = OFFSETS[direction]
    row, col = state.row + dr, state.col + dc
    if not (0 <= row < 5 and 0 <= col < 5):
        return state
    tile = grid.rows[row][col]
    if tile == "#" or (tile == "D" and not state.has_key):
        return state
    return State(row, col, state.has_key or tile == "K")
