#!/usr/bin/env python3
"""
Intelligence / enrichment layer for the Global Infectious Disease Dashboard.

The build pipeline (build_dashboard.py) assembles a *raw* model — one metric
per disease plus a WHO Disease Outbreak News feed. This module turns that raw
model into an **intelligence** model by adding the analytic layers that a real
epidemiological watchboard needs, none of which existed before:

  1. Data-confidence scoring   – per disease: freshness, coverage, granularity,
                                  estimate-type and uncertainty-availability, each
                                  scored transparently so a user can see *where the
                                  data is too weak to trust*.
  2. Recent-change / movers     – which countries are worsening or improving fastest
                                  (percent change is unit-free, so this is one of the
                                  few genuinely cross-disease-comparable signals).
  3. Alert intelligence         – replaces keyword tagging with a disease ontology
                                  (agent + viral/bacterial family) and classifies every
                                  WHO DON item: new / escalating / resolved / high-CFR /
                                  vaccine-preventable / cross-border / novel-threat, with
                                  a priority score and a plain-language reason.
  4. Normalised comparison      – per-capita (per 100k) layers for count-based diseases,
                                  computed from population, alongside the raw counts.
  5. Historical vs active split – the 2014-16 Ebola epidemic is flagged as an ARCHIVE
                                  layer, kept distinct from the active 2026 Bundibugyo
                                  alerts in the feed.
  6. Methods metadata           – exact indicator code, endpoint, estimate type, cadence
                                  and licence for every disease, for the Methods view.

Pure standard library. Deterministic. Safe to run on either a freshly-fetched
model or a saved data/model.json snapshot.
"""

