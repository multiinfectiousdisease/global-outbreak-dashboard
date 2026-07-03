#!/usr/bin/env python3
"""
Global Infectious Disease Dashboard - build pipeline.

Mirrors the architecture of the INRB/UMIE Bundibugyo (BDBV2026) dashboard:
  fetch open data  ->  normalise into one JSON model  ->  bake a single
  self-contained dashboard.html  ->  serve as a static file (GitHub Pages).

No live backend. No API keys. Re-run this script to refresh the snapshot.

Diseases & sources (all free / open):
  TB          WHO GHO   MDG_0000000020        incidence per 100k       (yearly, per country)
  Malaria     WHO GHO   MALARIA_EST_INCIDENCE incidence per 1000 risk  (yearly, per country)
  HIV         WHO GHO   MDG_0000000029        prevalence % adults15-49 (yearly, per country)
  COVID-19    OWID      compact.csv           cases / deaths           (daily, per country)
  Influenza   WHO FluNet VIW_FNT              lab-confirmed detections (weekly, per country)

Python 3.9+; standard library only.
"""

import csv
import io
import json
import os
import sys
import ssl
import time
import urllib.request
import urllib.error
import urllib.parse
from collections import defaultdict
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DATA_DIR = os.path.join(ROOT, "data")
OUT_HTML = os.path.join(ROOT, "dashboard.html")

# Intelligence / enrichment layer (confidence, movers, alert ontology, ...).
sys.path.insert(0, HERE)
import enrich  # noqa: E402

USER_AGENT = "GlobalEpiDashboard/1.0 (+build script; open data)"
SSL_CTX = ssl.create_default_context()

# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------

def _open(url, timeout=90):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept-Encoding": "identity"})
    return urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX)


def get_bytes(url, timeout=120, retries=3):
    last = None
    for attempt in range(retries):
        try:
            with _open(url, timeout=timeout) as r:
                return r.read()
        except (urllib.error.URLError, ssl.SSLError, TimeoutError) as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise last


def get_json(url, timeout=120, retries=3):
    return json.loads(get_bytes(url, timeout=timeout, retries=retries).decode("utf-8", "replace"))


def get_odata_all(url, timeout=120, page_cap=200):
    """Follow @odata.nextLink paging (used by WHO xmart / GHO)."""
    rows = []
    pages = 0
    while url and pages < page_cap:
        doc = get_json(url, timeout=timeout)
        rows.extend(doc.get("value", []))
        url = doc.get("@odata.nextLink")
        pages += 1
    return rows


# ---------------------------------------------------------------------------
# Country crosswalk (ISO3 <-> name) from WHO GHO dimension
# ---------------------------------------------------------------------------

def load_country_crosswalk():
    """Returns (iso3->name, name_lower->iso3)."""
    try:
        doc = get_json("https://ghoapi.azureedge.net/api/DIMENSION/COUNTRY/DimensionValues")
        iso3_name, name_iso3 = {}, {}
        for v in doc.get("value", []):
            code = (v.get("Code") or "").strip().upper()
            title = (v.get("Title") or "").strip()
            if len(code) == 3 and title:
                iso3_name[code] = title
                name_iso3[title.lower()] = code
        # Aliases so OWID / FluNet country names resolve to WHO ISO3.
        for alias, iso in COUNTRY_ALIASES.items():
            name_iso3.setdefault(alias.lower(), iso)
        return iso3_name, name_iso3
    except Exception as e:  # pragma: no cover
        print("  ! crosswalk failed:", e)
        return {}, dict((k.lower(), v) for k, v in COUNTRY_ALIASES.items())


# Common name variants used by OWID / FluNet that differ from WHO GHO titles.
COUNTRY_ALIASES = {
    "United States": "USA", "United States of America": "USA",
    "United Kingdom": "GBR", "Russia": "RUS",
    "South Korea": "KOR", "Republic of Korea": "KOR",
    "North Korea": "PRK", "Iran": "IRN", "Syria": "SYR",
    "Venezuela": "VEN", "Vietnam": "VNM", "Laos": "LAO",
    "Tanzania": "TZA", "Bolivia": "BOL", "Moldova": "MDA",
    "Democratic Republic of Congo": "COD", "Congo": "COG",
    "Cote d'Ivoire": "CIV", "Ivory Coast": "CIV",
    "Czechia": "CZE", "Czech Republic": "CZE", "Turkey": "TUR",
    "Brunei": "BRN", "Cape Verde": "CPV", "East Timor": "TLS",
    "Timor": "TLS", "Micronesia (country)": "FSM",
    "Democratic Republic of the Congo": "COD",
    "United Republic of Tanzania": "TZA", "Bolivia (Plurinational State of)": "BOL",
    "Venezuela (Bolivarian Republic of)": "VEN",
    "Iran (Islamic Republic of)": "IRN", "Republic of Moldova": "MDA",
    "Syrian Arab Republic": "SYR", "Viet Nam": "VNM",
    "Lao People's Democratic Republic": "LAO",
    "Democratic People's Republic of Korea": "PRK",
    "United Kingdom of Great Britain and Northern Ireland": "GBR",
    "Russian Federation": "RUS", "Republic of North Macedonia": "MKD",
    "North Macedonia": "MKD", "Eswatini": "SWZ", "Swaziland": "SWZ",
}

# Rows in OWID that are NOT countries (aggregates / income groups / regions).
OWID_NON_COUNTRIES = {
    "world", "africa", "asia", "europe", "european union (27)", "european union",
    "north america", "south america", "oceania", "high-income countries",
    "low-income countries", "lower-middle-income countries",
    "upper-middle-income countries", "international",
}


