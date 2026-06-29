"""fuelpricesit: Italian fuel price lookups via MIMIT open data.

Text output by default; pass --output json for machine-readable output
intended for use from a Hermes skill.
"""

from __future__ import annotations

import json
from enum import Enum
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from . import core

app = typer.Typer(help="Query Italian fuel prices (MIMIT open data).")
console = Console()
err_console = Console(stderr=True)


class OutputFormat(str, Enum):
    text = "text"
    json = "json"


def _load_stations(cache_dir: Path) -> list[core.Station]:
    return core.parse_anagrafica(core.fetch_anagrafica(cache_dir=cache_dir))


def _load_prices(cache_dir: Path) -> list[core.PriceRow]:
    return core.parse_prezzi(core.fetch_prezzi(cache_dir=cache_dir))


def _price_rows_to_dicts(
    rows: list[core.PriceRow], stations_by_id: dict[str, core.Station]
) -> list[dict]:
    out = []
    for p in rows:
        st = stations_by_id.get(p.id_impianto)
        out.append(
            {
                "id_impianto": p.id_impianto,
                "nome_impianto": st.nome_impianto if st else None,
                "bandiera": st.bandiera if st else None,
                "comune": st.comune if st else None,
                "indirizzo": st.indirizzo if st else None,
                "fuel": p.fuel_category,
                "fuel_label": p.desc_carburante,
                "prezzo": p.prezzo,
                "self_service": p.is_self,
                "last_updated": p.dt_comu,
                "age_days": round(p.age_days, 1) if p.age_days is not None else None,
            }
        )
    return out


@app.command()
def near(
    lat: float = typer.Option(..., help="Latitude of the search point"),
    lon: float = typer.Option(..., help="Longitude of the search point"),
    radius_km: float = typer.Option(5.0, help="Search radius in km"),
    fuel: Optional[str] = typer.Option(
        None, help="Fuel category: benzina, gasolio, gpl, metano"
    ),
    self_service: bool = typer.Option(
        False, "--self-service", help="Only self-service prices"
    ),
    limit: int = typer.Option(10, help="Max number of cheapest results to return"),
    max_age_days: Optional[float] = typer.Option(
        30.0,
        help="Exclude prices older than this many days (MIMIT data can contain "
        "stale entries). Pass 0 or a negative number to disable this filter.",
    ),
    output: OutputFormat = typer.Option(OutputFormat.text, "--output"),
    cache_dir: Path = typer.Option(core.DEFAULT_CACHE_DIR, help="Cache directory"),
):
    """Find the cheapest fuel prices near a lat/lon point."""
    stations = _load_stations(cache_dir)
    prices = _load_prices(cache_dir)

    nearby = core.stations_near(stations, lat, lon, radius_km)
    if not nearby:
        if output == OutputFormat.json:
            print(json.dumps({"results": [], "message": "no stations in radius"}))
        else:
            console.print(f"No stations found within {radius_km} km.")
        return

    distance_by_id = {s.id_impianto: d for s, d in nearby}
    station_ids = set(distance_by_id.keys())
    fuel_cat = core.normalize_fuel(fuel) if fuel else None
    age_filter = None if max_age_days is not None and max_age_days <= 0 else max_age_days

    matched = core.best_prices_for_stations(
        station_ids,
        prices,
        fuel_category=fuel_cat,
        self_service_only=self_service,
        max_age_days=age_filter,
    )
    matched.sort(key=lambda p: p.prezzo)
    matched = matched[:limit]

    stations_by_id = {s.id_impianto: s for s in stations}

    if output == OutputFormat.json:
        rows = _price_rows_to_dicts(matched, stations_by_id)
        for r in rows:
            r["distance_km"] = round(distance_by_id.get(r["id_impianto"], 0.0), 2)
        print(json.dumps({"results": rows}, ensure_ascii=False))
        return

    if not matched:
        console.print("No matching prices found for that fuel/filter combination.")
        return

    table = Table(title=f"Cheapest fuel within {radius_km} km")
    table.add_column("Stazione")
    table.add_column("Bandiera")
    table.add_column("Comune")
    table.add_column("Carburante")
    table.add_column("Prezzo (EUR/L)", justify="right")
    table.add_column("Self", justify="center")
    table.add_column("km", justify="right")
    table.add_column("Aggiornato")

    for p in matched:
        st = stations_by_id.get(p.id_impianto)
        table.add_row(
            st.nome_impianto if st else p.id_impianto,
            st.bandiera if st else "-",
            st.comune if st else "-",
            p.desc_carburante,
            f"{p.prezzo:.3f}",
            "si" if p.is_self else "no",
            f"{distance_by_id.get(p.id_impianto, 0.0):.1f}",
            p.dt_comu,
        )
    console.print(table)