import re
from collections import defaultdict
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Reference population (persons, ~2023, UN WPP order of magnitude).
# Used ONLY for per-capita normalisation of count-based diseases. In a live
# rebuild build_dashboard.py overrides this with source-derived population
# (OWID total_cases / total_cases_per_million); this table is the offline
# fallback so per-capita still works from a saved snapshot. Approximate by
# design — per-capita is a comparison aid shown with an explicit caveat.
# ---------------------------------------------------------------------------
POP = {
    "IND": 1_428_600_000, "CHN": 1_425_700_000, "USA": 339_997_000, "IDN": 277_534_000,
    "PAK": 240_486_000, "NGA": 223_805_000, "BRA": 216_422_000, "BGD": 172_954_000,
    "RUS": 144_444_000, "MEX": 128_456_000, "ETH": 126_527_000, "JPN": 123_295_000,
    "PHL": 117_337_000, "EGY": 112_717_000, "COD": 102_262_000, "VNM": 98_859_000,
    "IRN": 89_173_000, "TUR": 85_816_000, "DEU": 83_295_000, "THA": 71_801_000,
    "GBR": 67_736_000, "TZA": 67_438_000, "FRA": 64_757_000, "ZAF": 60_414_000,
    "ITA": 58_871_000, "KEN": 55_100_000, "MMR": 54_578_000, "COL": 52_085_000,
    "KOR": 51_784_000, "UGA": 48_582_000, "SDN": 48_109_000, "ESP": 47_519_000,
    "ARG": 45_773_000, "DZA": 45_606_000, "IRQ": 45_505_000, "AFG": 42_239_000,
    "POL": 41_026_000, "CAN": 38_781_000, "MAR": 37_840_000, "AGO": 36_684_000,
    "UKR": 36_744_000, "UZB": 35_164_000, "MYS": 34_309_000, "MOZ": 33_897_000,
    "GHA": 33_476_000, "PER": 34_352_000, "SAU": 36_947_000, "YEM": 34_449_000,
    "CIV": 28_873_000, "NPL": 30_897_000, "VEN": 28_838_000, "MDG": 30_326_000,
    "CMR": 28_647_000, "NER": 27_202_000, "AUS": 26_439_000, "PRK": 26_161_000,
    "MLI": 23_294_000, "BFA": 23_251_000, "LKA": 21_894_000, "SYR": 23_227_000,
    "MWI": 20_931_000, "ZMB": 20_570_000, "TCD": 18_279_000, "ROU": 19_892_000,
    "KAZ": 19_606_000, "CHL": 19_630_000, "SOM": 18_143_000, "SEN": 17_763_000,
    "GTM": 18_092_000, "NLD": 17_618_000, "ECU": 18_190_000, "KHM": 16_945_000,
    "ZWE": 16_665_000, "GIN": 14_190_000, "RWA": 14_095_000, "BEN": 13_713_000,
    "BDI": 13_238_000, "TUN": 12_458_000, "BOL": 12_388_000, "HTI": 11_724_000,
    "BEL": 11_686_000, "JOR": 11_337_000, "CUB": 11_194_000, "SSD": 11_089_000,
    "DOM": 11_332_000, "CZE": 10_495_000, "GRC": 10_341_000, "PRT": 10_247_000,
    "SWE": 10_612_000, "AZE": 10_413_000, "HUN": 10_156_000, "TJK": 10_143_000,
    "ARE": 9_517_000, "HND": 10_593_000, "BLR": 9_498_000, "ISR": 9_175_000,
    "AUT": 8_959_000, "PNG": 10_330_000, "CHE": 8_770_000, "SLE": 8_791_000,
    "TGO": 9_054_000, "LAO": 7_633_000, "HKG": 7_492_000, "PRY": 6_862_000,
    "LBY": 6_888_000, "NIC": 7_046_000, "BGR": 6_688_000, "SRB": 7_150_000,
    "SLV": 6_365_000, "COG": 6_107_000, "DNK": 5_910_000, "SGP": 5_942_000,
    "FIN": 5_546_000, "LBN": 5_353_000, "NOR": 5_474_000, "CAF": 5_742_000,
    "SVK": 5_795_000, "PSE": 5_371_000, "OMN": 4_644_000, "LBR": 5_418_000,
    "IRL": 5_056_000, "NZL": 5_228_000, "CRI": 5_212_000, "MRT": 4_863_000,
    "PAN": 4_468_000, "KWT": 4_310_000, "HRV": 4_008_000, "GEO": 3_728_000,
    "ERI": 3_749_000, "URY": 3_424_000, "MNG": 3_447_000, "BIH": 3_211_000,
    "ARM": 2_777_000, "JAM": 2_827_000, "ALB": 2_832_000, "QAT": 2_716_000,
    "LTU": 2_718_000, "NAM": 2_604_000, "GMB": 2_705_000, "BWA": 2_675_000,
    "GAB": 2_436_000, "LSO": 2_306_000, "MKD": 2_085_000, "SVN": 2_120_000,
    "LVA": 1_830_000, "GNB": 2_150_000, "KOS": 1_663_000, "GNQ": 1_714_000,
    "TTO": 1_534_000, "EST": 1_322_000, "MUS": 1_301_000, "TLS": 1_360_000,
    "SWZ": 1_211_000, "DJI": 1_136_000, "FJI": 936_000, "CYP": 1_260_000,
    "COM": 852_000, "GUY": 813_000, "BTN": 787_000, "SLB": 740_000,
    "MNE": 626_000, "LUX": 654_000, "SUR": 623_000, "CPV": 598_000,
    "MDV": 521_000, "MLT": 535_000, "BRN": 452_000, "BLZ": 410_000,
    "BHS": 412_000, "ISL": 375_000, "VUT": 334_000, "BRB": 281_000,
    "STP": 231_000, "WSM": 225_000, "LCA": 180_000, "KIR": 133_000,
    "FSM": 115_000, "GRD": 126_000, "TON": 107_000, "SYC": 108_000,
    "ATG": 94_000, "AND": 80_000, "DMA": 73_000, "KNA": 47_000,
    "MHL": 42_000, "TUV": 11_000, "NRU": 12_000, "PLW": 18_000,
    "SMR": 34_000, "MCO": 36_000, "LIE": 39_000,
}

# ---------------------------------------------------------------------------
# Per-disease metric character + methods metadata.
# metric_kind drives the "estimate vs reported" honesty badge and confidence.
# ---------------------------------------------------------------------------
METRIC_KIND = {
    "tb":      "modelled_rate",
    "malaria": "modelled_rate",
    "hiv":     "modelled_prevalence",
    "covid":   "reported_cumulative",
    "flu":     "surveillance_detection",
    "cholera": "reported_count",
    "measles": "reported_count",
    "mpox":    "reported_cumulative",
    "dengue":  "reported_count",
    "ebola":   "historical",
}

KIND_LABEL = {
    "modelled_rate":       "Modelled estimate",
    "modelled_prevalence": "Modelled estimate",
    "reported_count":      "Reported cases",
    "reported_cumulative": "Reported cumulative",
    "surveillance_detection": "Lab / sentinel surveillance",
    "historical":          "Historical archive",
}

# Count-like metrics that make sense to normalise per-capita (per 100k).
COUNT_LIKE = {"cholera", "measles", "mpox", "dengue"}

