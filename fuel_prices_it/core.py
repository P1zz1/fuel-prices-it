"""Core logic: download, cache, parse, and query MIMIT fuel price data."""

from __future__ import annotations

import csv
import io
import math
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Optional

import httpx

PREZZI_URL = "https://www.mimit.gov.it/images/exportCSV/prezzo_alle_8.csv"
ANAGRAFICA_URL = "https://www.mimit.gov.it/images/exportCSV/anagrafica_impianti_attivi.csv"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

# Nominatim usage policy (https://operations.osmfoundation.org/policies/nominatim/)
# requires a real, identifying User-Agent (stock http-library agents are
# rejected) and a max of 1 request/second. This is a single-user home
# install, well within the policy's "end-user triggered, moderate volume"
# allowance, but we still rate-limit and cache geocode results locally so
# repeat lookups of the same address never re-hit the network at all.
NOMINATIM_USER_AGENT = "hermes-fuel-prices-it-skill/0.1 (personal home use)"
NOMINATIM_MIN_INTERVAL_SECONDS = 1.1

# Default cache location; overridable by callers (e.g. via --cache-dir)
DEFAULT_CACHE_DIR = Path.home() / ".cache" / "fuel-prices-it"

# Field separator changed to "|" on 2026-02-10 per MIMIT's own notice.
SEP = "|"

# Normalize the messy real-world descCarburante free text into stable
# categories. Brand-specific premium names (Blue Super, HiQ Perform+, Hi-Q
# Diesel, Supreme Diesel, etc.) are mapped to their base fuel category so
# "benzina" queries still find them, while the original label is preserved
# for display.
FUEL_CATEGORY_MAP = {
    "benzina": "benzina",
    "benzina speciale": "benzina",
    "benzina wr 100": "benzina",
    "benzina plus 98": "benzina",
    "blue super": "benzina",
    "hiq perform+": "benzina",
    "gasolio": "gasolio",
    "gasolio speciale": "gasolio",
    "gasolio premium": "gasolio",
    "gasolio gelo": "gasolio",
    "gasolio alpino": "gasolio",
    "gasolio oro diesel": "gasolio",
    "blue diesel": "gasolio",
    "hi-q diesel": "gasolio",
    "supreme diesel": "gasolio",
    "hvolution": "gasolio",
    "hvo": "gasolio",
    "hvo100": "gasolio",
    "metano": "metano",
    "gnl": "metano",
    "gpl": "gpl",
}


def normalize_fuel(desc_carburante: str) -> str:
    """Map a raw descCarburante value to a stable category."""
    key = desc_carburante.strip().lower()
    return FUEL_CATEGORY_MAP.get(key, key)


def normalize_fuel_list(fuel: Optional[str]) -> Optional[set[str]]:
    """Parse a --fuel option value into a set of normalized categories.

    Accepts a single value ("benzina") or a comma-separated list
    ("benzina,gasolio") and normalizes each one independently. Returns
    None if fuel is None/empty, meaning "no filter."
    """
    if not fuel:
        return None
    parts = [p.strip() for p in fuel.split(",") if p.strip()]
    if not parts:
        return None
    return {normalize_fuel(p) for p in parts}


@dataclass
class Station:
    id_impianto: str
    gestore: str
    bandiera: str
    tipo_impianto: str
    nome_impianto: str
    indirizzo: str
    comune: str
    provincia: str
    lat: float
    lon: float


@dataclass
class PriceRow:
    id_impianto: str
    desc_carburante: str
    fuel_category: str
    prezzo: float
    is_self: bool
    dt_comu: str  # raw string, e.g. "28/05/2026 17:00:07", as published by MIMIT

    @property
    def dt_comu_parsed(self) -> Optional[datetime]:
        try:
            return datetime.strptime(self.dt_comu, "%d/%m/%Y %H:%M:%S")
        except ValueError:
            return None

    @property
    def age_days(self) -> Optional[float]:
        dt = self.dt_comu_parsed
        if dt is None:
            return None
        return (datetime.now() - dt).total_seconds() / 86400