# ---------------------------------------------------------------------------
# WHO GHO (TB, Malaria, HIV) - yearly per-country rate indicators
# ---------------------------------------------------------------------------

def _gho_num(r):
    """NumericValue, falling back to the string Value (some GHO indicators, e.g.
    cholera, populate only Value). Handles '41421', '168 [70-308]', '1 234'."""
    v = r.get("NumericValue")
    if v is not None:
        return float(v)
    s = r.get("Value")
    if s:
        s = str(s).split("[")[0].strip().replace(",", "").replace(" ", "")
        try:
            return float(s)
        except ValueError:
            return None
    return None


def _clean_float(s):
    try:
        return float(str(s).strip().replace(",", "").replace(" ", ""))
    except (TypeError, ValueError):
        return None


def _gho_range(r):
    """Parse the uncertainty band from a GHO row. Prefers Low/High columns,
    otherwise the '168 [70-308]' bracket in the Value string. Returns
    (value, low, high) with low/high possibly None."""
    val = _gho_num(r)
    lo = _clean_float(r.get("Low")) if r.get("Low") is not None else None
    hi = _clean_float(r.get("High")) if r.get("High") is not None else None
    if (lo is None or hi is None):
        s = r.get("Value")
        if s:
            import re as _re2
            m = _re2.search(r"\[\s*([\d.,\s]+)\s*[-–]\s*([\d.,\s]+)\s*\]", str(s))
            if m:
                lo = _clean_float(m.group(1)) if lo is None else lo
                hi = _clean_float(m.group(2)) if hi is None else hi
    return val, lo, hi


def fetch_gho_indicator(code):
    """Returns dict: iso3 -> {year: value} for COUNTRY spatial rows, both sexes."""
    url = "https://ghoapi.azureedge.net/api/%s" % code
    rows = get_json(url).get("value", [])
    series = defaultdict(dict)
    for r in rows:
        if r.get("SpatialDimType") != "COUNTRY":
            continue
        # Skip sex/age breakdowns where present; keep aggregate (Dim1 empty) rows.
        if r.get("Dim1"):
            continue
        iso3 = (r.get("SpatialDim") or "").upper()
        year = r.get("TimeDim")
        val = _gho_num(r)
        if len(iso3) == 3 and year is not None and val is not None:
            series[iso3][int(year)] = float(val)
    return series


def fetch_gho_indicator_ranges(code):
    """Like fetch_gho_indicator but keeps the uncertainty band:
    iso3 -> {year: (value, low, high)}."""
    url = "https://ghoapi.azureedge.net/api/%s" % code
    rows = get_json(url).get("value", [])
    series = defaultdict(dict)
    for r in rows:
        if r.get("SpatialDimType") != "COUNTRY":
            continue
        if r.get("Dim1"):
            continue
        iso3 = (r.get("SpatialDim") or "").upper()
        year = r.get("TimeDim")
        val, lo, hi = _gho_range(r)
        if len(iso3) == 3 and year is not None and val is not None:
            series[iso3][int(year)] = (float(val), lo, hi)
    return series


def build_gho_disease(disease_id, name, icon, code, metric_label, unit,
                      source, source_url, caveats, higher_is_worse=True,
                      group="Endemic burden"):
    print("  - fetching GHO %s (%s)" % (name, code))
    rng = fetch_gho_indicator_ranges(code)          # iso3 -> {year: (val, lo, hi)}
    series = {iso: {y: t[0] for y, t in yv.items()} for iso, yv in rng.items()}
    choropleth = {}
    choropleth_lo, choropleth_hi = {}, {}
    country_trend = {}
    latest_year = 0
    has_uncertainty = False
    for iso3, yv in series.items():
        if not yv:
            continue
        yrs = sorted(yv)
        latest_year = max(latest_year, yrs[-1])
        choropleth[iso3] = round(yv[yrs[-1]], 3)
        _v, _lo, _hi = rng[iso3][yrs[-1]]
        if _lo is not None and _hi is not None:
            choropleth_lo[iso3] = round(_lo, 3)
            choropleth_hi[iso3] = round(_hi, 3)
            has_uncertainty = True
        ct = {"x": [str(y) for y in yrs], "y": [round(yv[y], 3) for y in yrs]}
        ylo = [(round(rng[iso3][y][1], 3) if rng[iso3][y][1] is not None else None) for y in yrs]
        yhi = [(round(rng[iso3][y][2], 3) if rng[iso3][y][2] is not None else None) for y in yrs]
        if any(v is not None for v in ylo):
            ct["ylo"], ct["yhi"] = ylo, yhi
        country_trend[iso3] = ct
    # Global trend = median across reporting countries per year (rates aren't summable).
    per_year = defaultdict(list)
    for yv in series.values():
        for y, v in yv.items():
            per_year[y].append(v)
    gx = sorted(per_year)
    gy = [round(_median(per_year[y]), 3) for y in gx]
    # KPIs
    vals = list(choropleth.values())
    top_iso = max(choropleth, key=choropleth.get) if choropleth else None
    kpis = [
        {"label": "Countries reporting", "value": _fmt(len(choropleth)),
         "sub": "latest year %s" % latest_year},
        {"label": "Global median rate", "value": _fmt(round(_median(vals), 1)) if vals else "-",
         "sub": unit},
        {"label": "Highest-burden country", "value": (top_iso or "-"),
         "sub": (_fmt(round(choropleth[top_iso], 1)) + " " + unit) if top_iso else ""},
    ]
    return {
        "id": disease_id, "name": name, "icon": icon, "group": group,
        "metric_label": metric_label, "unit": unit,
        "trend_label": "%s (%s)" % (metric_label, unit),
        "asof": str(latest_year), "asof_kind": "year",
        "source": source, "source_url": source_url, "caveats": caveats,
        "higher_is_worse": higher_is_worse,
        "has_uncertainty": has_uncertainty,
        "choropleth": choropleth,
        "choropleth_lo": choropleth_lo,
        "choropleth_hi": choropleth_hi,
        "country_trend": country_trend,
        "global_trend": {"x": [str(y) for y in gx], "y": gy,
                         "label": "Global median (%s)" % unit},
    }


