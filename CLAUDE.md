# CLAUDE.md

## Prompt files: NEW or OLD

Work for this project may be handed over in prompt files such as `prompt.txt` in the repo root. The first line of every prompt file is a status label:

- `STATUS: NEW`: not done yet. Carry out the prompt.
- `STATUS: OLD`: already done. Don't redo it. Only use it for context.

1. If it is `NEW`, do the work it describes.
2. When you have finished all of it, change the line to `STATUS: OLD`, then commit and push that change with the rest of the work.
3. If it is `OLD`, don't redo it. Tell the user it is already marked done and ask what they want.
4. If a file has no status line, ask the user before acting on it.

## Project

Whale Watch: a phone web app (PWA on GitHub Pages) for whale sightings near Edmonds, WA. It also sends
push alerts from a scheduled GitHub Action when whales are near Edmonds or heading toward it. `README.md`
has user-facing setup and the architecture diagram.

- Live app: https://liamrock.github.io/edmonds-whale-watch/ (Pages serves `main` at `/`, so pushing to `main` deploys)
- Repo: https://github.com/LiamRock/edmonds-whale-watch (public, so Pages and Actions minutes are free)

### Files

- `index.html`: the whole app, plain HTML/CSS/JS with no build step and no npm. Tabs: Now, Map, Alerts.
  Prefs and the last data are kept in `localStorage` (`ww-prefs`, `ww-ui`, `ww-cache`, `ww-code`).
- `sw.js`: offline shell cache, `push` and `notificationclick` handlers. **Bump `SHELL`** when app files change, so phones update.
- `checker/check.py`: the alert checker (Python, stdlib plus `pywebpush`). `decide()` holds the alert rules.
  Tests are in `checker/tests/`, run against `sample_sightings.json`, a real week of API data (Nov 20–25 2026).
- `.github/workflows/check.yml`: runs the checker every 5 min from 12:00 to 04:59 UTC. `workflow_dispatch` with
  `test: true` sends a test push. `tests.yml` runs the unit tests on push.
- `tools/make_icons.py`: generates `icon-*.png` and `badge-72.png`. Edit the script and rerun it. Don't hand-edit the PNGs.

### Data: Acartia

- `GET https://acartia.io/api/v1/sightings/current` needs no key, sends CORS `*`, and returns about the last 7 days (~200 rows).
- Fields used: `entry_id`, `created` (**UTC**, `"YYYY-MM-DD HH:MM:SS"`), `latitude`, `longitude`, `type`
  ("Southern Resident Orca", "Orca", "Humpback", "Gray Whale", "Unspecified", …), `no_sighted`, and
  `data_source_comments`, which is free text starting with `[Orca Network]` and is where the travel direction comes from.
- Most rows come from Orca Network via Conserve.io's Spotter API. Reports land about 5 min after they're made.
- `/current` already includes every contributor's last week. The other endpoints (`/sightings`, `/sightings/trusted`)
  return 401 without a token from a free acartia.io account, and would add history, not new live sources.
- No other public API was found: Whale Alert, Happywhale and WRAS have none.
- **No source URLs.** Records have no link or post ID. Orca Network posts live reports in Facebook group
  `564701038927716`. Its website's "recent sightings" pages are gone (404), and the monthly archive lags about a year.
  So the app links to a group search for the observer, taken from the last `(...)` in the note, skipping `(ID ...)`
  (`observerOf()` / `sourceLinks()` in `index.html`).

### Data: Orcasound hydrophones

- `GET https://live.orcasound.net/api/json/detections?include=feed&filter[source]=human&filter[category]=whale&sort=-timestamp&page[limit]=N`
  (JSON:API, no key, CORS `*`, send `Accept: application/vnd.api+json`). Feed location is GeoJSON
  `location_point.coordinates = [lon, lat]`. Listen page: `https://live.orcasound.net/listen/<slug>`.
