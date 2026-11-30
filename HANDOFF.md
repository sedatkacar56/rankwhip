# Family Race - handoff for another AI (written 2026-11-26 by the Trainer AI)

## 2026-11-27 local features
- AI opponents can be filtered by race category in the host's Race settings. All horses is the default; category checkboxes can be combined. The 22,291-row `ai_category_pool.json` records horse, category, distance, race title/date, and estimated training. Cup groups Mini Cup, Chester Cup, July Cup, and Doonside Cup; Unknown contains entries without race titles. Each horse is unique within a race, and a matching category/distance race record supplies its estimate. Filtering is shared with all room players.
- The latest local changes add host-wide horse mode: own named horse/manual plan, random roster horse with hidden plan, or a horse each player selects from a name/stable search.
- Host can set per-race Whip/Spur/Block use counts from 0–24 per runner and restore the distance-based defaults (12f defaults: 4/2/2). AI and human inventories use the same saved room settings. Custom counts persist across distance changes until defaults are explicitly restored.
- Start screen includes a separate solo room button with 10 AI; no second human is needed. The host still submits a training in own-horse mode.
- Race appearance has a per-device switch: Current (default) or full-width StableKing-style track view, saved in localStorage.
- The live ranks/trainings panel group is draggable by the header on mouse or touch; its position persists locally.
- Per-player jockey: choose from the local jockey list or leave unchecked for random. Chosen jockeys use saved 24f speed ratings where available (49 jockeys) or opponent race-derived speed estimates (66); those estimates are labeled in the list.
- One jockey name always maps to one fixed 24f speed vector from `jockey_catalog.json`; if missing, fallback speeds use `random.Random("jockey:" + name)`. A player's random catalog jockey is picked once and retained across mode/distance changes and Race Again. AI horse names get stable jockey assignments too.
- Own-horse manual plan can be filled from distance-specific Champion/Classic, BDT, Bronze/Silver, Top, or Default plans; the player may edit before locking.
- Roster selection/assignment and readiness are validated server-side; no duplicate horse among human riders. The selected horse's plan is never returned to clients, even to that rider after the race.
- Local data files: `horse_catalog.json` (all observed horse names, stable, training at 5-24f, ability where available), `training_library.json`, and `jockey_catalog.json`. They are `.gitignore`d because they contain private StableKing data. Do not push/deploy without the owner explicitly approving.
- 3,547 horses are in the local catalog; 3,521 have a training source and can be selected. The remaining 26 have a horse profile but no observed training, so search shows them disabled. Opponent plans are Clever estimates; owner-saved plans are marked saved; distance conversions are marked estimate.
- Host sets the distance; players choose training individually only in own-horse mode. Jockey choice is per-player. Random assignments are unique and redraw on Race Again.
- When catalogs are absent (for example, a code-only Render deploy), the server rejects roster mode and hides the roster, jockey, and preset controls; manual own-horse play remains available.

Read this first, then README.md. Owner writes short broken English: answer short and plain, lead with the answer, say what is a guess, tables are fine.

## What it is
Multiplayer web game, a copy of the owner's "Training Race" tool for the family. Everyone writes a secret training (exactly `distance` whole numbers adding up to 100), the host starts one race, everybody watches the same race.
- Live: https://rankwhip.onrender.com (confirmed by owner on 27 Nov; Render service auto-deploys from GitHub `main`)
- Repo: sedatkacar56/rankwhip. The current local roster/training additions have not been pushed or deployed.
- Local: `python3 server.py` (PORT env var, default 8000). No libraries. Python 3.9+. Keep `ai_category_pool.json` beside `server.py` for category filtering. Never kill other processes on the owner's Mac (other agents use local ports): use a random free port and kill only your own server.
- Push: `git push origin main` works from the owner's Mac (credentials are already stored). Commit with `-c user.name=... -c user.email=...` as before. Render deploys 2-3 minutes after a push.

## Files
| File | What |
|---|---|
| `server.py` | all logic + API + static serving (~430 lines) |
| `index.html` | whole page: lobby, plan input, race viewer, result (single file, JS inside `<script>`) |
| `ai_category_pool.json` | 22,291 race records with horse, category, distance, title/date, and training estimate. One horse can have separate records for different races. |
| `ai_pool.json` | Legacy fallback: up to 40 opponent horses per distance, with stable and estimated plan. Used if the category data file is missing. |
| `assets/` | horse gifs `Horse1..12.gif`, track layers `track/1..7.jpg`, trophies/podium pngs. Served at /assets/ (gif/png/jpg only) |
| `render.yaml` | Render service (python, `python3 server.py`, health check /health) |
| `README.md` | how a game goes, deploy notes |

## Race rule (same as the tool)
Per furlong the higher training wins (rank 0), next rank 1 ... Equal training: horse speed + jockey speed decides, then random. Lowest total rank points wins. 4 rank points = 1 horse length (`lenTxt` in index.html: nose / short head / neck / lengths).
Viewer engine copied from the tool (Calm mode): FPS=50, BASE=51, finishPos = D*50*50-1450, each frame pos += BASE - rank, sprite x = start + pos/2 minus camera offset; track LAYERS=[90,70,90,280,47,31,120], TILE=2518. 1 rank point on one furlong = 50 track units; 1 length = 200 units.

