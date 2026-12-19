# Whale Watch: Edmonds

A phone web app that shows live whale sightings around Edmonds, WA and sends a notification when
whales are close enough to drive over and see from shore. It also warns you when whales are
heading toward Edmonds, or when listeners hear whale calls on the Sunset Bay hydrophone just north of town.

**App:** https://liamrock.github.io/edmonds-whale-watch/

**Built with AI:** made by Liam Rock with Claude (Anthropic) as an AI coding assistant. Liam directs the project and tests it; Claude wrote much of the code.

## Install on your phone

- **iPhone:** open the link in Safari, tap **Share → Add to Home Screen**, then open it from the home screen.
  (iOS only sends notifications to web apps on the home screen. Needs iOS 16.4 or later.)
- **Android:** open the link in Chrome and tap **Install app** (or **⋮ → Add to Home screen**).

## Turn on alerts

1. In the app, open **Alerts**, set your home and distances, and tap **Turn on alerts**.
2. **Connect GitHub (recommended, one-time):** create a
   [fine-grained token](https://github.com/settings/personal-access-tokens/new) with access to only
   this repository and only the **Variables: Read and write** permission, then paste it into the app.
   The app then keeps its alert record (push subscription, settings, home and roaming spot) in a
   private repository variable `DEVICE_<id>`, and updates it whenever something changes.
   *Without a token:* tap **Or copy an alert code by hand**, and paste the code into the `ALERT_DEVICES`
   secret as its own line. That code doesn't roam, and you have to copy it again after changing settings.
3. To check it works: **Actions → Check for whales → Run workflow**, tick *Send a test notification*.

## If alerts stop arriving

Phones' push connections can expire (clearing app data, reinstalling the app, or the push service dropping
them). When a push is rejected, the checker records that phone in `state.json` (`dead`) on the `state` branch.
Next time you open the app it sees that, gets a new connection and, with the GitHub token connected, updates
its alert record and deletes the old one by itself. Without the token, or if that fails, a banner on the Now
tab says "Alerts stopped reaching this phone" with a **Fix alerts** button (without the token you then copy the
new alert code again). Old `DEVICE_*` variables from phones you no longer use stay in
**Settings → Secrets and variables → Actions → Variables** and just log a warning each run; delete them there.

## Home and roaming

- **Home:** set it with **Use my location** or **Pick on map**, and give it a name.
- **Measure from the shore:** distances are measured from the nearest viewpoint on
  [Orca Network's map of shore viewpoints](https://www.google.com/maps/d/viewer?mid=1xIsepZY5h_8oA2nd6IwJN-Y7lhk)
  (within 15 km), or one you pick, since the whales are on the water and not at your door.
  The same 224 viewpoints are used for "Drive to". Regenerate them with `python tools/fetch_viewpoints.py`.
- **Roaming** (*Ask* / *Automatic* / *Off*): when the app is open and you're more than
  max(8 km, "whales here" distance) from home, it offers to watch from the viewpoint nearest to you, or
  switches automatically. Coming back home switches it back.
  - **Only while the app is open:** phones don't let web apps track location in the background, so the
    check runs when you open the app and every 5 minutes while it's open.
  - **Expiry:** a roaming spot lasts 3 days after you last open the app, then alerts fall back to home.
  - **Alerts follow you** only with the GitHub token connected.
  - **"Nearest" is straight-line,** so it can pick a viewpoint on the wrong side of an island. Tap
    **Back to home** if it picks a bad one.

## How it works

```
Acartia API ─────┐
                 ├─► GitHub Action (every 5 min, daylight) ──► Web Push ──► your phone
Orcasound API ───┤
                 └─► the app (live list, map, "drive here", source links, "listen live")
```

- **Sightings:** the [Acartia](https://acartia.io) data cooperative pools community whale reports. Its
  `GET /api/v1/sightings/current` endpoint needs no key and returns the last week of sightings from every
  contributor. In practice almost all of them come from [Orca Network](https://www.orcanetwork.org),
  whose volunteers watch the Edmonds area closely. Reports appear a few minutes after they're made.
  A free Acartia account (API token) unlocks the older history, but no extra live sources.
- **Source links:** Acartia records carry no link to the original post, and Orca Network posts its live
  reports in its [Facebook group](https://www.facebook.com/groups/564701038927716). Each Orca Network
  sighting gets a **Find post** link (searches the group for the observer named in the report) and an
  **Orca Network group** link. Both need you signed in to Facebook and a member of the group.
- **Hydrophones:** [Orcasound](https://live.orcasound.net)'s public API lists detections that listeners
  flag on its underwater microphones. Only listener-confirmed whale detections are used (the machine
  detector is too noisy). An alert needs 2+ reports within 45 minutes on a hydrophone within 1.5× your
  "whales here" distance, which means Sunset Bay for Edmonds. On 22 Nov 2026 it heard J, K and L pods
  about 30 minutes before anyone saw them.
- **Alerts:** `checker/check.py` runs in `.github/workflows/check.yml`. For each phone it finds new
  reports (under 90 minutes old) within the "whales here" distance, or further out but heading toward
  your spot (the direction is read from words like "southbound" or "NB" in the report). It sends at most
  one notification per check, then "still there" updates at the interval you chose. Priority:
  whales seen nearby, then calls on a nearby hydrophone, then whales heading your way. What it has
  already sent is saved on the `state` branch.
- **App:** `index.html` is a single-file PWA (no build step). It reads both APIs directly, refreshes
  every 2 minutes while open and works offline with the last data. Map tiles are © OpenStreetMap.

## Secrets

| Secret | What |
| --- | --- |
| `VAPID_PRIVATE` | Private half of the Web Push key. The public half is `VAPID_PUBLIC` in `index.html`. |
| `ALERT_DEVICES` | Alert codes copied by hand from the app, one per line (the no-token option). |

Repository **variables** named `DEVICE_<id>` hold the records the app writes itself. They are JSON like
`{"s": <push subscription>, "p": <settings incl. home spot>, "roam": {"name", "lat", "lon", "at"} | null}`.
Variables aren't visible to the public even on a public repo. Delete one to forget a phone.

To make a new key pair, generate a P-256 key, put the base64url raw private key in `VAPID_PRIVATE`
and the base64url uncompressed public key in `index.html`. Every phone then has to turn alerts on again.

## Development

```sh
python -m http.server 8765      # then open http://localhost:8765
python -m unittest discover checker/tests
python tools/make_icons.py      # regenerate the icons
```

Bump `SHELL` in `sw.js` when you change the app files, so phones pick up the new version.

## Alert server (optional, for sharing the app)

By default each phone needs a GitHub token to keep its settings in the repo. For an app other people can use, `worker/` holds a free Cloudflare Worker that stores phone settings instead, so alerts are one tap. See [worker/README.md](worker/README.md). The checker stays on GitHub Actions.

## Limits

- GitHub runs scheduled workflows on a best-effort basis. Checks can be a few minutes late, and sometimes later at busy times.
- Arrival estimates assume about 7 km/h and a straight line. Whales mill and turn around, so treat them as a hint.
- Please follow the [Be Whale Wise](https://www.bewhalewise.org) guidelines on the water.
