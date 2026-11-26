# CLAUDE.md

Whale Watch: a phone web app (PWA on GitHub Pages) for whale sightings near Edmonds, WA, with push alerts
sent by a scheduled GitHub Action. See `README.md` for setup and how it works.

- `index.html`: the whole app (no build step). `sw.js`: offline cache and push handling. Bump `SHELL` in `sw.js` when app files change.
- `checker/check.py`: the alert checker. The direction parsing and distance maths are duplicated in `index.html`; keep them in step.
- `tools/make_icons.py` generates the icons. Edit the script and rerun it; don't hand-edit the PNGs.
- Data comes from the Acartia API (`https://acartia.io/api/v1/sightings/current`); `created` times are UTC.

Before committing:

```sh
python -m unittest discover checker/tests
```
