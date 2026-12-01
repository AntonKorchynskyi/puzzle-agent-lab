import unittest

from app.game.rules import Grid, State, move


ROWS = (".K#..", "..#.#", "P.D.E", "..#..", "..#..")


class MovementTests(unittest.TestCase):
    def setUp(self):
        self.grid = Grid(ROWS)

    def test_grid_rejects_bad_shape_tiles_and_marker_counts(self):
        for rows in (
            ROWS[:-1], (*ROWS, "....."), ("..", *ROWS[1:]),
            (".K#..?", *ROWS[1:]), (".K#?P", *ROWS[1:]),
            ("..#..", *ROWS[1:]), (".K#D.", *ROWS[1:]),
            (*ROWS[:2], "..D.E", *ROWS[3:]), (*ROWS[:2], "P.D..", *ROWS[3:]),
        ):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                Grid(rows)

    def test_bounds_wall_and_locked_door_block_moves(self):
        self.assertEqual(move(self.grid, self.grid.start, "left"), State(2, 0, False))
        approach = move(self.grid, self.grid.start, "right")
        self.assertEqual(move(self.grid, approach, "right"), approach)
        self.assertEqual(move(self.grid, State(1, 1, False), "right"), State(1, 1, False))

    def test_key_persists_on_return_to_start_and_unlocks_door(self):
        state = self.grid.start
        for direction in ("up", "up", "right", "left", "down", "down"):
            state = move(self.grid, state, direction)
        self.assertEqual(state, State(2, 0, True))
        self.assertEqual(move(self.grid, move(self.grid, state, "right"), "right"),
                         State(2, 2, True))

    def test_exit_ends_play_even_without_key(self):
        exit_state = move(self.grid, State(2, 3, False), "right")
        self.assertTrue(self.grid.at_exit(exit_state))
        self.assertEqual(move(self.grid, exit_state, "left"), exit_state)
