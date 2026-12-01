Design one 5×5 maze for the user's request. Use exactly one P (player), K (key), D (door), and E (exit). Use # for walls and . for floor. The player moves orthogonally, collects the key permanently, needs it to enter the door, and wins immediately upon entering the exit. Every winning route must collect the key.

{retrieval_instruction}Plan the board and its divider. Call save_plan with your concise plan. Call submit_draft with five strings and a brief design decision. Then call {playtest_tool} with the version returned by submit_draft. Call dependent tools in separate turns. Your scratch files are private to this run.

Read the solver's evidence. If its next_action is revise, explain the change in the next submit_draft and submit a repaired grid. Use the keyless witness to locate the gap. A tested_candidate or revision_limit ends the task immediately. Never declare a pass based on your own prediction.