METHODS = {
    "tb": dict(indicator_code="MDG_0000000020", endpoint="ghoapi.azureedge.net/api/MDG_0000000020",
               estimate_type="Modelled incidence (WHO Global TB Programme)", cadence="Annual",
               spatial="National", license="WHO GHO (open)",
               query_note="COUNTRY spatial rows, both sexes (Dim1 empty); latest year per country."),
    "malaria": dict(indicator_code="MALARIA_EST_INCIDENCE", endpoint="ghoapi.azureedge.net/api/MALARIA_EST_INCIDENCE",
                    estimate_type="Modelled incidence among population at risk (World Malaria Report)",
                    cadence="Annual", spatial="National", license="WHO GHO (open)",
                    query_note="Endemic countries only; incidence per 1000 population at risk."),
    "hiv": dict(indicator_code="MDG_0000000029", endpoint="ghoapi.azureedge.net/api/MDG_0000000029",
                estimate_type="Modelled prevalence, adults 15-49 (UNAIDS/WHO)", cadence="Annual",
                spatial="National", license="WHO GHO / UNAIDS (open)",
                query_note="Prevalence (a stock), not new infections; not directly comparable to incidence metrics."),
    "covid": dict(indicator_code="OWID compact.csv", endpoint="catalog.ourworldindata.org/garden/covid/latest/compact",
                  estimate_type="Reported cumulative cases & deaths (JHU/WHO via OWID)", cadence="Daily (winding down)",
                  spatial="National", license="Our World in Data (CC-BY)",
                  query_note="Map shows cumulative cases per million; global trend is new cases per month."),
    "flu": dict(indicator_code="VIW_FNT / INF_ALL", endpoint="xmart-api-public.who.int/FLUMART/VIW_FNT",
                estimate_type="Lab-confirmed detections (GISRS/FluNet)", cadence="Weekly",
                spatial="National", license="WHO FluNet (open)",
                query_note="Detections from sentinel + non-sentinel labs — surveillance signal, not community incidence."),
    "cholera": dict(indicator_code="CHOLERA_0000000001 / _2", endpoint="ghoapi.azureedge.net/api/CHOLERA_0000000001",
                    estimate_type="Reported cases & deaths", cadence="Annual (GHO series ends 2016)",
                    spatial="National", license="WHO GHO (open)",
                    query_note="GHO annual cholera series is stale (ends 2016); active surges appear in the WHO DON feed."),
    "measles": dict(indicator_code="WHS3_62", endpoint="ghoapi.azureedge.net/api/WHS3_62",
                    estimate_type="Reported cases (immunization surveillance)", cadence="Annual",
                    spatial="National", license="WHO GHO (open)",
                    query_note="Sensitive to surveillance quality and vaccination coverage; episodic outbreaks swing totals."),
    "mpox": dict(indicator_code="owid-monkeypox-data.csv", endpoint="raw.githubusercontent.com/owid/monkeypox",
                 estimate_type="Reported cases & deaths since 2022 (WHO via OWID)", cadence="Irregular",
                 spatial="National", license="Our World in Data (CC-BY)",
                 query_note="Clade I (central Africa) and clade II are combined; recent months may be incomplete."),
    "dengue": dict(indicator_code="National_extract_V1_3", endpoint="github.com/OpenDengue/master-repo",
                   estimate_type="Reported cases (suspected + confirmed)", cadence="Annual (per-country lag)",
                   spatial="National", license="OpenDengue v1.3 (CC-BY)",
                   query_note="Finest temporal resolution kept per country-year; case definitions differ across systems."),
    "ebola": dict(indicator_code="country_timeseries.csv", endpoint="github.com/cmrivers/ebola",
                  estimate_type="Final reported cases & deaths, 2014-16 epidemic", cadence="Static (archive)",
                  spatial="National", license="WHO / cmrivers (open)",
                  query_note="Closed historical epidemic. Active Ebola/Sudan/Bundibugyo events live in the WHO DON feed."),
}