- Only `source=human` is used: `machine` detections include trains and boats. Human `whale` reports are sometimes
  wrong too, hence the 2-report minimum. 100 human whale detections cover about 6 days.
- Feeds near Edmonds: `sunset-bay` ("Beach Camp at Sunset Bay", 47.865, -122.334, about 7 km NE). `bush-point` is about 30 km away
  across Whidbey, so it's excluded by `HYDRO_RANGE` (1.5 × `near_km`).
- Fixture: `checker/tests/sample_detections.json` (human whale detections, 20–26 Nov 2026).

### Alerts: how they reach the phone

1. The app subscribes with the VAPID public key (`VAPID_PUBLIC` in `index.html`).
2. **With a GitHub token (main path):** the user pastes a fine-grained PAT that can only touch this repo with
   Variables: read/write. It's stored in `localStorage` (`ww-token`). `syncDevice()` writes the record
   `{s, p, roam}` to repo variable `DEVICE_<first 12 hex of sha256(endpoint)>`: PATCH, then POST on 404. It
   skips the write when the value hasn't changed (`ww-sync`). It's called on prefs change (debounced), roaming
   change, app open and visibility change. "Turn off" deletes the variable.
   **Without a token:** the user copies an alert code (base64url `{s, p}`) into the `ALERT_DEVICES` secret.
   Lines starting with `#` are ignored.
3. The workflow passes `ALERT_VARS: ${{ toJSON(vars) }}`. `all_devices()` merges the secret and the variables, and
   for the same phone the variable wins. `device_from()` swaps in the roaming spot if `roam.at` is under `ROAM_TTL_H`
   (72 h) old.
4. The checker saves which reports it has already alerted on to `state.json` on the **`state` branch**. It only
   commits when something changes.

### Home, coast snapping and roaming (app side)

- `prefs.home` is `{name, lat, lon}` (older saved prefs with top-level `name/lat/lon` are migrated). `prefs.snap`
  measures from the nearest `VIEWPOINTS` entry within 15 km (`snapSpot()`), or `prefs.spot` if one was picked.
- `here` (from `updateHere()`) is the point every distance in the UI is measured from: the roaming spot if it's
  active, else the home spot. `serverPrefs()` always sends the *home* spot; the roaming spot goes in `roam`.
- `checkRoaming(mayPrompt)` runs on open, on visibility change and every 5 min. It only prompts for location
  permission after a tap. Away means more than `max(near_km, 10)` km from home. The modes are `ask` (banner,
  remembers "Not now" for 12 h within 10 km), `auto` and `off`. A roaming spot's `at` is refreshed at most hourly
  while the app is opened near it.
- The pane test trick: `geoState = async () => 'granted'; getPos = async () => ({lat, lon}); await checkRoaming(false)`.
- `viewpoints.js` is generated by `tools/fetch_viewpoints.py` from Orca Network's public My Maps KML (224 shore
  viewpoints, hydrophone entries dropped). Don't hand-edit it; add missing spots to `EXTRA` in the script.

5. **Dead subscriptions:** when a push gets 404/410, `send()` sets `device["gone"]` and `process()` records the
   device id in `state["dead"]` (first-seen time; cleared when a push succeeds or the device is unregistered).
   The app reads `state.json` from `raw.githubusercontent.com/.../state/state.json` on open (`checkPushHealth()`).
   If its own id (first 12 hex of sha256(endpoint), lowercase) is listed, `fixAlerts()` unsubscribes, subscribes
   again, `syncDevice(true)` writes the new `DEVICE_*` variable and deletes the old one (`syncInfo.name`). Without a
   token it shows the `#pushbar` banner, and `ww-resub` makes the Alerts tab ask for the new code. `sw.js` also
   handles `pushsubscriptionchange`. The checker can't delete variables itself: `GITHUB_TOKEN` has no
   variables scope, so dead variables from abandoned phones stay until deleted by hand.