def _http_get_text(url: str, timeout: float = 30.0) -> str:
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.text


@dataclass
class GeocodeResult:
    query: str
    display_name: str
    lat: float
    lon: float


class GeocodeUnavailableError(RuntimeError):
    """Raised when Nominatim can't be reached or rejects the request."""


_LAST_NOMINATIM_CALL = 0.0


def _nominatim_rate_limit() -> None:
    """Enforce the policy's 1 request/second cap, process-wide."""
    global _LAST_NOMINATIM_CALL
    elapsed = time.time() - _LAST_NOMINATIM_CALL
    if elapsed < NOMINATIM_MIN_INTERVAL_SECONDS:
        time.sleep(NOMINATIM_MIN_INTERVAL_SECONDS - elapsed)
    _LAST_NOMINATIM_CALL = time.time()


def _geocode_cache_path(cache_dir: Path) -> Path:
    return _cache_path(cache_dir, "geocode_cache.csv")


def _load_geocode_cache(cache_dir: Path) -> dict[str, GeocodeResult]:
    path = _geocode_cache_path(cache_dir)
    if not path.exists():
        return {}
    out: dict[str, GeocodeResult] = {}
    with path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.reader(f):
            if len(row) != 4:
                continue
            query, display_name, lat, lon = row
            try:
                out[query] = GeocodeResult(query, display_name, float(lat), float(lon))
            except ValueError:
                continue
    return out


