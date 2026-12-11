#!/usr/bin/env python3
"""Family Race - a multiplayer version of the Training Race game (no StableKing, no real horses).
Players join a room with a code, the host picks the distance (5-24 furlongs) and how many AI horses join.
Every player writes ONE training: exactly `distance` whole numbers that add up to 100. Plans stay hidden until the race starts.
Race rule (same as the tool): in every furlong the horse with the HIGHER number wins it (rank 0 = best);
ties are broken at random (equal speeds, no jockeys). Rank points are added over all furlongs: the LOWEST total wins.
No outside libraries: python3 server.py   (uses the PORT environment variable, default 8000).
"""
import hmac, json, math, os, random, re, secrets, string, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
class PriorityLock:
    """Serialize shared game-state access while letting live power actions jump queued polls."""
    def __init__(self):
        self.condition = threading.Condition()
        self.active = False
        self.sequence = 0
        self.waiters = []

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc_value, traceback):
        self.release()

    def acquire(self, priority=0):
        with self.condition:
            self.sequence += 1
            ticket = (int(priority), -self.sequence)
            self.waiters.append(ticket)
            while self.active or ticket != max(self.waiters):
                self.condition.wait()
            self.waiters.remove(ticket)
            self.active = True
        return True

    def release(self):
        with self.condition:
            if not self.active:
                raise RuntimeError("release unlocked PriorityLock")
            self.active = False
            self.condition.notify_all()


LOCK = PriorityLock()
try:
    with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_pool.json"), encoding="utf8") as _f:
        AI_POOL = {int(k): v for k, v in json.load(_f).items()}
except Exception:
    AI_POOL = {}
def load_json_file(name, fallback):
    try:
        with open(os.path.join(HERE, name), encoding="utf8") as f:
            return json.load(f)
    except Exception:
        return fallback

HORSE_CATALOG = load_json_file("horse_catalog.json", [])
HORSE_BY_ID = {str(i): h for i, h in enumerate(HORSE_CATALOG)}
TRAINING_LIBRARY = load_json_file("training_library.json", {})
JOCKEY_CATALOG = load_json_file("jockey_catalog.json", [])
JOCKEY_BY_NAME = {j.get("name"): j for j in JOCKEY_CATALOG if isinstance(j, dict) and j.get("name")}
AI_CATEGORY_POOL = load_json_file("ai_category_pool.json", [])
AI_HORSE_STABLES = load_json_file("ai_horse_stables.json", {})
AI_CATEGORY_FILTERS = ["Champion", "Classic", "Bronze", "Silver", "Gold", "Cup", "Knockout", "Unknown"]
AI_CATEGORY_MEMBERS = {
    "Champion": {"Champion"}, "Classic": {"Classic"}, "Bronze": {"Bronze"},
    "Silver": {"Silver"}, "Gold": {"Gold"}, "Cup": {"Mini Cup", "Chester Cup", "July Cup", "Doonside Cup"},
    "Knockout": {"Knockout"}, "Unknown": {"Unknown"},
}
AI_CATEGORY_CANONICAL = {name.casefold(): name for names in AI_CATEGORY_MEMBERS.values() for name in names}
AI_CATEGORY_CANONICAL["unknown"] = "Unknown"
HORSE_STABLE_BY_NAME = {str(name).casefold(): str(stable).strip() for name, stable in AI_HORSE_STABLES.items() if name and stable}
HORSE_STABLE_BY_NAME.update({str(h.get("name", "")).casefold(): h.get("stable", "") for h in HORSE_CATALOG if isinstance(h, dict) and h.get("name") and h.get("stable")})

def build_ai_category_index(rows):
    index = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            distance = int(row.get("distance"))
            plan = row.get("training")
            if not 5 <= distance <= 24 or not isinstance(plan, list) or len(plan) != distance:
                continue
            if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in plan) or sum(plan) != 100:
                continue
        except (TypeError, ValueError):
            continue
        name = str(row.get("horse", "")).strip()
        if not name:
            continue
        category = AI_CATEGORY_CANONICAL.get(str(row.get("category") or "Unknown").strip().casefold(), "Unknown")
        index.setdefault(distance, {}).setdefault(category, {}).setdefault(name.casefold(), []).append(row)
    return index

AI_CATEGORY_INDEX = build_ai_category_index(AI_CATEGORY_POOL)
ROOMS = {}
MAX_ROOMS = 300
ROOM_TTL = 6 * 3600
ROOM_CREATE_PASSWORD = os.environ.get("ROOM_CREATE_PASSWORD", "")
MAX_PLAYERS = 24
MAX_AI = 23
MAX_RUNNERS = 24
MAX_BODY = 20000
RACE_FPS = 50
GATE_HOLD_SECONDS = 3.0   # the horses stand in the closed gate this long after the host presses start (the race clock starts negative)
FURLONG_SECONDS = 6.0  # one furlong at 1x speed takes 6 s whatever the field size (was 100 + 5 x horses ms per frame)
RACE_BASE = 51
RACE_RUNON = 10
# Track bend mode (optional room mode): on the turns, a horse's rank gets worse by (its start lane - 1), in proportion to how much
# of each frame is on a turn. Lane 1 is the rail. Only tracks with a known shape take part: lap length, finish post and the
# turn stretches, all in furlongs round the lap from the lap's zero point.
BEND_TRACKS = {"bluegrass": dict(lap=8.0, finish=1.4203851277396535, turns=[(2.0, 4.0), (6.0, 8.0)])}


def bend_in_turn(b, pos):
    """Strictly inside a turn (the exact edge counts as straight)."""
    m = pos % b["lap"]
    return any(a < m < e for a, e in b["turns"])


BEND_CHUTE = 5.0   # Long finish straight: the last 5 furlongs leave the oval and run straight out to the finish


def bend_finish(track, distance, chute=0):
    """Where the finish post stands in Track bend mode. The race never starts on a bend (the first furlong lies on a straight) and
    the finish should be smooth too (the last 2 furlongs on a straight). The start is moved to a straight and the finish falls
    where the distance ends. Order of preference: last 2 furlongs straight, else last furlong straight, then the finish nearest
    the course's usual finish post."""
    b = BEND_TRACKS[track]
    lap, best = b["lap"], None
    if chute:
        return lap + chute          # the chute starts where the last turn ends (lap position 8) and runs straight for `chute` furlongs
    for i in range(int(lap * 100)):
        start = i / 100.0
        if any(bend_in_turn(b, start + k / 20.0) for k in range(21)):
            continue
        fin = (start + distance) % lap
        tier = 0 if not any(bend_in_turn(b, fin - 2 + k / 10.0) for k in range(0, 21)) else \
            1 if not any(bend_in_turn(b, fin - 1 + k / 20.0) for k in range(0, 21)) else 2
        gap = min(abs(fin - b["finish"]), lap - abs(fin - b["finish"]))
        key = (tier, round(gap, 3))
        if best is None or key < best[0]:
            best = (key, round(fin, 2))
    return best[1] if best else b["finish"]


def bend_distances(track, chute=0):
    """Distances (5-24 furlongs) at which the course allows a straight first furlong AND straight last 2 furlongs."""
    b = BEND_TRACKS[track]
    out = []
    for D in range(5, 25):
        bb = dict(b, finish=bend_finish(track, D, chute), chute=chute)
        starts = [bend_on_turn(bb, D, k) for k in range(RACE_FPS)]
        ends = [bend_on_turn(bb, D, D * RACE_FPS - 1 - k) for k in range(2 * RACE_FPS)]
        if not any(starts) and not any(ends):
            out.append(D)
    return out


BEND_LANE_GAP = 200.0      # one horse length in race units: the room a horse needs in a lane (and the closest it may follow another)
BEND_LANE_BEHIND = 300.0   # room needed behind a horse that wants to move into a lane (a faster horse may be closing)
BEND_LANE_ZONE = 300.0     # a slower horse this close ahead (1.5 lengths) makes a horse look for another lane
BEND_LANE_MOVE = 20        # frames a one-lane move takes (about 0.4 furlong): the horse drifts across smoothly


