import json
from pathlib import Path
import unittest

from app.game.rules import Grid, move
from app.game.solver import solve


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
KEY_ROUTE = ("up", "up", "right", "down", "down", "right", "right", "right")
BYPASS = ("right", "down", "down", "right", "right", "up", "up", "right")


def fixture(name):
    return Grid(tuple(json.loads((FIXTURES / f"{name}.json").read_text())["rows"]))


class SolverTests(unittest.TestCase):
    def test_bypass_finds_both_routes_even_when_key_route_is_found_first(self):
        report = solve(fixture("bypass"))
        self.assertTrue(report.exit_reachable)
        self.assertTrue(report.keyless_exit_reachable)
        self.assertEqual(report.key_route, KEY_ROUTE)
        self.assertEqual(report.keyless_route, BYPASS)

    def test_valid_preserves_key_state_when_revisiting_positions(self):
        report = solve(fixture("valid"))
        self.assertTrue(report.exit_reachable)
        self.assertFalse(report.keyless_exit_reachable)
        self.assertEqual(report.key_route, KEY_ROUTE)
        self.assertIsNone(report.keyless_route)

    def test_unreachable_exhausts_search_and_has_no_routes(self):
        report = solve(fixture("unreachable"))
        self.assertFalse(report.exit_reachable)
        self.assertFalse(report.keyless_exit_reachable)
        self.assertIsNone(report.key_route)
        self.assertIsNone(report.keyless_route)
        self.assertEqual(report.visited_states, 20)

    def test_exit_cannot_be_used_as_a_shortcut_to_collect_key_after_winning(self):
        report = solve(Grid(("PEK.D", "#####", ".....", ".....", ".....")))
        self.assertTrue(report.exit_reachable)
        self.assertIsNone(report.key_route)
        self.assertEqual(report.keyless_route, ("right",))

    def test_each_witness_replays_through_the_play_rules_and_is_repeatable(self):
        for name in ("bypass", "valid", "unreachable"):
            grid = fixture(name)
            report = solve(grid)
            self.assertEqual(report, solve(grid))
            for has_key, route in ((True, report.key_route), (False, report.keyless_route)):
                if route is None:
                    continue
                with self.subTest(name=name, has_key=has_key):
                    state = grid.start
                    for direction in route:
                        next_state = move(grid, state, direction)
                        self.assertNotEqual(next_state, state)
                        state = next_state
                    self.assertTrue(grid.at_exit(state))
                    self.assertEqual(state.has_key, has_key)
