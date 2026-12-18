# Whale Watch alert server (Cloudflare Worker)

A small free service that stores each phone's alert settings, so people can turn on alerts with one tap and no GitHub account or token.

It is only a **registry**. The GitHub Action still does the whale checking and sends the notifications:

```
phone app ──PUT──▶ Worker + D1 database ◀──GET── GitHub Action (checker/check.py) ──push──▶ phones
```

The Action reads the phones from the Worker every run, and tells it which phones the push service rejected, so those phones can re-subscribe themselves the next time the app opens.

## Cost

Everything here fits Cloudflare's free plan (Workers, D1) and GitHub's free Actions minutes for a public repo. The Worker only handles a few requests per phone per day. Limits to know about: 100,000 D1 row writes per day and 100,000 Worker requests per day. If you ever get near that, Workers Paid is $5/month. There is no cost for the checker, because it is a public repo.

## Deploy (once)

You need a free Cloudflare account, Node 20+ and this repo cloned on your computer.

```sh
cd worker
npm install
npx wrangler login
npx wrangler d1 create whale-watch        # prints a database_id
```

1. Paste that `database_id` into `wrangler.toml` (replace the zeros).
2. Create the table, then set a long random token that only the checker will know:

```sh
npm run db:init
openssl rand -hex 32                       # copy this
npx wrangler secret put CHECKER_TOKEN      # paste it when asked
npm run deploy                             # prints https://whale-watch.<you>.workers.dev
```

3. In the GitHub repo → Settings → Secrets and variables → Actions → **Secrets**, add:
   - `REGISTRY_URL`: the workers.dev address from the deploy step (no trailing path)
   - `REGISTRY_TOKEN`: the same random token

   As soon as `REGISTRY_TOKEN` exists, the workflow stops passing repo variables to the checker, so phone details no longer appear in public logs.
4. In `index.html`, set `const WORKER_URL = 'https://whale-watch.<you>.workers.dev';`, push, and let Pages deploy.
5. Open the app on each phone once. It takes a fresh push subscription (the old ones' addresses were printed in public logs) and registers it with the Worker. You can then delete the old `DEVICE_*` variables and the `ALERT_DEVICES` secret.

`ALLOWED_ORIGIN` in `wrangler.toml` must match where the app is served (already `https://liamrock.github.io`).

### Optional: rate limit

Uncomment the `[[ratelimits]]` block in `wrangler.toml` if your plan offers the Rate Limiting binding. It caps how often one address can register. Without it the Worker still limits request size, push hosts and total devices (`MAX_DEVICES`).

## API

| Route | Who | What |
|---|---|---|
| `PUT /api/device` | the app | save `{s, p, roam, old?}`; `old` is a previous endpoint to remove |
| `DELETE /api/device` | the app | `{endpoint}`: forget this phone |
| `GET /api/status/:id` | the app | `{registered, dead}` |
| `GET /api/devices` | checker (Bearer token) | every phone, including rejected ones |
| `POST /api/dead` | checker (Bearer token) | `{ids}`: mark phones the push service rejected |
| `GET /api/health` | anyone | `{ok:true}` |

A daily cron deletes phones rejected for over 30 days and ones not updated for over 400 days.

## Develop

```sh
npm test          # 14 tests on a SQLite stand-in for D1
npm run db:init:local
npx wrangler dev --local   # needs .dev.vars with CHECKER_TOKEN=... (16+ characters)
```
