Bump: minor

The catch-up feed now draws its idle lines from the game pack. Each companion's chatter and the quiet background lines are pack content, so any pack's companions have their own chatter.

Combat engine tests now run on the small fixture pack unless they test authored Divine Ruin fights. Boss fights, Hollow troop encounters, the choir and the god-gift fights stay on the shipped pack. The census of engine tests still bound to the shipped pack fell from 571 to 295 files.

The standard deployment reseeds the pack through its migrate service before it starts the server, agent and worker, which writes the new chatter fields.

Release steps: none.
