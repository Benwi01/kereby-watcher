# Boligvagt (Kereby-watcher)

Tjekker https://kereby.dk/bolig/ hvert 5.–15. minut via GitHub Actions og sender en push-besked, når der kommer nye boliger, der matcher dine krav, eller når en reserveret bolig bliver ledig igen.

- **App:** https://benwi01.github.io/kereby-watcher/ (åbn den i Safari, tryk på Del og vælg *Føj til hjemmeskærm*)
- **Push-beskeder:** Installer **ntfy** fra App Store og abonnér på dit emne. Emnet ligger som hemmeligheden `NTFY_TOPIC` under Settings → Secrets → Actions.

## Krav for push-beskeder
Ret `config.json`. Det kan du også gøre fra telefonen på github.com: åbn filen og tryk på blyanten. Eksempel:
```json
"postnumre": ["2200", "2100", "1556"],
"min_vaerelser": 2,
"min_m2": 60,
"max_husleje": 15000,
"statusser": ["available"]
```
Filtrene i appen påvirker kun, hvad du ser i appen.

## Filer
- `watcher.py`: henter siden, sender beskeder og skriver `docs/listings.json`
- `seen.json`: boliger, der allerede er set
- `docs/`: web-appen (GitHub Pages)
- `.github/workflows/watch.yml`: den planlagte kørsel

Kør lokalt: `python watcher.py --list` viser alle boliger nu, og `python watcher.py --test` sender en test-notifikation.
