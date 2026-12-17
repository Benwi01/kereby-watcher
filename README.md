# Jeg elsker min kæreste ❤️ (Boligvagt)

Holder øje med nye lejligheder på https://kereby.dk/bolig/ og sender push-beskeder via ntfy.

**App:** https://boligvagt.glas-player.workers.dev (åbn i Safari → Del → Føj til hjemmeskærm)

## Sådan virker det
En Cloudflare Worker (`worker/index.js`) gør det hele:
- **Cron hvert 5. minut** henter Kerebys boligside, finder nye boliger (og boliger der bliver ledige igen) og sender push til hver telefon, hvis filter de matcher.
- **KV** gemmer boligerne (`state`) og hver telefons ntfy-emne og filter (`user:<id>`).
- **`/api/listings`** og **`/api/user/:id`** bruges af appen i `public/`.

Hver telefon får sit eget id og ntfy-emne første gang appen åbnes fra hjemmeskærmen. Budget og filtre i appen styrer både, hvad man ser, og hvad man får push om.

## Udvikling
```
npx wrangler dev --test-scheduled      # lokalt; kør cron med /__scheduled
npx wrangler deploy
```
`watcher.py` er den gamle Python-version (bruges stadig til `python watcher.py --list`).