def _append_geocode_cache(cache_dir: Path, result: GeocodeResult) -> None:
    path = _geocode_cache_path(cache_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow([result.query, result.display_name, result.lat, result.lon])


def geocode_address(
    address: str, cache_dir: Path = DEFAULT_CACHE_DIR
) -> Optional[GeocodeResult]:
    """Resolve a free-text address to lat/lon via Nominatim, with a
    permanent on-disk cache (addresses don't move) and the rate limiting
    and User-Agent the Nominatim usage policy requires."""
    cache_key = address.strip().lower()
    cache = _load_geocode_cache(cache_dir)
    if cache_key in cache:
        return cache[cache_key]

    _nominatim_rate_limit()
    params = {
        "q": address,
        "format": "json",
        "limit": "1",
        "countrycodes": "it",
    }
    headers = {"User-Agent": NOMINATIM_USER_AGENT}
    try:
        with httpx.Client(timeout=15.0, headers=headers) as client:
            resp = client.get(NOMINATIM_URL, params=params)
            resp.raise_for_status()
            data = resp.json()
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        if status in (403, 429):
            raise GeocodeUnavailableError(
                "Nominatim rejected the request (rate-limited or blocked for this "
                "network). Try again later, or use 'comune'/'near' with coordinates "
                "instead."
            ) from exc
        raise GeocodeUnavailableError(f"Nominatim request failed: HTTP {status}") from exc
    except httpx.RequestError as exc:
        raise GeocodeUnavailableError(f"Could not reach Nominatim: {exc}") from exc

    if not data:
        return None

    top = data[0]
    result = GeocodeResult(
        query=cache_key,
        display_name=top.get("display_name", address),
        lat=float(top["lat"]),
        lon=float(top["lon"]),
    )
    _append_geocode_cache(cache_dir, result)
    return result


def _cache_path(cache_dir: Path, name: str) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / name


def _is_stale(path: Path, max_age_seconds: int) -> bool:
    if not path.exists():
        return True
    return (time.time() - path.stat().st_mtime) > max_age_seconds


def fetch_anagrafica(cache_dir: Path = DEFAULT_CACHE_DIR, max_age_seconds: int = 24 * 3600) -> str:
    """Return raw anagrafica CSV text, using a daily on-disk cache."""
    path = _cache_path(cache_dir, "anagrafica_impianti_attivi.csv")
    if _is_stale(path, max_age_seconds):
        text = _http_get_text(ANAGRAFICA_URL)
        path.write_text(text, encoding="utf-8")
        return text
    return path.read_text(encoding="utf-8")


def fetch_prezzi(cache_dir: Path = DEFAULT_CACHE_DIR, max_age_seconds: int = 6 * 3600) -> str:
    """Return raw prezzo_alle_8 CSV text, using a cache refreshed a few times a day."""
    path = _cache_path(cache_dir, "prezzo_alle_8.csv")
    if _is_stale(path, max_age_seconds):
        text = _http_get_text(PREZZI_URL)
        path.write_text(text, encoding="utf-8")
        return text
    return path.read_text(encoding="utf-8")


def parse_anagrafica(text: str) -> list[Station]:
    lines = text.splitlines()
    # First line is "Estrazione del YYYY-MM-DD", second is the header.
    body = lines[2:] if lines and lines[0].lower().startswith("estrazione") else lines[1:]
    reader = csv.reader(body, delimiter=SEP)
    stations: list[Station] = []
    for row in reader:
        if len(row) < 10:
            continue
        try:
            stations.append(
                Station(
                    id_impianto=row[0].strip(),
                    gestore=row[1].strip(),
                    bandiera=row[2].strip(),
                    tipo_impianto=row[3].strip(),
                    nome_impianto=row[4].strip(),
                    indirizzo=row[5].strip(),
                    comune=row[6].strip(),
                    provincia=row[7].strip(),
                    lat=float(row[8]),
                    lon=float(row[9]),
                )
            )
        except (ValueError, IndexError):
            continue
    return stations


def parse_prezzi(text: str) -> list[PriceRow]:
    lines = text.splitlines()
    body = lines[2:] if lines and lines[0].lower().startswith("estrazione") else lines[1:]
    reader = csv.reader(body, delimiter=SEP)
    rows: list[PriceRow] = []
    for row in reader:
        if len(row) < 5:
            continue
        try:
            rows.append(
                PriceRow(
                    id_impianto=row[0].strip(),
                    desc_carburante=row[1].strip(),
                    fuel_category=normalize_fuel(row[1]),
                    prezzo=float(row[2]),
                    is_self=row[3].strip() == "1",
                    dt_comu=row[4].strip(),
                )
            )
        except (ValueError, IndexError):
            continue
    return rows


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlambda / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def stations_near(
    stations: list[Station], lat: float, lon: float, radius_km: float
) -> list[tuple[Station, float]]:
    out = []
    for s in stations:
        d = haversine_km(lat, lon, s.lat, s.lon)
        if d <= radius_km:
            out.append((s, d))
    out.sort(key=lambda t: t[1])
    return out


def stations_in_comune(stations: list[Station], comune: str) -> list[Station]:
    target = comune.strip().lower()
    return [s for s in stations if s.comune.strip().lower() == target]


def best_prices_for_stations(
    station_ids: set[str],
    prices: list[PriceRow],
    fuel_categories: Optional[set[str]] = None,
    self_service_only: bool = False,
    max_age_days: Optional[float] = 30.0,
) -> list[PriceRow]:
    """Filter price rows by station set, fuel categories (any-of), and
    self-service flag.

    fuel_categories, if given, is a set of normalized categories (e.g.
    {"benzina", "gasolio"}) — a row matches if its category is in the set.
    Pass None for no fuel filter at all.

    By default, rows older than max_age_days are excluded — MIMIT's feed
    occasionally contains prices that haven't been updated by the station
    operator in months or years (seen as old as 2013 in practice), which
    would otherwise surface as misleadingly cheap "best" results. Pass
    max_age_days=None to disable this filter entirely.
    """
    out = []
    for p in prices:
        if p.id_impianto not in station_ids:
            continue
        if fuel_categories and p.fuel_category not in fuel_categories:
            continue
        if self_service_only and not p.is_self:
            continue
        if max_age_days is not None:
            age = p.age_days
            if age is not None and age > max_age_days:
                continue
        out.append(p)
    return out