# ---------------------------------------------------------------------------
# Disease ontology for outbreak-alert tagging.
# Ordered: more specific agents first so e.g. MERS is not swallowed by "covid",
# and Sudan/Bundibugyo are distinguished from generic Ebola.
# fields: (patterns, agent, family, disease_id, high_cfr)
# ---------------------------------------------------------------------------
ONTOLOGY = [
    (("bundibugyo",),            "Bundibugyo virus (Ebola)", "Filovirus",     "ebola",   True),
    (("sudan virus", "sudan ebolavirus", "svd"), "Sudan virus (Ebola)", "Filovirus", "ebola", True),
    (("ebola", "evd", "zaire ebolavirus"), "Ebola virus", "Filovirus",       "ebola",   True),
    (("marburg", "mvd"),         "Marburg virus",            "Filovirus",     None,      True),
    (("nipah", "niv"),           "Nipah virus",              "Henipavirus",   None,      True),
    (("lassa",),                 "Lassa virus",              "Arenavirus",    None,      True),
    (("rift valley",),           "Rift Valley fever virus",  "Phlebovirus",   None,      True),
    (("mers",),                  "MERS-CoV",                 "Coronavirus",   None,      True),
    (("h5n1", "h5n5", "h5n", "h7n", "h9n2", "avian influenza", "avian", "a(h5", "a(h9", "a(h7"),
                                 "Avian influenza A",        "Orthomyxovirus", "flu",    True),
    (("seasonal influenza", "influenza", "flu "), "Seasonal influenza", "Orthomyxovirus", "flu", False),
    (("sars-cov-2", "covid", "coronavirus disease"), "SARS-CoV-2 (COVID-19)", "Coronavirus", "covid", False),
    (("mpox", "monkeypox", "mpxv"), "Monkeypox virus (mpox)", "Orthopoxvirus", "mpox",  False),
    (("yellow fever",),          "Yellow fever virus",       "Flavivirus",    None,      True),
    (("dengue",),                "Dengue virus",             "Flavivirus",    "dengue",  False),
    (("zika",),                  "Zika virus",               "Flavivirus",    None,      False),
    (("chikungunya", "chikv"),   "Chikungunya virus",        "Alphavirus",    None,      False),
    (("cholera", "vibrio"),      "Vibrio cholerae",          "Bacterial",     "cholera", False),
    (("measles",),               "Measles virus",            "Morbillivirus", "measles", False),
    (("poliovirus", "polio", "cvdpv", "cvdpv1", "cvdpv2", "wpv"),
                                 "Poliovirus (incl. cVDPV)", "Enterovirus",   None,      False),
    (("diphtheria",),            "Corynebacterium diphtheriae", "Bacterial",  None,      True),
    (("meningitis", "meningococcal"), "Neisseria meningitidis", "Bacterial",  None,      True),
    (("hantavirus", "andes",),   "Hantavirus (Andes)",       "Hantavirus",    None,      True),
    (("plague", "yersinia"),     "Yersinia pestis",          "Bacterial",     None,      True),
    (("anthrax", "bacillus anthracis"), "Bacillus anthracis", "Bacterial",    None,      True),
    (("rabies",),                "Rabies virus",             "Lyssavirus",    None,      True),
]

# Diseases where a resurgence is a vaccine-programme failure signal.
VACCINE_PREVENTABLE_FAMILIES_AGENTS = {
    "Measles virus", "Poliovirus (incl. cVDPV)", "Corynebacterium diphtheriae",
    "Yellow fever virus", "Vibrio cholerae", "Neisseria meningitidis",
}

_RESOLVED_RE = re.compile(r"declared the end|end of the .{0,40}outbreak|outbreak is over|no longer|"
                          r"has ended|declared over", re.I)
_ESCALATING_RE = re.compile(r"continues to evolve rapidly|increasing case|increase (of|in) cases|"
                            r"deteriorat|resurgenc|surge|broader transmission|sustained transmission|"
                            r"expanding|geographic(al)? (spread|expansion)|rising|upsurge|"
                            r"spread(ing)? (to|across)|high-mortality|higher than", re.I)
_NOVEL_RE = re.compile(r"recombinant|reassort|new clade|clade i[bx]?\b|first (human |laboratory )?case|"
                       r"unknown (illness|aetiology|etiology)|novel|newly identified|not previously", re.I)
_CROSSBORDER_RE = re.compile(r"multi-countr|multi-locat|multi country|global|region of the|"
                             r"african region|regional|cross-border|several countries|"
                             r"number of countries|& uganda|and uganda|multiple who", re.I)
_CFR_RE = re.compile(r"(?:case fatality (?:ratio|rate)|cfr)[^0-9]{0,12}(\d{1,2}(?:\.\d+)?)\s*%", re.I)


def _now_year():
    return datetime.now(timezone.utc).year


# ---------------------------------------------------------------------------
# 1. Data-confidence scoring
# ---------------------------------------------------------------------------

def _years_stale(disease):
    """How many years old is the 'as of' point, roughly."""
    asof = str(disease.get("asof", ""))
    kind = disease.get("asof_kind", "")
    m = re.search(r"(\d{4})", asof)
    if not m:
        return None
    yr = int(m.group(1))
    now = datetime.now(timezone.utc)
    if kind in ("month", "week") or re.search(r"\d{4}-\d{2}", asof):
        # sub-annual: measure in fractional years from the date if parseable
        dm = re.search(r"(\d{4})-(\d{2})(?:-(\d{2}))?", asof)
        if dm:
            y, mo, d = int(dm.group(1)), int(dm.group(2)), int(dm.group(3) or 15)
            try:
                dt = datetime(y, mo, d, tzinfo=timezone.utc)
                return max(0.0, (now - dt).days / 365.25)
            except ValueError:
                pass
    return max(0.0, (now.year - yr) + (now.month - 6) / 12.0)


