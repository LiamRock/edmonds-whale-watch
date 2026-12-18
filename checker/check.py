#!/usr/bin/env python3
"""Whale alert checker.

Runs on a schedule in GitHub Actions. Fetches current sightings from the Acartia
data cooperative and human-confirmed whale detections from Orcasound hydrophones,
works out which matter to each registered phone (close to its home spot, heading
toward it, or heard on a nearby hydrophone) and sends a Web Push notification.

Environment:
  ALERT_DEVICES   one alert code per line (copied from the app's Alerts tab)
  ALERT_VARS      JSON of all repository variables; DEVICE_<id> ones are records the app keeps up to date
  REGISTRY_URL    base URL of the Cloudflare Worker that stores phones' alert records (optional)
  REGISTRY_TOKEN  bearer token for its /api/devices and /api/dead (the Worker's CHECKER_TOKEN secret)
  VAPID_PRIVATE   VAPID private key (base64url, raw 32 bytes)
  SEND_TEST       "true" to send a test notification to every device and stop

Usage: check.py STATE_FILE
"""

import base64
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://acartia.io/api/v1/sightings/current"
ORCASOUND = (
    "https://live.orcasound.net/api/json/detections?include=feed&sort=-timestamp"
    "&filter%5Bsource%5D=human&filter%5Bcategory%5D=whale&page%5Blimit%5D=100"
    "&fields%5Bfeed%5D=slug,name,location_point"
)
APP_URL = "https://liamrock.github.io/edmonds-whale-watch/"
VAPID_SUB = "https://liamrock.github.io"  # contact for push services: an origin, no path

DEFAULT_PREFS = {
    "name": "Edmonds",
    "lat": 47.8110,
    "lon": -122.3860,
    "near_km": 8,
    "watch_km": 30,
    "approaching": True,
    "repeat_min": 45,
    "hydrophones": True,  # alert on whale calls heard on Orcasound hydrophones in range  # "still there" updates at most this often; 0 turns them off
    "species": ["orca", "humpback", "gray", "minke", "other"],
}

FRESH_MIN = 90  # reports older than this are too stale to drive for
WATCH_REPEAT_MIN = 60  # "heading your way" alerts at most this often
ENCOUNTER_GAP_MIN = 180  # a near alert after this long counts as a new encounter
HYDRO_FRESH_MIN = 45  # hydrophone detections count for this long
HYDRO_MIN_REPORTS = 2  # one listener report alone is often a seal, a boat or a train
HYDRO_REPEAT_MIN = 60
HYDRO_RANGE = 1.5  # hydrophones within this many times near_km count (Sunset Bay is 7 km from Edmonds)
NEAR_QUIET_MIN = 45  # no hydrophone alert this soon after a "whales near" alert
ROAM_TTL_H = 72  # a roaming spot not refreshed by the app for this long falls back to home
SPEED_KMH = 7.0  # rough whale travel speed, for the arrival estimate
MAX_SEEN = 3000

# 16-point compass, in degrees clockwise from north.
COMPASS = {
    "n": 0, "nne": 22.5, "ne": 45, "ene": 67.5, "e": 90, "ese": 112.5, "se": 135, "sse": 157.5,
    "s": 180, "ssw": 202.5, "sw": 225, "wsw": 247.5, "w": 270, "wnw": 292.5, "nw": 315, "nnw": 337.5,
}
WORDS = {
    "north": "n", "south": "s", "east": "e", "west": "w",
    "northeast": "ne", "northwest": "nw", "southeast": "se", "southwest": "sw",
}
_word = r"(north|south|east|west|northeast|northwest|southeast|southwest|north-east|north-west|south-east|south-west)"
_abbr = r"(nnw|nne|ene|ese|sse|ssw|wsw|wnw|ne|nw|se|sw|n|s|e|w)"
DIR_PATTERNS = [
    re.compile(r"\b([NSEW]{1,3})B\b"),  # NB, SB, NWB (case-sensitive so "sb" in words can't match)
    re.compile(r"\b" + _abbr + r"[\s-]*bound\b", re.I),  # N bound, SE-bound
    re.compile(r"\b" + _word + r"[\s-]*bound\b", re.I),  # northbound, south bound
    re.compile(
        r"\b(?:heading|headed|trending|trend|travel+ing|moving|going|swimming)\s+(?:to(?:wards?)?\s+the\s+)?" + _word + r"\b",
        re.I,
    ),
]