- Secrets can't be read back. The VAPID private key exists only in the secret. If it has to change, make a new
  P-256 pair (see README), update both halves, and every phone must re-subscribe.
- Changing prefs in the app gives a new code, because prefs travel inside the code. The app shows a banner when
  the copied code is out of date.
- Alert rules: a report counts if it's under 90 min old. "Near" means within `near_km`. "Coming" means within
  `watch_km` with a parsed heading whose straight-line path passes within `near_km`. At most one push per device
  per run. "Still near" updates follow `repeat_min`, and an encounter counts as new after a 3 h gap.
- Hydrophone alerts (`hydrophone_events()`, pref `hydrophones`): 2+ human whale detections in the last 45 min on a
  feed within `near_km * 1.5`. They come after "near" and before "coming" in priority. None are sent within 45 min of a near
  alert, and they repeat at most every `max(repeat_min, 60)` min. The notification URL is `#h=<slug>`, which opens the Now tab.
- The direction parsing, flat-earth distance maths and hydrophone rule are **duplicated** in `index.html` and
  `check.py` (`hydroNow()` / `hydroSessions()` on the app side). Keep them in step.

### Alert server (branch `cloudflare-backend`)

- `worker/` is a Cloudflare Worker + D1 **registry only** (no pushing, no decisions): `PUT/DELETE /api/device`, `GET /api/status/:id`,
  and checker-only `GET /api/devices` / `POST /api/dead` (Bearer `CHECKER_TOKEN`). Tests: `cd worker && npm test` (Node 22, `node:sqlite` fake of D1).
- `check.py` merges phones from `REGISTRY_URL`/`REGISTRY_TOKEN` (registry wins over secret/variables). If the registry can't be read the run exits
  without touching state. Phones the registry flags dead (`registry_dead`) are skipped; newly rejected ones are POSTed back via `report_dead()`.
- `check.yml` passes empty `ALERT_VARS` once the `REGISTRY_TOKEN` secret exists, so repo variables stop being printed in public logs.
- `index.html`: `WORKER_URL` empty = GitHub-token mode; set = server mode (`syncServer()`, `/api/status` health check, one-time re-subscribe flagged by `ww-srv`).

### Gotchas found while building

- CARTO basemap tiles now need an API key, so the map uses `tile.openstreetmap.org`, inverted with a CSS filter in dark mode.
- py_vapid rejects a `sub` claim with a path. Use an origin only (`https://liamrock.github.io`), or a `mailto:` address (don't put the user's real email in a public repo).
- The Claude desktop browser pane doesn't run service workers, so the Notifications card can't be tested there
  (it times out after 6 s and shows a message). Test push on a real phone.
- GitHub turns off scheduled workflows in public repos after 60 days without activity. The workflow calls
  the "enable workflow" API each run to prevent that.
- To test the status cards locally, serve with `python -m http.server 8765`, then in the console set
  `data = {at: Date.now(), rows: normalize([...])}; render();` with fake fresh rows.

### Status (2026-11-26)

- Done: app, map, alert settings, checker, tests, Pages, secrets, `state` branch. A manual checker run succeeded
  ("No devices registered yet"). Added later the same day: Orca Network source links, Orcasound hydrophone detections
  (status card, list rows, map pins, alerts).
- **Not yet verified:** a real push reaching a phone (nobody has registered a device yet), and whether the
  Facebook "Find post" search reliably lands on the right post.
- Also added: home settings (my location / pick on map / name), coast snapping to Orca Network viewpoints, roaming,
  and GitHub-token sync through repo variables. The checker's handling of a `DEVICE_*` variable was tested end to end with
  a fake device; the app's real sync needs a phone with a push subscription and the user's token.
- Ideas not built: sightings history beyond 7 days (needs an Acartia token, which the user would have to create);
  a ferry-route viewpoint (Edmonds–Kingston); letting the user pick a different roaming viewpoint.

## Before committing

```sh
python -m unittest discover checker/tests
```