def _freshness_component(disease):
    kind = METRIC_KIND.get(disease["id"], "")
    if kind == "historical":
        return None, "Closed epidemic — figures are final, not current."
    stale = _years_stale(disease)
    if stale is None:
        return 0.4, "Reference date could not be parsed."
    if stale <= 0.5:
        c = 1.0
    elif stale <= 1.2:
        c = 0.85
    elif stale <= 2.2:
        c = 0.65
    elif stale <= 3.2:
        c = 0.45
    elif stale <= 5.2:
        c = 0.30
    elif stale <= 9.5:
        c = 0.15
    else:
        c = 0.05
    yrs = round(stale)
    note = ("Latest data is current." if stale <= 0.6 else
            "Latest data is ~%d year%s old." % (yrs, "" if yrs == 1 else "s"))
    if stale > 5:
        note += " Flagged as stale."
    return c, note


def _coverage_component(disease):
    n = len(disease.get("choropleth", {}))
    c = min(1.0, n / 195.0)
    return c, "%d countries/areas reporting." % n


def _estimate_component(disease):
    kind = METRIC_KIND.get(disease["id"], "")
    table = {
        "modelled_rate":       (0.72, "Modelled estimate: geographically complete but model-dependent."),
        "modelled_prevalence": (0.70, "Modelled prevalence (a stock, not new infections)."),
        "reported_count":      (0.45, "Passive reported counts: real, but undercount and vary by system."),
        "reported_cumulative": (0.50, "Reported cumulative totals; reporting effort has changed over time."),
        "surveillance_detection": (0.42, "Lab/sentinel detections — a signal, not community incidence."),
        "historical":          (0.90, "Final, well-documented epidemic figures."),
    }
    return table.get(kind, (0.5, "Reported values."))


def _granularity_component(disease):
    # No source here is sub-national, so national coverage caps the score.
    if METRIC_KIND.get(disease["id"]) == "historical":
        return 0.5, "National, single closed epidemic."
    return 0.6, "National only — no sub-national resolution."


def _uncertainty_component(disease):
    has = bool(disease.get("has_uncertainty"))
    if has:
        return 1.0, "Uncertainty ranges available from source."
    kind = METRIC_KIND.get(disease["id"], "")
    if kind in ("modelled_rate", "modelled_prevalence"):
        return 0.35, "Modelled figure but uncertainty band not captured in this build."
    return 0.5, "Point estimate; no uncertainty band expected from source."


def compute_confidence(disease):
    fresh = _freshness_component(disease)
    cov = _coverage_component(disease)
    est = _estimate_component(disease)
    gran = _granularity_component(disease)
    unc = _uncertainty_component(disease)

    # Weights. When freshness is N/A (historical), redistribute its weight.
    weights = {"freshness": 0.30, "coverage": 0.25, "estimate": 0.20,
               "granularity": 0.10, "uncertainty": 0.15}
    comps = {
        "freshness":   {"score": fresh[0], "note": fresh[1]},
        "coverage":    {"score": cov[0], "note": cov[1]},
        "estimate":    {"score": est[0], "note": est[1]},
        "granularity": {"score": gran[0], "note": gran[1]},
        "uncertainty": {"score": unc[0], "note": unc[1]},
    }
    active = {k: v for k, v in comps.items() if v["score"] is not None}
    wsum = sum(weights[k] for k in active)
    score01 = sum(weights[k] * active[k]["score"] for k in active) / wsum if wsum else 0.0
    score = round(100 * score01)

    if METRIC_KIND.get(disease["id"]) == "historical":
        label = "Archive"
    elif score >= 75:
        label = "High"
    elif score >= 55:
        label = "Moderate"
    elif score >= 35:
        label = "Low"
    else:
        label = "Very low"

    return {
        "score": score,
        "label": label,
        "kind": METRIC_KIND.get(disease["id"], ""),
        "kind_label": KIND_LABEL.get(METRIC_KIND.get(disease["id"], ""), "Reported"),
        "components": [
            {"key": "freshness",   "weight": weights["freshness"],   **comps["freshness"]},
            {"key": "coverage",    "weight": weights["coverage"],    **comps["coverage"]},
            {"key": "estimate",    "weight": weights["estimate"],    **comps["estimate"]},
            {"key": "granularity", "weight": weights["granularity"], **comps["granularity"]},
            {"key": "uncertainty", "weight": weights["uncertainty"], **comps["uncertainty"]},
        ],
    }


