---
name: fuel-prices-it
description: Look up current Italian fuel prices (benzina, gasolio, GPL, metano) by location, using official MIMIT (Ministero delle Imprese e del Made in Italy) open data. Use this whenever the user asks about fuel/gas prices in Italy, the cheapest station nearby, or prices in a specific comune/town.
---

# Fuel Prices IT

Queries official Italian government fuel price data (MIMIT "Osservaprezzi
Carburanti", updated daily) via the `fuelpricesit` CLI. Covers benzina,
gasolio, GPL, and metano, both self-service and attended (servito) prices.

Data is published daily as of 8am the previous day, sourced from station
operators under L. 99/2009 art. 51. Some individual stations may not have
reported a fresh price recently — always check the `last_updated` /
`Aggiornato` field before treating a price as current, especially if it
looks unusually low or high.

By default, results older than 30 days are excluded automatically (MIMIT's
feed occasionally contains prices the station never updated, sometimes for
years — these can otherwise sort to the top as misleadingly "cheap"). Each
JSON result also includes `age_days` for transparency. Pass
`--max-age-days 0` to any command to disable this filter if you specifically
need to see stale entries.

## When to use this

- "Dove è la benzina più economica vicino a me?"
- "Quanto costa il gasolio a <comune>?"
- "Cerca il GPL più economico in un raggio di X km da queste coordinate"

## Commands

All commands support `--output json` for structured results (use this when
you need to process results programmatically) or default text-table output
(use this when showing results directly to the user).

### Search by coordinates (radius)

```bash
fuelpricesit near --lat <LAT> --lon <LON> --radius-km <KM> [--fuel benzina|gasolio|gpl|metano] [--self-service] [--limit N] --output json
```

Use this when you have or can determine the user's coordinates (e.g. from
Home Assistant's `zone.home`, or a location they've shared). Results are
sorted cheapest-first and include `distance_km`.

### Search by free-text address

```bash
fuelpricesit address "<via, città>" --radius-km <KM> [--fuel ...] [--self-service] [--limit N] --output json
```

Use this when the user gives a street address rather than coordinates or a
comune name (e.g. "Via Roma 10, Pomezia"). Resolves the address via
OpenStreetMap/Nominatim, then searches the same way as `near`. Geocoded
addresses are cached permanently on disk, so repeat lookups of the same
address are instant and don't touch the network again.

This command can occasionally fail with a geocoding error if the public
Nominatim service is rate-limiting the network it's running on — if that
happens, fall back to `comune` with the town name instead, or ask the user
for coordinates.

### Search by comune (town/city name)

```bash
fuelpricesit comune "<NomeComune>" [--fuel benzina|gasolio|gpl|metano] [--self-service] [--limit N] --output json
```

Use this when the user names a town rather than giving coordinates. Comune
names should match Italian administrative names (e.g. "Roma", "Agrigento",
"Reggio Calabria"). If no results are found, the comune name may be
misspelled or not have any registered stations — ask the user to confirm or
try a nearby larger comune.

### Force a data refresh

```bash
fuelpricesit refresh
```

Data is cached locally (~24h for the station registry, ~6h for prices) so
repeated queries don't hit MIMIT's servers every time. Use `refresh` only if
the user explicitly asks for the absolute latest prices and you suspect the
cache is stale.

## Fuel categories

Use the normalized category names below in `--fuel`, not brand-specific
labels — the CLI already maps brand premium fuels (e.g. "Blue Super", "HiQ
Perform+", "Hi-Q Diesel", "Supreme Diesel") into these categories while
preserving the original label in output for display:

- `benzina` — petrol, including premium/branded variants
- `gasolio` — diesel, including premium/branded and HVO variants
- `gpl` — LPG
- `metano` — CNG/LNG

## Notes

- `isSelf`/`self_service`: `true` means self-service pump price (usually
  cheaper), `false` means attended/servito price.
- Prices are EUR per litre (or per kg for metano/GPL where applicable per
  MIMIT's own metadata).
- This is official government data, not a real-time aggregator — individual
  station updates can lag by hours to (rarely) much longer. Mention the
  `last_updated` timestamp to the user if it looks stale.
