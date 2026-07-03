# Global Infectious-Disease Intelligence Dashboard

An interactive, single-file dashboard covering ten major infectious diseases — built
not as a broad disease *atlas* but as an **intelligence watchboard**. On top of the
raw open data it adds the analytic layers a real epidemiological triage view needs:
a **data-confidence score** for every metric, **cross-disease movers**, an **outbreak-alert
ontology with signal classification**, **per-capita normalisation**, and a clean
**historical-vs-active** split.

Inspired by the INRB/UMIE
[BDBV2026 Bundibugyo epidemic dashboard](https://inrb-umie.github.io/BDBV2026-Epidemic_Dashboard/),
and built on the same principle: **compile open data → normalise one model → bake one
self-contained `index.html` → serve as a static file** (GitHub Pages). No backend, no API keys.

## What it answers

The dashboard is organised around six questions a global-health analyst actually asks:

| Question | Where it's answered |
|---|---|
| Which alerts are genuinely **new or escalating**? | **Intelligence** → escalating alerts; **Outbreak alerts** → signal filters |
| Which countries are **worsening fastest**? | **Intelligence** → fastest-worsening movers (percent change is unit-free → comparable) |
| What is each disease's **current burden**? | **Intelligence** → burden league (with a "not comparable across rows" warning) |
| Which numbers are **estimates vs reported surveillance**? | data-kind badge on every disease + **Methods** |
| **Where is the data too weak to trust?** | **Data quality** → transparent confidence scorecards |
| **What source produced each number, when, with what caveats?** | **Methods** + per-disease source/caveats box |

## The five views

- **🧭 Intelligence** — a triage front page: alert stat-strip (active / escalating / high-CFR /
  new / vaccine-preventable / resolved), the top escalating alerts with signal chips, the
  fastest-worsening countries, a "where the data is weakest" confidence league, and a current-burden table.
- **🗺️ Diseases** — the per-disease explorer: KPIs, a world choropleth (with a **Raw / Per-capita**
  normalisation toggle and a **linear / log** scale toggle), a global trend that **drills into any
  country on click** and draws an **uncertainty band** where the source provides one, plus source,
  data-kind, indicator code and caveats. Historical diseases (2014-16 Ebola) carry an **archive** banner.
- **🚨 Outbreak alerts** — every WHO Disease Outbreak News item, tagged by a disease **ontology**
  (pathogen + viral/bacterial family) instead of loose keywords, and classified by intelligence
  **signal** — *new / escalating / resolved / high-CFR / vaccine-preventable / cross-border / novel* —
  each with a one-line "why this matters". Filter by status, signal or family.
- **🔎 Data quality** — a confidence scorecard per disease breaking the 0–100 score into
  weighted components (freshness, coverage, estimate-type, granularity, uncertainty) each shown with its reason.
- **📋 Methods** — exact indicator codes, endpoints, estimate types, cadence and licences, so any
  number is traceable to its source query.

## Diseases & data sources (all free / open)

### Endemic burden
| Disease | Source | Indicator | Data kind |
|---|---|---|---|
| Tuberculosis | WHO Global Health Observatory | Incidence per 100k (`MDG_0000000020`) | Modelled estimate |
| Malaria | WHO GHO (World Malaria Report) | Incidence per 1000 at risk (`MALARIA_EST_INCIDENCE`) | Modelled estimate |
| HIV / AIDS | WHO GHO / UNAIDS | Adult (15–49) prevalence % (`MDG_0000000029`) | Modelled prevalence |
| COVID-19 | Our World in Data (JHU/WHO) | Cases & deaths (`compact.csv`) | Reported cumulative |
| Influenza | WHO FluNet (GISRS) | Lab-confirmed detections (`VIW_FNT` → `INF_ALL`) | Surveillance detection |

### Outbreak / epidemic-prone
| Disease | Source | Indicator | Data kind |
|---|---|---|---|
| Cholera | WHO GHO | Reported cases + deaths (`CHOLERA_0000000001/2`, 1949–2016) | Reported cases |
| Measles | WHO GHO | Reported cases (`WHS3_62`) | Reported cases |
| Mpox | Our World in Data (WHO) | Cases & deaths since 2022 (`owid-monkeypox-data.csv`) | Reported cumulative |
| Dengue | OpenDengue v1.3 (CC-BY) | Reported cases (`National_extract`) | Reported cases |
| Ebola | WHO / cmrivers dataset | 2014–2016 West Africa epidemic time series | **Historical archive** |

### Outbreak-alert feed
| Feed | Source | Endpoint |
|---|---|---|
| WHO Disease Outbreak News | WHO | `who.int/api/news/diseaseoutbreaknews` (OData, latest 40, newest first) |

> Data-sourcing notes: WHO dengue data via OWID is **non-redistributable**, so dengue uses the
> openly-licensed OpenDengue database instead. The Ebola *tab* shows the historical 2014–2016 West
> Africa epidemic (an **archive** layer); **active** Ebola / Sudan / Bundibugyo activity — including the
> 2026 DRC Bundibugyo outbreak — is surfaced in the **Outbreak alerts** view via the WHO DON feed.

## The intelligence layer (`Scripts/enrich.py`)

The build separates *fetching* raw data from *reasoning* about it:

- **Confidence scoring** — each disease gets a 0–100 score from five weighted components
  (freshness 0.30, coverage 0.25, estimate-type 0.20, granularity 0.10, uncertainty 0.15),
  each shown transparently with its reason. Cholera's 2016 series scores **Low** for staleness;
  COVID scores **High**; the Ebola archive is labelled **Archive** rather than scored as current.
- **Recent-change movers** — per-country percent change (last vs previous point). Because percent is
  unit-free it is one of the few genuinely cross-disease-comparable signals; big jumps show as `×N`.
- **Alert ontology + signals** — an ordered ontology maps DON titles to a pathogen + family
  (so **MERS-CoV** is no longer mis-tagged as COVID-19, and **Sudan / Bundibugyo** are distinguished
  from generic Ebola) and classifies each item by signal with a priority score and a plain-language reason.
- **Per-capita normalisation** — count-based diseases get a per-100k choropleth layer from population.
- **Methods metadata** — indicator code, endpoint, estimate type, cadence and licence per disease.

## Architecture

```
Open data ──▶ Scripts/build_dashboard.py   fetch + normalise → one raw model
          ──▶ Scripts/enrich.py            add the intelligence layer
          ──▶ Scripts/template.html        multi-view UI shell (Plotly via CDN)
          ──▶ index.html                   generated, self-contained (data embedded)
          ──▶ data/model.json              separate enriched audit trail (also published to Pages)
```

## Build / refresh

```bash
python Scripts/build_dashboard.py            # live fetch + enrich → dashboard.html + data/model.json
cp dashboard.html index.html                 # index.html is what GitHub Pages serves

# Offline rebuild (re-run enrichment + render against the committed snapshot, no network):
python Scripts/build_dashboard.py --snapshot
```

Requirements: **Python 3.9+, standard library only** (no pandas/pip installs).
The build is resilient — if one source is unreachable, the others still build.

## Files

```
Scripts/build_dashboard.py   fetch + normalise pipeline (+ --snapshot offline mode)
Scripts/enrich.py            intelligence layer: confidence, movers, alert ontology, per-capita, methods
Scripts/template.html        multi-view UI shell; build injects the model at /*__DATA__*/
index.html                   generated, self-contained (~1.3 MB); served by GitHub Pages
data/model.json              committed enriched model — audit trail + offline-rebuild seed
```

## Deploy to GitHub Pages

The [`deploy.yml`](.github/workflows/deploy.yml) workflow **rebuilds from live sources and publishes**
on every push to `main`, weekly (Mondays), and on manual trigger. It publishes the self-contained
`index.html` **and** the separate `data/model.json` audit trail. One-time setup: in the repo,
**Settings → Pages → Source: GitHub Actions**.

## Known limitations / next steps

- Indicators come from **different surveillance systems** and are **not directly comparable across
  diseases** — the UI enforces this with data-kind and confidence badges; read them.
- WHO GHO rate indicators (TB, malaria, HIV) are **modelled annual estimates**; uncertainty bands are
  captured on live rebuilds and drawn on the trend where present.
- COVID reporting largely wound down after 2023; cholera's GHO series ends in 2016 (flagged Low-confidence).
- Possible additions: sub-national drill-down, English/French toggle, surveillance-adjusted burden
  estimates, and richer deaths/CFR series per disease.