# ---------------------------------------------------------------------------
# 2. Recent change / movers
# ---------------------------------------------------------------------------

def _last_two_meaningful(y):
    """Return (prev, latest) using the last two numeric points."""
    ys = [v for v in y if isinstance(v, (int, float))]
    if len(ys) < 2:
        return None
    return ys[-2], ys[-1]


def compute_recent_change(disease, iso3_name):
    kind = METRIC_KIND.get(disease["id"], "")
    is_rate = kind in ("modelled_rate", "modelled_prevalence")
    # Floors to suppress percent-change noise from tiny bases.
    latest_floor = 1.0 if is_rate else 25.0
    prev_floor = 1.0 if is_rate else 40.0

    movers = []
    ct = disease.get("country_trend", {})
    for iso, s in ct.items():
        pair = _last_two_meaningful(s.get("y", []))
        if not pair:
            continue
        prev, latest = pair
        if latest < latest_floor and prev < latest_floor:
            continue
        if prev <= 0:
            continue
        pct = (latest - prev) / prev * 100.0
        movers.append({
            "iso": iso, "name": iso3_name.get(iso, iso),
            "latest": round(latest, 2), "prev": round(prev, 2),
            "pct": round(pct, 1),
            "substantive": (prev >= prev_floor and latest >= latest_floor),
        })

    worsening = sorted([m for m in movers if m["pct"] > 0], key=lambda m: -m["pct"])
    improving = sorted([m for m in movers if m["pct"] < 0], key=lambda m: m["pct"])
    return {
        "worsening": worsening[:10],
        "improving": improving[:10],
        "n_countries": len(movers),
        "higher_is_worse": disease.get("higher_is_worse", True),
    }


# ---------------------------------------------------------------------------
# 3. Alert intelligence (ontology + signals)
# ---------------------------------------------------------------------------

def classify_alert(item):
    text = ((item.get("title") or "") + " . " + (item.get("summary") or "")).lower()
    agent, family, disease_id, high_cfr = "Other / unspecified", "Other", None, False
    for patterns, ag, fam, did, hc in ONTOLOGY:
        if any(p in text for p in patterns):
            agent, family, disease_id, high_cfr = ag, fam, did, hc
            break

    status = "resolved" if _RESOLVED_RE.search(text) else "active"
    escalating = bool(_ESCALATING_RE.search(text)) and status != "resolved"
    novel = bool(_NOVEL_RE.search(text))
    cross_border = bool(_CROSSBORDER_RE.search(text))
    cfr_m = _CFR_RE.search(text)
    cfr_val = float(cfr_m.group(1)) if cfr_m else None
    high_cfr_flag = high_cfr or (cfr_val is not None and cfr_val >= 5.0) or ("high-mortality" in text)
    vaccine_pv = agent in VACCINE_PREVENTABLE_FAMILIES_AGENTS and status != "resolved"
    is_new = bool(item.get("is_new"))

    signals = []
    if status == "resolved":
        signals.append({"key": "resolved", "label": "Outbreak declared over"})
    else:
        if is_new:
            signals.append({"key": "new", "label": "New posting (≤30 days)"})
        if escalating:
            signals.append({"key": "escalating", "label": "Escalating / worsening"})
        if high_cfr_flag:
            lab = "High case-fatality"
            if cfr_val is not None:
                lab += " (CFR %.0f%%)" % cfr_val
            signals.append({"key": "high_cfr", "label": lab})
        if vaccine_pv:
            signals.append({"key": "vaccine_preventable", "label": "Vaccine-preventable resurgence"})
        if cross_border:
            signals.append({"key": "cross_border", "label": "Cross-border / multi-country"})
        if novel:
            signals.append({"key": "novel", "label": "Novel threat / new variant"})

    # Priority score for ranking active alerts (0-100).
    priority = 0
    if status == "active":
        priority = 20
        if high_cfr_flag:
            priority += 30
        if escalating:
            priority += 25
        if is_new:
            priority += 12
        if cross_border:
            priority += 8
        if novel:
            priority += 10
        if vaccine_pv:
            priority += 6
        priority = min(100, priority)

    # A one-line "why this matters".
    if status == "resolved":
        why = "Resolved — %s outbreak declared over." % agent
    else:
        bits = []
        if escalating:
            bits.append("actively worsening")
        if high_cfr_flag:
            bits.append("high fatality")
        if novel:
            bits.append("novel variant/threat")
        if cross_border:
            bits.append("crossing borders")
        if vaccine_pv:
            bits.append("vaccine-preventable")
        if not bits:
            bits.append("new posting" if is_new else "monitoring")
        why = agent + " — " + ", ".join(bits) + "."

    return {
        "agent": agent, "family": family, "disease_id": disease_id,
        "status": status, "signals": signals, "priority": priority,
        "cfr": cfr_val, "why": why,
    }