def heading_of(text):
    """Travel direction mentioned in a report, in degrees, or None."""
    best = None
    for pat in DIR_PATTERNS:
        m = pat.search(text or "")
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), m.group(1))
    if not best:
        return None
    tok = best[1].lower().replace("-", "")
    tok = WORDS.get(tok, tok)
    return COMPASS.get(tok)


def species_of(kind):
    k = (kind or "").lower()
    if "orca" in k or "killer" in k:
        return "orca"
    for s in ("humpback", "minke"):
        if s in k:
            return s
    if "gray" in k or "grey" in k:
        return "gray"
    return "other"


def species_label(kind):
    return {"orca": "Orcas", "humpback": "Humpback", "gray": "Gray whale", "minke": "Minke whale"}.get(
        species_of(kind), "Whales"
    )


def offset_km(lat0, lon0, lat, lon):
    """East/north offset in km of (lat, lon) from (lat0, lon0). Flat-earth, fine within ~50 km."""
    x = (lon - lon0) * 111.32 * math.cos(math.radians(lat0))
    y = (lat - lat0) * 110.57
    return x, y


def compass_name(deg):
    names = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
    return names[int(((deg % 360) + 22.5) // 45) % 8]


def assess(s, prefs):
    """Distance, bearing and approach estimate of sighting s relative to the home spot."""
    x, y = offset_km(prefs["lat"], prefs["lon"], s["latitude"], s["longitude"])
    dist = math.hypot(x, y)
    out = {"dist": dist, "bearing": math.degrees(math.atan2(x, y)) % 360, "heading": heading_of(s.get("data_source_comments"))}
    out["approach"] = None
    if out["heading"] is not None and dist > 0:
        h = math.radians(out["heading"])
        hx, hy = math.sin(h), math.cos(h)
        along = -(x * hx + y * hy)  # km still to travel before passing closest to home
        cross = abs(x * hy - y * hx)  # how close they would pass
        if along > 0:
            out["approach"] = {"along": along, "cross": cross, "eta_min": along / SPEED_KMH * 60}
    return out


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def clean_note(text):
    return re.sub(r"^\s*\[[^\]]+\]\s*", "", text or "").strip()


def ago(minutes):
    minutes = max(0, int(round(minutes)))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    return f"{minutes // 60}h {minutes % 60:02d}m ago"


def duration(minutes):
    minutes = int(round(minutes / 5.0) * 5)
    if minutes < 60:
        return f"{max(minutes, 5)} min"
    return f"{minutes // 60}h {minutes % 60:02d}m" if minutes % 60 else f"{minutes // 60}h"


def device_from(obj, now=None):
    """A device from an alert record {s: subscription, p: prefs, roam: {lat, lon, name, at}}, or None.

    A roaming spot fresher than ROAM_TTL_H replaces the home spot in the returned prefs.
    """
    sub = obj.get("s") or obj.get("subscription")
    if not isinstance(sub, dict) or "endpoint" not in sub:
        return None
    prefs = dict(DEFAULT_PREFS)
    prefs.update(obj.get("p") or {})
    roam = obj.get("roam")
    now = time.time() if now is None else now
    roaming = False
    if isinstance(roam, dict) and {"lat", "lon", "at"} <= roam.keys():
        try:
            if 0 <= now - float(roam["at"]) <= ROAM_TTL_H * 3600:
                prefs.update(lat=float(roam["lat"]), lon=float(roam["lon"]), name=roam.get("name") or "your spot")
                roaming = True
        except (TypeError, ValueError):
            pass
    dev_id = hashlib.sha256(sub["endpoint"].encode()).hexdigest()[:12]
    return {"id": dev_id, "sub": sub, "prefs": prefs, "roaming": roaming}


def parse_devices(raw, now=None):
    """Alert codes from the ALERT_DEVICES secret, one per line."""
    devices = []
    for line in (raw or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            if line.startswith("{"):
                obj = json.loads(line)
            else:
                obj = json.loads(base64.urlsafe_b64decode(line + "=" * (-len(line) % 4)))
        except ValueError as e:
            print(f"::warning::Skipping an alert code that could not be read ({e})")
            continue
        dev = device_from(obj, now)
        if dev:
            devices.append(dev)
        else:
            print("::warning::Skipping an alert code with no push subscription in it")
    return devices


def parse_var_devices(raw_vars, now=None):
    """Devices the app registered itself as DEVICE_<id> repository variables (JSON of all variables)."""
    try:
        all_vars = json.loads(raw_vars or "{}") or {}
    except ValueError:
        return []
    devices = []
    for name, value in sorted(all_vars.items()):
        if not name.upper().startswith("DEVICE_"):
            continue
        try:
            dev = device_from(json.loads(value), now)
        except (TypeError, ValueError, AttributeError) as e:
            print(f"::warning::Skipping variable {name} ({e})")
            continue
        if dev:
            devices.append(dev)
    return devices


def all_devices(secret_raw, vars_raw, now=None):
    """Devices from both places. A phone registered in both is taken from its variable, which is kept current."""
    by_id = {d["id"]: d for d in parse_devices(secret_raw, now)}
    by_id.update({d["id"]: d for d in parse_var_devices(vars_raw, now)})
    return list(by_id.values())


class RegistryError(Exception):
    pass


def _registry_request(base, token, path, data=None):
    headers = {"Authorization": f"Bearer {token}", "User-Agent": "edmonds-whale-watch-checker/1", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    return urllib.request.Request(
        base.rstrip("/") + path, data=None if data is None else json.dumps(data).encode(), headers=headers,
        method="GET" if data is None else "POST",
    )


def fetch_registry(base, token, now=None, sleep=time.sleep):
    """Devices the Cloudflare Worker holds. A device the push service rejected has `registry_dead` set to when.

    Raises RegistryError if the list can't be read, so a run never mistakes "couldn't reach it" for "no phones".
    """
    data, last = None, None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(_registry_request(base, token, "/api/devices"), timeout=20) as r:
                data = json.load(r)
            if not isinstance(data, dict) or not isinstance(data.get("devices"), list):
                data = None
                raise ValueError("unexpected response shape")
            break
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 403):
                break  # a wrong token won't get better by retrying
            if attempt < 2:
                sleep(3 * (attempt + 1))
    if data is None:
        raise RegistryError(str(last))
    devices = []
    for rec in data["devices"]:
        dev = device_from(rec, now) if isinstance(rec, dict) else None
        if not dev:
            print("::warning::Skipping a registry record with no push subscription in it")
            continue
        if rec.get("dead_at"):
            dev["registry_dead"] = int(rec["dead_at"])
        devices.append(dev)
    return devices


def report_dead(base, token, ids):
    """Tell the Worker which phones the push service rejected, so the app can fix itself. Best effort."""
    if not ids:
        return
    try:
        with urllib.request.urlopen(_registry_request(base, token, "/api/dead", {"ids": list(ids)}), timeout=20) as r:
            r.read()
        print(f"Reported {len(ids)} rejected device(s) to the registry")
    except (urllib.error.URLError, OSError) as e:
        print(f"::warning::Could not report rejected devices to the registry ({e}); will retry next run")


def newly_dead(state, registry_devices):
    """Registry devices the checker has seen rejected that the registry doesn't know about yet."""
    known = {d["id"] for d in registry_devices if d.get("registry_dead")}
    mine = {d["id"] for d in registry_devices}
    return sorted(i for i in state.get("dead", {}) if i in mine and i not in known)


def hydrophone_events(detections, prefs, now):
    """Hydrophones in range with enough fresh human-confirmed whale detections to trust.

    Returns a list of dicts sorted nearest first: slug, name, dist, bearing, count, ids, notes, latest.
    """
    by_feed = {}
    for d in detections:
        age_min = (now - d["t"]) / 60
        if age_min > HYDRO_FRESH_MIN or age_min < -30:
            continue
        by_feed.setdefault(d["slug"], []).append(d)
    events = []
    for slug, ds in by_feed.items():
        if len(ds) < HYDRO_MIN_REPORTS:
            continue
        f = ds[0]
        x, y = offset_km(prefs["lat"], prefs["lon"], f["lat"], f["lon"])
        dist = math.hypot(x, y)
        if dist > prefs["near_km"] * HYDRO_RANGE:
            continue
        notes = []
        for d in sorted(ds, key=lambda d: -d["t"]):
            n = (d.get("desc") or "").strip()
            if n and n.lower() not in (m.lower() for m in notes):
                notes.append(n)
        events.append(
            {
                "slug": slug,
                "name": f["name"],
                "dist": dist,
                "bearing": math.degrees(math.atan2(x, y)) % 360,
                "count": len(ds),
                "ids": [d["id"] for d in ds],
                "notes": notes[:3],
                "latest": max(d["t"] for d in ds),
            }
        )
    return sorted(events, key=lambda e: e["dist"])


def decide(sightings, prefs, dev_state, now, detections=()):
    """Pick at most one notification for a device. Mutates dev_state. Returns payload or None."""
    seen = set(dev_state.get("seen", []))
    allowed = set(prefs.get("species") or DEFAULT_PREFS["species"])
    near, coming = [], []
    for s in sightings:
        sid = s.get("entry_id") or s.get("ssemmi_id")
        if not sid or sid in seen:
            continue
        try:
            t = parse_time(s["created"])
            lat, lon = float(s["latitude"]), float(s["longitude"])
        except (KeyError, TypeError, ValueError):
            continue
        age_min = (now - t) / 60
        if age_min > FRESH_MIN or age_min < -30:
            continue
        if species_of(s.get("type")) not in allowed:
            continue
        s = dict(s, latitude=lat, longitude=lon)
        a = assess(s, prefs)
        if a["dist"] > prefs["watch_km"]:
            continue
        seen.add(sid)
        item = (t, s, a, age_min)
        if a["dist"] <= prefs["near_km"]:
            near.append(item)
        elif prefs.get("approaching", True) and a["approach"] and a["approach"]["cross"] <= prefs["near_km"]:
            coming.append(item)

    # Hydrophones: only events with at least one detection we haven't counted before.
    heard = []
    if prefs.get("hydrophones", True):
        for e in hydrophone_events(detections, prefs, now):
            if any(i not in seen for i in e["ids"]):
                heard.append(e)
            seen.update(e["ids"])

    dev_state["seen"] = sorted(seen)[-MAX_SEEN:] if len(seen) > MAX_SEEN else sorted(seen)
    last_near = dev_state.get("last_near", 0)
    last_watch = dev_state.get("last_watch", 0)
    last_hydro = dev_state.get("last_hydro", 0)
    place = prefs.get("name") or "your spot"

    still = now - last_near < ENCOUNTER_GAP_MIN * 60
    repeat = float(prefs.get("repeat_min") or 0)
    if near and (not still or (repeat > 0 and now - last_near >= repeat * 60)):
        t, s, a, age_min = max(near, key=lambda i: i[0])
        what = species_label(s.get("type"))
        title = f"{what} still near {place}" if still else f"{what} near {place} now!"
        bits = [f"{a['dist']:.1f} km {compass_name(a['bearing'])}"]
        if a["heading"] is not None:
            bits.append(f"heading {compass_name(a['heading'])}")
        bits.append(ago(age_min))
        dev_state["last_near"] = now
        dev_state["last_watch"] = now
        return {
            "title": title,
            "body": f"{clean_note(s.get('data_source_comments'))}\n{' · '.join(bits)}",
            "tag": "whales-near",
            "url": f"{APP_URL}#s={s.get('entry_id', '')}",
        }

    # A visual report says more than a hydrophone, so stay quiet while near-alerts are flowing.
    hydro_gap = max(repeat, HYDRO_REPEAT_MIN) if repeat > 0 else ENCOUNTER_GAP_MIN
    if heard and now - last_near >= NEAR_QUIET_MIN * 60 and now - last_hydro >= hydro_gap * 60:
        e = heard[0]
        body = [f"{e['count']} listener reports in the last {HYDRO_FRESH_MIN} min, latest {ago((now - e['latest']) / 60)}"]
        if e["notes"]:
            body.insert(0, " · ".join(f"“{n}”" for n in e["notes"]))
        body.append(f"Hydrophone is {e['dist']:.1f} km {compass_name(e['bearing'])} of {place}. Tap to listen.")
        dev_state["last_hydro"] = now
        dev_state["last_watch"] = now
        return {
            "title": f"Whale calls on the {e['name']} hydrophone",
            "body": "\n".join(body),
            "tag": "whales-heard",
            "url": f"{APP_URL}#h={e['slug']}",
        }

    quiet_since = max(last_near, last_watch)
    if coming and now - quiet_since >= WATCH_REPEAT_MIN * 60:
        t, s, a, age_min = min(coming, key=lambda i: i[2]["approach"]["eta_min"] + i[3])
        eta = max(5, a["approach"]["eta_min"] - age_min)
        what = species_label(s.get("type"))
        dev_state["last_watch"] = now
        return {
            "title": f"{what} heading toward {place}",
            "body": (
                f"{clean_note(s.get('data_source_comments'))}\n"
                f"{a['dist']:.0f} km {compass_name(a['bearing'])}, heading {compass_name(a['heading'])} · "
                f"could pass in ~{duration(eta)} · {ago(age_min)}"
            ),
            "tag": "whales-coming",
            "url": f"{APP_URL}#s={s.get('entry_id', '')}",
        }
    return None


def parse_detections(doc):
    """Orcasound JSON:API detections (with included feeds) -> flat dicts."""
    feeds = {}
    for inc in doc.get("included", []):
        if inc.get("type") == "feed":
            a = inc.get("attributes", {})
            p = a.get("location_point") or {}
            coords = p.get("coordinates") if isinstance(p, dict) else None
            if coords and len(coords) == 2:
                feeds[inc["id"]] = {"slug": a.get("slug"), "name": a.get("name"), "lon": coords[0], "lat": coords[1]}
    out = []
    for d in doc.get("data", []):
        a = d.get("attributes", {})
        feed = feeds.get(((d.get("relationships") or {}).get("feed") or {}).get("data", {}).get("id"))
        if not feed or a.get("source") != "human" or a.get("category") != "whale":
            continue
        try:
            t = datetime.fromisoformat(a["timestamp"].replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError):
            continue
        out.append(dict(feed, id=d["id"], t=t, desc=a.get("description")))
    return out


def fetch_detections():
    """Human-confirmed whale detections from Orcasound. Never fatal: returns [] on failure."""
    req = urllib.request.Request(ORCASOUND, headers={"Accept": "application/vnd.api+json", "User-Agent": "edmonds-whale-watch (github actions)"})
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            return parse_detections(json.load(r))
    except Exception as e:  # noqa: BLE001 - hydrophones are a bonus; carry on without them
        print(f"::warning::Orcasound fetch failed ({e})")
        return []


def fetch_sightings():
    req = urllib.request.Request(API, headers={"User-Agent": "edmonds-whale-watch (github actions)"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                data = json.load(r)
            if isinstance(data, list):
                return data
            raise ValueError("unexpected response shape")
        except Exception as e:  # noqa: BLE001 - retry any network or parse failure
            print(f"Acartia fetch failed ({e}), attempt {attempt + 1}")
            time.sleep(5 * (attempt + 1))
    raise SystemExit("Could not reach Acartia")


def send(device, payload, vapid_private):
    from pywebpush import WebPushException, webpush

    device["gone"] = False
    try:
        webpush(
            subscription_info=device["sub"],
            data=json.dumps(payload),
            vapid_private_key=vapid_private,
            vapid_claims={"sub": VAPID_SUB},
            ttl=1800,
            headers={"Urgency": "high"},
        )
        print(f"Sent to {device['id']}: {payload['title']}")
        return True
    except WebPushException as e:
        code = getattr(e.response, "status_code", None)
        if code in (404, 410):
            device["gone"] = True  # the push service dropped this subscription; main() records it for the app
            print(f"::warning::Device {device['id']} is no longer subscribed. Re-enable alerts in the app and update ALERT_DEVICES.")
        else:
            print(f"::warning::Push to {device['id']} failed: {e}")
        return False


def process(devices, state, sightings, detections, now, vapid, sender=None):
    """Decide and send for every device, and update state in place.

    state["dead"] maps a device id to the time its push subscription was first rejected (404/410).
    The app reads it from the state branch and re-subscribes that phone. The entry goes away when a
    push to the device succeeds or the device is no longer registered.
    """
    sender = sender or send
    devs = state.setdefault("devices", {})
    dead = state.setdefault("dead", {})
    for d in devices:
        if d.get("registry_dead"):
            dead.setdefault(d["id"], d["registry_dead"])  # already known to be rejected: don't spend a push on it
            continue
        ds = devs.setdefault(d["id"], {})
        saved = json.loads(json.dumps(ds))
        payload = decide(sightings, d["prefs"], ds, now, detections)
        if not payload:
            continue
        if sender(d, payload, vapid):
            dead.pop(d["id"], None)
        else:
            # Push failed (e.g. the phone's subscription expired): don't mark these reports as
            # alerted, so the next run tries again once the phone is re-subscribed.
            ds.clear()
            ds.update(saved)
            if d.get("gone"):
                dead.setdefault(d["id"], int(now))  # keep the first time, so state doesn't change every run
    # Forget devices that are no longer registered.
    registered = {d["id"] for d in devices}
    for k in list(devs):
        if k not in registered:
            del devs[k]
    for k in list(dead):
        if k not in registered:
            del dead[k]
    if not dead:
        del state["dead"]


def save_state(path, state, before):
    """Write the state file if it changed since `before` (its JSON when loaded)."""
    if json.dumps(state, sort_keys=True) == before:
        return
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1, sort_keys=True)
        f.write("\n")
    print("State updated")


def send_test(devices, state, now, vapid, sender=None):
    """Send the test notification to every device, and note which ones the push service has dropped."""
    sender = sender or send
    dead = state.setdefault("dead", {})
    for d in devices:
        if d.get("registry_dead"):
            dead.setdefault(d["id"], d["registry_dead"])
            continue
        payload = {"title": "Whale alerts are working", "body": f"You'll hear from me when whales are near {d['prefs']['name']}.", "tag": "test", "url": APP_URL}
        if sender(d, payload, vapid):
            dead.pop(d["id"], None)
        elif d.get("gone"):
            dead.setdefault(d["id"], int(now))
    for k in list(dead):
        if k not in {d["id"] for d in devices}:
            del dead[k]
    if not dead:
        del state["dead"]


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    state_path = sys.argv[1]
    devices = all_devices(os.environ.get("ALERT_DEVICES"), os.environ.get("ALERT_VARS"))
    registry_url = os.environ.get("REGISTRY_URL", "").strip()
    registry_token = os.environ.get("REGISTRY_TOKEN", "").strip()
    registry_devices = []
    if registry_url:
        if not registry_token:
            raise SystemExit("REGISTRY_URL is set but REGISTRY_TOKEN is missing")
        try:
            registry_devices = fetch_registry(registry_url, registry_token)
        except RegistryError as e:
            # Stop here: carrying on without the registry's phones would make the state forget them.
            raise SystemExit(f"::error::Could not read the device registry ({e}). Stopping without changes.")
        by_id = {d["id"]: d for d in devices}
        by_id.update({d["id"]: d for d in registry_devices})  # the registry is kept current by the app, so it wins
        devices = list(by_id.values())
    vapid = os.environ.get("VAPID_PRIVATE", "").strip()
    if not devices:
        print("::notice::No devices registered yet. Turn on alerts in the app.")
        return
    if not vapid:
        raise SystemExit("VAPID_PRIVATE secret is missing")

    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (FileNotFoundError, ValueError):
        state = {}
    before = json.dumps(state, sort_keys=True)

    if os.environ.get("SEND_TEST", "").lower() == "true":
        send_test(devices, state, time.time(), vapid)
        save_state(state_path, state, before)
        if registry_url:
            report_dead(registry_url, registry_token, newly_dead(state, registry_devices))
        return

    sightings = fetch_sightings()
    detections = fetch_detections()
    now = time.time()
    print(f"{len(sightings)} sightings from Acartia, {len(detections)} hydrophone detections, {len(devices)} device(s)")
    for d in devices:
        print(f"  {d['id']}: watching {d['prefs']['name']}" + (" (roaming)" if d["roaming"] else ""))
    process(devices, state, sightings, detections, now, vapid)

    save_state(state_path, state, before)
    if registry_url:
        report_dead(registry_url, registry_token, newly_dead(state, registry_devices))


if __name__ == "__main__":
    main()
