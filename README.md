# Whale Watch: Edmonds

A phone web app that shows live whale sightings around Edmonds, WA and sends a notification when
whales are close enough to drive over and see from shore. It also warns you when whales are
heading toward Edmonds.

**App:** https://liamrock.github.io/edmonds-whale-watch/

## Install on your phone

- **iPhone:** open the link in Safari, tap **Share → Add to Home Screen**, then open it from the home screen.
  (iOS only sends notifications to web apps on the home screen. Needs iOS 16.4 or later.)
- **Android:** open the link in Chrome and tap **Install app** (or **⋮ → Add to Home screen**).

## Turn on alerts

1. In the app, open **Alerts**, pick your spot and distances, and tap **Turn on alerts**.
2. Tap **Copy code**, then **Open GitHub secret**. Paste the code into the `ALERT_DEVICES`
   secret on its own line (one line per phone; lines starting with `#` are ignored) and save.
3. To check it works: **Actions → Check for whales → Run workflow**, tick *Send a test notification*.

If you change your alert settings later, the app shows a new code. Replace the old line in the secret with it.

## How it works

```
Acartia API ──► GitHub Action (every 5 min, daylight) ──► Web Push ──► your phone
     │
     └────────► the app (live list, map, "drive here" button)
```

- **Data:** the [Acartia](https://acartia.io) data cooperative pools community whale reports from
  [Orca Network](https://www.orcanetwork.org), Whale Alert / Conserve.io and others. Its
  `GET /api/v1/sightings/current` endpoint needs no key and returns the last week of sightings.
  Reports usually appear a few minutes after they're made. Orca Network's volunteers watch the Edmonds
  area closely, so most local reports come from them.
- **Alerts:** `checker/check.py` runs in `.github/workflows/check.yml`. For each phone it finds new
  reports (under 90 minutes old) within the "whales here" distance, or further out but heading toward
  your spot (the direction is read from words like "southbound" or "NB" in the report). It sends at most
  one notification per check, then "still there" updates at the interval you chose. What it has
  already sent is saved on the `state` branch.
- **App:** `index.html` is a single-file PWA (no build step). It reads Acartia directly, refreshes
  every 2 minutes while open and works offline with the last data. Map tiles are © OpenStreetMap.

## Secrets

| Secret | What |
| --- | --- |
| `VAPID_PRIVATE` | Private half of the Web Push key. The public half is `VAPID_PUBLIC` in `index.html`. |
| `ALERT_DEVICES` | Alert codes from the app, one per line. |

To make a new key pair, generate a P-256 key, put the base64url raw private key in `VAPID_PRIVATE`
and the base64url uncompressed public key in `index.html`. Every phone then has to turn alerts on again.

## Development

```sh
python -m http.server 8765      # then open http://localhost:8765
python -m unittest discover checker/tests
python tools/make_icons.py      # regenerate the icons
```

Bump `SHELL` in `sw.js` when you change the app files, so phones pick up the new version.

## Limits

- GitHub runs scheduled workflows on a best-effort basis. Checks can be a few minutes late, and sometimes later at busy times.
- Arrival estimates assume about 7 km/h and a straight line. Whales mill and turn around, so treat them as a hint.
- Please follow the [Be Whale Wise](https://www.bewhalewise.org) guidelines on the water.
