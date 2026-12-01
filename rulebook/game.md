# Maze rulebook

## door-01

The player may enter the door only while holding the key. In a maze where the
player must collect the key before reaching the exit, every winning route must
visit the key. Check for paths around the locked door that lead to a keyless win.

## board-01

A maze has five rows of five tiles. Use one start (P), one key (K), one door
(D), and one exit (E). Fill the other squares with floor (.) or walls (#).

## move-01

From the start, move one square up, right, down, or left. Walls and the board
edge block movement. A blocked move leaves the player in the same square.

## win-01

Entering the key square adds the key to inventory for the rest of the game.
Entering the exit ends the game immediately, even if the inventory is empty.