def build_gho_count_disease(disease_id, name, icon, code, metric_label, unit,
                            source, source_url, caveats, deaths_code=None,
                            group="Outbreak / epidemic-prone"):
    """For GHO indicators that are absolute reported COUNTS (summable):
    cholera, measles. Choropleth = latest-year cases; global = yearly sum."""
    print("  - fetching GHO %s (%s)" % (name, code))
    series = fetch_gho_indicator(code)          # iso3 -> {year: cases}
    deaths = fetch_gho_indicator(deaths_code) if deaths_code else {}

    choropleth, country_trend = {}, {}
    latest_year = 0
    for iso3, yv in series.items():
        if not yv:
            continue
        yrs = sorted(yv)
        latest_year = max(latest_year, yrs[-1])
        choropleth[iso3] = round(yv[yrs[-1]])
        country_trend[iso3] = {"x": [str(y) for y in yrs],
                               "y": [round(yv[y]) for y in yrs]}
    per_year = defaultdict(float)
    for yv in series.values():
        for y, v in yv.items():
            per_year[y] += v
    gx = sorted(per_year)
    gtrend = {"x": [str(y) for y in gx], "y": [round(per_year[y]) for y in gx],
              "label": "Global reported cases / year"}

    latest_total = round(per_year[gx[-1]]) if gx else 0
    top_iso = max(choropleth, key=choropleth.get) if choropleth else None
    # Global CFR for the latest year, if deaths available.
    kpis = [
        {"label": "Reported cases (%s)" % latest_year, "value": _fmt(latest_total),
         "sub": "global"},
        {"label": "Countries reporting", "value": _fmt(len(choropleth)),
         "sub": "latest year"},
        {"label": "Most cases", "value": (top_iso or "-"),
         "sub": (_fmt(choropleth[top_iso]) if top_iso else "")},
    ]
    if deaths:
        dsum = defaultdict(float)
        for yv in deaths.values():
            for y, v in yv.items():
                dsum[y] += v
        if gx and per_year[gx[-1]]:
            cfr = dsum.get(gx[-1], 0) / per_year[gx[-1]] * 100.0
            kpis.append({"label": "Case fatality ratio", "value": "%.2f%%" % cfr,
                         "sub": "%s (reported)" % latest_year})
    return {
        "id": disease_id, "name": name, "icon": icon, "group": group,
        "metric_label": metric_label, "unit": unit,
        "trend_label": "Reported cases per year",
        "asof": str(latest_year), "asof_kind": "year",
        "source": source, "source_url": source_url, "caveats": caveats,
        "higher_is_worse": True,
        "choropleth": choropleth, "country_trend": country_trend,
        "global_trend": gtrend, "kpis": kpis,
    }


# ---------------------------------------------------------------------------
# COVID-19 (Our World in Data compact)
# ---------------------------------------------------------------------------

def fetch_owid_covid(name_iso3):
    print("  - fetching OWID COVID compact.csv (large, please wait)")
    raw = get_bytes("https://catalog.ourworldindata.org/garden/covid/latest/compact/compact.csv",
                    timeout=240)
    text = io.StringIO(raw.decode("utf-8", "replace"))
    reader = csv.DictReader(text)

    latest_total_cases, latest_total_deaths = {}, {}   # iso3 -> value
    latest_pm = {}                                      # iso3 -> total_cases_per_million
    pop_est = {}                                        # iso3 -> derived population
    monthly_new = defaultdict(lambda: defaultdict(float))  # iso3 -> {ym: new_cases}
    world_month = defaultdict(float)                    # ym -> new_cases (World row)
    world_totals = {"cases": 0.0, "deaths": 0.0}

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    for row in reader:
        country = (row.get("country") or "").strip()
        cl = country.lower()
        date = row.get("date") or ""
        ym = date[:7]
        nc = num(row.get("new_cases")) or 0.0
        if cl == "world":
            world_month[ym] += nc
            tc = num(row.get("total_cases"))
            td = num(row.get("total_deaths"))
            if tc is not None:
                world_totals["cases"] = tc
            if td is not None:
                world_totals["deaths"] = td
            continue
        if cl in OWID_NON_COUNTRIES:
            continue
        iso3 = name_iso3.get(cl)
        if not iso3:
            continue
        tc = num(row.get("total_cases"))
        td = num(row.get("total_deaths"))
        pm = num(row.get("total_cases_per_million"))
        if tc is not None:
            latest_total_cases[iso3] = tc
        if td is not None:
            latest_total_deaths[iso3] = td
        if pm is not None:
            latest_pm[iso3] = pm
            if tc is not None and pm > 0:
                pop_est[iso3] = tc / pm * 1_000_000.0   # source-derived population
        if ym:
            monthly_new[iso3][ym] += nc

    country_trend = {}
    for iso3, mm in monthly_new.items():
        xs = sorted(mm)
        country_trend[iso3] = {"x": xs, "y": [round(mm[m]) for m in xs]}

    gx = sorted(world_month)
    gtrend = {"x": gx, "y": [round(world_month[m]) for m in gx],
              "label": "Global new cases / month"}

    choropleth = {k: round(v, 1) for k, v in latest_pm.items()}
    cfr = (world_totals["deaths"] / world_totals["cases"] * 100.0) if world_totals["cases"] else 0.0
    kpis = [
        {"label": "Cumulative cases (world)", "value": _fmt(world_totals["cases"]), "sub": "reported"},
        {"label": "Cumulative deaths (world)", "value": _fmt(world_totals["deaths"]), "sub": "reported"},
        {"label": "Case fatality ratio", "value": ("%.2f%%" % cfr), "sub": "deaths / cases"},
        {"label": "Countries reporting", "value": _fmt(len(choropleth)), "sub": ""},
    ]
    return {
        "id": "covid", "name": "COVID-19", "icon": "🦠", "group": "Endemic burden",
        "metric_label": "Cumulative cases per million", "unit": "per million",
        "trend_label": "New cases per month",
        "asof": _latest_ym(gx), "asof_kind": "month",
        "source": "Our World in Data (JHU / WHO)",
        "source_url": "https://ourworldindata.org/coronavirus",
        "caveats": ["Reporting largely wound down after 2023; recent months undercount severely.",
                    "Testing and reporting practices differ greatly between countries.",
                    "Totals are cumulative reported, not infections."],
        "higher_is_worse": True,
        "choropleth": choropleth,
        "country_trend": country_trend,
        "global_trend": gtrend,
        "kpis_override": kpis,
        "_pop_est": {k: round(v) for k, v in pop_est.items() if v > 0},
    }, kpis


