# fuel-prices-it

Italian fuel price lookups via MIMIT (Ministero delle Imprese e del Made in
Italy) "Osservaprezzi Carburanti" open data — benzina, gasolio, GPL, metano.

## Install

```bash
pip install .
```

Installs the `fuelpricesit` command.

## Usage

```bash
fuelpricesit comune "Roma" --fuel benzina --output json
fuelpricesit near --lat 41.89 --lon 12.51 --radius-km 5 --fuel gasolio
fuelpricesit address "Via Roma 10, Pomezia" --radius-km 10
```

See `skill/SKILL.md` for the full command reference (written for use as a
Hermes Agent skill, but documents every flag and behavior either way).

## Notes

- Data refreshed daily by MIMIT; cached locally (~24h for the station
  registry, ~6h for prices).
- Prices older than 30 days are excluded by default (`--max-age-days 0` to
  disable) — the upstream feed occasionally contains stale entries.
- Address geocoding via OpenStreetMap/Nominatim, cached permanently,
  rate-limited per Nominatim's usage policy.
