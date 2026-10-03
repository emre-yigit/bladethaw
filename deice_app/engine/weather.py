"""Hourly weather (Open-Meteo, no API key) and Finnish spot prices (porssisahko.net, no API key)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
PRICE_URL = "https://api.porssisahko.net/v1/latest-prices.json"
LAPSE_RATE = 0.0065  # K/m, standard atmosphere — used to move 2 m temperature to hub height
FI_VAT = 1.255  # porssisahko prices include Finnish VAT


def _hourly_frame(hourly: dict, wind_cols: list[str]) -> pd.DataFrame:
    df = pd.DataFrame(hourly)
    df["time"] = pd.to_datetime(df["time"], utc=True)
    df["wind_hub"] = df[wind_cols].mean(axis=1)
    return df.rename(columns={
        "temperature_2m": "t2m", "relative_humidity_2m": "rh", "cloud_cover_low": "cloud_low",
    })[["time", "t2m", "rh", "cloud_low", "wind_hub", "precipitation"]]


def get_forecast(lat: float, lon: float, hours: int = 48) -> pd.DataFrame:
    params = {
        "latitude": lat, "longitude": lon, "forecast_days": 3, "timezone": "UTC", "wind_speed_unit": "ms",
        "hourly": "temperature_2m,relative_humidity_2m,cloud_cover_low,precipitation,wind_speed_80m,wind_speed_120m",
    }
    r = requests.get(FORECAST_URL, params=params, timeout=20)
    r.raise_for_status()
    df = _hourly_frame(r.json()["hourly"], ["wind_speed_80m", "wind_speed_120m"])
    now = pd.Timestamp.now(tz="UTC").floor("h")
    return df[df["time"] >= now].head(hours).reset_index(drop=True)


def get_history(lat: float, lon: float, start: date, hours: int = 48) -> pd.DataFrame:
    end = start + timedelta(days=hours // 24 + 1)
    params = {
        "latitude": lat, "longitude": lon, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "timezone": "UTC", "wind_speed_unit": "ms",
        "hourly": "temperature_2m,relative_humidity_2m,cloud_cover_low,precipitation,wind_speed_100m",
    }
    r = requests.get(ARCHIVE_URL, params=params, timeout=20)
    r.raise_for_status()
    return _hourly_frame(r.json()["hourly"], ["wind_speed_100m"]).head(hours).reset_index(drop=True)


def add_hub_conditions(df: pd.DataFrame, hub_height: float) -> pd.DataFrame:
    df = df.copy()
    df["t_hub"] = df["t2m"] - LAPSE_RATE * (hub_height - 2)
    # In-cloud icing proxy: sub-zero at hub height and saturated air / low cloud at the site.
    df["icing"] = (df["t_hub"] <= 0.5) & ((df["rh"] >= 95) | (df["cloud_low"] >= 90))
    return df


def get_spot_prices() -> pd.DataFrame | None:
    """Finnish day-ahead prices [€/MWh, VAT removed]; None if the service is unreachable."""
    try:
        r = requests.get(PRICE_URL, timeout=10)
        r.raise_for_status()
    except requests.RequestException:
        return None
    rows = [
        (pd.Timestamp(p["startDate"]).floor("h"), p["price"] * 10 / FI_VAT)  # c/kWh incl. VAT -> €/MWh excl. VAT
        for p in r.json()["prices"]
    ]
    df = pd.DataFrame(rows, columns=["time", "price"])
    return df.groupby("time", as_index=False)["price"].mean()  # 15-min products -> hourly mean


# ---------------------------------------------------------------- any place, any date
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
ENERGY_CHARTS_URL = "https://api.energy-charts.info/price"  # Fraunhofer ISE, day-ahead prices per bidding zone


def geocode(name: str, n: int = 6) -> list[dict]:
    r = requests.get(GEOCODE_URL, params={"name": name, "count": n}, timeout=10)
    r.raise_for_status()
    return [{"name": g["name"], "region": g.get("admin1", ""), "country": g.get("country", ""),
             "cc": g.get("country_code", ""), "lat": g["latitude"], "lon": g["longitude"]}
            for g in r.json().get("results", [])]


def get_weather(lat: float, lon: float, start: date, hours: int = 48) -> tuple[pd.DataFrame, str]:
    """Hourly weather from `start` (UTC midnight): ERA5 archive for the past, forecast model otherwise."""
    today = datetime.now(timezone.utc).date()
    if start < today - timedelta(days=6):
        return get_history(lat, lon, start, hours), "Open-Meteo ERA5 archive"
    end = start + timedelta(days=hours // 24 + 1)
    params = {
        "latitude": lat, "longitude": lon, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "timezone": "UTC", "wind_speed_unit": "ms",
        "hourly": "temperature_2m,relative_humidity_2m,cloud_cover_low,precipitation,wind_speed_80m,wind_speed_120m",
    }
    r = requests.get(FORECAST_URL, params=params, timeout=20)
    r.raise_for_status()
    df = _hourly_frame(r.json()["hourly"], ["wind_speed_80m", "wind_speed_120m"])
    return df.head(hours).reset_index(drop=True), "Open-Meteo forecast"


def bidding_zone(cc: str, lat: float, lon: float) -> str | None:
    """Rough mapping from a location to its day-ahead price zone."""
    cc = cc.upper()
    if cc == "SE":
        return "SE1" if lat > 65.5 else "SE2" if lat > 61.5 else "SE3" if lat > 57.3 else "SE4"
    if cc == "NO":
        return "NO4" if lat > 65 else "NO3" if lat > 62 else "NO5" if lon < 7.5 else "NO1"
    if cc == "DK":
        return "DK1" if lon < 11 else "DK2"
    if cc in ("DE", "LU"):
        return "DE-LU"
    if cc == "IT":
        return "IT-North"
    return cc if cc in {"FI", "EE", "LV", "LT", "PL", "NL", "BE", "FR", "AT", "CH", "CZ", "SK", "HU", "SI", "HR",
                        "RO", "BG", "GR", "ES", "PT"} else None


def get_prices_for(cc: str, lat: float, lon: float, start: date, hours: int = 48) -> tuple[pd.DataFrame | None, str]:
    """Hourly day-ahead price [€/MWh] for the location's bidding zone (Energy-Charts)."""
    bzn = bidding_zone(cc, lat, lon)
    if bzn is None:
        return None, "no day-ahead market data for this country — flat price used"
    end = start + timedelta(days=hours // 24 + 1)
    try:
        r = requests.get(ENERGY_CHARTS_URL, params={"bzn": bzn, "start": start.isoformat(), "end": end.isoformat()}, timeout=15)
        r.raise_for_status()
        d = r.json()
    except (requests.RequestException, ValueError):
        return None, f"price service unavailable for {bzn} — flat price used"
    df = pd.DataFrame({"time": pd.to_datetime(d["unix_seconds"], unit="s", utc=True), "price": d["price"]}).dropna()
    if df.empty:
        return None, f"no published prices for {bzn} on these dates — flat price used"
    df["time"] = df["time"].dt.floor("h")
    return df.groupby("time", as_index=False)["price"].mean(), f"day-ahead price {bzn} (Energy-Charts / EPEX, private use)"