def enrich_alerts(news):
    for item in news:
        cls = classify_alert(item)
        item.update(cls)
        # keep a readable chip label = agent short form; disease_id may relink tabs
        item["tag"] = _short_agent(cls["agent"])
    return news


def _short_agent(agent):
    short = {
        "Bundibugyo virus (Ebola)": "Ebola (Bundibugyo)",
        "Sudan virus (Ebola)": "Ebola (Sudan)",
        "Ebola virus": "Ebola",
        "SARS-CoV-2 (COVID-19)": "COVID-19",
        "Monkeypox virus (mpox)": "Mpox",
        "Avian influenza A": "Avian influenza",
        "Seasonal influenza": "Influenza",
        "Poliovirus (incl. cVDPV)": "Polio",
        "Corynebacterium diphtheriae": "Diphtheria",
        "Neisseria meningitidis": "Meningitis",
        "Vibrio cholerae": "Cholera",
        "Yellow fever virus": "Yellow fever",
        "Rift Valley fever virus": "Rift Valley fever",
        "Hantavirus (Andes)": "Hantavirus",
        "MERS-CoV": "MERS-CoV",
        "Marburg virus": "Marburg",
        "Nipah virus": "Nipah",
        "Lassa virus": "Lassa",
        "Dengue virus": "Dengue",
        "Measles virus": "Measles",
        "Zika virus": "Zika",
        "Chikungunya virus": "Chikungunya",
        "Yersinia pestis": "Plague",
        "Bacillus anthracis": "Anthrax",
        "Rabies virus": "Rabies",
    }
    return short.get(agent, agent)


# Colour per family for the alert chips (kept in one place).
FAMILY_COLOR = {
    "Filovirus": "#c0362c", "Henipavirus": "#8f6fd0", "Arenavirus": "#c77d43",
    "Phlebovirus": "#a0703c", "Coronavirus": "#4b90c6", "Orthomyxovirus": "#f0a03c",
    "Orthopoxvirus": "#b06fd0", "Flavivirus": "#d9a520", "Alphavirus": "#c9843e",
    "Bacterial": "#6fa0a0", "Morbillivirus": "#e0554b", "Enterovirus": "#7cc576",
    "Hantavirus": "#9a8f7a", "Lyssavirus": "#7a5c5c", "Other": "#8b98a9",
}


# ---------------------------------------------------------------------------
# 4. Per-capita normalisation
# ---------------------------------------------------------------------------

def add_percapita(disease, pop):
    if disease["id"] not in COUNT_LIKE:
        return
    ch = disease.get("choropleth", {})
    per = {}
    for iso, v in ch.items():
        p = pop.get(iso)
        if p and p > 0 and isinstance(v, (int, float)):
            per[iso] = round(v / p * 100000.0, 2)
    if per:
        disease["choropleth_percap"] = per
        disease["percap_unit"] = "per 100k pop"


# ---------------------------------------------------------------------------
# 5/6. Top-level assembly
# ---------------------------------------------------------------------------

def _fmt_num(n):
    try:
        n = float(n)
    except (TypeError, ValueError):
        return str(n)
    if abs(n) >= 1e9:
        return "%.2fB" % (n / 1e9)
    if abs(n) >= 1e6:
        return "%.2fM" % (n / 1e6)
    if abs(n) >= 1e3:
        return "%.1fK" % (n / 1e3)
    return str(int(n)) if n == int(n) else "%.1f" % n


def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return 0.0
    m = n // 2
    return s[m] if n % 2 else (s[m - 1] + s[m]) / 2.0


def _burden_headline(disease):
    """A compact, honest headline value + descriptor for the burden league table.

    For modelled RATE metrics (TB/malaria/HIV) the representative figure is the
    global median rate — NOT a KPI like 'countries reporting'. For count/detection
    metrics the builder's first KPI already holds the headline total."""
    kind = METRIC_KIND.get(disease["id"], "")
    ch = disease.get("choropleth", {})
    if kind in ("modelled_rate", "modelled_prevalence") and ch:
        med = _median([v for v in ch.values() if isinstance(v, (int, float))])
        return {"value": _fmt_num(round(med, 1)), "descriptor": "Global median",
                "metric_label": disease.get("metric_label", ""),
                "unit": disease.get("unit", ""), "kind_label": KIND_LABEL.get(kind, "Reported")}
    kpis = disease.get("kpis", [])
    val, sub = ("—", "")
    if kpis:
        val = kpis[0].get("value", "—")
        sub = kpis[0].get("label", "")
    return {"value": val, "descriptor": sub, "metric_label": disease.get("metric_label", ""),
            "unit": disease.get("unit", ""), "kind_label": KIND_LABEL.get(kind, "Reported")}


