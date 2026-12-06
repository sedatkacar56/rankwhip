# Family Race (multiplayer Training Race)
Multiplayer training race with Whip, Spur, and Block. The host can use the default named-horse/manual-training mode, assign random roster horses, or let each player choose a roster horse.

## How a game goes
1. One person opens the link, writes a name, presses **Create a new room** and gets a 4-letter code.
2. Friends open the same link, write a name and enter the code (**Join room**).
3. Host picks the distance (5-24 furlongs), horse mode, AI count, and optional AI race categories. **All horses** is the default; category checks can be combined. One horse appears only once in a race, using an estimate from a matching category and distance.
4. In default mode, each player selects a training set or writes a secret plan: exactly `distance` whole numbers that add up to 100. In random/chosen horse mode, the horse's saved training is automatic and secret even from its rider.
5. Host can adjust Whip, Spur, and Block use counts for everyone (0-24 each) or restore the distance defaults. AI gets the same count settings.
6. Host presses **Start the race**. The race is shown furlong by furlong; plans are revealed according to the room mode.
7. Host presses **Next round** for new trainings (same people, new distance if wanted).

## Race rule
Per furlong: higher number = better (rank 0), next = 1 point, ... Ties are random (equal speeds, no jockeys, no ground). Lowest total rank points wins; a tie for the win is decided at random and shown.
AI horses use training estimates derived from race ranks. With `ai_category_pool.json`, the host can filter by Champion, Classic, Bronze, Silver, Gold, Cup, Knockout, or Unknown. Cup combines Mini Cup and named Cup races. The same horse may have separate records and training estimates for different races. If the category file is absent, the older unfiltered AI pool is used.

## Future note: horse PR changes after a race
Family Race currently has no persistent horse PR/rating, so this rule is not applied to its race results. If persistent horse PR is added later, update it from the horse's finishing place and the number of race entrants (`N`):
- 1st: add `N` PR.
- 2nd: add half of `N`, rounded up.
- 3rd: add `N ÷ 5`, rounded to a whole number.
- 4th: no change.
- 5th or lower: subtract 1 PR.

This is separate from the per-furlong rank-point calculation above. Do not use it to change race speed or the current finish order.

## Run on your computer
    python3 server.py
Open http://localhost:8000 . Phones on the same wifi: http://<your-mac-ip>:8000 . No libraries needed (Python 3.9+).

## Deploy on Render (free)
The local `horse_catalog.json`, `training_library.json`, and `jockey_catalog.json` are excluded from Git. The category filter uses the included `ai_category_pool.json` data, which contains horse names, race categories, and training estimates derived from race ranks. A code-only deploy without the category file falls back to the older unfiltered AI pool.

1. Put this folder in a GitHub repository (private is fine) only after the owner approves the data release.
2. Render dashboard -> New -> Web Service -> pick the repo. Render reads `render.yaml` (runtime Python, start command `python3 server.py`, health check `/health`).
3. When it is live, share the https link with the family.
Notes: rooms live in memory only. The free plan sleeps after ~15 minutes without visitors and a restart deletes rooms (the first visit takes ~1 minute to wake up). Rooms close after 6 hours. Max 12 players and 300 rooms.

## Files
- `server.py` race logic, rooms, API (no outside libraries)
- `index.html` the whole page
- `ai_category_pool.json` category and distance-specific AI race records (training values are estimates)
- `horse_catalog.json`, `training_library.json`, `jockey_catalog.json` local-only roster, training, and jockey lists (ignored by Git)
- `render.yaml`, `.gitignore`, this README