# ---------------------------------------------------------------------------
# Influenza (WHO FluNet VIW_FNT)
# ---------------------------------------------------------------------------

def fetch_flunet(iso3_name):
    print("  - fetching WHO FluNet VIW_FNT (weekly, 2023+)")
    qs = urllib.parse.urlencode({
        "$select": "COUNTRY_CODE,ISO_WEEKSTARTDATE,ISO_YEAR,ISO_WEEK,INF_ALL",
        "$filter": "ISO_YEAR ge 2023",
    })
    base = "https://xmart-api-public.who.int/FLUMART/VIW_FNT?" + qs
    rows = get_odata_all(base, timeout=180)

    weekly = defaultdict(lambda: defaultdict(float))   # iso3 -> {weekstart: INF_ALL}
    global_week = defaultdict(float)                   # weekstart -> INF_ALL
    for r in rows:
        iso3 = (r.get("COUNTRY_CODE") or "").upper()
        wk = r.get("ISO_WEEKSTARTDATE") or ""
        val = r.get("INF_ALL")
        if len(iso3) != 3 or not wk:
            continue
        v = float(val) if val is not None else 0.0
        weekly[iso3][wk[:10]] += v
        global_week[wk[:10]] += v

    # Choropleth = total detections in the most recent 52 ISO weeks.
    all_weeks = sorted(global_week)
    recent = set(all_weeks[-52:]) if all_weeks else set()
    choropleth = {}
    country_trend = {}
    for iso3, wm in weekly.items():
        xs = sorted(wm)
        country_trend[iso3] = {"x": xs, "y": [round(wm[w]) for w in xs]}
        s = sum(v for w, v in wm.items() if w in recent)
        if s > 0:
            choropleth[iso3] = round(s)

    gx = sorted(global_week)
    gtrend = {"x": gx, "y": [round(global_week[w]) for w in gx],
              "label": "Global lab-confirmed detections / week"}

    total_recent = sum(choropleth.values())
    top_iso = max(choropleth, key=choropleth.get) if choropleth else None
    kpis = [
        {"label": "Detections (last 52 wks)", "value": _fmt(total_recent), "sub": "lab-confirmed"},
        {"label": "Countries reporting", "value": _fmt(len(choropleth)), "sub": "to FluNet"},
        {"label": "Most detections", "value": (iso3_name.get(top_iso, top_iso) if top_iso else "-"),
         "sub": (_fmt(choropleth[top_iso]) if top_iso else "")},
    ]
    return {
        "id": "flu", "name": "Influenza", "icon": "🤧", "group": "Endemic burden",
        "metric_label": "Lab-confirmed detections (last 52 weeks)", "unit": "detections",
        "trend_label": "Detections per week",
        "asof": (all_weeks[-1] if all_weeks else "-"), "asof_kind": "week",
        "source": "WHO FluNet (GISRS)",
        "source_url": "https://www.who.int/tools/flunet",
        "caveats": ["Counts sentinel & non-sentinel lab detections, not community incidence.",
                    "Surveillance intensity varies by country and season.",
                    "Absence of data is not absence of influenza."],
        "higher_is_worse": True,
        "choropleth": choropleth,
        "country_trend": country_trend,
        "global_trend": gtrend,
        "kpis_override": kpis,
    }


# ---------------------------------------------------------------------------
# Mpox (Our World in Data - has iso_code directly)
# ---------------------------------------------------------------------------