def enrich_model(model, pop_override=None):
    """Add all intelligence layers in place and return the model."""
    pop = dict(POP)
    if pop_override:
        pop.update({k: v for k, v in pop_override.items() if v})

    iso3_name = model.get("iso3_name", {})
    diseases = model.get("diseases", [])

    for d in diseases:
        d["metric_kind"] = METRIC_KIND.get(d["id"], "reported_count")
        d["metric_kind_label"] = KIND_LABEL.get(d["metric_kind"], "Reported")
        d["is_historical"] = (d["metric_kind"] == "historical")
        d["methods"] = METHODS.get(d["id"], {})
        d["confidence"] = compute_confidence(d)
        d["recent_change"] = compute_recent_change(d, iso3_name)
        add_percapita(d, pop)
        d["burden_headline"] = _burden_headline(d)

    news = model.get("outbreak_news", [])
    enrich_alerts(news)
    for item in news:
        item["family_color"] = FAMILY_COLOR.get(item.get("family", "Other"), "#8b98a9")

    # ---- cross-disease intelligence ----
    # Escalating / high-priority active alerts.
    active = [n for n in news if n.get("status") == "active"]
    resolved = [n for n in news if n.get("status") == "resolved"]
    # Rank active alerts by priority, then collapse repeat postings of the SAME
    # outbreak (same agent) to the most recent one so the overview isn't 4x Ebola.
    ranked = sorted(active, key=lambda n: (-n.get("priority", 0), n.get("date", "")))
    seen_agents, escalating_alerts = set(), []
    for n in ranked:
        key = n.get("agent")
        if key in seen_agents:
            continue
        seen_agents.add(key)
        escalating_alerts.append(n)
    escalating_alerts = escalating_alerts[:8]

    # Cross-disease movers: substantive worsening across all diseases (percent is
    # unit-free, so comparable). Cap to 2 countries per disease for a varied view.
    movers = []
    for d in diseases:
        if d.get("is_historical"):
            continue
        rc = d.get("recent_change", {})
        taken = 0
        for m in rc.get("worsening", []):
            if not m.get("substantive"):
                continue
            movers.append({
                "disease": d["name"], "disease_id": d["id"], "icon": d.get("icon", ""),
                "iso": m["iso"], "name": m["name"], "pct": m["pct"],
                "mult": round(m["latest"] / m["prev"], 1) if m["prev"] else None,
                "latest": m["latest"], "prev": m["prev"],
                "unit": d.get("unit", ""), "metric_label": d.get("metric_label", ""),
                "confidence": d["confidence"]["label"],
            })
            taken += 1
            if taken >= 2:
                break
    movers = sorted(movers, key=lambda m: -m["pct"])[:12]

    # Data-quality league (weakest first) to answer "where is data too weak to trust".
    dq = sorted(
        [{"id": d["id"], "name": d["name"], "icon": d.get("icon", ""),
          "score": d["confidence"]["score"], "label": d["confidence"]["label"],
          "kind_label": d["confidence"]["kind_label"], "asof": d.get("asof", "")}
         for d in diseases],
        key=lambda x: x["score"])

    # Alert signal tallies.
    def _count(sig):
        return sum(1 for n in active if any(s["key"] == sig for s in n.get("signals", [])))

    model["intelligence"] = {
        "escalating_alerts": escalating_alerts,
        "movers": movers,
        "data_quality": dq,
        "burden": [
            {"id": d["id"], "name": d["name"], "icon": d.get("icon", ""),
             "group": d.get("group", ""), "headline": d["burden_headline"],
             "confidence": d["confidence"]["label"], "confidence_score": d["confidence"]["score"],
             "kind_label": d["metric_kind_label"], "is_historical": d.get("is_historical", False)}
            for d in diseases],
        "alert_stats": {
            "total": len(news), "active": len(active), "resolved": len(resolved),
            "new": sum(1 for n in active if n.get("is_new")),
            "escalating": _count("escalating"),
            "high_cfr": _count("high_cfr"),
            "vaccine_preventable": _count("vaccine_preventable"),
            "cross_border": _count("cross_border"),
            "novel": _count("novel"),
            "unlinked": sum(1 for n in news if not n.get("disease_id")),
        },
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    return model