@app.command()
def comune(
    nome_comune: str = typer.Argument(..., help="Comune name, e.g. 'Milano'"),
    fuel: Optional[str] = typer.Option(None, help="Fuel category filter"),
    self_service: bool = typer.Option(False, "--self-service"),
    limit: int = typer.Option(10),
    max_age_days: Optional[float] = typer.Option(
        30.0, help="Exclude prices older than this many days. 0 or negative disables."
    ),
    output: OutputFormat = typer.Option(OutputFormat.text, "--output"),
    cache_dir: Path = typer.Option(core.DEFAULT_CACHE_DIR),
):
    """Find the cheapest fuel prices in a given comune (town/city)."""
    stations = _load_stations(cache_dir)
    prices = _load_prices(cache_dir)

    local = core.stations_in_comune(stations, nome_comune)
    if not local:
        if output == OutputFormat.json:
            print(json.dumps({"results": [], "message": "comune not found"}))
        else:
            console.print(f"No stations found for comune '{nome_comune}'.")
        return

    station_ids = {s.id_impianto for s in local}
    fuel_cat = core.normalize_fuel(fuel) if fuel else None
    age_filter = None if max_age_days is not None and max_age_days <= 0 else max_age_days
    matched = core.best_prices_for_stations(
        station_ids,
        prices,
        fuel_category=fuel_cat,
        self_service_only=self_service,
        max_age_days=age_filter,
    )
    matched.sort(key=lambda p: p.prezzo)
    matched = matched[:limit]

    stations_by_id = {s.id_impianto: s for s in stations}

    if output == OutputFormat.json:
        rows = _price_rows_to_dicts(matched, stations_by_id)
        print(json.dumps({"results": rows}, ensure_ascii=False))
        return

    if not matched:
        console.print(f"No matching prices found in {nome_comune}.")
        return

    table = Table(title=f"Cheapest fuel in {nome_comune}")
    table.add_column("Stazione")
    table.add_column("Bandiera")
    table.add_column("Carburante")
    table.add_column("Prezzo (EUR/L)", justify="right")
    table.add_column("Self", justify="center")
    table.add_column("Aggiornato")

    for p in matched:
        st = stations_by_id.get(p.id_impianto)
        table.add_row(
            st.nome_impianto if st else p.id_impianto,
            st.bandiera if st else "-",
            p.desc_carburante,
            f"{p.prezzo:.3f}",
            "si" if p.is_self else "no",
            p.dt_comu,
        )
    console.print(table)


@app.command()
def address(
    query: str = typer.Argument(..., help="Free-text Italian address, e.g. 'Via Roma 10, Pomezia'"),
    radius_km: float = typer.Option(5.0, help="Search radius in km around the resolved address"),
    fuel: Optional[str] = typer.Option(
        None, help="Fuel category: benzina, gasolio, gpl, metano"
    ),
    self_service: bool = typer.Option(
        False, "--self-service", help="Only self-service prices"
    ),
    limit: int = typer.Option(10, help="Max number of cheapest results to return"),
    max_age_days: Optional[float] = typer.Option(
        30.0, help="Exclude prices older than this many days. 0 or negative disables."
    ),
    output: OutputFormat = typer.Option(OutputFormat.text, "--output"),
    cache_dir: Path = typer.Option(core.DEFAULT_CACHE_DIR, help="Cache directory"),
):
    """Resolve a free-text Italian address via OpenStreetMap/Nominatim, then
    find the cheapest fuel prices within radius_km of it.

    Geocode results are cached permanently on disk (addresses don't move),
    so repeated lookups of the same address never re-hit the network.
    """
    try:
        geo = core.geocode_address(query, cache_dir=cache_dir)
    except core.GeocodeUnavailableError as exc:
        if output == OutputFormat.json:
            print(json.dumps({"results": [], "error": str(exc)}))
        else:
            err_console.print(f"[red]Geocoding error:[/red] {exc}")
        raise typer.Exit(code=1)

    if geo is None:
        if output == OutputFormat.json:
            print(json.dumps({"results": [], "message": "address not found"}))
        else:
            err_console.print(f"Could not resolve address: {query}")
        return

    if output == OutputFormat.text:
        console.print(f"[dim]Resolved to: {geo.display_name} ({geo.lat:.5f}, {geo.lon:.5f})[/dim]")

    # Delegate to the same logic as `near`, now that we have coordinates.
    near(
        lat=geo.lat,
        lon=geo.lon,
        radius_km=radius_km,
        fuel=fuel,
        self_service=self_service,
        limit=limit,
        max_age_days=max_age_days,
        output=output,
        cache_dir=cache_dir,
    )


@app.command()
def refresh(
    cache_dir: Path = typer.Option(core.DEFAULT_CACHE_DIR),
):
    """Force a fresh download of both MIMIT datasets, bypassing the cache."""
    anagrafica_path = cache_dir / "anagrafica_impianti_attivi.csv"
    prezzi_path = cache_dir / "prezzo_alle_8.csv"
    for p in (anagrafica_path, prezzi_path):
        if p.exists():
            p.unlink()
    core.fetch_anagrafica(cache_dir=cache_dir, max_age_seconds=0)
    core.fetch_prezzi(cache_dir=cache_dir, max_age_seconds=0)
    console.print("Cache refreshed.")


def main():
    app()


if __name__ == "__main__":
    main()