def fetch_mpox(iso3_name):
    print("  - fetching OWID mpox data")
    raw = get_bytes("https://raw.githubusercontent.com/owid/monkeypox/main/"
                    "owid-monkeypox-data.csv", timeout=120)
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8", "replace")))

    def num(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    latest_cases, latest_deaths = {}, {}
    monthly_new = defaultdict(lambda: defaultdict(float))
    world_month = defaultdict(float)
    world_tot = {"cases": 0.0, "deaths": 0.0}
    for row in reader:
        iso = (row.get("iso_code") or "").upper()
        loc = (row.get("location") or "")
        ym = (row.get("date") or "")[:7]
        nc = num(row.get("new_cases")) or 0.0
        if loc == "World":                       # World row has an EMPTY iso_code
            world_month[ym] += nc
            tc = num(row.get("total_cases")); td = num(row.get("total_deaths"))
            if tc is not None:
                world_tot["cases"] = tc
            if td is not None:
                world_tot["deaths"] = td
            continue
        if not iso or iso.startswith("OWID_") or len(iso) != 3:   # skip continents/aggregates
            continue
        tc = num(row.get("total_cases")); td = num(row.get("total_deaths"))
        if tc is not None:
            latest_cases[iso] = tc
        if td is not None:
            latest_deaths[iso] = td
        if ym:
            monthly_new[iso][ym] += nc

    country_trend = {}
    for iso, mm in monthly_new.items():
        xs = sorted(mm)
        country_trend[iso] = {"x": xs, "y": [round(mm[m]) for m in xs]}
    gx = sorted(world_month)
    gtrend = {"x": gx, "y": [round(world_month[m]) for m in gx],
              "label": "Global new cases / month"}
    choropleth = {k: round(v) for k, v in latest_cases.items()}
    top = max(choropleth, key=choropleth.get) if choropleth else None
    kpis = [
        {"label": "Cumulative cases (world)", "value": _fmt(world_tot["cases"]), "sub": "since 2022"},
        {"label": "Cumulative deaths (world)", "value": _fmt(world_tot["deaths"]), "sub": "reported"},
        {"label": "Countries affected", "value": _fmt(len(choropleth)), "sub": ""},
        {"label": "Most cases", "value": (iso3_name.get(top, top) if top else "-"),
         "sub": (_fmt(choropleth[top]) if top else "")},
    ]
    return {
        "id": "mpox", "name": "Mpox", "icon": "🐒", "group": "Outbreak / epidemic-prone",
        "metric_label": "Cumulative cases (since 2022)", "unit": "cases",
        "trend_label": "New cases per month",
        "asof": _latest_ym(gx), "asof_kind": "month",
        "source": "Our World in Data (WHO)",
        "source_url": "https://ourworldindata.org/mpox",
        "caveats": ["Global mpox emergency data; reporting completeness varies by country.",
                    "Clade I (central Africa) and clade II lineages are combined here.",
                    "Recent months may be incomplete pending WHO updates."],
        "higher_is_worse": True,
        "choropleth": choropleth, "country_trend": country_trend,
        "global_trend": gtrend, "kpis": kpis,
    }


# ---------------------------------------------------------------------------
# Dengue (OpenDengue National extract, CC-BY)
# ---------------------------------------------------------------------------

def fetch_dengue(iso3_name):
    import zipfile
    print("  - fetching OpenDengue National extract (zip)")
    raw = get_bytes("https://raw.githubusercontent.com/OpenDengue/master-repo/"
                    "main/data/releases/V1.3/National_extract_V1_3.zip", timeout=180)
    z = zipfile.ZipFile(io.BytesIO(raw))
    csv_bytes = z.read(z.namelist()[0]).decode("utf-8", "replace")
    reader = csv.DictReader(io.StringIO(csv_bytes))

    # Aggregate to (iso3, year), but avoid mixing temporal resolutions:
    # keep the finest available resolution per country-year (Week > Month > Year).
    RES_RANK = {"Week": 3, "Month": 2, "Year": 1}
    buckets = defaultdict(lambda: defaultdict(float))   # (iso,year) -> {res: sum}
    for row in reader:
        iso = (row.get("ISO_A0") or "").upper()
        yr = row.get("Year")
        tres = row.get("T_res") or "Year"
        val = row.get("dengue_total")
        if len(iso) != 3 or not yr:
            continue
        try:
            y = int(float(yr)); v = float(val)
        except (TypeError, ValueError):
            continue
        buckets[(iso, y)][tres] += v

    series = defaultdict(dict)   # iso -> {year: cases}
    for (iso, y), byres in buckets.items():
        best = max(byres, key=lambda r: RES_RANK.get(r, 0))
        series[iso][y] = byres[best]

    country_trend = {}
    for iso, yv in series.items():
        yrs = sorted(yv)
        if yrs:
            country_trend[iso] = {"x": [str(y) for y in yrs],
                                  "y": [round(yv[y]) for y in yrs]}
    per_year = defaultdict(float)
    counts = defaultdict(int)
    for yv in series.values():
        for y, v in yv.items():
            per_year[y] += v
            counts[y] += 1
    gx = sorted(per_year)
    gtrend = {"x": [str(y) for y in gx], "y": [round(per_year[y]) for y in gx],
              "label": "Global reported cases / year"}

    # Reference year = the most RECENT year with good country coverage, so the
    # map and the headline KPI describe the same (not-yet-incomplete) year.
    if counts:
        maxc = max(counts.values())
        good = [y for y, c in counts.items() if c >= 0.6 * maxc]
        ref_year = max(good) if good else max(per_year)
    else:
        ref_year = 0
    choropleth = {iso: round(yv[ref_year]) for iso, yv in series.items() if ref_year in yv}
    top = max(choropleth, key=choropleth.get) if choropleth else None
    ref_total = round(per_year.get(ref_year, 0))
    latest_year = ref_year
    kpis = [
        {"label": "Reported cases (%s)" % ref_year, "value": _fmt(ref_total), "sub": "global"},
        {"label": "Countries reporting (%s)" % ref_year,
         "value": _fmt(len(choropleth)), "sub": ""},
        {"label": "Most cases", "value": (iso3_name.get(top, top) if top else "-"),
         "sub": (_fmt(choropleth[top]) if top else "")},
    ]
    return {
        "id": "dengue", "name": "Dengue", "icon": "🦟", "group": "Outbreak / epidemic-prone",
        "metric_label": "Reported cases (latest year)", "unit": "cases",
        "trend_label": "Reported cases per year",
        "asof": str(latest_year), "asof_kind": "year",
        "source": "OpenDengue (v1.3, CC-BY)",
        "source_url": "https://opendengue.org/",
        "caveats": ["Aggregated from many national systems with differing case definitions.",
                    "Suspected + confirmed cases are combined; not directly comparable across countries.",
                    "Latest complete year varies by country; global total undercounts recent years."],
        "higher_is_worse": True,
        "choropleth": choropleth, "country_trend": country_trend,
        "global_trend": gtrend, "kpis": kpis,
    }


# ---------------------------------------------------------------------------
# Ebola (2014-2016 West Africa epidemic - cmrivers / WHO)
# ---------------------------------------------------------------------------

EBOLA_ISO = {"Guinea": "GIN", "Liberia": "LBR", "SierraLeone": "SLE",
             "Nigeria": "NGA", "Senegal": "SEN", "UnitedStates": "USA",
             "Spain": "ESP", "Mali": "MLI"}


def fetch_ebola(iso3_name):
    print("  - fetching Ebola 2014-2016 West Africa time series")
    raw = get_bytes("https://raw.githubusercontent.com/cmrivers/ebola/master/"
                    "country_timeseries.csv", timeout=90)
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8", "replace"))))

    def parse_date(s):
        m, d, y = s.split("/")
        return "%04d-%02d-%02d" % (int(y), int(m), int(d))

    rows_sorted = sorted(rows, key=lambda r: parse_date(r["Date"]))
    country_trend = defaultdict(lambda: {"x": [], "y": []})
    global_by_date = defaultdict(float)
    last_cases, last_deaths = {}, {}
    for r in rows_sorted:
        date = parse_date(r["Date"])
        day_total = 0.0
        for name, iso in EBOLA_ISO.items():
            v = r.get("Cases_" + name)
            try:
                cv = float(v)
            except (TypeError, ValueError):
                cv = None
            if cv is not None:
                country_trend[iso]["x"].append(date)
                country_trend[iso]["y"].append(round(cv))
                last_cases[iso] = cv
                day_total += cv
            dv = r.get("Deaths_" + name)
            try:
                last_deaths[iso] = float(dv)
            except (TypeError, ValueError):
                pass
        global_by_date[date] = day_total  # cumulative sum across countries

    gx = sorted(global_by_date)
    gtrend = {"x": gx, "y": [round(global_by_date[d]) for d in gx],
              "label": "Cumulative cases (all countries)"}
    choropleth = {iso: round(v) for iso, v in last_cases.items() if v > 0}
    tot_cases = sum(last_cases.values())
    tot_deaths = sum(last_deaths.values())
    cfr = (tot_deaths / tot_cases * 100.0) if tot_cases else 0.0
    top = max(choropleth, key=choropleth.get) if choropleth else None
    kpis = [
        {"label": "Total cases", "value": _fmt(tot_cases), "sub": "2014-2016 epidemic"},
        {"label": "Total deaths", "value": _fmt(tot_deaths), "sub": "reported"},
        {"label": "Case fatality ratio", "value": "%.1f%%" % cfr, "sub": "overall"},
        {"label": "Worst-hit", "value": (iso3_name.get(top, top) if top else "-"),
         "sub": (_fmt(choropleth[top]) if top else "")},
    ]
    return {
        "id": "ebola", "name": "Ebola (2014-16)", "icon": "🧬", "group": "Outbreak / epidemic-prone",
        "metric_label": "Cumulative cases (West Africa epidemic)", "unit": "cases",
        "trend_label": "Cumulative cases",
        "asof": "2015-03 (final)", "asof_kind": "epidemic",
        "source": "WHO / Caitlin Rivers Ebola dataset",
        "source_url": "https://github.com/cmrivers/ebola",
        "caveats": ["Historical: the 2014-2016 West Africa epidemic (largest in history).",
                    "Live Ebola outbreaks (e.g. the 2026 DRC Bundibugyo outbreak) are tracked "
                    "by dedicated dashboards such as the INRB/UMIE BDBV2026 dashboard.",
                    "Ebola is geographically focal - most countries have never reported a case."],
        "higher_is_worse": True,
        "choropleth": choropleth, "country_trend": country_trend,
        "global_trend": gtrend, "kpis": kpis,
    }


# ---------------------------------------------------------------------------
# Live outbreak alerts (WHO Disease Outbreak News)
# ---------------------------------------------------------------------------

# keyword(s) -> (display tag, matching disease id or None, colour)
NEWS_TAGS = [
    (("ebola",), "Ebola", "ebola", "#c0362c"),
    (("marburg",), "Marburg", None, "#a83232"),
    (("cholera",), "Cholera", "cholera", "#3ca0f0"),
    (("measles",), "Measles", "measles", "#e0554b"),
    (("mpox", "monkeypox"), "Mpox", "mpox", "#b06fd0"),
    (("dengue",), "Dengue", "dengue", "#e0902b"),
    (("avian influenza", "h5n1", "h5n", "influenza", "avian"), "Influenza", "flu", "#f0a03c"),
    (("covid", "sars-cov", "coronavirus"), "COVID-19", "covid", "#4bb3d6"),
    (("poliovirus", "polio"), "Polio", None, "#7cc576"),
    (("yellow fever",), "Yellow fever", None, "#d9a520"),
    (("nipah",), "Nipah", None, "#8f6fd0"),
    (("lassa",), "Lassa fever", None, "#c77d43"),
    (("hantavirus",), "Hantavirus", None, "#9a8f7a"),
    (("mers",), "MERS-CoV", None, "#4b90c6"),
    (("rift valley",), "Rift Valley fever", None, "#a0703c"),
    (("chikungunya",), "Chikungunya", None, "#c9843e"),
    (("zika",), "Zika", None, "#8fb03c"),
    (("plague",), "Plague", None, "#7a5c5c"),
    (("diphtheria",), "Diphtheria", None, "#6fa0a0"),
    (("meningitis", "meningococcal"), "Meningitis", None, "#5f8fb0"),
]

import re as _re


def _strip_html(s):
    if not s:
        return ""
    import html as _html
    s = _re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    return _re.sub(r"\s+", " ", s).strip()


def _tag_news(title):
    tl = (title or "").lower()
    for keys, label, did, colour in NEWS_TAGS:
        if any(k in tl for k in keys):
            return label, did, colour
    return "Other", None, "#8b98a9"


def fetch_outbreak_news(top=40):
    print("  - fetching WHO Disease Outbreak News (live feed)")
    qs = urllib.parse.urlencode({
        "$orderby": "PublicationDate desc",
        "$top": str(top),
        "$select": "Title,PublicationDate,UrlName,Overview,Summary",
    })
    url = "https://www.who.int/api/news/diseaseoutbreaknews?" + qs
    rows = get_json(url, timeout=90).get("value", [])
    today = datetime.now(timezone.utc).date()
    items = []
    for r in rows:
        title = (r.get("Title") or "").strip()
        pub = (r.get("PublicationDate") or "")[:10]
        urlname = r.get("UrlName") or ""
        if not (title and pub and urlname):
            continue
        summ = _strip_html(r.get("Summary")) or _strip_html(r.get("Overview"))
        if len(summ) > 260:
            summ = summ[:257].rsplit(" ", 1)[0] + "…"
        try:
            d = datetime.strptime(pub, "%Y-%m-%d").date()
            days_ago = (today - d).days
        except ValueError:
            days_ago = None
        label, did, colour = _tag_news(title)
        items.append({
            "date": pub, "title": title, "summary": summ,
            "url": "https://www.who.int/emergencies/disease-outbreak-news/item/" + urlname,
            "tag": label, "disease_id": did, "color": colour,
            "days_ago": days_ago, "is_new": (days_ago is not None and days_ago <= 30),
        })
    print("    %d outbreak-news items" % len(items))
    return items


# ---------------------------------------------------------------------------
# small utils
# ---------------------------------------------------------------------------

def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else (s[m - 1] + s[m]) / 2.0


def _fmt(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    if n >= 1e9:
        return "%.2fB" % (n / 1e9)
    if n >= 1e6:
        return "%.2fM" % (n / 1e6)
    if n >= 1e3:
        return "%.1fK" % (n / 1e3)
    if n == int(n):
        return str(int(n))
    return "%.1f" % n


def _latest_ym(xs):
    return xs[-1] if xs else "-"


# ---------------------------------------------------------------------------
# main build
# ---------------------------------------------------------------------------

def build():
    print("Global Infectious Disease Dashboard - build")
    print("Loading country crosswalk ...")
    iso3_name, name_iso3 = load_country_crosswalk()
    print("  %d countries" % len(iso3_name))

    diseases = []

    def safe(label, fn):
        try:
            return fn()
        except Exception as e:
            print("  ! %s failed: %s" % (label, e))
            return None

    print("Fetching diseases ...")

    tb = safe("TB", lambda: build_gho_disease(
        "tb", "Tuberculosis", "🫁", "MDG_0000000020",
        "Incidence", "per 100k / yr",
        "WHO Global Health Observatory",
        "https://www.who.int/data/gho/data/themes/tuberculosis",
        ["Modelled estimates with uncertainty ranges (not raw notifications).",
         "Latest available year varies by country."]))
    if tb:
        diseases.append(tb)

    mal = safe("Malaria", lambda: build_gho_disease(
        "malaria", "Malaria", "🦟", "MALARIA_EST_INCIDENCE",
        "Incidence", "per 1000 at risk",
        "WHO Global Health Observatory (World Malaria Report)",
        "https://www.who.int/teams/global-malaria-programme",
        ["Estimated incidence among populations at risk.",
         "Reported only for malaria-endemic countries."]))
    if mal:
        diseases.append(mal)

    hiv = safe("HIV", lambda: build_gho_disease(
        "hiv", "HIV / AIDS", "🎗️", "MDG_0000000029",
        "Prevalence (ages 15-49)", "% of adults",
        "WHO GHO / UNAIDS",
        "https://www.who.int/data/gho/data/themes/hiv-aids",
        ["Prevalence among adults 15-49, modelled estimate.",
         "Does not reflect new infections (incidence) directly."]))
    if hiv:
        diseases.append(hiv)

    covid = safe("COVID-19", lambda: fetch_owid_covid(name_iso3))
    if covid:
        cov, cov_kpis = covid
        cov["kpis"] = cov.pop("kpis_override")
        diseases.append(cov)

    flu = safe("Influenza", lambda: fetch_flunet(iso3_name))
    if flu:
        flu["kpis"] = flu.pop("kpis_override")
        diseases.append(flu)

    # --- Outbreak / epidemic-prone set ---
    cholera = safe("Cholera", lambda: build_gho_count_disease(
        "cholera", "Cholera", "💧", "CHOLERA_0000000001",
        "Reported cases", "cases",
        "WHO Global Health Observatory",
        "https://www.who.int/health-topics/cholera",
        ["Reported cases only; large and variable under-reporting across countries.",
         "Case definitions and testing capacity differ widely."],
        deaths_code="CHOLERA_0000000002"))
    if cholera:
        diseases.append(cholera)

    measles = safe("Measles", lambda: build_gho_count_disease(
        "measles", "Measles", "🔴", "WHS3_62",
        "Reported cases", "cases",
        "WHO GHO (immunization surveillance)",
        "https://www.who.int/data/gho/data/themes/immunization",
        ["Reported cases; sensitive to surveillance quality and vaccination coverage.",
         "Outbreaks are episodic - annual totals swing sharply."]))
    if measles:
        diseases.append(measles)

    mpox = safe("Mpox", lambda: fetch_mpox(iso3_name))
    if mpox:
        diseases.append(mpox)

    dengue = safe("Dengue", lambda: fetch_dengue(iso3_name))
    if dengue:
        diseases.append(dengue)

    ebola = safe("Ebola", lambda: fetch_ebola(iso3_name))
    if ebola:
        diseases.append(ebola)

    # attach KPIs for GHO diseases (built inline uses default structure)
    for d in diseases:
        if "kpis" not in d:
            d["kpis"] = _gho_kpis(d)

    # Source-derived population (from the COVID feed) for accurate per-capita.
    pop_override = {}
    for d in diseases:
        pop_override.update(d.pop("_pop_est", {}) or {})

    news = safe("Outbreak news", fetch_outbreak_news) or []

    model = {
        "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "iso3_name": iso3_name,
        "diseases": diseases,
        "outbreak_news": news,
        "news_source_url": "https://www.who.int/emergencies/disease-outbreak-news",
    }
    finalize(model, pop_override)


def finalize(model, pop_override=None):
    """Enrich a raw model with the intelligence layer, then write model.json +
    dashboard.html. Shared by the live build and the offline snapshot rebuild."""
    for d in model.get("diseases", []):
        d.pop("_pop_est", None)
    print("Enriching model (confidence, movers, alert ontology) ...")
    enrich.enrich_model(model, pop_override=pop_override)

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(os.path.join(DATA_DIR, "model.json"), "w", encoding="utf-8") as f:
        json.dump(model, f, ensure_ascii=False)
    print("Wrote data/model.json (%d diseases, %d alerts)"
          % (len(model.get("diseases", [])), len(model.get("outbreak_news", []))))

    html = render_html(model)
    with open(OUT_HTML, "w", encoding="utf-8") as f:
        f.write(html)
    size_mb = os.path.getsize(OUT_HTML) / 1e6
    print("Wrote dashboard.html (%.2f MB)" % size_mb)
    print("Done. Open dashboard.html in a browser.")


def build_from_snapshot(path):
    """Rebuild the dashboard offline from a previously-saved raw model.json.
    Used when live sources are unreachable; re-runs enrichment + render only.
    Strips previously-added intelligence keys so enrichment is idempotent."""
    print("Rebuilding from snapshot: %s" % path)
    with open(path, "r", encoding="utf-8") as f:
        model = json.load(f)
    _INTEL_KEYS = ("metric_kind", "metric_kind_label", "is_historical", "methods",
                   "confidence", "recent_change", "burden_headline",
                   "choropleth_percap", "percap_unit")
    for d in model.get("diseases", []):
        for k in _INTEL_KEYS:
            d.pop(k, None)
    model.pop("intelligence", None)
    finalize(model, pop_override=None)


def _gho_kpis(d):
    ch = d["choropleth"]
    if not ch:
        return [{"label": "No data", "value": "-", "sub": ""}]
    top = max(ch, key=ch.get)
    vals = list(ch.values())
    return [
        {"label": "Countries reporting", "value": _fmt(len(ch)), "sub": "year %s" % d["asof"]},
        {"label": "Global median", "value": _fmt(round(_median(vals), 1)), "sub": d["unit"]},
        {"label": "Highest burden", "value": top, "sub": _fmt(round(ch[top], 1)) + " " + d["unit"]},
    ]


# ---------------------------------------------------------------------------
# HTML rendering
# ---------------------------------------------------------------------------

def render_html(model):
    payload = json.dumps(model, ensure_ascii=False, separators=(",", ":"))
    tpl_path = os.path.join(HERE, "template.html")
    with open(tpl_path, "r", encoding="utf-8") as f:
        tpl = f.read()
    return tpl.replace("/*__DATA__*/", payload)


if __name__ == "__main__":
    # Offline rebuild:  python build_dashboard.py --snapshot [path]
    # (re-runs enrichment + render against a saved raw model.json, no network).
    if "--snapshot" in sys.argv:
        i = sys.argv.index("--snapshot")
        snap = sys.argv[i + 1] if len(sys.argv) > i + 1 and not sys.argv[i + 1].startswith("-") \
            else os.path.join(DATA_DIR, "model.json")
        build_from_snapshot(snap)
    else:
        build()
