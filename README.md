# Family Race (multiplayer Training Race)
Multiplayer training race with Whip, Spur, and Block. The host can use the default named-horse/manual-training mode, assign random roster horses, or let each player choose a roster horse.

## How a game goes
1. One person opens the link, writes a name, presses **Create a new room** and gets a 4-letter code.
2. Friends open the same link, write a name and enter the code (**Join room**).
3. Host picks the distance (5-24 furlongs), horse mode, and AI count.
4. In default mode, each player selects a training set or writes a secret plan: exactly `distance` whole numbers that add up to 100. In random/chosen horse mode, the horse's saved training is automatic and secret even from its rider.
5. Host can adjust Whip, Spur, and Block use counts for everyone (0-24 each) or restore the distance defaults. AI gets the same count settings.
6. Host presses **Start the race**. The race is shown furlong by furlong; plans are revealed according to the room mode.
7. Host presses **Next round** for new trainings (same people, new distance if wanted).

## Race rule
Per furlong: higher number = better (rank 0), next = 1 point, ... Ties are random (equal speeds, no jockeys, no ground). Lowest total rank points wins; a tie for the win is decided at random and shown.
AI horses use random plans in several styles (flat, levels, spikes, equal share, front/back loaded, blocks).

## Run on your computer
    python3 server.py
Open http://localhost:8000 . Phones on the same wifi: http://<your-mac-ip>:8000 . No libraries needed (Python 3.9+).

## Deploy on Render (free)
The local `horse_catalog.json`, `training_library.json`, and `jockey_catalog.json` contain real horse/stable names and private training material. They are excluded from Git. Do not publish these files or deploy this version until the owner explicitly approves. A code-only deploy hides roster/jockey/preset controls and leaves the default manual mode available.

1. Put this folder in a GitHub repository (private is fine) only after the owner approves the data release.
2. Render dashboard -> New -> Web Service -> pick the repo. Render reads `render.yaml` (runtime Python, start command `python3 server.py`, health check `/health`).
3. When it is live, share the https link with the family.
Notes: rooms live in memory only. The free plan sleeps after ~15 minutes without visitors and a restart deletes rooms (the first visit takes ~1 minute to wake up). Rooms close after 6 hours. Max 12 players and 300 rooms.

## Files
- `server.py` race logic, rooms, API (no outside libraries)
- `index.html` the whole page
- `horse_catalog.json`, `training_library.json`, `jockey_catalog.json` local-only roster, training, and jockey lists (ignored by Git)
- `render.yaml`, `.gitignore`, this README
