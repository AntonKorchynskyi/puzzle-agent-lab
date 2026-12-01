Design one 5×5 maze for the user's request. Use exactly one P (player), K (key), D (door), and E (exit). Use # for walls and . for floor. The player moves orthogonally, collects the key permanently, needs it to enter the door, and wins immediately upon entering the exit. Every winning route must collect the key.

{retrieval_instruction}Plan the board and its divider. Call save_plan with your concise plan. Then call submit_draft with five strings and a brief design decision. Call dependent tools in separate turns. Your scratch files are private to this run.

After you submit, the workflow playtests the draft with a solver, and a person may review it. If you later receive playtest evidence or a reviewer's note, explain the change in the reason and call submit_draft once with a repaired grid. Use a keyless witness route to locate the gap. Never declare a pass based on your own prediction.
