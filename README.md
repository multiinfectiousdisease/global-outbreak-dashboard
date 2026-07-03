# Global Infectious Disease Surveillance Dashboard (prototype)

An interactive, single-file dashboard covering ten major infectious diseases with
comparable open-source indicators, split into two groups: **endemic burden** and
**outbreak / epidemic-prone**. Inspired by the INRB/UMIE
[BDBV2026 Bundibugyo epidemic dashboard](https://inrb-umie.github.io/BDBV2026-Epidemic_Dashboard/),
and built on the same principle: **compile open data → bake one self-contained
`dashboard.html` → serve as a static file** (e.g. GitHub Pages). No backend, no API keys.

## Diseases & data sources (all free / open)

### Endemic burden
| Disease | Source | Indicator | Granularity |
|---|---|---|---|
| Tuberculosis | WHO Global Health Observatory | Incidence per 100k (`MDG_0000000020`) | per-country, yearly |
| Malaria | WHO GHO (World Malaria Report) | Incidence per 1000 at risk (`MALARIA_EST_INCIDENCE`) | per-country, yearly |
| HIV / AIDS | WHO GHO / UNAIDS | Adult (15–49) prevalence % (`MDG_0000000029`) | per-country, yearly |
| COVID-19 | Our World in Data (JHU/WHO) | Cases & deaths (`compact.csv`) | per-country, daily → monthly |
| Influenza | WHO FluNet (GISRS) | Lab-confirmed detections (`VIW_FNT` → `INF_ALL`) | per-country, weekly |

### Outbreak / epidemic-prone
| Disease | Source | Indicator | Granularity |
|---|---|---|---|
| Cholera | WHO GHO | Reported cases + deaths (`CHOLERA_0000000001/2`, 1949–2016) | per-country, yearly |
| Measles | WHO GHO | Reported cases (`WHS3_62`) | per-country, yearly |
| Mpox | Our World in Data (WHO) | Cases & deaths since 2022 (`owid-monkeypox-data.csv`) | per-country, daily → monthly |
| Dengue | OpenDengue v1.3 (CC-BY) | Reported cases (`National_extract`) | per-country, → yearly |
| Ebola | WHO / cmrivers dataset | 2014–2016 West Africa epidemic time series | per-country, historical |

### Live outbreak alerts feed
| Feed | Source | Endpoint |
|---|---|---|
| WHO Disease Outbreak News | WHO | `who.int/api/news/diseaseoutbreaknews` (OData, latest 40, newest first) |

> Data-sourcing notes: WHO dengue data via OWID is **non-redistributable** (licensing),
> so dengue uses the openly-licensed OpenDengue database instead. Live Ebola outbreaks
> (e.g. the 2026 DRC Bundibugyo outbreak) are tracked by dedicated dashboards; the Ebola
> tab here shows the historical 2014–2016 West Africa epidemic (the largest on record).

## Features (mirroring the reference dashboard)

- Disease selector (5 tabs) — swaps the whole view.
- **World choropleth** with an ISO-3 country layer and a **linear/log color-scale toggle**.
- **KPI cards** per disease (headline metrics, "as of" date).
- **Trend panel** — global time series; **click any country on the map** to drill into
  that country's trend, "← Back to global" to reset.
- **🚨 Live outbreak alerts** — a feed of the latest **WHO Disease Outbreak News (DON)**
  events (Ebola, Marburg, Nipah, yellow fever, avian influenza, etc.), each with a
  colour-coded disease chip, a "NEW" badge for the last 30 days, a plain-text summary and a
  deep link to the WHO source. Filter to **"Related to disease"** to see only events tagged
  to the currently-selected disease.
- **Source attribution + per-metric caveats** on every disease (the credibility features
  that separate a real epi dashboard from a hobby tracker).
- Honest cross-disease disclaimer: indicators come from different surveillance systems and
  are **not directly comparable across diseases**.

## Build / refresh

```bash
python Scripts/build_dashboard.py     # fetches live data, writes dashboard.html + data/model.json
cp dashboard.html index.html          # index.html is what GitHub Pages serves
```

Requirements: **Python 3.9+, standard library only** (no pandas/pip installs).
The build is resilient — if one source is unreachable, the others still build.

## Files

```
Scripts/build_dashboard.py   fetch + normalise + render pipeline
Scripts/template.html        UI shell (Plotly via CDN); build injects data at /*__DATA__*/
dashboard.html               generated, self-contained (~0.9 MB)
index.html                   copy of dashboard.html for GitHub Pages
data/model.json              generated normalised data snapshot
```

## Deploy to GitHub Pages

This repo ships a GitHub Actions workflow ([`.github/workflows/deploy.yml`](.github/workflows/deploy.yml))
that **rebuilds the dashboard from live sources and publishes it** on every push to `main`,
weekly (Mondays), and on manual trigger. One-time setup:

```bash
# from inside this folder
git init -b main            # already done if you cloned this
git add -A
git commit -m "Initial dashboard"
gh repo create global-epidemic-dashboard --public --source=. --push   # or create on github.com and:
# git remote add origin https://github.com/<you>/global-epidemic-dashboard.git
# git push -u origin main
```

Then in the repo on GitHub: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
The first workflow run publishes to `https://<you>.github.io/global-epidemic-dashboard/`.

To refresh the data manually later: **Actions → Build & deploy dashboard → Run workflow**
(or just `git push` any change). The build fetches everything at run time — no secrets needed.

> The whole site is a single self-contained `index.html` (data embedded, Plotly from CDN),
> so a plain "Deploy from branch → root" also works if you prefer not to use Actions.

## Known limitations / next steps

- Indicators come from **different surveillance systems** and are **not directly comparable
  across diseases** — always read each disease's caveats (shown in the UI).
- WHO GHO rate indicators (TB, malaria, HIV) are **modelled annual estimates**, not raw
  daily notifications.
- COVID reporting largely wound down after 2023 — recent months undercount severely.
- Cholera's GHO series ends in 2016; Ebola is the historical 2014–2016 epidemic only.
- Dengue mixes suspected + confirmed cases across national systems with differing case
  definitions; the map/KPI use a recent well-reported "reference year" for consistency.
- Possible additions: sub-national drill-down, English/French toggle, a Methods tab,
  per-capita normalisation, and a live WHO Disease Outbreak News feed for emerging events.