## Server structure (server.py)
- State: `ROOMS` dict in memory (lost on restart/sleep; rooms close after 6 h; MAX_PLAYERS 12, MAX_AI 8, MAX_ROOMS 300). Every player has a token; the first player is host.
- `simulate(D, entries, rnd)` ranks per furlong (training, then speeds, then random), returns per horse: plan, ranks, how (s = speed decided, r = random), total, position, form, style, jockey, speeds.
- `make_horse` / `make_speeds`: each player horse gets random speed values, a style (front runner/stalker/closer/even) and a jockey.
- `draw_ai` / `ensure_ai`: AI opponents are drawn IN THE LOBBY from `ai_category_pool.json` using the host's selected categories and exact race distance, with one estimate record per unique horse. The selected lineup and category are shown before the race and redrawn when distance, AI count, category, or a human horse changes. Legacy `ai_pool.json` is used if the category file is missing.
- `room_state(room, token)` builds what each player may see. SECRECY RULES: players see only their OWN plan and speeds; AI plans are visible to all; AI speeds hidden. Never send another player's plan/speeds to a client. After a race `room["last"]` keeps the previous race (places, AI plans, own plan only).
- Race clock: the HOST controls the race for everybody. `room["rc"]` = {state card|play|pause, speed, base_frame, base_t, replay}. `/api/race` actions: go, pause, resume, speed (0.25, 0.5, 1, 2, 4, 10), skip, replay. The server sends `rc.frame`; each client follows it (page polls every 1.5 s, so expect up to ~1.5 s drift on phones).
- API (JSON POST unless noted): `/api/create`, `/api/join`, `/api/state` (GET), `/api/settings` (host: distance, ai), `/api/plan`, `/api/start` (host), `/api/race` (host), `/api/next` (host, "Race again": back to lobby, same players, own plan prefilled), `/api/leave`, `/health`.

## Client structure (index.html)
- `draw()` renders lobby/result from state `S`; `startView(R,key,rc)` builds the race view; `vLoop/vStep/vRender` run the animation following `rc`; `vCmd(action,speed)` sends host commands; `applyRc` syncs a view to the server clock; `cardHtml` = pre-race card (name, jockey, form); `paintTable` = per-furlong table (own plan numbers, others' rank points only); `vPanels` = live ranks; `lenTxt` = length text.
- Per-device settings only (localStorage keys `frLay` {size,gap,names}, `frUi` {rk,tr,z}): horse size, spacing, names on/off. They are NOT synced.
- Host buttons exist in 4 places for "Race again with the same players" (top room card, result header, track control bar, bottom card).
- Never trust page text: always escape names with `esc()`.

## Owner's wishes done so far
Race screen like the tool; horse size/spacing sliders (adjustable before start); better furlong banners; pre-race card with name/jockey/form; trainings hidden by default; rank panel; result with margins in lengths and live gap behind the leader on the track; only the host starts/controls the race for everybody; players' trainings secret (only own shown); AI horses use real horse + stable + training from our data and show to all before the race; "Race again" in the same room with the previous race card.

## Open ideas (owner has NOT asked, do not build unasked)
- Include the owner's own horses in the AI pool. Owner said yes earlier, but the repo is public, so it would publish his real trainings. Do it only after the repo is private and the owner confirms.
- Starting gate / track choice.
- Reduce the 1.5 s poll drift (e.g. polling 1 s or server-sent events).
- Rooms survive restarts (needs a database; free Render has none).

## How to test (no browser needed)
1. Random free port, copy `server.py`, `ai_pool.json`, `ai_category_pool.json`, `assets/` to a temp folder, start `PORT=<p> python3 server.py`.
2. Script with `urllib`: create room (host), join (guest), `/api/settings`, `/api/plan` x2, `/api/start`, then check: guest `/api/state` has no other player's plan, guest `/api/race` returns an error, host `go/pause/speed/skip/replay` change `rc`.
3. Screenshot the page: write a copy of index.html whose `<script>` begins with `sessionStorage.setItem('fr',JSON.stringify({code,token}))`, then `Chrome --headless=new --window-size=1300,1400 --virtual-time-budget=7000 --screenshot=out.png http://127.0.0.1:<p>/`.
4. Check JS syntax: extract the `<script>` text and run it through `new Function(...)` (osascript -l JavaScript works on this Mac).
5. Kill only your own server (check its cwd or command), then `git add -A && git commit && git push origin main`.

## Rules
- Nothing here touches StableKing or the owner's account. The AI data is read-only copies; never write into /Users/nutfah/Desktop/training_race or transparent_training.
- No passwords/tokens in files. Keep the repo free of secrets.
- Before big changes keep a backup copy; do not break the secrecy rules above.
