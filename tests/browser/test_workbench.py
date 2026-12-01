"""Run against the local app with Playwright and Chromium (or BROWSER_CHANNEL)."""

import os
import unittest

from playwright.sync_api import expect, sync_playwright


class WorkbenchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(channel=os.getenv("BROWSER_CHANNEL"))
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.page.goto(os.getenv("LAB_URL", "http://127.0.0.1:8000"))
        expect(self.page.get_by_role("radio", name="Door bypass")).to_be_checked()

    def solve(self):
        self.page.get_by_role("button", name="Solve puzzle").click()
        expect(self.page.locator("#evidence")).to_be_visible()

    def start_design(self, demo="Scripted repair demo"):
        self.page.get_by_role("link", name="Level designer").click()
        self.page.get_by_label("Designer", exact=True).select_option(label=demo)
        self.page.get_by_role("button", name="Start run").click()

    def test_scripted_designer_pauses_for_review_and_survives_a_reload(self):
        self.start_design()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review", timeout=15000)
        self.page.get_by_text("Local solver call · v001", exact=True).click()
        expect(self.page.get_by_text("40 states visited. Keyless route found.")).to_be_visible()
        expect(self.page.locator("#events pre.draft")).to_have_count(2)
        expect(self.page.locator("#review-title")).to_have_text("Human review · v002")
        expect(self.page.locator("#review-keyless")).to_have_text("No")
        expect(self.page.locator("#budget")).to_have_text("Requesting changes uses the last remaining revision.")
        self.page.reload()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review")
        expect(self.page.locator("#review-title")).to_have_text("Human review · v002")

    def test_approved_draft_is_the_one_you_play(self):
        self.start_design()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review", timeout=15000)
        digest = self.page.locator("#review-digest").inner_text()
        self.page.get_by_role("button", name="Approve").click()
        expect(self.page.locator("#status")).to_have_text("Published")
        expect(self.page.get_by_role("button", name="Resume run")).to_be_hidden()
        self.page.get_by_role("link", name="Play approved level").click()
        expect(self.page.locator("#approved-version")).to_have_text("Approved v002")
        expect(self.page.locator("#approved-digest")).to_have_text(digest)
        expect(self.page.locator(".picker")).to_be_hidden()
        for direction in ("Right", "Down", "Down", "Right"):
            self.page.keyboard.press(f"Arrow{direction}")
        expect(self.page.locator("#status")).to_have_text("That move is blocked.")
        for direction in ("Up", "Up", "Up", "Up", "Down", "Down", "Right", "Right", "Right"):
            self.page.keyboard.press(f"Arrow{direction}")
        expect(self.page.locator("#status")).to_have_text("Exit reached with the key.")

    def test_change_request_needs_a_note_and_produces_a_new_draft(self):
        self.start_design()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review", timeout=15000)
        self.page.get_by_role("button", name="Request changes").click()
        expect(self.page.locator("#decision-error")).to_have_text("Describe the change you want the designer to make.")
        self.page.get_by_label("Note for the designer").fill("Wall off the southwest corner.")
        self.page.get_by_role("button", name="Request changes").click()
        expect(self.page.locator("#review-title")).to_have_text("Human review · v003", timeout=15000)
        expect(self.page.locator("#budget")).to_have_text("No revisions remain. Requesting changes ends the run unpublished.")
        expect(self.page.get_by_text("Note: Wall off the southwest corner.").first).to_be_visible()
        self.page.get_by_role("button", name="Reject").click()
        expect(self.page.locator("#status")).to_have_text("Rejected")
        expect(self.page.locator("#outcome-text")).to_have_text("Rejected. The run ended unpublished.")
        expect(self.page.get_by_role("link", name="Play approved level")).to_be_hidden()

    def test_revision_limit_demo_ends_unpublished(self):
        self.start_design("Scripted revision-limit demo")
        expect(self.page.locator("#status")).to_have_text("Revision limit reached", timeout=15000)
        expect(self.page.locator("#outcome-text")).to_contain_text("The last allowed draft failed its playtest.")
        expect(self.page.locator("#review")).to_be_hidden()
        expect(self.page.locator("#events pre.draft")).to_have_count(3)

    def test_replay_and_keyboard_both_win_without_key(self):
        self.solve()
        expect(self.page.locator("#reachable")).to_have_text("Yes")
        expect(self.page.locator("#keyless")).to_have_text("Yes")
        self.page.get_by_role("button", name="Replay keyless route").click()
        expect(self.page.locator("#status")).to_have_text("Exit reached without the key.")
        self.page.get_by_role("button", name="Reset").click()
        for direction in ("Right", "Down", "Down", "Right", "Right", "Up", "Up", "Right"):
            self.page.keyboard.press(f"Arrow{direction}")
        expect(self.page.locator("#status")).to_have_text("Exit reached without the key.")
        expect(self.page.locator("#inventory")).to_have_text("Empty")
        expect(self.page.locator("#moves")).to_have_text("08")

    def test_repaired_crossing_blocks_bypass_and_key_route_wins(self):
        self.page.get_by_text("Key required", exact=True).click()
        for direction in ("right", "down", "down", "right"):
            self.page.get_by_role("button", name=f"Move {direction}").click()
        expect(self.page.locator("#status")).to_have_text("That move is blocked.")
        expect(self.page.locator("#moves")).to_have_text("03")
        self.solve()
        expect(self.page.locator("#reachable")).to_have_text("Yes")
        expect(self.page.locator("#keyless")).to_have_text("No")
        self.page.get_by_role("button", name="Replay key route").click()
        expect(self.page.locator("#status")).to_have_text("Exit reached with the key.")
        expect(self.page.locator("#inventory")).to_have_text("Collected")
        expect(self.page.locator("#moves")).to_have_text("08")

    def test_switching_fixture_during_replay_discards_previous_game(self):
        self.solve()
        self.page.get_by_role("button", name="Replay keyless route").click()
        expect(self.page.locator("#moves")).to_have_text("01")
        self.page.get_by_text("Unreachable exit", exact=True).click()
        self.solve()
        expect(self.page.locator("#reachable")).to_have_text("No")
        expect(self.page.locator("#keyless")).to_have_text("No")
        expect(self.page.locator("#verdict")).to_contain_text("Search exhausted")
        expect(self.page.get_by_role("button", name="Replay", exact=False)).to_have_count(0)
        expect(self.page.locator("#moves")).to_have_text("00")

    def test_reselecting_fixture_ignores_a_delayed_solve_from_its_first_visit(self):
        delayed = []
        self.page.route("**/api/fixtures/bypass/solve", lambda route: delayed.append(route))
        with self.page.expect_request("**/api/fixtures/bypass/solve"):
            self.page.get_by_role("button", name="Solve puzzle").click()
        self.page.get_by_text("Key required", exact=True).click()
        self.page.get_by_text("Door bypass", exact=True).click()
        route = delayed.pop()
        with self.page.expect_request_finished():
            route.fulfill(response=route.fetch())
        self.page.wait_for_load_state("networkidle")
        expect(self.page.locator("#evidence")).to_be_hidden()
        expect(self.page.locator("#keyless")).to_have_text("Unchecked")

    def test_narrow_screen_and_how_to_play(self):
        self.page.set_viewport_size({"width": 360, "height": 780})
        self.assertLessEqual(self.page.locator("body").evaluate("(e) => e.scrollWidth"), 360)
        self.page.get_by_role("button", name="How to play").click()
        expect(self.page.get_by_role("dialog")).to_be_visible()
        self.page.keyboard.press("ArrowRight")
        self.page.get_by_role("button", name="Got it").click()
        expect(self.page.locator("#moves")).to_have_text("00")
        self.page.get_by_role("button", name="Move right").click()
        expect(self.page.locator("#moves")).to_have_text("01")
        expect(self.page.locator("#map")).to_be_in_viewport(ratio=1)
        self.solve()
        self.page.get_by_role("button", name="Replay keyless route").click()
        expect(self.page.locator("#map")).to_be_in_viewport(ratio=1)

    @unittest.skipUnless(os.getenv("LAB_REVIEW_SERVICES"), "Requires the Step 3 services and one billed embedding")
    def test_reviewed_designer_traces_rule_task_and_digest(self):
        self.page.get_by_role("link", name="Level designer").click()
        self.page.get_by_label("Retrieve rules and delegate review").check()
        self.page.get_by_role("button", name="Start run").click()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review", timeout=60000)
        self.page.get_by_text("MCP rule search", exact=True).click()
        expect(self.page.get_by_text("door-01 · rulebook/game.md")).to_be_visible()
        self.page.get_by_text("A2A result artifact · v001", exact=True).click()
        artifact = self.page.locator("#events > li").filter(has_text="A2A result artifact · v001")
        expect(artifact).to_contain_text("Verdict: fail · The exit can be reached without the key")
        digest = self.page.locator("#events > li").filter(has_text="Draft submitted · v001").locator("pre").nth(1)
        expect(artifact).to_contain_text(digest.inner_text())
        task = artifact.locator("pre").first.inner_text()
        self.page.get_by_text("Revise the draft · v001", exact=True).click()
        expect(self.page.locator("#events > li").filter(has_text="Revise the draft · v001")).to_contain_text(task)
        expect(self.page.get_by_text("A2A result artifact · v002", exact=True)).to_be_visible()
        self.page.reload()
        expect(self.page.locator("#status")).to_have_text("Awaiting your review")
        expect(self.page.get_by_label("Retrieve rules and delegate review")).to_be_checked()
        expect(self.page.locator("#location")).to_contain_text("scripted · reviewed")

    def test_review_option_label_toggles_its_checkbox(self):
        self.page.get_by_role("link", name="Level designer").click()
        self.page.get_by_text("Retrieve rules and delegate review").click()
        expect(self.page.get_by_role("checkbox", name="Retrieve rules and delegate review")).to_be_checked()