def bend_simulate(room, upto=None, probe=None):
    """Lane Change mode: run the race frame by frame with moving lanes (lanes are counted in twentieths so two presses can chain).
    - An auto horse moves one lane toward the rail when no horse is within 1.5 lengths behind or ahead in that lane.
    - A faster auto horse stuck behind a slower one in its lane moves one lane outward when that lane is free.
    - In the last two furlongs auto horses stop drifting to the rail; any horse with a horse right ahead moves outward to open lane.
    - Everyone follows: nobody may come closer than one length to the horse in front of it in the same lane; the ground lost
      counts as rank points (a Spur cannot help a horse that is boxed in).
    - A manual horse (its player switched Auto off) changes lane only on a press (In or Out), when the lane it asks for has one
      length of room ahead and behind. A press is applied at the start of its frame.
    - The front horse chooses first. The client runs the same steps, so screen and server agree.
    probe=(horse name, direction) asks whether that press would be allowed right after `upto` frames.
    Returns (positions, extra rank points by furlong, lane values, probe answer)."""
    result = room["result"]
    bend, horses, D = result["bend"], result["horses"], result["distance"]
    count, total = len(horses), result["distance"] * RACE_FPS
    stop = total if upto is None else max(0, min(total, int(upto)))
    events = room.get("power_events", [])
    beyond, strength = bend.get("beyond"), bend.get("strength", 1.0)
    pe = [dict() for _ in horses]
    spurs = [[] for _ in horses]
    for i, h in enumerate(horses):
        for e in events:
            if e["horse"] != h["name"] or e.get("power") == "shield":
                continue
            if e.get("power") == "spur":
                spurs[i].append((e["start_frame"], e["end_frame"]))
            for fs in range(max(0, int(e["start_frame"])), min(total, int(math.ceil(e["end_frame"])))):
                ov = power_event_overlap(events, e, fs, fs + 1)
                if ov:
                    pe[i].setdefault(fs, []).append((e, ov))
    base_ranks = [h.get("base_ranks", h["ranks"]) for h in horses]
    sup = [dict() for _ in horses]                  # Super mode: frames where another horse's Whip / Spur pushes this horse down one rank
    if room.get("super_mode") and events:
        by_name = {h["name"]: h for h in horses}
        for e in events:
            if e.get("power") not in ("whip", "spur", "push"):
                continue
            for fs in range(max(0, int(e["start_frame"])), min(total, int(math.ceil(e["end_frame"])))):
                for i, h in enumerate(horses):
                    c = super_cost([e], by_name, h["name"], min(D - 1, fs // RACE_FPS), fs, fs + 1, count)
                    if c:
                        sup[i][fs] = sup[i].get(fs, 0.0) + c
    lane_no = [int(h.get("start_lane", i + 1)) for i, h in enumerate(horses)]
    idx = {h["name"]: i for i, h in enumerate(horses)}
    manual = {idx[n] for n in (bend.get("manual") or []) if n in idx}          # Auto is off: only presses move the horse
    steer = {idx[n] for n in (bend.get("steer") or bend.get("manual") or []) if n in idx} | manual   # every human horse can press In / Out
    hold = [-1] * count                                                         # after a press, an auto horse waits one furlong before moving by itself again
    cmds = {}
    for e in room.get("lane_events", []):
        cmds.setdefault(int(e["frame"]), []).append(e)
    M = BEND_LANE_MOVE
    pos = [0.0] * count
    lane20 = [x * M for x in lane_no]
    tgt20 = lane20[:]
    extra = [[0.0] * D for _ in horses]

    def build_occ():
        occ = {}
        for j in range(count):
            for ln in {lane20[j] // M, -(-lane20[j] // M), tgt20[j] // M}:
                occ.setdefault(ln, []).append(j)
        return occ

    def room_in(occ, lane_wanted, i, steps=None):
        # one length of room ahead and behind; one and a half when the horse behind is faster, or this horse is faster than the one ahead
        for j in occ.get(lane_wanted, ()):
            if j == i:
                continue
            d = pos[j] - pos[i]
            if d >= 0:
                need = BEND_LANE_ZONE if steps is not None and steps[i] > steps[j] else BEND_LANE_GAP
                if d < need:
                    return False
            else:
                need = BEND_LANE_BEHIND if steps is not None and steps[j] > steps[i] else BEND_LANE_GAP
                if -d < need:
                    return False
        return True

    def press_ok(i, direction):
        want = tgt20[i] // M + (1 if direction > 0 else -1)
        return 1 <= want <= count and room_in(build_occ(), want, i), want

    for fr in range(stop):
        f = fr // RACE_FPS
        for e in cmds.get(fr, ()):
            i = idx.get(e["horse"])
            if i is not None and i in steer:
                ok, want = press_ok(i, e["dir"])
                if ok:
                    tgt20[i] = want * M
                    hold[i] = fr + RACE_FPS
        turn = bend_on_turn(bend, D, fr)
        istep, ex = [0.0] * count, [0.0] * count
        for i in range(count):
            base = base_ranks[i][min(f, D - 1)]
            step = RACE_BASE - base
            for ev, ov in pe[i].get(fr, ()):
                shifted = event_rank(ev, base, count)
                step += (base - shifted) * ov
            step -= sup[i].get(fr, 0.0)
            if turn and not any(a <= fr < b for a, b in spurs[i]):
                ex[i] = bend_extra(count, base, lane20[i] / M, beyond, strength)
                step -= ex[i]
            istep[i] = step
        cand = [pos[i] + istep[i] for i in range(count)]
        # following: nobody may come closer than one length to the horse in front of it in the same lane
        lk = [int(math.floor(lane20[i] / M + 0.5)) for i in range(count)]
        front = {}
        for i in sorted(range(count), key=lambda k: (-cand[k], lane_no[k])):
            lim = front.get(lk[i])
            if lim is not None and cand[i] > lim - BEND_LANE_GAP:
                ex[i] += cand[i] - (lim - BEND_LANE_GAP)
                cand[i] = lim - BEND_LANE_GAP
            front[lk[i]] = cand[i]
        pos = cand
        for i in range(count):
            extra[i][f] += ex[i]
        # automatic lane decisions, front horse first (manual horses wait for a press)
        occ = build_occ()
        for i in sorted(range(count), key=lambda k: (-pos[k], lane_no[k])):
            if i in manual or lane20[i] != tgt20[i] or fr < hold[i]:
                continue
            cur = lane20[i] // M
            moved = None
            stretch = fr >= (D - max(2.0, bend.get("chute") or 0)) * RACE_FPS      # last two furlongs (the whole long finish straight when there is one): nobody drifts to the rail, and any horse with a horse right ahead looks for open lane to attack
            if cur > 1 and not stretch and room_in(occ, cur - 1, i, istep):
                moved = cur - 1
            elif cur < count and any(j != i and 0 < pos[j] - pos[i] < BEND_LANE_ZONE and (stretch or istep[i] > istep[j]) for j in occ.get(cur, ())) \
                    and room_in(occ, cur + 1, i, istep):
                moved = cur + 1
            if moved is not None:
                tgt20[i] = moved * M
                occ.setdefault(moved, []).append(i)
        for i in range(count):
            if lane20[i] != tgt20[i]:
                lane20[i] += 1 if tgt20[i] > lane20[i] else -1
    answer = None
    if probe is not None:
        i = idx.get(probe[0])
        answer = bool(i is not None and i in steer and press_ok(i, probe[1])[0])
    return pos, extra, [x / M for x in lane20], answer


def bend_info(track, distance, chute=0):
    b = BEND_TRACKS.get(track)
    return dict(track=track, lap=b["lap"], finish=bend_finish(track, distance, chute), turns=[list(t) for t in b["turns"]], chute=float(chute)) if b else None


def bend_on_turn(bend, distance, frame_start):
    """True when the middle of this 1/50 furlong is on a turn of the course (the long finish straight has none)."""
    if bend.get("chute") and frame_start >= (distance - bend["chute"]) * RACE_FPS:
        return False
    s = (bend["finish"] - distance + (frame_start + 0.5) / RACE_FPS) % bend["lap"]
    return any(a <= s < e for a, e in bend["turns"])


def event_rank(event, base, count):
    """The rank a horse runs in while a power is on it. Push holds an absolute rank (never worse than the horse's own);
    the other powers move the rank by their shift."""
    if event.get("hold") is not None:
        return min(base, max(0.0, min(count - 1.0, float(event["hold"]))))
    return max(0, min(count - 1, base + event["shift"]))


def super_cost(events, by_name, name_i, f, start, end, count):
    """Super mode: when another horse's Whip, Spur or Push lifts it past this horse (this horse's rank is between the other
    horse's new rank and its old one), this horse drops one rank for as long as the power lasts. Returns rank-frames."""
    hi = by_name.get(name_i)
    if hi is None:
        return 0.0
    base_i = hi.get("base_ranks", hi["ranks"])[f]
    total = 0.0
    for e in events:
        if e.get("power") not in ("whip", "spur", "push") or e["horse"] == name_i:
            continue
        k = by_name.get(e["horse"])
        if k is None:
            continue
        ov = power_event_overlap(events, e, start, end)
        if not ov:
            continue
        base_k = k.get("base_ranks", k["ranks"])[f]
        if event_rank(e, base_k, count) <= base_i < base_k:
            total += ov
    return total


def spur_active(events, name, frame):
    """True while a Spur is running on this horse: Track bend mode charges no lane cost during those frames."""
    return any(e["horse"] == name and e.get("power") == "spur" and e["start_frame"] <= frame < e["end_frame"] for e in events)


def bend_extra(count, base, lane, beyond=False, strength=1.0):
    """How many rank places worse a horse in this lane runs on a full turn. Normally never past last place; with `beyond`
    (host option) the lane cost is added on top of the rank with no limit."""
    cost = max(0.0, float(lane or 1) - 1.0) * float(strength)
    return float(cost) if beyond else max(0.0, min(count - 1.0, base + cost) - base)
POWER_TYPES = {"whip", "spur", "block", "shield"}
POWER_EFFECT_TYPES = {"whip", "spur", "block"}
DEFAULT_POWER_EFFECTS = {"whip": 0.5, "spur": 1.0, "block": 0.5}      # share of the field a power moves a horse: Spur reaches rank 0, Whip and Block are half of that
SILKS_COLOUR_IDS = set(range(1, 25))
SILKS_CAP_PATTERNS = {0, 1, 2, 3, 5}


def clean_silks(value):
    if not isinstance(value, dict):
        raise Err("Choose a valid silks design.")
    fields = {"jacket": (1, 24), "sleeves": (1, 24), "trousers": (1, 24), "cap": (1, 24),
              "jacket_pattern": (0, 19), "jacket_second": (0, 24),
              "cap_pattern": (0, 5), "cap_second": (0, 24)}
    out = {}
    for key, (minimum, maximum) in fields.items():
        item = value.get(key)
        if isinstance(item, bool) or not isinstance(item, int) or not minimum <= item <= maximum:
            raise Err("Silks colours and patterns are outside the allowed choices.")
        out[key] = item
    if out["cap_pattern"] not in SILKS_CAP_PATTERNS:
        raise Err("Choose one of the five available cap patterns.")
    for pattern_key, second_key, main_key in (("jacket_pattern", "jacket_second", "jacket"),
                                               ("cap_pattern", "cap_second", "cap")):
        if out[pattern_key] == 0 and out[second_key] != 0:
            raise Err("A second colour is only used with a pattern.")
        if out[second_key] and out[second_key] == out[main_key]:
            raise Err("Choose a different second colour for a visible pattern.")
    return out


def clean_horse_colors(value):
    if not isinstance(value, dict):
        raise Err("Choose valid horse colors.")
    out = {}
    for key in ("coat", "mane", "markings_color"):
        color = str(value.get(key) or "").strip().lower()
        if color and not re.fullmatch(r"#[0-9a-f]{6}", color):
            raise Err("Horse colors must be valid six-digit colors.")
        out[key] = color
    out["markings"] = str(value.get("markings") or "plain")
    if out["markings"] not in {"plain", "spots", "dapple", "pinto", "roan"}:
        raise Err("Choose one of the available coat markings.")
    return out


HORSE_DESIGN_COUNT = 12  # assets/Horse1-12.gif are the distinct default looks; 13-24 repeat them with other numbers


def clean_horse_design(value):
    """0 = the default horse for the runner's lane; 1-12 = one of the default horse artworks."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= HORSE_DESIGN_COUNT:
        raise Err("Choose one of the default horses.")
    return value


RACE_TRACK_LOOKS = ["classic", "bluegrass", "goldenpalms", "spasprings", "coralbay", "chesapeake", "lonestar", "magnolia",
                    "saguaro", "evergreen", "lakeshore", "aspenridge", "ozark", "hoosier",
                    "silvermirage", "smokymountain", "olddominion", "riverboat", "palmetto",
                    "bigsky", "aloha", "baycolony", "greatlakes"]  # background looks; the running surface is the same on all
RACE_TRACKS = set(RACE_TRACK_LOOKS) | {"random"}  # "random" picks a new look for every race
RACE_GROUND_LOOKS = ["hard", "firm", "good", "soft", "heavy", "dirt", "sand", "wetdirt"]  # the going shown under the horses; looks only, never changes scoring
RACE_TRACK_GROUNDS = {
    "classic": ["hard", "firm", "good", "soft", "heavy", "dirt", "sand", "wetdirt"],
    "bluegrass": ["hard", "firm", "good", "soft", "heavy", "dirt", "wetdirt"],
    "goldenpalms": ["hard", "firm", "good", "dirt"],
    "spasprings": ["firm", "good", "soft", "dirt", "wetdirt"],
    "coralbay": ["firm", "good", "soft", "dirt", "wetdirt"],
    "chesapeake": ["good", "soft", "heavy", "dirt", "wetdirt"],
    "lonestar": ["hard", "firm", "dirt"],
    "magnolia": ["good", "soft", "heavy", "dirt", "wetdirt"],
    "saguaro": ["hard", "firm", "dirt", "sand"],
    "evergreen": ["good", "soft", "heavy", "wetdirt"],
    "lakeshore": ["firm", "good", "soft", "dirt"],
    "aspenridge": ["firm", "good", "dirt"],
    "ozark": ["good", "soft", "dirt", "wetdirt"],
    "hoosier": ["firm", "good", "soft", "dirt"],
    "silvermirage": ["hard", "firm", "dirt", "sand"],
    "smokymountain": ["good", "soft", "heavy"],
    "olddominion": ["firm", "good", "soft", "heavy"],
    "riverboat": ["good", "soft", "dirt", "wetdirt"],
    "palmetto": ["firm", "good", "soft", "sand"],
    "bigsky": ["hard", "firm", "dirt"],
    "aloha": ["firm", "good", "soft", "sand"],
    "baycolony": ["good", "soft", "heavy", "wetdirt"],
    "greatlakes": ["firm", "good", "sand"],
}  # grounds that suit each track; "random" picks from these
RACE_GROUNDS = set(RACE_GROUND_LOOKS) | {"random"}
# Weather over the race: looks only, never changes scoring. "auto" picks weather that suits the ground
# (rain on soft, heavy or wet dirt; sun on fast ground); a chosen weather makes a random ground pick a going that suits it.
RACE_WEATHER_LOOKS = ["sunny", "cloudy", "rain"]
RACE_WEATHERS = set(RACE_WEATHER_LOOKS) | {"auto", "random"}
WEATHER_GROUNDS = {"sunny": {"hard", "firm", "good", "dirt", "sand"}, "rain": {"good", "soft", "heavy", "wetdirt"}}


def weather_for_ground(ground, rnd=random):
    """the weather that suits a ground: wet going is usually raining, fast going usually sunny."""
    if ground in ("soft", "heavy", "wetdirt"):
        return rnd.choices(["rain", "cloudy"], [60, 40])[0]
    if ground == "good":
        return rnd.choices(["sunny", "cloudy", "rain"], [40, 45, 15])[0]
    return rnd.choices(["sunny", "cloudy"], [75, 25])[0]
HORSE_COAT_CHOICES = {
    "body": {"bay", "darkbay", "chestnut", "liver", "black", "grey", "dapple", "white",
             "palomino", "buckskin", "dun", "redroan", "blueroan",
             "sealbrown", "cremello", "champagne", "fleabitten", "bayroan", "rosegrey"},
    "mane": {"black", "brown", "flaxen", "silver", "same"},
    "legs": {"body", "black"},
    "socks": {"none", "socks", "stockings"},
    "face": {"none", "star", "stripe", "blaze"},
    "pattern": {"none", "leopard", "blanket", "tobiano", "overo", "sabino"},
}
# parts added later may be missing from coats saved before them: they take this value
HORSE_COAT_OPTIONAL = {"pattern": "none"}


def clean_horse_coat(value):
    """None = use the chosen default horse; otherwise natural coat parts painted on the default horse artwork."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise Err("Choose a valid horse coat.")
    out = {}
    for key, allowed in HORSE_COAT_CHOICES.items():
        item = value.get(key, HORSE_COAT_OPTIONAL.get(key))
        if item not in allowed:
            raise Err("Horse coat colours are outside the allowed natural choices.")
        out[key] = item
    return out


def default_horse_colors():
    return {"coat": "", "mane": "", "markings": "plain", "markings_color": "#f5f5f5"}


def silks_signature(value):
    try:
        return json.dumps(clean_silks(value), sort_keys=True, separators=(",", ":"))
    except Err:
        return ""


def default_silks(index):
    i = int(index) % 24
    jacket = i + 1
    jacket_second = ((i + 12) % 24) + 1
    cap = ((i + 15) % 24) + 1
    cap_second = ((i + 3) % 24) + 1
    cap_patterns = (0, 1, 2, 3, 5)
    cap_pattern = cap_patterns[i % len(cap_patterns)]
    return dict(jacket=jacket, sleeves=((i + 8) % 24) + 1, trousers=((i + 5) % 24) + 1,
                cap=cap, jacket_pattern=i % 10, jacket_second=jacket_second if i % 10 else 0,
                cap_pattern=cap_pattern, cap_second=cap_second if cap_pattern else 0)


def available_default_silks(players):
    taken = {silks_signature(p.get("silks")) for p in players if p.get("silks")}
    for index in range(24):
        design = default_silks(index)
        if silks_signature(design) not in taken:
            return design
    return default_silks(secrets.randbelow(24))


def power_counts(distance):
    """Set standard power allowances; optional Shield starts disabled."""
    whips = max(1, (int(distance) + 2) // 3)
    return {"whip": whips, "spur": max(1, (whips + 2) // 3), "block": max(1, (whips + 1) // 2), "shield": 0}


def clean_power_counts(values, distance):
    defaults = power_counts(distance)
    if not isinstance(values, dict):
        return defaults
    out = {}
    for kind in POWER_TYPES:
        value = values.get(kind, defaults[kind])
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 24:
            raise Err("Power counts must be whole numbers from 0 to 24.")
        out[kind] = value
    return out


def player_power_counts(room, player):
    """A player's own starting powers: the room's counts, except the host's own unsaved counts (typed but not saved for everyone)."""
    counts = room_power_counts(room)
    mine = room.get("host_power_counts")
    if mine and player.get("token") == room.get("host"):
        counts.update({k: v for k, v in mine.items() if k in ("whip", "spur", "block")})
        counts["push"] = counts["whip"] if room.get("push_on") else 0
    return counts


def room_power_counts(room):
    counts = clean_power_counts(room.get("power_count_settings"), room["distance"])
    counts["shield"] = 1 if room.get("shield_enabled", False) else 0
    counts["push"] = counts["whip"] if room.get("push_on") else 0       # optional Push: as many uses as Whip
    return counts


def clean_power_effects(values, fallback=None):
    base = fallback or DEFAULT_POWER_EFFECTS
    out = {}
    for kind in POWER_EFFECT_TYPES:
        try:
            value = float(values.get(kind, base[kind])) if isinstance(values, dict) else float(base[kind])
        except (TypeError, ValueError):
            value = float(base[kind])
        out[kind] = max(0.0, min(1.0, value)) if math.isfinite(value) else float(base[kind])
    return out
AI_NAMES = ["Thunder Bolt", "Silver Arrow", "Desert Wind", "Night Rider", "Golden Gate", "Storm Chaser", "Red Comet",
            "Blue Lagoon", "Iron Duke", "Lucky Star", "Wild Flame", "Misty Lane", "Royal Quest", "Shadow Dancer"]



HORSE_COLORS = ["#d62828", "#1d6fb8", "#2a9d3f", "#f4a300", "#8e44ad", "#00a6a6", "#e75480", "#7a5230", "#455a64", "#9acd32", "#ff7f50", "#3f51b5"]
JOCKEYS = ["A. Rider", "B. Swift", "C. Morgan", "D. Patel", "E. Novak", "F. Ortiz", "G. Lindqvist", "H. Okafor", "I. Tanaka", "J. Silva"]
STYLES = ["front runner", "stalker", "closer", "even"]


def make_speeds(D, rnd, style=None):
    """24 speed values (like the StableKing horse page): higher = faster on that furlong. Used only to break ties in training."""
    style = style or rnd.choice(STYLES)
    base = rnd.randint(95, 125)
    out = []
    for f in range(24):
        t = f / 23.0
        shape = {"front runner": 22 * (1 - t) - 8, "stalker": 14 * (1 - abs(2 * t - 1)) - 4, "closer": 22 * t - 12, "even": 0}[style]
        out.append(int(max(60, min(160, base + shape + rnd.gauss(0, 7)))))
    return style, out


def random_jockey_name(rnd):
    names = [j["name"] for j in JOCKEY_CATALOG if isinstance(j, dict) and j.get("name")]
    return rnd.choice(names or JOCKEYS)


def stable_ai_jockey_name(horse_name):
    names = [j["name"] for j in JOCKEY_CATALOG if isinstance(j, dict) and j.get("name")]
    return random.Random("ai-jockey:" + str(horse_name)).choice(names or JOCKEYS)


def jockey_speeds(name):
    profile = JOCKEY_BY_NAME.get(str(name))
    speeds = profile.get("speeds") if isinstance(profile, dict) else None
    if isinstance(speeds, list) and len(speeds) == 24:
        try:
            return [int(float(x)) for x in speeds]
        except (TypeError, ValueError):
            pass
    # Deterministic fallback: a jockey's name always maps to the same 24 speeds.
    return make_speeds(24, random.Random("jockey:" + str(name)), "even")[1]


def make_jockey(name):
    return dict(name=name, speeds=jockey_speeds(name))


def player_jockey_name(player):
    if player.get("jockey_choice"):
        return player["jockey_choice"]
    if not player.get("jockey_random"):
        own = player.get("own_horse") or {}
        saved = (own.get("jockey") or {}).get("name")
        player["jockey_random"] = saved or random_jockey_name(random.Random(secrets.randbits(64)))
    return player["jockey_random"]


def apply_player_jockey(player):
    if player.get("horse"):
        player["horse"]["jockey"] = make_jockey(player_jockey_name(player))


def make_horse(name, rnd, color, jockey_name=None):
    style, sp = make_speeds(24, rnd)
    j = jockey_name or random_jockey_name(rnd)
    return dict(name=name, color=color, style=style, speeds=sp, jockey=make_jockey(j))


def make_roster_horse(horse_id, rnd, color, jockey_name=None, distance=12):
    profile = HORSE_BY_ID.get(str(horse_id))
    if not profile:
        raise Err("Choose a horse from the list.")
    plan_info = profile.get("plans", {}).get(str(distance))
    if not plan_info:
        raise Err("This horse has no saved training to use. Choose another horse.")
    speeds = profile.get("speed")
    if not isinstance(speeds, list) or len(speeds) < 24:
        style, speeds = make_speeds(24, rnd)
    else:
        style = "roster"
        speeds = [int(float(x)) for x in speeds[:24]]
    jname = jockey_name or random_jockey_name(rnd)
    return dict(name=profile["name"], stable=profile.get("stable", ""), roster_id=str(horse_id),
                roster_quality=plan_info.get("quality", "estimate"), color=color, style=style, speeds=speeds,
                jockey=make_jockey(jname))


# Limited training shift game: from the second race a player starts from last race's training and may move only
# shift_limit points: first take points away (and lock), then give exactly as many back to other furlongs (and lock).
# One restart from last race's training is allowed; the second try is locked for good.
SHIFT_TRIES = 2


def shift_base(room, player):
    if not room.get("shift_mode") or room.get("solo_mode") or room.get("horse_mode", "own") != "own":
        return None
    base = player.get("last_plan")
    return base if isinstance(base, list) and len(base) == room["distance"] and valid_plan(base, room["distance"]) else None


def shift_reset(player):
    player.update(shift_stage="down", shift_low=None, shift_tries=1)


def player_ready(room, player):
    if room.get("solo_mode"):
        plans = player.get("solo_plans", [])
        return bool(player.get("solo_horses") and len(plans) == len(player["solo_horses"])
                    and all(valid_plan(plan, room["distance"]) for plan in plans))
    return bool(player.get("horse") and (room.get("horse_mode", "own") != "own" or player.get("plan") is not None))


def assign_random_roster(room, redraw=True):
    existing = {p["horse"].get("roster_id") for p in room["players"] if p.get("horse") and p["horse"].get("roster_id")}
    candidates = [str(i) for i, h in enumerate(HORSE_CATALOG) if h.get("plans", {}).get(str(room["distance"])) and (redraw or str(i) not in existing)]
    random.SystemRandom().shuffle(candidates)
    needs = len(room["players"]) if redraw else sum(not p.get("horse") or not p["horse"].get("roster_id") for p in room["players"])
    if len(candidates) < needs:
        raise Err("Not enough horses have a training at this distance.")
    assigned = 0
    for i, p in enumerate(room["players"]):
        if not redraw and p.get("horse") and p["horse"].get("roster_id"):
            continue
        p["horse"] = make_roster_horse(candidates[assigned], random.Random(secrets.randbits(64)), HORSE_COLORS[i % len(HORSE_COLORS)], player_jockey_name(p), room["distance"])
        p["plan"] = None
        assigned += 1


# ---------- race logic (pure functions, easy to test) ----------
def valid_plan(plan, D):
    return (isinstance(plan, list) and len(plan) == D and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 100 for x in plan)
            and sum(plan) == 100)


def to100(weights):
    """float weights -> whole numbers that add up to exactly 100 (largest remainder)."""
    s = sum(weights) or 1.0
    q = [w * 100.0 / s for w in weights]
    r = [int(x) for x in q]
    for i in sorted(range(len(q)), key=lambda i: -(q[i] - r[i]))[:100 - sum(r)]:
        r[i] += 1
    return r


def ai_plan(D, rnd):
    """a random AI training in one of several styles that real stables use."""
    style = rnd.choice(["flat", "levels", "spikes", "equal", "front", "back", "blocks"])
    if style == "flat":
        w = [rnd.uniform(0.7, 1.3) for _ in range(D)]
    elif style == "levels":
        lv = [rnd.uniform(0.3, 2.2) for _ in range(3)]
        w = [rnd.choice(lv) for _ in range(D)]
    elif style == "spikes":
        w = [rnd.uniform(0.4, 1.0) for _ in range(D)]
        for f in rnd.sample(range(D), min(D, rnd.randint(2, 4))):
            w[f] = rnd.uniform(2.5, 4.0)
    elif style == "equal":
        W = D // 2 + 1
        on = set(rnd.sample(range(D), W))
        w = [1.0 if f in on else 0.0 for f in range(D)]
    elif style == "front":
        w = [1.6 - 1.2 * f / max(1, D - 1) + rnd.uniform(-.2, .2) for f in range(D)]
    elif style == "back":
        w = [0.4 + 1.2 * f / max(1, D - 1) + rnd.uniform(-.2, .2) for f in range(D)]
    else:  # blocks: a heavy block and a light block
        a = rnd.randint(0, max(0, D - 3)); b = min(D, a + rnd.randint(2, max(2, D // 2)))
        w = [2.0 if a <= f < b else 0.5 for f in range(D)]
    w = [max(0.0, x) for x in w]
    if sum(w) <= 0:
        w = [1.0] * D
    return to100(w)


def simulate(D, entries, rnd):
    """entries: list of dicts(name, plan, ai, owner, color, style, speeds, jockey). Per furlong: MORE training wins; with EQUAL
    training horse speed + jockey speed decides; if that is equal too, random. Rank 0 = best. Lowest total rank points wins."""
    n = len(entries)
    ranks = [[0] * D for _ in range(n)]
    how = [[""] * D for _ in range(n)]   # "s" = the place was decided by speed after equal training, "r" = random
    for f in range(D):
        tr = [e["plan"][f] for e in entries]
        eff = [e["speeds"][f] + e["jockey"]["speeds"][f] for e in entries]
        order = sorted(range(n), key=lambda i: (-tr[i], -eff[i], rnd.random()))
        for r, i in enumerate(order):
            ranks[i][f] = r
            same = [j for j in range(n) if j != i and tr[j] == tr[i]]
            if same:
                how[i][f] = "r" if any(eff[j] == eff[i] for j in same) else "s"
    totals = [sum(r) for r in ranks]
    order = sorted(range(n), key=lambda i: (totals[i], rnd.random()))
    pos = [0] * n
    for p, i in enumerate(order):
        pos[i] = p + 1
    tie_top = sum(1 for t in totals if t == min(totals)) > 1
    horses = []
    for i, e in enumerate(entries):
        horses.append(dict(stable=e.get("stable", ""), real=e.get("real", False), category=e.get("category", ""), race=e.get("race", ""), date=e.get("date", ""), roster_id=e.get("roster_id"), form=e.get("form", ""), name=e["name"], plan=e["plan"], ai=e["ai"], owner=e["owner"], color=e["color"], style=e["style"],
                           silks=clean_silks(e["silks"]) if e.get("silks") else None,
                           horse_colors=clean_horse_colors(e.get("horse_colors", default_horse_colors())),
                           horse_design=clean_horse_design(e.get("horse_design", 0)),
                           horse_coat=clean_horse_coat(e.get("horse_coat")),
                           jockey=e["jockey"]["name"], speeds=e["speeds"][:D], jspeeds=e["jockey"]["speeds"][:D],
                           ranks=ranks[i][:], base_ranks=ranks[i][:], how=how[i], total=totals[i], position=pos[i], base_position=pos[i]))
    horses.sort(key=lambda h: h["position"])
    return dict(distance=D, horses=horses, tie_for_win=tie_top)


def apply_power_events(room):
    """Re-score only the targeted horse for the exact frame fractions covered by powers."""
    result = room.get("result")
    if not result:
        return
    events = room.get("power_events", [])
    count = len(result["horses"])
    distance = result["distance"]
    bend = result.get("bend")
    moves = bool(bend and bend.get("moves"))
    sim_extra = bend_simulate(room)[1] if moves else None
    by_name_all = {h["name"]: h for h in result["horses"]}
    for hi, horse in enumerate(result["horses"]):
        base = horse.get("base_ranks", horse["ranks"])
        scores = []
        cost = 0.0
        for f in range(distance):
            start, end = f * RACE_FPS, (f + 1) * RACE_FPS
            value = float(base[f])
            if moves:
                extra = sim_extra[hi][f] / RACE_FPS
                value += extra
                cost += extra
            elif bend:
                turn_frames = sum(1 for fr in range(start, end) if bend_on_turn(bend, distance, fr) and not spur_active(events, horse["name"], fr))
                extra = bend_extra(count, base[f], horse.get("start_lane", 1), bend.get("beyond"), bend.get("strength", 1.0)) * turn_frames / RACE_FPS
                value += extra
                cost += extra
            for event in events:
                if event["horse"] != horse["name"] or event.get("power") == "shield":
                    continue
                overlap = power_event_overlap(events, event, start, end)
                if overlap:
                    shifted = event_rank(event, base[f], count)
                    value += (shifted - base[f]) * overlap / RACE_FPS
            if room.get("super_mode") and events:
                value += super_cost(events, by_name_all, horse["name"], f, start, end, count) / RACE_FPS
            scores.append(round(value, 2))
        if bend:
            horse["bend_cost"] = round(cost, 2)
        horse["ranks"] = scores
        total = round(sum(scores), 2)
        horse["total"] = int(total) if total.is_integer() else total
    order = sorted(result["horses"], key=lambda horse: (horse["total"], horse.get("base_position", horse["position"])))
    for position, horse in enumerate(order, 1):
        horse["position"] = position
    result["horses"] = order
    result["tie_for_win"] = sum(horse["total"] == order[0]["total"] for horse in order) > 1
    update_race_points(room)


PR_MAX = 200


def pr_change(place, n):
    """Performance Rating change for a place in a race of n horses: 1st +n, 2nd +n/2 (up), 3rd +n/5 (rounded), 4th 0, 5th or lower -1."""
    if place == 1:
        return n
    if place == 2:
        return -(-n // 2)
    if place == 3:
        return int(n / 5 + 0.5)
    if place == 4:
        return 0
    return -1


def pr_info(room):
    """Each horse's PR before this race, its change and its PR after (capped 0 to 200); None when PR is off."""
    result = room.get("result")
    if not result or not room.get("pr_on") or room.get("solo_mode"):
        return None
    n, store, start = len(result["horses"]), room.get("pr", {}), int(room.get("pr_start", 65))
    out = {}
    for h in result["horses"]:
        before = int(store.get(h["name"], start))
        after = max(0, min(PR_MAX, before + pr_change(int(h["position"]), n)))
        out[h["name"]] = dict(before=before, delta=after - before, after=after)
    return out


def update_race_points(room):
    """One game point per horse beaten; last place receives zero."""
    result = room.get("result")
    if not result or not room.get("points_enabled"):
        return
    field_size = len(result["horses"])
    for horse in result["horses"]:
        horse["points_earned"] = max(0, field_size - int(horse["position"]))


def power_event_overlap(events, event, start, end):
    overlap_start = max(start, event["start_frame"])
    overlap_end = min(end, event["end_frame"])
    overlap = max(0.0, overlap_end - overlap_start)
    if not overlap or event.get("power") != "block":
        return overlap
    # Shield cancels Block only while both effects overlap.
    protected = []
    for shield in events:
        if shield.get("power") != "shield" or shield.get("horse") != event.get("horse"):
            continue
        left = max(overlap_start, shield["start_frame"])
        right = min(overlap_end, shield["end_frame"])
        if right > left:
            protected.append((left, right))
    if not protected:
        return overlap
    protected.sort()
    covered = 0.0
    left, right = protected[0]
    for next_left, next_right in protected[1:]:
        if next_left <= right:
            right = max(right, next_right)
        else:
            covered += right - left
            left, right = next_left, next_right
    covered += right - left
    return max(0.0, overlap - covered)


def current_race_positions(room, frame):
    """Reconstruct live positions using the viewer's 50-frame furlong movement rule."""
    result = room["result"]
    horses = result["horses"]
    distance = result["distance"]
    count = len(horses)
    positions = {horse["name"]: 0.0 for horse in horses}
    by_name_cur = {horse["name"]: horse for horse in horses}
    events = room.get("power_events", [])
    if result.get("bend", {}).get("moves"):
        sim_pos = bend_simulate(room, frame)[0]
        return {horse["name"]: sim_pos[i] for i, horse in enumerate(horses)}
    for frame_start in range(max(0, math.ceil(frame))):
        fraction = max(0.0, min(frame, frame_start + 1) - frame_start)
        if not fraction:
            continue
        frame_number = frame_start + 1
        furlong = (frame_number - 1) // RACE_FPS
        for horse in horses:
            if frame_number > distance * RACE_FPS:
                positions[horse["name"]] += (RACE_BASE - RACE_RUNON) * fraction
                continue
            base_ranks = horse.get("base_ranks", horse["ranks"])
            base = base_ranks[min(furlong, distance - 1)]
            positions[horse["name"]] += (RACE_BASE - base) * fraction
            if result.get("bend") and bend_on_turn(result["bend"], distance, frame_start) and not spur_active(events, horse["name"], frame_start):
                positions[horse["name"]] -= bend_extra(count, base, horse.get("start_lane", 1), result["bend"].get("beyond"), result["bend"].get("strength", 1.0)) * fraction
            for event in events:
                if event["horse"] != horse["name"] or event.get("power") == "shield":
                    continue
                overlap = power_event_overlap(events, event, frame_start, frame_start + 1)
                if overlap:
                    shifted = event_rank(event, base, count)
                    positions[horse["name"]] += (base - shifted) * overlap
            if room.get("super_mode") and events:
                positions[horse["name"]] -= super_cost(events, by_name_cur, horse["name"], furlong, frame_start, frame_start + 1, count)
    return positions


def advance_ai_powers(room, frame):
    """Let AI spend finite powers at spaced decision points during live play."""
    rc = room.get("rc")
    if (not room.get("ai_use_powers") or not rc or rc.get("state") != "play"
            or rc.get("replaying") or not room.get("result") or frame < 0):
        return
    result = room["result"]
    distance = result["distance"]
    finish = distance * RACE_FPS
    count = len(result["horses"])
    limits = room_power_counts(room)
    interval = max(RACE_FPS, finish // (sum(limits.values()) + 1))
    inventories = room.setdefault("ai_powers", {})
    next_frames = room.setdefault("ai_next_power_frame", {})
    rotations = room.setdefault("ai_power_rotation", {})
    positions = None
    for horse in result["horses"]:
        if not horse.get("ai"):
            continue
        name = horse["name"]
        inventory = inventories.setdefault(name, dict(limits))
        live_events = [e for e in room.get("power_events", []) if e["start_frame"] <= frame < e["end_frame"]]
        if (room.get("shield_enabled") and inventory.get("shield", 0) > 0
                and frame < finish
                and any(e.get("power") == "block" and e["horse"] == name for e in live_events)
                and not any(e.get("power") == "shield" and e["horse"] == name for e in live_events)):
            duration = min(room.get("shield_duration", 1) * RACE_FPS, finish - frame)
            room.setdefault("power_events", []).append(dict(power="shield", horse=name, by=name, ai=True, shift=0,
                start_frame=frame, end_frame=frame + duration))
            inventory["shield"] -= 1
            apply_power_events(room)
            positions = None
        next_frame = next_frames.setdefault(name, RACE_FPS + random.randint(0, max(0, interval - 1)))
        while next_frame <= frame and next_frame < finish:
            next_frames[name] = next_frame + interval
            base_ranks = horse.get("base_ranks", horse["ranks"])
            furlong = min(distance - 1, int(next_frame // RACE_FPS))
            rank = base_ranks[furlong]
            active_events = [e for e in room.get("power_events", []) if e["start_frame"] <= next_frame < e["end_frame"]]
            incoming_block = any(e.get("power") == "block" and e["horse"] == name for e in active_events)
            active_shield = any(e.get("power") == "shield" and e["horse"] == name for e in active_events)
            shield_duration = room.get("shield_duration", 1) * RACE_FPS
            if (room.get("shield_enabled") and inventory.get("shield", 0) > 0 and incoming_block
                    and not active_shield and next_frame < finish):
                shield_duration = min(shield_duration, finish - next_frame)
                room.setdefault("power_events", []).append(dict(power="shield", horse=name, by=name, ai=True, shift=0,
                    start_frame=next_frame, end_frame=next_frame + shield_duration))
                inventory["shield"] -= 1
                apply_power_events(room)
                positions = None
            elif not any(e["horse"] == name and e.get("power") != "shield" for e in active_events):
                if positions is None:
                    positions = current_race_positions(room, next_frame)
                ahead = sorted((positions[h["name"]] - positions[name], h["name"])
                               for h in result["horses"] if h["name"] != name and positions[h["name"]] > positions[name])
                rotation = rotations.get(name, 0)
                choices = ["whip", "spur", "block"]
                choices = choices[rotation % len(choices):] + choices[:rotation % len(choices)]
                for kind in choices:
                    if inventory.get(kind, 0) <= 0 or next_frame >= finish:
                        continue
                    target = name
                    if kind in ("whip", "spur"):
                        if rank <= 0:
                            continue
                        improvement = count * room.get("power_effects", DEFAULT_POWER_EFFECTS)[kind]
                        if max(0, rank - improvement) >= rank:
                            continue
                        shift = -improvement
                    else:
                        shift = count * room.get("power_effects", DEFAULT_POWER_EFFECTS)[kind]
                        target = next((candidate for _, candidate in ahead
                                       if not any(e.get("power") == "shield" and e["horse"] == candidate and e["start_frame"] <= next_frame < e["end_frame"]
                                                   for e in room.get("power_events", []))
                                       and not any(e["horse"] == candidate and e["start_frame"] <= next_frame < e["end_frame"] for e in room.get("power_events", []))), None)
                        if target is None:
                            continue
                    room.setdefault("power_events", []).append(dict(power=kind, horse=target, by=name, ai=True,
                        shift=shift, start_frame=next_frame, end_frame=min(next_frame + RACE_FPS, finish)))
                    inventory[kind] -= 1
                    rotations[name] = rotation + 1
                    apply_power_events(room)
                    positions = None
                    break
            next_frame = next_frames[name]


# ---------- rooms ----------
def code_new():
    while True:
        c = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
        if c not in ROOMS:
            return c


def purge():
    now = time.time()
    for c in [c for c, r in ROOMS.items() if now - r["touched"] > ROOM_TTL]:
        del ROOMS[c]


def clean_name(s):
    s = " ".join(str(s or "").split())[:20]
    return s


def room_state(room, token):
    me = next((p for p in room["players"] if p["token"] == token), None)
    solo_horses = me.get("solo_horses", []) if me and room.get("solo_mode") else []
    human_names = room_human_horse_names(room)
    max_ai = min(MAX_AI, MAX_RUNNERS - (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"])))
    if AI_CATEGORY_INDEX:
        max_ai = min(max_ai, len(ai_category_candidates(room["distance"], room.get("ai_categories", []), human_names, room_human_stables(room))))
    field_size = (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"])) + room["ai"]
    st = dict(code=room["code"], phase=room["phase"], track=room.get("track", "classic"), bend_mode=bool(room.get("bend_mode")), bend_demo=bool(room.get("bend_demo")), bend_beyond=bool(room.get("bend_beyond")), bend_moves=bool(room.get("bend_moves")), bend_strength=float(room.get("bend_strength", 1.0)), bend_tracks=sorted(BEND_TRACKS), bend_chute=bool(room.get("bend_chute")), push_on=bool(room.get("push_on")), power_anim=bool(room.get("power_anim", True)), super_mode=bool(room.get("super_mode", False)), push_len=float(room.get("push_len", 0.25)), push_loss=float(room.get("push_loss", 1)), bend_distances=(bend_distances(room.get("track"), BEND_CHUTE if room.get("bend_chute") else 0) if room.get("track") in BEND_TRACKS else None), bend_finish=(bend_finish(room.get("track"), room["distance"], BEND_CHUTE if room.get("bend_chute") else 0) if room.get("track") in BEND_TRACKS else None), ground=room.get("ground", "firm"), weather=room.get("weather", "auto"), look=room.get("look"), distance=room["distance"], ai=room["ai"], round=room["round"],
              solo_mode=bool(room.get("solo_mode")), solo_level=room.get("solo_level", 1), solo_horse_count=room.get("solo_horse_count", 1),
              change_horses_on_replay=bool(room.get("change_horses_on_replay", True)),
              shift_on=bool(room.get("shift_mode", False)), shift_limit=int(room.get("shift_limit", 10)),
              points_enabled=bool(room.get("points_enabled", False)),
              pr_on=bool(room.get("pr_on", False)), pr_start=int(room.get("pr_start", 65)), pr=room.get("pr", {}) if room.get("pr_on") else {},
              pr_race=pr_info(room) if room.get("phase") == "done" else None,
              point_scores=[dict(name=name, points=score) for name, score in sorted(room.get("scores", {}).items(), key=lambda x: (-x[1], x[0].casefold()))],
              host=bool(me and me["token"] == room["host"]), you=me["name"] if me else None,
              players=[dict(name=p["name"], horse=(" / ".join(h["name"] for h in p.get("solo_horses", [])) if room.get("solo_mode") else p["horse"]["name"] if p.get("horse") else "Choose a horse"), color=(p.get("solo_horses", [{}])[0].get("color", HORSE_COLORS[0]) if room.get("solo_mode") else p["horse"]["color"] if p.get("horse") else HORSE_COLORS[0]), silks=p.get("silks"), horse_colors=p.get("horse_colors", default_horse_colors()), horse_design=p.get("horse_design", 0), horse_coat=p.get("horse_coat"), ready=player_ready(room,p), host=p["token"] == room["host"]) for p in room["players"]],
              horse_mode=room.get("horse_mode", "own"), roster_available=bool(HORSE_CATALOG), training_library_available=bool(TRAINING_LIBRARY), jockey_names=[dict(id=i, name=j["name"], stable=j.get("stable", ""), group=j.get("group", ""), quality=j.get("quality", "estimate")) for i, j in sorted(enumerate(JOCKEY_CATALOG), key=lambda pair: str(pair[1].get("name", "")).casefold()) if isinstance(j, dict) and j.get("name")],
              ai_category_filter_available=bool(AI_CATEGORY_INDEX), ai_categories=room.get("ai_categories", []), ai_category_counts=ai_category_counts(room["distance"], human_names) if AI_CATEGORY_INDEX else {},
              hide_ai_training=bool(room.get("hide_ai_training", True)),
              your_horse_id=me["horse"].get("roster_id") if me and me.get("horse") else None,
              your_jockey_choice=me.get("jockey_choice") if me else None,
              your_plan=me["plan"] if me and room.get("horse_mode", "own") == "own" else None, lane_auto=bool(room.get("lane_auto_all", False)), your_powers={**room_power_counts(room), **(me.get("powers", {}) if me else {})},
              power_limits=room_power_counts(room), default_power_limits=power_counts(room["distance"]), power_counts_custom=bool(room.get("power_counts_custom", False)), host_power_counts=(room.get("host_power_counts") if me and me["token"] == room["host"] else None), max_ai=max_ai,
              ai_use_powers=bool(room.get("ai_use_powers", False)),
              shield_enabled=bool(room.get("shield_enabled", False)), shield_duration=room.get("shield_duration", 1),
              power_effect_pct={k: round(v * 100) for k, v in room.get("power_effects", DEFAULT_POWER_EFFECTS).items()},
              power_effect_ranks={k: round(v * field_size, 2) for k, v in room.get("power_effects", DEFAULT_POWER_EFFECTS).items()},
              field_size=field_size,
              chat=room.get("chat", [])[-40:],
              pokes=[dict(id=n["id"], from_name=n.get("from_name", "Host"), message=n["message"], at=n["at"]) for n in room.get("pokes", []) if me and n.get("from_token") != token and n.get("to") in (None, token)],
              your_horse=dict(name=me["horse"]["name"], stable=me["horse"].get("stable", ""), color=me["horse"]["color"], style=me["horse"]["style"], speeds=me["horse"]["speeds"][:room["distance"]],
                              jockey=me["horse"]["jockey"]["name"], jspeeds=me["horse"]["jockey"]["speeds"][:room["distance"]]) if me and me.get("horse") else None)
    st["your_silks"] = me.get("silks") if me else None
    st["your_horse_colors"] = me.get("horse_colors", default_horse_colors()) if me else None
    st["your_horse_design"] = me.get("horse_design", 0) if me else None
    st["your_horse_coat"] = me.get("horse_coat") if me else None
    if room.get("solo_mode") and me:
        st["your_horses"] = [dict(name=h["name"], stable=h.get("stable", ""), color=h["color"], style=h["style"], silks=me.get("silks"), horse_colors=me.get("horse_colors", default_horse_colors()),
                                  jockey=h["jockey"]["name"], speeds=h["speeds"][:room["distance"]],
                                  jspeeds=h["jockey"]["speeds"][:room["distance"]]) for h in solo_horses]
        st["your_plans"] = me.get("solo_plans", [])
        st["solo_history"] = room.get("solo_history", [])
        st["solo_won"] = bool(room.get("result") and any(not h["ai"] and h["owner"] == me["name"] and h["position"] == 1 for h in room["result"]["horses"]))
        st["solo_opponents"] = room.get("solo_opponents", room["ai"])
    if room["phase"] == "lobby":
        ensure_ai(room)
        st["ai_field"] = [dict(name=e["name"], stable=e["stable"], real=e["real"], category=e.get("category", ""), race=e.get("race", ""), date=e.get("date", ""), plan=None if room.get("hide_ai_training", True) else e["plan"], style=e["style"], jockey=e["jockey"]["name"]) for e in room["ai_field"]]
    lt = room.get("last")
    if lt and room["phase"] == "lobby":
        st["last"] = dict(distance=lt["distance"], horses=[dict(name=h["name"], stable=h["stable"], ai=h["ai"], position=h["position"], total=h["total"],
                          ranks=h.get("ranks", []),
                          plan=h["plan"] if ((h["ai"] and not room.get("hide_ai_training", True)) or (not h["ai"] and not h.get("roster_id") and me and h["owner"] == me["name"])) else None, you=bool(me and not h["ai"] and h["owner"] == me["name"])) for h in lt["horses"]])
        st["your_last"] = me.get("last_plan") if me else None
        base = shift_base(room, me) if me else None
        st["your_shift"] = dict(base=base, stage=me.get("shift_stage") or "down", low=me.get("shift_low"), tries=me.get("shift_tries") or 1, max_tries=SHIFT_TRIES) if base else None
    if room["phase"] == "done":
        R = room["result"]
        hs = []
        for h in R["horses"]:
            c = dict(h)
            c["savg"] = round(sum(h["speeds"]) / max(1, len(h["speeds"])))
            c["javg"] = round(sum(h["jspeeds"]) / max(1, len(h["jspeeds"])))
            if h["ai"]:
                c["speeds"], c["jspeeds"] = None, None
                if room.get("hide_ai_training", True):
                    c["plan"] = None
            elif h.get("roster_id") or not me or h["owner"] != me["name"]: # roster plans stay secret even from the rider
                c["plan"], c["speeds"], c["jspeeds"] = None, None, None
            hs.append(c)
        st["result"] = dict(R, horses=hs)
        st["power_events"] = [dict(event) for event in room.get("power_events", [])]
        st["lane_events"] = [dict(event) for event in room.get("lane_events", [])]
        rc = room.get("rc")
        if rc:
            st["rc"] = dict(state=rc["state"], speed=rc["speed"], replay=rc["replay"], frame=frame_now(rc), server_time=time.time(), fps=RACE_FPS / FURLONG_SECONDS)
    return st


def add_room_message(room, name, text, kind="message"):
    room.setdefault("chat", [])
    room["next_chat_id"] = room.get("next_chat_id", 0) + 1
    room["chat"].append(dict(id=room["next_chat_id"], name=name, text=text, kind=kind, at=int(time.time())))
    room["chat"] = room["chat"][-80:]


def announce_powers(room, before):
    """Tell everyone in the room the race distance and power counts when they change. Changes made close together
    (a random distance and then Block on/off) update one message instead of adding many."""
    after = (room["distance"], room_power_counts(room))
    if after == before:
        return
    c = after[1]
    plural = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    text = (f"⚡ Race set: {after[0]} furlongs · {plural(c['whip'], 'Whip')} · {plural(c['spur'], 'Spur')} · "
            + (plural(c['block'], 'Block') if c["block"] else "Block off") + (" · Shield on" if c.get("shield") else ""))
    chat = room.setdefault("chat", [])
    if chat and chat[-1].get("kind") == "powers" and time.time() - chat[-1].get("at", 0) < 90:
        chat[-1]["text"], chat[-1]["at"] = text, int(time.time())
    else:
        add_room_message(room, "Room", text, "powers")


def clean_room_message(value, limit=240):
    return " ".join(str(value or "").split()).strip()[:limit]


def clean_ai_categories(value):
    if value is None:
        return []
    if not isinstance(value, list):
        return None
    selected = []
    for item in value:
        label = str(item or "").strip()
        if label not in AI_CATEGORY_FILTERS:
            return None
        if label not in selected:
            selected.append(label)
    return selected


def ai_category_groups(distance, categories=None, exclude_names=None):
    excluded = {str(n).casefold() for n in (exclude_names or [])}
    selected = set(categories or [])
    allowed = set().union(*(AI_CATEGORY_MEMBERS[c] for c in selected)) if selected else None
    groups = {}
    for category, horses in AI_CATEGORY_INDEX.get(int(distance), {}).items():
        if allowed is not None and category not in allowed:
            continue
        for name, records in horses.items():
            if name in excluded:
                continue
            groups.setdefault(name, []).extend(records)
    return groups


def stable_cap_group(category):
    if category in ("Champion", "Classic"):
        return "champion_classic", 1
    if category in ("Bronze", "Silver", "Gold"):
        return "bronze_silver_gold", 2
    if category == "Knockout":
        return "knockout", 3
    return "other", 1


def ai_category_candidates(distance, categories=None, exclude_names=None, exclude_stables=None, rnd=None):
    """Pick unique category horses while respecting stable limits for that race."""
    groups = ai_category_groups(distance, categories, exclude_names)
    names = list(groups)
    records_for = lambda name: list(groups[name])
    if rnd:
        rnd.shuffle(names)
    else:
        names.sort(key=str.casefold)
    used = {}
    # A human runner from a known stable also uses one place in each applicable cap.
    for stable in exclude_stables or []:
        stable_key = " ".join(str(stable or "").casefold().split())
        if not stable_key:
            continue
        for group in ("champion_classic", "bronze_silver_gold", "knockout", "other"):
            used[(stable_key, group)] = used.get((stable_key, group), 0) + 1
    chosen = []
    for name in names:
        records = records_for(name)
        if rnd:
            rnd.shuffle(records)
        else:
            records.sort(key=lambda row: str(row.get("category") or "Unknown").casefold())
        for record in records:
            category = AI_CATEGORY_CANONICAL.get(str(record.get("category") or "Unknown").strip().casefold(), "Unknown")
            group, limit = stable_cap_group(category)
            stable = str(record.get("stable") or HORSE_STABLE_BY_NAME.get(name, "") or "").strip()
            stable_key = " ".join(stable.casefold().split())
            # Do not enter a horse when its stable cannot be verified; otherwise
            # we could unknowingly exceed the requested stable cap.
            if not stable_key:
                continue
            if stable_key and used.get((stable_key, group), 0) >= limit:
                continue
            chosen.append((name, record, stable))
            if stable_key:
                used[(stable_key, group)] = used.get((stable_key, group), 0) + 1
            break
    return chosen


def ai_category_counts(distance, exclude_names=None):
    return {category: len(ai_category_candidates(distance, [category], exclude_names)) for category in AI_CATEGORY_FILTERS}


def room_human_horse_names(room):
    names = {p.get("horse", {}).get("name", "").casefold() for p in room.get("players", []) if p.get("horse")}
    names.update(h.get("name", "").casefold() for p in room.get("players", []) for h in p.get("solo_horses", []))
    return names


def room_human_stables(room):
    stables = []
    for player in room.get("players", []):
        horses = ([player.get("horse")] if player.get("horse") else []) + player.get("solo_horses", [])
        stables.extend(h.get("stable", "") for h in horses if isinstance(h, dict) and h.get("stable"))
    return stables


def frame_now(rc):
    if rc["state"] == "play":
        return rc["base_frame"] + (time.time() - rc["base_t"]) * (RACE_FPS / FURLONG_SECONDS) * rc["speed"]
    return rc["base_frame"]


def draw_ai(room, rnd=None):
    """AI opponents are drawn in the lobby so every player can see their trainings BEFORE the race and adjust."""
    rnd = rnd or random.Random(secrets.randbits(64))
    D = room["distance"]
    human_names = room_human_horse_names(room)
    used = set(human_names)
    used.update(str(n).casefold() for n in room.get("solo_previous_names", []))
    category_choices = ai_category_candidates(D, room.get("ai_categories", []), used,
                                              room_human_stables(room), rnd) if AI_CATEGORY_INDEX else []
    cand = [r for r in AI_POOL.get(D, []) if r[0].casefold() not in human_names and len(r[2]) == D and sum(r[2]) == 100]
    rnd.shuffle(cand)
    field = []
    for k in range(room["ai"]):
        category = race = date = source = ""
        if k < len(category_choices):
            nm, record, stable = category_choices[k]
            nm = str(record.get("horse") or nm).strip()
            plan = list(record["training"])
            category = AI_CATEGORY_CANONICAL.get(str(record.get("category") or "Unknown").strip().casefold(), "Unknown")
            race, date, source = str(record.get("race") or ""), str(record.get("date") or ""), str(record.get("source") or "estimate")
            real = True
        elif not AI_CATEGORY_INDEX and k < len(cand):
            nm, stable, plan, real = cand[k][0], cand[k][1], list(cand[k][2]), True
        else:
            free = [x for x in AI_NAMES if x.casefold() not in used]
            nm = rnd.choice(free) if free else "AI %d" % (k + 1)
            suffix = 2
            base = nm
            while nm.casefold() in used:
                nm = "%s-%d" % (base, suffix)
                suffix += 1
            stable, plan, real = "", ai_plan(D, rnd), False
        used.add(nm.casefold())
        h = make_horse(nm, rnd, HORSE_COLORS[k % len(HORSE_COLORS)], stable_ai_jockey_name(nm))
        field.append(dict(name=nm, plan=plan, ai=True, owner="AI", stable=stable, real=real, category=category, race=race, date=date, source=source, color=h["color"], style=h["style"], speeds=h["speeds"], jockey=h["jockey"]))
    room["ai_field"], room["ai_key"] = field, (D, room["ai"], tuple(sorted(room.get("ai_categories", []))))


def ensure_ai(room):
    names = room_human_horse_names(room)
    f = room.get("ai_field")
    key = (room["distance"], room["ai"], tuple(sorted(room.get("ai_categories", []))))
    if f is None or room.get("ai_key") != key or any(e["name"].casefold() in names for e in f):
        draw_ai(room)


def draw_solo_horses(room, player, rnd=None):
    """Keep existing solo horses and only add extras when the team needs them."""
    rnd = rnd or random.Random(secrets.randbits(64))
    D = room["distance"]
    candidates = [x for x in AI_POOL.get(D, []) if len(x[2]) == D and sum(x[2]) == 100]
    rnd.shuffle(candidates)
    count = room.get("solo_horse_count", 2)
    horses = list(player.get("solo_horses", []))[:count]
    used = {h["name"].casefold() for h in horses}
    for i in range(len(horses), count):
        choice = next((x for x in candidates if x[0].casefold() not in used), None)
        if choice:
            name, stable = choice[0], choice[1]
        else:
            name, stable = "Challenge Horse %d-L%d" % (i + 1, room.get("solo_level", 1)), ""
        horse = make_horse(name, rnd, HORSE_COLORS[i % len(HORSE_COLORS)])
        horse["stable"] = stable
        horses.append(horse)
        used.add(name.casefold())
    player["solo_horses"] = horses
    player["horse"] = horses[0] if horses else None
    if len(player.get("solo_plans", [])) != count:
        old = player.get("solo_plans", [])
        player["solo_plans"] = (old + [None] * count)[:count]


class Err(Exception):
    pass


def need_room(d):
    room = ROOMS.get(str(d.get("code", "")).upper())
    if not room:
        raise Err("Room not found. Check the code (rooms close after 6 hours).")
    room["touched"] = time.time()
    return room


def need_player(room, d):
    p = next((p for p in room["players"] if p["token"] == d.get("token")), None)
    if not p:
        raise Err("You are not in this room.")
    return p


def api(path, d):
    if path == "/api/create":
        supplied_password = str(d.get("room_password", ""))
        if not ROOM_CREATE_PASSWORD:
            raise Err("Room creation is unavailable until the host password is configured.")
        if not hmac.compare_digest(supplied_password, ROOM_CREATE_PASSWORD):
            raise Err("Room creation password is incorrect.")
        name = clean_name(d.get("name"))
        if not name:
            raise Err("Write your name first.")
        solo_mode = bool(d.get("solo_mode", False))
        solo_count = int(d.get("solo_horses", 2)) if solo_mode else 1
        if solo_mode and not 1 <= solo_count <= 12:
            raise Err("Choose 1 to 12 horses for your solo team.")
        # Solo starts with a small field; wins add one challenger per level.
        initial_ai = int(d.get("ai", 2))
        if (solo_mode and initial_ai < 1) or not 0 <= initial_ai <= min(MAX_AI, MAX_RUNNERS - solo_count):
            raise Err("The total field must be 1 to 24 horses.")
        purge()
        if len(ROOMS) >= MAX_ROOMS:
            raise Err("Too many rooms right now. Try again later.")
        tok = secrets.token_hex(12)
        c = code_new()
        hn = clean_name(d.get("horse")) or (name + "'s horse")
        own = make_horse(hn, random.Random(secrets.randbits(64)), HORSE_COLORS[0])
        player = dict(name=name, token=tok, plan=None, powers=power_counts(12), horse=own, own_horse=own, jockey_choice=None, jockey_random=own["jockey"]["name"], silks=default_silks(0), horse_colors=default_horse_colors())
        room = dict(code=c, created=time.time(), touched=time.time(), host=tok, distance=12, ai=initial_ai, ai_categories=[], ai_use_powers=False, hide_ai_training=True,
                    solo_mode=solo_mode, solo_level=1, solo_horse_count=solo_count, solo_opponents=initial_ai, change_horses_on_replay=True,
                    points_enabled=False, scores={name: 0},
                    solo_history=[],
                    shield_enabled=False, shield_duration=1, horse_mode="own", power_count_settings=power_counts(12), power_counts_custom=False, phase="lobby", round=1, result=None, power_events=[], power_effects=dict(DEFAULT_POWER_EFFECTS), chat=[], pokes=[], next_chat_id=0, next_poke_id=0,
                    players=[player])
        ROOMS[c] = room
        if solo_mode:
            player["solo_horses"] = [own]
            player["solo_plans"] = [None] * solo_count
            draw_solo_horses(room, player)
            room["hide_ai_training"] = True
            room["power_count_settings"] = {"whip": 0, "spur": 0, "block": 0, "shield": 0}
            room["power_counts_custom"] = True
        add_room_message(ROOMS[c], "Room", f"{name} created the room.", "system")
        return dict(code=c, token=tok)
    room = need_room(d)
    if path == "/api/join":
        if room.get("solo_mode"):
            raise Err("This is a solo training challenge. Start a multiplayer room to invite players.")
        name = clean_name(d.get("name"))
        if not name:
            raise Err("Write your name first.")
        old = next((p for p in room["players"] if p["name"].lower() == name.lower()), None)
        if old:
            raise Err("That name is taken in this room. Use another name.")
        if room["phase"] != "lobby":
            raise Err("The race already started. Wait for the next round, then join.")
        if len(room["players"]) >= MAX_PLAYERS or len(room["players"]) + room["ai"] >= MAX_RUNNERS:
            raise Err("The room is full. The maximum field is 24 horses including AI.")
        tok = secrets.token_hex(12)
        hn = clean_name(d.get("horse")) or (name + "'s horse")
        if any((p.get("own_horse") or p.get("horse") or {}).get("name", "").lower() == hn.lower() for p in room["players"]):
            raise Err("A horse with that name is already in this room. Use another horse name.")
        own = make_horse(hn, random.Random(secrets.randbits(64)), HORSE_COLORS[len(room["players"]) % len(HORSE_COLORS)])
        player=dict(name=name, token=tok, plan=None, powers=room_power_counts(room), horse=own, own_horse=own, jockey_choice=None, jockey_random=own["jockey"]["name"], silks=available_default_silks(room["players"]), horse_colors=default_horse_colors())
        room["players"].append(player)
        room.setdefault("scores", {}).setdefault(name, 0)
        add_room_message(room, "Room", f"{name} joined the room.", "system")
        if room.get("horse_mode") == "random": assign_random_roster(room, redraw=False)
        elif room.get("horse_mode") == "choose": player["horse"] = None
        return dict(code=room["code"], token=tok)
    if path == "/api/state":
        me = need_player(room, d)
        if room.get("rc"):
            advance_ai_powers(room, frame_now(room["rc"]))
        return room_state(room, me["token"])
    me = need_player(room, d)
    host = me["token"] == room["host"]
    if path == "/api/silks":
        if room["phase"] != "lobby":
            raise Err("Silks can be changed only between races.")
        design = clean_silks(d.get("silks"))
        signature = silks_signature(design)
        if any(player is not me and silks_signature(player.get("silks")) == signature for player in room["players"]):
            raise Err("Those silks are already used by another player in this room. Change a colour or pattern.")
        me["silks"] = design
        return room_state(room, me["token"])
    if path == "/api/horse-design":
        if room["phase"] != "lobby":
            raise Err("Your horse can be changed only between races.")
        me["horse_design"] = clean_horse_design(d.get("horse_design"))
        return room_state(room, me["token"])
    if path == "/api/horse-coat":
        if room["phase"] != "lobby":
            raise Err("Your horse can be changed only between races.")
        me["horse_coat"] = clean_horse_coat(d.get("horse_coat"))
        return room_state(room, me["token"])
    if path == "/api/horse-colors":
        if room["phase"] != "lobby":
            raise Err("Horse colors can be changed only between races.")
        me["horse_colors"] = clean_horse_colors(d.get("horse_colors"))
        return room_state(room, me["token"])
    if path == "/api/horse-search":
        query=str(d.get("q", "")).strip().casefold()
        found=[]
        for i,h in enumerate(HORSE_CATALOG):
            if query and query not in h["name"].casefold() and query not in h.get("stable", "").casefold(): continue
            info=h.get("plans",{}).get(str(room["distance"]))
            found.append(dict(id=i,name=h["name"],stable=h.get("stable", ""),usable=bool(info),quality=info.get("quality","estimate") if info else "none",taken=any(p is not me and p.get("horse") and p["horse"].get("roster_id")==str(i) for p in room["players"])))
            if len(found)>=40: break
        return dict(horses=found)
    if path == "/api/training-options":
        category=str(d.get("category", ""))
        cats=sorted(TRAINING_LIBRARY)
        if not category:return dict(categories=cats,plans=[])
        return dict(categories=cats,plans=TRAINING_LIBRARY.get(category,{}).get(str(room["distance"]),[]))
    if path == "/api/look":
        # the host's horse pictures and jockey: every guest in the room sees the race the way the host chose (looks only)
        if not host:
            raise Err("Only the host can choose how the horses look.")
        look = d.get("look")
        if not isinstance(look, dict) or look.get("horse") not in ("calm", "classic", "mixed") \
                or look.get("jockey") not in ("new", "classic") or look.get("ride") not in ("bounce", "still"):
            raise Err("Choose one of the available horse looks.")
        room["look"] = {"horse": look["horse"], "jockey": look["jockey"], "ride": look["ride"]}
        # also the host's rails, scenery and starting gate: everybody in the room sees the same track (names, horse size and spacing stay personal)
        if look.get("rail") in ("classic", "modern", "wood", "hedge"):
            room["look"]["rail"] = look["rail"]
        if look.get("scenery") in ("auto", "full", "less", "none"):
            room["look"]["scenery"] = look["scenery"]
        if isinstance(look.get("gate"), bool):
            room["look"]["gate"] = look["gate"]
        return room_state(room, me["token"])
    if path == "/api/chat":
        message = clean_room_message(d.get("message"))
        if not message:
            raise Err("Write a message first.")
        add_room_message(room, me["name"], message)
        return room_state(room, me["token"])
    if path == "/api/poke":
        if not host:
            raise Err("Only the host can poke players.")
        if room["phase"] != "lobby":
            raise Err("Pokes are available before the race starts.")
        target_name = clean_name(d.get("player_name"))
        if target_name:
            targets = [p for p in room["players"] if p["name"].casefold() == target_name.casefold()]
            if not targets or targets[0] is me:
                raise Err("Choose another player to poke.")
        else:
            targets = [p for p in room["players"] if p is not me]
        if not targets:
            raise Err("No other players are in the room yet.")
        message = clean_room_message(d.get("message"), 120) or "Please join the room and get ready for the race."
        room.setdefault("pokes", [])
        for target in targets:
            room["next_poke_id"] = room.get("next_poke_id", 0) + 1
            room["pokes"].append(dict(id=room["next_poke_id"], to=target["token"], from_token=me["token"], from_name=me["name"], message=message, at=int(time.time())))
        room["pokes"] = room["pokes"][-80:]
        recipients = ", ".join(p["name"] for p in targets)
        add_room_message(room, "Room", f"{me['name']} nudged {recipients}: {message}", "system")
        return room_state(room, me["token"])
    if path == "/api/settings":
        if not host:
            raise Err("Only the host can change the race.")
        if room["phase"] != "lobby":
            raise Err("The race is already finished. Press Next round first.")
        powers_before = (room["distance"], room_power_counts(room))
        D = int(d.get("distance", room["distance"]))
        ai = int(d.get("ai", room["ai"]))
        if not 5 <= D <= 24:
            raise Err("Distance must be 5 to 24 furlongs.")
        # Track bend mode only offers the distances where the start and the finish are both smooth on this course
        bend_note = None
        eff_track = d.get("track", room.get("track"))
        eff_bend = bool(d["bend_mode"]) if "bend_mode" in d else bool(room.get("bend_mode"))
        if eff_bend and eff_track in BEND_TRACKS:
            eff_chute = bool(d["bend_chute"]) if "bend_chute" in d else bool(room.get("bend_chute"))
            allowed = bend_distances(eff_track, BEND_CHUTE if eff_chute else 0)
            if D not in allowed:
                new_D = min(allowed, key=lambda x: (abs(x - D), -x))
                bend_note = "↪ Track bend mode: %d furlongs does not fit this course's straights (the start and the finish must be smooth), so the distance is now %d furlongs. Allowed: %s." % (D, new_D, ", ".join(str(x) for x in allowed))
                D = new_D
        categories = clean_ai_categories(d.get("ai_categories", room.get("ai_categories", [])))
        if categories is None:
            raise Err("Choose valid AI race categories.")
        if categories and not AI_CATEGORY_INDEX:
            raise Err("AI race category data is unavailable on this server.")
        distance_changed = D != room["distance"]
        category_changed = categories != room.get("ai_categories", [])
        max_ai = min(MAX_AI, MAX_RUNNERS - (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"])))
        if AI_CATEGORY_INDEX:
            max_ai = min(max_ai, len(ai_category_candidates(D, categories, room_human_horse_names(room), room_human_stables(room))))
        if not 0 <= ai <= min(MAX_AI, MAX_RUNNERS - (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"]))):
            raise Err("With %d human players, choose 0 to %d AI horses (24 horses maximum)." % (len(room["players"]), min(MAX_AI, MAX_RUNNERS - (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"])))))
        if ai > max_ai:
            ai = max_ai
        if room.get("solo_mode") and ai < 1:
            raise Err("No AI horses match the selected category at this distance. Choose another category or distance.")
        mode = d.get("horse_mode", room.get("horse_mode", "own"))
        if mode not in ("own", "random", "choose"):
            raise Err("Choose own, random, or choose horse mode.")
        if mode != "own" and not HORSE_CATALOG:
            raise Err("Roster horse choices are unavailable on this server.")
        updated_power_counts = clean_power_counts(d.get("power_counts"), D) if "power_counts" in d else None
        use_default_counts = bool(d.get("use_default_power_counts", False))
        if use_default_counts:
            updated_power_counts = power_counts(D)
        shield_duration = None
        if "shield_duration" in d:
            shield_duration = d["shield_duration"]
            if isinstance(shield_duration, bool) or not isinstance(shield_duration, int) or not 1 <= shield_duration <= D:
                raise Err("Shield duration must be from 1 furlong up to the race distance.")
        if "track" in d:
            if d["track"] not in RACE_TRACKS:
                raise Err("Choose one of the available tracks.")
            room["track"] = d["track"]
        if "ground" in d:
            if d["ground"] not in RACE_GROUNDS:
                raise Err("Choose one of the available grounds.")
            room["ground"] = d["ground"]
        if "weather" in d:
            if d["weather"] not in RACE_WEATHERS:
                raise Err("Choose one of the available weathers.")
            room["weather"] = d["weather"]
        if "bend_strength" in d:
            try:
                new_strength = round(float(d["bend_strength"]), 2)
            except (TypeError, ValueError):
                raise Err("The bend punishment must be a number from 0 to 5.")
            if not 0 <= new_strength <= 5:
                raise Err("The bend punishment must be a number from 0 to 5.")
            if new_strength != float(room.get("bend_strength", 1.0)):
                room["bend_strength"] = new_strength
                add_room_message(room, "Room", "↪ Bend punishment is now %s rank point%s per lane on a full turn furlong." % (("%g" % new_strength), "" if new_strength == 1 else "s"), "system")
        if "bend_chute" in d:
            want_chute = bool(d["bend_chute"])
            if want_chute != bool(room.get("bend_chute")):
                room["bend_chute"] = want_chute
                add_room_message(room, "Room", ("↪ Long finish straight is ON: the last 5 furlongs leave the oval and run straight to the finish, with no bends and room to attack."
                                                 if want_chute else "↪ Long finish straight is OFF: the race finishes on the oval's own home straight."), "system")
        if "super_mode" in d:
            want_super = bool(d["super_mode"])
            if want_super != bool(room.get("super_mode")):
                room["super_mode"] = want_super
                add_room_message(room, "Room", ("⚡ Super mode is ON: when a Spur, Whip or Push lifts a horse past others, each horse it passes drops one rank for that time."
                                                 if want_super else "⚡ Super mode is OFF."), "system")
        if "power_anim" in d:
            room["power_anim"] = bool(d["power_anim"])
        if "push_on" in d:
            want_push = bool(d["push_on"])
            if want_push != bool(room.get("push_on")):
                room["push_on"] = want_push
                add_room_message(room, "Room", ("↪ Push is ON: it holds your current speed for a short time; each press in a row holds one rank slower, until it reaches your real speed."
                                                 if want_push else "↪ Push is OFF."), "system")
        for key, lo, hi, name in (("push_len", 0.25, 2.0, "Push length"), ("push_loss", 0.5, 5.0, "Push rank loss")):
            if key in d:
                try:
                    val = float(d[key])
                except (TypeError, ValueError):
                    raise Err(name + " must be a number.")
                if not math.isfinite(val) or not lo <= val <= hi or abs(val * 4 - round(val * 4)) > 1e-8:
                    raise Err(name + " must be from " + str(lo) + " to " + str(hi) + " in steps of 0.25.")
                room[key] = val
        if "lane_auto_all" in d:
            want_auto = bool(d["lane_auto_all"])
            if want_auto != bool(room.get("lane_auto_all", False)):
                room["lane_auto_all"] = want_auto
                add_room_message(room, "Room", ("🧭 Automatic lane changes are ON for every player's horse (they can still press In / Out)."
                                                 if want_auto else "🧭 Automatic lane changes are OFF: players steer their own horse with In / Out."), "system")
        if "bend_moves" in d:
            want_moves = bool(d["bend_moves"])
            if want_moves != bool(room.get("bend_moves")):
                room["bend_moves"] = want_moves
                add_room_message(room, "Room", ("↪ Lane changes are ON: a horse moves one lane toward the rail when there is room; a faster horse stuck behind a slower one goes round it on the outside when a lane is free, otherwise it follows. The front horse chooses first. The lane cost follows the horse's current lane."
                                                 if want_moves else "↪ Lane changes are OFF: every horse keeps its start lane."), "system")
        if "bend_beyond" in d:
            want_beyond = bool(d["bend_beyond"])
            if want_beyond != bool(room.get("bend_beyond")):
                room["bend_beyond"] = want_beyond
                add_room_message(room, "Room", ("↪ Bend lane cost can go past last place: a wide horse pays its full lane cost whatever its rank (no limit)."
                                                 if want_beyond else "↪ Bend lane cost is capped: a horse's rank never goes past last place."), "system")
        if "bend_demo" in d:
            want_demo = bool(d["bend_demo"])
            if want_demo != bool(room.get("bend_demo")):
                room["bend_demo"] = want_demo
                add_room_message(room, "Room", ("🧪 Bend demo is ON: every horse runs at the same speed (rank 0), so you can see how the bends and start lanes change the order. Training does not matter in this race."
                                                 if want_demo else "🧪 Bend demo is OFF."), "system")
        if "bend_mode" in d:
            want_bend = bool(d["bend_mode"])
            if want_bend != bool(room.get("bend_mode")):
                room["bend_mode"] = want_bend
                add_room_message(room, "Room", ("↪ Track bend mode is ON: on the turns every horse's rank gets worse by its start lane minus 1 (lane 1 = rail), in proportion to how much of the furlong is a turn. While a Spur is active the lane cost is off. Only tracks with a known shape take part (Bluegrass Downs so far)."
                                                 if want_bend else "↪ Track bend mode is OFF: the race uses the normal rules."), "system")
        room["distance"], room["ai"] = D, ai
        if bend_note:
            add_room_message(room, "Room", bend_note, "system")
        room["ai_categories"] = categories
        if category_changed:
            room["ai_field"] = None
        if room.get("solo_mode"):
            room["solo_opponents"] = ai
        if distance_changed and shield_duration is None:
            room["shield_duration"] = min(room.get("shield_duration", 1), D)
        if "ai_use_powers" in d:
            room["ai_use_powers"] = bool(d["ai_use_powers"])
        if "hide_ai_training" in d and not room.get("solo_mode"):
            room["hide_ai_training"] = bool(d["hide_ai_training"])
        if "change_horses_on_replay" in d and not room.get("solo_mode"):
            room["change_horses_on_replay"] = bool(d["change_horses_on_replay"])
        if "shift_limit" in d and not room.get("solo_mode"):
            try:
                room["shift_limit"] = max(1, min(100, int(d["shift_limit"])))
            except (TypeError, ValueError):
                raise Err("The training shift limit must be a whole number from 1 to 100.")
        if "shift_mode" in d and not room.get("solo_mode") and bool(d["shift_mode"]) != bool(room.get("shift_mode")):
            room["shift_mode"] = bool(d["shift_mode"])
            if room["shift_mode"]:
                # everyone keeps the same horses; whoever already has a last race starts the shift from it
                room["change_horses_on_replay"] = False
                for p in room["players"]:
                    shift_reset(p)
                    if shift_base(room, p):
                        p["plan"] = None
            add_room_message(room, "Room", ("Limited training shift game is on: from the second race everyone may move only %d training points." % room.get("shift_limit", 10)) if room["shift_mode"] else "Limited training shift game is off.", "system")
        if "pr_on" in d and not room.get("solo_mode"):
            want_pr = bool(d["pr_on"])
            if want_pr != bool(room.get("pr_on")):
                room["pr_on"] = want_pr
                add_room_message(room, "Room", ("📈 PR (Performance Rating) is ON: after each race a horse's PR goes up by the field size for a win, half of it (rounded up) for 2nd, a fifth (rounded) for 3rd, nothing for 4th and down 1 for 5th or lower. Maximum 200."
                                                 if want_pr else "📈 PR is OFF."), "system")
        if "pr_start" in d:
            try:
                start_pr = int(d["pr_start"])
            except (TypeError, ValueError):
                raise Err("Starting PR must be a whole number from 0 to 200.")
            if not 0 <= start_pr <= PR_MAX:
                raise Err("Starting PR must be a whole number from 0 to 200.")
            room["pr_start"] = start_pr
        if "points_enabled" in d and not room.get("solo_mode"):
            room["points_enabled"] = bool(d["points_enabled"])
            for player in room["players"]:
                room.setdefault("scores", {}).setdefault(player["name"], 0)
        if room.get("solo_mode"):
            room["hide_ai_training"] = True
            room["ai_use_powers"] = False
        if "shield_enabled" in d:
            room["shield_enabled"] = bool(d["shield_enabled"])
            for player in room["players"]:
                player.setdefault("powers", {})["shield"] = 1 if room["shield_enabled"] else 0
        if shield_duration is not None:
            room["shield_duration"] = shield_duration
        old_mode = room.get("horse_mode", "own")
        if mode != old_mode:
            room["horse_mode"] = mode
            if mode == "random" and not distance_changed: assign_random_roster(room)
            elif mode == "own":
                for p in room["players"]:
                    p["horse"] = p["own_horse"]
                    p["plan"] = None
                    apply_player_jockey(p)
            else:
                for p in room["players"]:
                    p["horse"] = None
                    p["plan"] = None
        if distance_changed:
            for p in room["players"]:
                p["plan"] = None
            # a new distance always brings that distance's standard counts back, even after the host had typed their own
            room["power_count_settings"] = power_counts(D)
            room["power_counts_custom"] = False
            room.pop("host_power_counts", None)
            for p in room["players"]:
                p["powers"] = room_power_counts(room)
            if room.get("horse_mode") == "random": assign_random_roster(room)
            elif room.get("horse_mode") == "choose":
                for p in room["players"]: p["horse"] = None
            if room.get("solo_mode"):
                room["power_count_settings"] = {"whip": 0, "spur": 0, "block": 0, "shield": 0}
                for p in room["players"]:
                    p["powers"] = dict(room["power_count_settings"])
                for p in room["players"]:
                    p["solo_plans"] = [None] * room["solo_horse_count"]
                    draw_solo_horses(room, p)
                room["ai_field"] = None
        if updated_power_counts is not None and not use_default_counts and d.get("power_counts_save") is False:
            # typed but not saved: only the host uses these; everybody else keeps the saved / distance-default counts
            room["host_power_counts"] = {k: updated_power_counts[k] for k in ("whip", "spur", "block")}
            for p in room["players"]:
                if p["token"] == room["host"]:
                    p["powers"] = player_power_counts(room, p)
        elif updated_power_counts is not None:
            room["power_count_settings"] = updated_power_counts
            room["power_counts_custom"] = not use_default_counts
            room.pop("host_power_counts", None)
            for p in room["players"]:
                p["powers"] = dict(room_power_counts(room))
        if isinstance(d.get("power_effect_pct"), dict):
            values = {}
            for k, v in d["power_effect_pct"].items():
                try:
                    values[k] = float(v) / 100
                except (TypeError, ValueError):
                    continue
            room["power_effects"] = clean_power_effects(values, room.get("power_effects", DEFAULT_POWER_EFFECTS))
        announce_powers(room, powers_before)
        return room_state(room, me["token"])
    if path == "/api/player-options":
        if room["phase"] != "lobby": raise Err("Player choices lock when the race starts.")
        mode=room.get("horse_mode", "own")
        jid=d.get("jockey_id")
        if d.get("choose_jockey"):
            selected_name=d.get("jockey_name")
            if isinstance(selected_name, str):
                if selected_name not in JOCKEY_BY_NAME: raise Err("That jockey is no longer in the list. Search and select again.")
                me["jockey_choice"]=selected_name
            elif not isinstance(jid,int) or not 0 <= jid < len(JOCKEY_CATALOG): raise Err("Choose a jockey from the list.")
            else:
                me["jockey_choice"]=JOCKEY_CATALOG[jid]["name"]
        else:
            me["jockey_choice"]=None
        apply_player_jockey(me)
        if mode == "choose":
            hid=d.get("horse_id")
            if hid is None:
                if me.get("horse"): me["plan"]=None
            else:
                pprofile=HORSE_BY_ID.get(str(hid))
                if not pprofile or not pprofile.get("plans",{}).get(str(room["distance"])): raise Err("That horse has no training for this distance. Choose another.")
                if any(p is not me and p.get("horse") and p["horse"].get("roster_id")==str(hid) for p in room["players"]): raise Err("That horse is already chosen by another player.")
                me["horse"]=make_roster_horse(hid,random.Random(secrets.randbits(64)),HORSE_COLORS[room["players"].index(me)%len(HORSE_COLORS)],me.get("jockey_choice"),room["distance"])
                me["plan"]=None
        return room_state(room,me["token"])
    if path == "/api/plan":
        if room["phase"] != "lobby":
            raise Err("The race already started.")
        if room.get("solo_mode"):
            plans = d.get("plans")
            if not isinstance(plans, list) or len(plans) != room["solo_horse_count"] or not all(valid_plan(plan, room["distance"]) for plan in plans):
                raise Err("Enter one training for each of your horses. Each plan needs %d whole numbers adding up to 100." % room["distance"])
            me["solo_plans"] = [plan[:] for plan in plans]
            me["plan"] = me["solo_plans"][0]
            return room_state(room, me["token"])
        if room.get("horse_mode", "own") != "own": raise Err("Training is automatic for the selected horse mode.")
        if shift_base(room, me):
            raise Err("Limited training shift game: take points away first, then give them back.")
        plan = d.get("plan")
        if not valid_plan(plan, room["distance"]):
            raise Err("A training needs exactly %d whole numbers that add up to 100." % room["distance"])
        me["plan"] = plan
        return room_state(room, me["token"])
    if path == "/api/shift":
        if room["phase"] != "lobby":
            raise Err("The race already started.")
        base = shift_base(room, me)
        if not base:
            raise Err("The limited training shift is not on for you in this race.")
        D, lim = room["distance"], int(room.get("shift_limit", 10))
        stage, tries, action, plan = me.get("shift_stage") or "down", me.get("shift_tries") or 1, d.get("action"), d.get("plan")
        whole = isinstance(plan, list) and len(plan) == D and all(isinstance(x, int) and not isinstance(x, bool) and 0 <= x <= 100 for x in plan)
        if action == "down":
            if stage != "down":
                raise Err("The take-away is already locked.")
            if not whole or any(plan[i] > base[i] for i in range(D)):
                raise Err("Now you can only lower furlongs (no furlong above last race's training).")
            taken = 100 - sum(plan)
            if taken > lim:
                raise Err("You can take away at most %d points; you took %d." % (lim, taken))
            if taken == 0:
                me.update(plan=base[:], shift_low=None, shift_stage="done")
            else:
                me.update(shift_low=plan[:], shift_stage="up")
        elif action == "up":
            low = me.get("shift_low")
            if stage != "up" or not low:
                raise Err("Take points away and lock that first.")
            if not whole or any(plan[i] < low[i] for i in range(D)):
                raise Err("Now you can only raise furlongs.")
            if any(low[i] < base[i] and plan[i] != low[i] for i in range(D)):
                raise Err("A furlong you lowered cannot be raised again.")
            if sum(plan) != 100:
                raise Err("Give back exactly the %d points you took away." % (100 - sum(low)))
            me.update(plan=plan[:], shift_stage="done")
        elif action == "restart":
            if stage == "down":
                raise Err("Nothing to restart yet.")
            if tries >= SHIFT_TRIES:
                raise Err("This was your last try: your training is locked for the race.")
            me.update(plan=None, shift_low=None, shift_stage="down", shift_tries=tries + 1)
        else:
            raise Err("Unknown training shift action.")
        return room_state(room, me["token"])
    if path == "/api/start":
        if not host:
            raise Err("Only the host can start the race.")
        if room["phase"] != "lobby":
            raise Err("Already started.")
        if any(not player_ready(room,p) for p in room["players"]):
            raise Err("Waiting for: " + ", ".join(p["name"] for p in room["players"] if not player_ready(room,p)))
        runner_count = (room.get("solo_horse_count", 1) if room.get("solo_mode") else len(room["players"])) + room["ai"]
        if runner_count < 2:
            raise Err("Add at least one AI horse or wait for another player.")
        rnd = random.Random(secrets.randbits(64))
        names = rnd.sample(AI_NAMES, min(room["ai"], len(AI_NAMES))) + ["AI %d" % (i + 1) for i in range(max(0, room["ai"] - len(AI_NAMES)))]
        entries = []
        for p in room["players"]:
            if room.get("solo_mode"):
                for i, horse in enumerate(p.get("solo_horses", [])):
                    entries.append(dict(name=horse["name"], plan=p["solo_plans"][i], ai=False, owner=p["name"], color=horse["color"], style=horse["style"], stable=horse.get("stable", ""), silks=p.get("silks"), horse_colors=p.get("horse_colors", default_horse_colors()), horse_design=p.get("horse_design", 0), horse_coat=p.get("horse_coat"),
                                        speeds=horse["speeds"], jockey=horse["jockey"], form=""))
            else:
                entries.append(dict(name=p["horse"]["name"], plan=(p["plan"] if room.get("horse_mode", "own")=="own" else HORSE_BY_ID[p["horse"]["roster_id"]]["plans"][str(room["distance"])]["plan"]), ai=False, owner=p["name"], color=p["horse"]["color"], style=p["horse"]["style"], stable=p["horse"].get("stable", ""), roster_id=p["horse"].get("roster_id"),
                                     speeds=p["horse"]["speeds"], jockey=p["horse"]["jockey"], silks=p.get("silks"), horse_colors=p.get("horse_colors", default_horse_colors()), horse_design=p.get("horse_design", 0), horse_coat=p.get("horse_coat"),
                                     form=" ".join(str(x) for x in reversed(room.get("form", {}).get(p["horse"]["name"].lower(), [])[-8:]))))
        ensure_ai(room)
        for k, e in enumerate(room["ai_field"]):
            entries.append(dict(e, color=HORSE_COLORS[(len(room["players"]) + k) % len(HORSE_COLORS)]))
        room["result"] = simulate(room["distance"], entries, rnd)
        chosen_track = room.get("track", "classic")
        room["result"]["track"] = random.choice(RACE_TRACK_LOOKS) if chosen_track == "random" else chosen_track
        chosen_ground, chosen_weather = room.get("ground", "firm"), room.get("weather", "auto")
        track_grounds = RACE_TRACK_GROUNDS.get(room["result"]["track"], RACE_GROUND_LOOKS)
        if chosen_ground == "random":
            suits = [g for g in track_grounds if chosen_weather not in WEATHER_GROUNDS or g in WEATHER_GROUNDS[chosen_weather]]
            chosen_ground = random.choice(suits or track_grounds)
        room["result"]["ground"] = chosen_ground
        room["result"]["weather"] = (weather_for_ground(chosen_ground) if chosen_weather == "auto"
                                     else random.choice(RACE_WEATHER_LOOKS) if chosen_weather == "random" else chosen_weather)
        # Give every runner a unique, shared starting lane for this race.  This
        # changes only its top-to-bottom track position, never race scoring.
        lane_order = list(range(1, len(room["result"]["horses"]) + 1))
        rnd.shuffle(lane_order)
        for horse, lane in zip(room["result"]["horses"], lane_order):
            horse["start_lane"] = lane
        if room.get("bend_mode") and room["result"]["track"] in BEND_TRACKS:
            room["result"]["bend"] = bend_info(room["result"]["track"], room["distance"], BEND_CHUTE if room.get("bend_chute") else 0)
            room["result"]["bend"]["beyond"] = bool(room.get("bend_beyond"))
            room["result"]["bend"]["strength"] = float(room.get("bend_strength", 1.0))
            room["result"]["bend"]["moves"] = bool(room.get("bend_moves"))
            room["result"]["bend"]["steer"] = [h["name"] for h in room["result"]["horses"] if room["result"]["bend"]["moves"] and not h["ai"]]
            room["result"]["bend"]["manual"] = [h["name"] for h in room["result"]["horses"]
                                                if room["result"]["bend"]["moves"] and not h["ai"] and not room.get("lane_auto_all", False)]
            if room.get("bend_demo"):
                # demo: every horse runs the same base speed (rank 0) in every furlong, so only the bends and lanes change the order
                for horse in room["result"]["horses"]:
                    horse["base_ranks"] = [0] * room["distance"]
                    horse["ranks"] = [0] * room["distance"]
                    horse["total"] = 0
            apply_power_events(room)
        update_race_points(room)
        room["power_events"] = []
        room["lane_events"] = []
        room["ai_powers"] = {h["name"]: room_power_counts(room) for h in room["result"]["horses"] if h["ai"]}
        room["ai_next_power_frame"], room["ai_power_rotation"] = {}, {}
        for p in room["players"]:
            p["powers"] = player_power_counts(room, p)
        fm = room.setdefault("form", {})
        for hz in room["result"]["horses"]:
            if not hz["ai"]:
                fm.setdefault(hz["name"].lower(), []).append(hz["position"])
        room["phase"] = "done"
        room["rc"] = dict(state="card", speed=1.0, base_frame=0.0, base_t=time.time(), replay=0, n=len(entries))
        add_room_message(room, "Room", "The race is starting!", "system")
        return room_state(room, me["token"])
    if path == "/api/race":
        if not host:
            raise Err("Only the host controls the race.")
        rc = room.get("rc")
        if room["phase"] != "done" or not rc:
            raise Err("No race to control.")
        a = str(d.get("action", ""))
        now = time.time()
        cur = frame_now(rc)
        if a == "go" and rc["state"] == "card":
            rc.update(state="play", base_frame=-GATE_HOLD_SECONDS * (RACE_FPS / FURLONG_SECONDS) * rc["speed"], base_t=now, replaying=False)
        elif a == "pause" and rc["state"] == "play":
            rc.update(state="pause", base_frame=cur)
        elif a == "resume" and rc["state"] == "pause":
            rc.update(state="play", base_t=now)
        elif a == "speed":
            v = float(d.get("speed", 1))
            if not math.isfinite(v) or not 0.25 <= v <= 10 or abs(v * 4 - round(v * 4)) > 1e-8:
                raise Err("Speed must be between 0.25x and 10x in 0.25x steps.")
            rc.update(base_frame=cur, base_t=now, speed=v)
        elif a == "skip" and rc["state"] != "card":
            rc.update(state="pause", base_frame=1e6)
        elif a == "replay":
            rc.update(state="play", base_frame=-GATE_HOLD_SECONDS * (RACE_FPS / FURLONG_SECONDS) * rc["speed"], base_t=now, replay=rc["replay"] + 1, replaying=True)
        return room_state(room, me["token"])
    if path == "/api/power":
        if room["phase"] != "done" or not room.get("rc"):
            raise Err("Powers are available during a race.")
        rc = room["rc"]
        if rc["state"] != "play":
            raise Err("Start or resume the race before using a power.")
        kind = str(d.get("power", "")).lower()
        if kind == "push" and not room.get("push_on"):
            raise Err("The host has not enabled Push for this race.")
        if kind not in POWER_TYPES and kind != "push":
            raise Err("Choose Whip, Spur, Block, Shield, or Push.")
        if kind == "shield" and not room.get("shield_enabled", False):
            raise Err("The host has not enabled Shield for this race.")
        powers = me.setdefault("powers", room_power_counts(room))
        if powers.get(kind, 0) <= 0:
            raise Err("You have no " + kind + " uses left.")
        cur = frame_now(rc)
        if cur < 0:
            raise Err("Wait for the gates to open.")
        finish = room["result"]["distance"] * RACE_FPS
        duration = (min(room.get("shield_duration", 1) * RACE_FPS, finish - cur) if kind == "shield"
                    else min(round(float(room.get("push_len", 0.25)) * RACE_FPS), finish - cur) if kind == "push" else min(RACE_FPS, finish - cur))
        if duration <= 0:
            raise Err("The race has finished; powers are no longer available.")
        own_horse = me["horse"]["name"]
        target = own_horse
        shift = 0
        if kind in ("whip", "spur", "block"):
            shift_fraction = room.get("power_effects", DEFAULT_POWER_EFFECTS)[kind]
            magnitude = len(room["result"]["horses"]) * shift_fraction
            shift = -magnitude if kind in ("whip", "spur") else magnitude
        if kind == "block":
            positions = current_race_positions(room, cur)
            ahead = [(positions[h["name"]] - positions.get(own_horse, 0), h["name"]) for h in room["result"]["horses"] if h["name"] != own_horse and positions[h["name"]] > positions.get(own_horse, 0)
                     and not any(e.get("power") == "shield" and e["horse"] == h["name"] and e["start_frame"] <= cur < e["end_frame"] for e in room.get("power_events", []))]
            if not ahead:
                raise Err("No unshielded horse is ahead of you to block right now.")
            target = min(ahead)[1]
        race_names = {horse["name"] for horse in room["result"]["horses"]}
        if target not in race_names or (kind == "block" and target == own_horse):
            raise Err("Block must target another horse in this race.")
        hold = None
        start = cur
        own_events = [e for e in room.get("power_events", []) if e["horse"] == own_horse and e.get("power") != "shield" and e["end_frame"] > cur]
        if kind in ("whip", "spur"):
            if any(e.get("power") != "push" and e["start_frame"] <= cur for e in own_events):
                raise Err("That horse already has an active power.")
            for e in own_events:       # a Whip or Spur replaces any Push that is running or waiting
                if e.get("power") == "push":
                    if e["start_frame"] <= cur:
                        e["end_frame"] = cur
                    else:
                        room["power_events"].remove(e)
        elif kind == "push":
            # Push presses are always counted: one made while another power runs waits for it; up to 3 Pushes can be running or waiting
            pushes = [e for e in own_events if e.get("power") == "push"]
            if len(pushes) >= 3:
                for e in pushes:
                    if e["start_frame"] <= cur:
                        e["end_frame"] = cur
                    else:
                        room["power_events"].remove(e)
                powers[kind] -= 1
                apply_power_events(room)
                raise Err("Too many Pushes: all your running and waiting Pushes were cancelled.")
            last = max(own_events, key=lambda e: e["end_frame"]) if own_events else None
            if last:
                start = last["end_frame"]
            if start >= finish:
                raise Err("Not enough race left to queue that Push.")
            duration = min(round(float(room.get("push_len", 0.25)) * RACE_FPS), finish - start)
            horse_now = next(h for h in room["result"]["horses"] if h["name"] == own_horse)
            ranks_now = horse_now.get("base_ranks", horse_now["ranks"])
            # the first Push of a chain holds the speed you have when it starts; each Push right after another holds one rank slower than it
            if last and last.get("power") == "push":
                hold = min(len(room["result"]["horses"]) - 1.0, last["hold"] + float(room.get("push_loss", 1)))
            else:
                hold = float(ranks_now[min(len(ranks_now) - 1, int(start // RACE_FPS))])
        else:
            for event in room.get("power_events", []):
                if event["horse"] == target and event["start_frame"] <= cur < event["end_frame"]:
                    if kind == "shield" and event.get("power") == "shield":
                        raise Err("Your horse already has an active Shield.")
                    if kind == "block" and event.get("power") == "shield":
                        raise Err("That horse is protected by Shield.")
                    if kind not in ("shield",) and event.get("power") != "shield":
                        raise Err("That horse already has an active power.")
        event = dict(power=kind, horse=target, by=me["name"], shift=shift, start_frame=start, end_frame=start + duration)
        if kind == "push":
            event["hold"] = hold
        room.setdefault("power_events", []).append(event)
        powers[kind] -= 1
        apply_power_events(room)
        return room_state(room, me["token"])
    if path == "/api/lane_auto":
        if not host:
            raise Err("Only the host chooses automatic lane changes for the room.")
        if room["phase"] != "lobby":
            raise Err("Choose Auto or manual lane changes before the race starts.")
        room["lane_auto_all"] = bool(d.get("auto", True))
        return room_state(room, me["token"])
    if path == "/api/lane":
        if room["phase"] != "done" or not room.get("rc") or not room["result"].get("bend", {}).get("moves"):
            raise Err("Lane changes are not on in this race.")
        rc = room["rc"]
        if rc["state"] != "play":
            raise Err("Start or resume the race before changing lane.")
        own_horse = me["horse"]["name"]
        if own_horse not in (room["result"]["bend"].get("steer") or []):
            raise Err("Only a player's own horse can be steered.")
        direction = -1 if str(d.get("dir", "")).lower() in ("in", "-1") else 1
        cur = int(math.ceil(frame_now(rc)))
        if cur < 0:
            raise Err("Wait for the gates to open.")
        if cur >= room["result"]["distance"] * RACE_FPS:
            raise Err("The race has finished.")
        if not bend_simulate(room, cur, probe=(own_horse, direction))[3]:
            raise Err("No room to move " + ("in" if direction < 0 else "out") + " (a lane needs one length of room, and lanes run 1 to " + str(len(room["result"]["horses"])) + ").")
        room.setdefault("lane_events", []).append(dict(horse=own_horse, by=me["name"], dir=direction, frame=cur))
        apply_power_events(room)
        return room_state(room, me["token"])
    if path == "/api/next":
        if not host:
            raise Err("Only the host can start the next round.")
        R = room["result"]
        info = pr_info(room)
        if info:
            room.setdefault("pr", {}).update({name: v["after"] for name, v in info.items()})
        if room.get("points_enabled"):
            for horse in R["horses"]:
                if not horse["ai"]:
                    room.setdefault("scores", {}).setdefault(horse["owner"], 0)
                    room["scores"][horse["owner"]] += int(horse.get("points_earned", 0))
        solo_won = bool(room.get("solo_mode") and any(not h["ai"] and h["owner"] == me["name"] and h["position"] == 1 for h in R["horses"]))
        stay_solo_level = bool(room.get("solo_mode") and solo_won and d.get("solo_stay_level"))
        advance_solo_level = bool(room.get("solo_mode") and solo_won and not stay_solo_level)
        if room.get("solo_mode"):
            room.setdefault("solo_history", []).append(dict(
                level=room.get("solo_level", 1), race=room["round"], distance=R["distance"],
                horses=[dict(name=h["name"], ai=h["ai"], you=bool(not h["ai"] and h["owner"] == me["name"]),
                             position=h["position"], total=h["total"], ranks=h.get("ranks", []),
                             plan=h.get("plan") if not h["ai"] and h["owner"] == me["name"] else None)
                        for h in R["horses"]]))
        room["last"] = dict(distance=R["distance"], horses=[dict(name=h["name"], stable=h.get("stable", ""), ai=h["ai"], owner=h["owner"], roster_id=h.get("roster_id"), position=h["position"], total=h["total"], ranks=h.get("ranks", []), plan=h["plan"]) for h in R["horses"]])
        for p in room["players"]:
            p["last_plan"] = p["plan"] if room.get("horse_mode") == "own" else None
            shift_reset(p)
        if advance_solo_level:
            room["solo_level"] = room.get("solo_level", 1) + 1
            max_opponents = max(1, MAX_RUNNERS - room.get("solo_horse_count", 1))
            room["ai"] = min(max_opponents, room.get("ai", 1) + 1)
            room["solo_opponents"] = room["ai"]
        room["phase"], room["result"], room["rc"] = "lobby", None, None
        if advance_solo_level:
            # New level means a new lineup and one additional challenger.
            room["ai_field"] = None
        elif not room.get("solo_mode") and room.get("change_horses_on_replay", True):
            room["ai_field"] = None
        room["power_events"] = []
        room["lane_events"] = []
        room["round"] += 1
        for p in room["players"]:
            p["plan"] = p.get("solo_plans", [None])[0] if room.get("solo_mode") else None
            p["powers"] = player_power_counts(room, p)
        if room.get("horse_mode") == "random" and (not room.get("solo_mode") and room.get("change_horses_on_replay", True)):
            assign_random_roster(room)
        if room.get("solo_mode"):
            if advance_solo_level:
                message = "Level %d: new opponents, now %d AI challengers. Your horse stays the same." % (room["solo_level"], room["ai"])
            elif stay_solo_level:
                message = "You stayed on Level %d with the same opponents." % room["solo_level"]
            else:
                message = "Level %d: same opponents. Adjust your training and try again." % room["solo_level"]
            add_room_message(room, "Challenge", message, "system")
        return room_state(room, me["token"])
    if path == "/api/leave":
        add_room_message(room, "Room", f"{me['name']} left the room.", "system")
        room["players"] = [p for p in room["players"] if p is not me]
        if not room["players"]:
            del ROOMS[room["code"]]
        elif host:
            room["host"] = room["players"][0]["token"]
        return dict(ok=True)
    if path == "/api/kick":
        if not host:
            raise Err("Only the host can remove a player.")
        if room["phase"] != "lobby":
            raise Err("Players can only be removed before the race starts.")
        target_name = clean_name(d.get("player_name"))
        target = next((p for p in room["players"] if p["name"].casefold() == target_name.casefold()), None)
        if not target:
            raise Err("That player is no longer in the room.")
        if target["token"] == room["host"]:
            raise Err("The host cannot remove themselves.")
        add_room_message(room, "Room", f"{target['name']} was removed by the host.", "system")
        room["players"].remove(target)
        if room.get("horse_mode") == "random":
            assign_random_roster(room)
        return room_state(room, me["token"])
    raise Err("Unknown request.")


class H(BaseHTTPRequestHandler):
    server_version = "FamilyRace/1"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", cache="no-store"):
        b = body if isinstance(body, bytes) else body.encode("utf8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(b)

    def _api(self, path, d):
        try:
            LOCK.acquire(priority=100 if path in ("/api/power", "/api/lane") else 0)
            try:
                out = api(path, d)
            finally:
                LOCK.release()
            self._send(200, json.dumps(out))
        except Err as e:
            self._send(400, json.dumps(dict(error=str(e))))
        except (ValueError, TypeError, KeyError):
            self._send(400, json.dumps(dict(error="Bad request.")))

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self._send(200, f.read(), "text/html")
        if u.path.startswith("/assets/"):
            root = os.path.realpath(os.path.join(HERE, "assets"))
            fp = os.path.realpath(os.path.join(HERE, u.path.lstrip("/")))
            ext = os.path.splitext(fp)[1].lower()
            ct = {".gif": "image/gif", ".png": "image/png", ".jpg": "image/jpeg", ".svg": "image/svg+xml"}.get(ext)
            if fp.startswith(root + os.sep) and ct and os.path.isfile(fp):
                with open(fp, "rb") as f:
                    return self._send(200, f.read(), ct, "public, max-age=86400")
            return self._send(404, json.dumps(dict(error="Not found.")))
        if u.path == "/manifest.webmanifest":
            # lets a phone open the game from the Home Screen in full screen, sideways, with no browser bars
            manifest = dict(name="Family Race", short_name="Family Race", start_url="/", display="fullscreen", orientation="landscape",
                            background_color="#0f1a14", theme_color="#0f1a14")
            return self._send(200, json.dumps(manifest), "application/manifest+json")
        if u.path == "/health":
            return self._send(200, "ok", "text/plain")
        if u.path in ("/api/state", "/api/horse-search", "/api/training-options"):
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            return self._api(u.path, q)
        self._send(404, json.dumps(dict(error="Not found.")))

    def do_POST(self):
        u = urlparse(self.path)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > MAX_BODY:
                return self._send(413, json.dumps(dict(error="Too big.")))
            d = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(d, dict):
                raise ValueError
        except ValueError:
            return self._send(400, json.dumps(dict(error="Bad request.")))
        self._api(u.path, d)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print("Family Race on http://0.0.0.0:%d" % port, flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()
