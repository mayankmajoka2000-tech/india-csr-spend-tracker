"""
India CSR Spend Tracker API.

Company-wise CSR spending reported to the Ministry of Corporate Affairs (National CSR Portal),
FY2014-15 to FY2023-24, by development sector, sub-sector, state and PSU status; peer
benchmarking; a curated table of unspent CSR transfers; and a livelihood & skilling
outcomes module built on a published impact assessment.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal

import pandas as pd
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from api.ui import TimingCacheMiddleware, landing_page, mount_docs, to_csv_response, wants_html
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
DF = pd.read_parquet(ROOT / "data" / "processed" / "csr.parquet")
POP = pd.read_csv(ROOT / "data" / "raw" / "census2011_population.csv").set_index("state_key")["population_2011"]
UNSPENT = pd.read_csv(ROOT / "data" / "unspent_csr.csv")
CASE = json.loads((ROOT / "data" / "skilling_case.json").read_text())
YEARS = sorted(DF.fy.cat.categories)
LATEST = YEARS[-1]
SECTORS = sorted(DF.sector.cat.categories)
NON_GEO = {"PAN India", "PAN India (Central Funds)", "Not Mentioned"}
VERSION = "2.0.0"
DASHBOARD_URL = "https://mayankmajoka2000-tech.github.io/india-csr-spend-tracker/"
GITHUB_URL = "https://github.com/mayankmajoka2000-tech/india-csr-spend-tracker"
SOURCE = {
    "publisher": "Ministry of Corporate Affairs, Government of India",
    "portal": "National CSR Portal, https://www.csr.gov.in",
    "basis": "Project-level disclosures in e-form AOC-4 / CSR-2 (Section 135, Companies Act 2013)",
    "snapshot": "Portal export of 4 July 2026, as archived in github.com/2509Vaid/CSR-Analysis-CJSJ",
    "check": "FY2019-20 to FY2023-24 totals equal the Rs 1,44,159 crore stated by MCA in Rajya Sabha (PIB, 10 Feb 2026)",
}

app = FastAPI(
    title="India CSR Spend Tracker API",
    version=VERSION,
    description=(
        "Benchmark any Indian company's CSR spending against its peers. Data: Ministry of Corporate Affairs "
        "National CSR Portal, FY2014-15 to FY2023-24 (55,000+ companies, Rs 2.2 lakh crore), by development "
        "sector, sub-sector, state and PSU status. Also: curated unspent-CSR transfers and a livelihood & "
        "skilling outcomes calculator. Amounts in INR crore.\n\n"
        f"**Live dashboard:** {DASHBOARD_URL}"
    ),
    docs_url=None, redoc_url=None,
    contact={"name": "Mayank Majoka", "url": GITHUB_URL, "email": "mmajokadsf27@iifmbhopal.edu.in"},
    license_info={"name": "Open data · MCA National CSR Portal"},
    openapi_tags=[
        {"name": "Market", "description": "National CSR spend by year, sector, state and company."},
        {"name": "Insights", "description": "Trends, state profiles, PSU vs private and CSV export."},
        {"name": "Companies", "description": "Company search, profiles and peer benchmarking."},
        {"name": "Unspent CSR", "description": "Curated Section 135(6) unspent CSR transfers."},
        {"name": "Livelihood & skilling", "description": "Skilling outcomes case and calculator."},
        {"name": "CSR + carbon co-funding", "description": "Blended CSR and carbon-credit finance model."},
        {"name": "System", "description": "Service status."},
    ],
)
app.add_middleware(TimingCacheMiddleware)
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"],
                   expose_headers=["X-Response-Time"])
mount_docs(app)

FY = Query(None, description=f"Financial year, e.g. {LATEST}. Default: all years.", pattern=r"^\d{4}-\d{2}$")


def _fy(fy: str | None) -> pd.DataFrame:
    if fy is None:
        return DF
    if fy not in YEARS:
        raise HTTPException(400, f"Unknown fy '{fy}'. Available: {YEARS}")
    return DF[DF.fy == fy]


def _r(x, n=2):
    return None if x is None or (isinstance(x, float) and math.isnan(x)) else round(float(x), n)


def _share(s: pd.Series) -> list[dict]:
    tot = s.sum()
    return [{"name": k, "amount_cr": _r(v), "share": _r(v / tot, 4) if tot else None}
            for k, v in s.sort_values(ascending=False).items() if v != 0]


def _company(name: str) -> pd.DataFrame:
    q = name.strip().upper()
    sub = DF[DF.company == q]
    if sub.empty:
        cands = [c for c in DF.company.cat.categories if q in c]
        if len(cands) == 1:
            sub = DF[DF.company == cands[0]]
        else:
            raise HTTPException(404, {"error": f"No exact match for '{name}'",
                                      "did_you_mean": sorted(cands, key=len)[:10]})
    return sub


# ------------------------------------------------------------------------------- system
@app.get("/", tags=["System"], summary="Service status",
         description="JSON for API clients. Browsers get a landing page instead; add ?format=json to force JSON.")
def root(request: Request):
    if wants_html(request):
        last = DF[DF.fy == LATEST]
        cagr = (DF[DF.fy == LATEST].amount_cr.sum() / DF[DF.fy == YEARS[0]].amount_cr.sum()) ** (1 / (len(YEARS) - 1)) - 1
        return landing_page(
            app, request, name="India CSR Spend Tracker API", icon="₹",
            tagline=("Ten years of India's corporate social responsibility spending from the MCA National CSR Portal: "
                     "55,000+ companies by sector, state and PSU status, with peer benchmarking, unspent CSR, "
                     "a skilling outcomes calculator and a CSR + carbon co-funding model."),
            accent="#e24d8b", accent2="#d28e05",
            stats=[("Total CSR", f"₹{DF.amount_cr.sum() / 1e5:,.2f} lakh cr", f"FY{YEARS[0]} to FY{LATEST}"),
                   (f"FY{LATEST}", f"₹{last.amount_cr.sum():,.0f} cr", f"{last.company.nunique():,} companies"),
                   ("Growth", f"{cagr * 100:.1f}% a year", "CAGR since FY" + YEARS[0]),
                   ("Companies", f"{DF.company.nunique():,}", "ever reported a CSR project"),
                   ("Sectors", str(len(SECTORS)), "Schedule VII development sectors")],
            examples={"/companies/{name}": "/companies/TATA%20STEEL%20LIMITED",
                      "/companies/search": "/companies/search?q=INFOSYS",
                      "/benchmark": "/benchmark?company=INFOSYS%20LIMITED",
                      "/states/{state}/profile": "/states/Odisha/profile",
                      "/trends": "/trends?by=sector&top=6", "/top": "/top?limit=10",
                      "/export/top.csv": "/export/top.csv?limit=20"},
            links={"Open live dashboard ↗": DASHBOARD_URL, "Interactive docs": "/docs",
                   "Co-funding calculator": "/calculator", "Skilling case": "/skilling", "GitHub ↗": GITHUB_URL},
            sources=[SOURCE["publisher"] + ": " + SOURCE["portal"], SOURCE["basis"], SOURCE["snapshot"],
                     "Check: " + SOURCE["check"], "Population for per-resident spend: Census of India 2011"],
            snippet_path="/overview")
    return {"name": "India CSR Spend Tracker API", "version": VERSION, "status": "operational", "docs": "/docs",
            "dashboard": DASHBOARD_URL, "years": YEARS, "companies": int(DF.company.nunique()),
            "total_cr": _r(DF.amount_cr.sum()), "source": SOURCE,
            "endpoints": sorted({r.path for r in app.routes if getattr(r, "include_in_schema", False)} - {"/"})}


@app.get("/health", tags=["System"])
def health():
    return {"status": "healthy", "version": VERSION}


# ------------------------------------------------------------------------------- market
@app.get("/overview", tags=["Market"], summary="National CSR spend by year, with PSU split and growth")
def overview():
    rows = []
    prev = None
    for fy in YEARS:
        d = DF[DF.fy == fy]
        tot = float(d.amount_cr.sum())
        psu = float(d[d.psu == "PSU"].amount_cr.sum())
        rows.append({"fy": fy, "total_cr": _r(tot), "companies": int(d.company.nunique()),
                     "projects": int(d.projects.sum()), "psu_share": _r(psu / tot, 4),
                     "yoy": _r(tot / prev - 1, 4) if prev else None})
        prev = tot
    cagr = (rows[-1]["total_cr"] / rows[0]["total_cr"]) ** (1 / (len(rows) - 1)) - 1
    return {"years": rows, "cagr": _r(cagr, 4), "source": SOURCE}


@app.get("/sectors", tags=["Market"], summary="Spend by development sector (or sub-sector)")
def sectors(fy: str | None = FY, level: Literal["sector", "sub_sector"] = "sector",
            psu: Literal["PSU", "Non-PSU"] | None = None):
    d = _fy(fy)
    if psu:
        d = d[d.psu == psu]
    return {"fy": fy or "all", "level": level, "psu": psu or "all",
            "total_cr": _r(d.amount_cr.sum()),
            "items": _share(d.groupby(level, observed=True).amount_cr.sum())}


@app.get("/states", tags=["Market"], summary="Spend by state, with per-resident spend (Census 2011)")
def states(fy: str | None = FY, sector: str | None = Query(None, description="Sector name from /sectors")):
    d = _fy(fy)
    if sector:
        if sector not in SECTORS:
            raise HTTPException(400, f"Unknown sector. Valid: {SECTORS}")
        d = d[d.sector == sector]
    s = d.groupby("state", observed=True).amount_cr.sum()
    tot = s.sum()
    items = []
    for state, v in s.sort_values(ascending=False).items():
        pop = POP.get(state.lower())
        items.append({"state": state, "amount_cr": _r(v), "share": _r(v / tot, 4) if tot else None,
                      "inr_per_resident": _r(v * 1e7 / pop, 1) if pop and state not in NON_GEO else None})
    geo = [i for i in items if i["state"] not in NON_GEO]
    top5 = sum(i["amount_cr"] for i in geo[:5])
    return {"fy": fy or "all", "sector": sector or "all", "total_cr": _r(tot),
            "not_location_specific_share": _r(sum(i["amount_cr"] for i in items if i["state"] in NON_GEO) / tot, 4),
            "top5_states_share_of_located_spend": _r(top5 / sum(i["amount_cr"] for i in geo), 4) if geo else None,
            "items": items,
            "note": "District-level data is not in the portal export used here; PAN India and Not Mentioned "
                    "are reported by companies and cannot be placed in a state."}


@app.get("/top", tags=["Market"], summary="Largest CSR spenders, filterable")
def top(fy: str | None = Query(LATEST, pattern=r"^\d{4}-\d{2}$"), sector: str | None = None,
        state: str | None = None, psu: Literal["PSU", "Non-PSU"] | None = None,
        limit: int = Query(20, ge=1, le=200)):
    d = _fy(fy)
    if sector:
        d = d[d.sector == sector]
    if state:
        d = d[d.state.astype(str).str.lower() == state.lower()]
    if psu:
        d = d[d.psu == psu]
    s = d.groupby("company", observed=True).amount_cr.sum().sort_values(ascending=False)
    tot = s.sum()
    return {"fy": fy or "all", "filters": {"sector": sector, "state": state, "psu": psu},
            "companies_in_filter": int((s > 0).sum()), "total_cr": _r(tot),
            "top_n_share": _r(s.head(limit).sum() / tot, 4) if tot else None,
            "items": [{"rank": i + 1, "company": c, "amount_cr": _r(v)} for i, (c, v) in enumerate(s.head(limit).items())]}


# ------------------------------------------------------------------------------- companies
@app.get("/companies/search", tags=["Companies"], summary="Find a company's exact name")
def search(q: str = Query(..., min_length=3, examples=["TATA STEEL"]), limit: int = Query(20, ge=1, le=100)):
    qq = q.strip().upper()
    names = [c for c in DF.company.cat.categories if qq in c]
    totals = DF[DF.company.isin(names)].groupby("company", observed=True).amount_cr.sum()
    names.sort(key=lambda c: -totals.get(c, 0))
    return {"query": q, "count": len(names),
            "items": [{"company": c, "total_cr_all_years": _r(totals.get(c, 0))} for c in names[:limit]]}


@app.get("/companies/{name}", tags=["Companies"], summary="A company's CSR profile: trend, sectors, states")
def company(name: str, fy: str | None = FY):
    sub = _company(name)
    cname = str(sub.company.iloc[0])
    trend = sub.groupby("fy", observed=True).amount_cr.sum()
    d = sub if fy is None else sub[sub.fy == fy]
    if d.empty:
        raise HTTPException(404, f"{cname} reported no CSR projects in {fy}. Years with data: {list(trend.index)}")
    return {"company": cname, "psu": str(sub.psu.mode().iloc[0]), "fy": fy or "all",
            "total_cr": _r(d.amount_cr.sum()), "projects": int(d.projects.sum()),
            "trend": [{"fy": k, "amount_cr": _r(v)} for k, v in trend.items()],
            "sectors": _share(d.groupby("sector", observed=True).amount_cr.sum()),
            "sub_sectors": _share(d.groupby("sub_sector", observed=True).amount_cr.sum())[:10],
            "states": _share(d.groupby("state", observed=True).amount_cr.sum())[:15],
            "source": SOURCE["portal"]}


@app.get("/benchmark", tags=["Companies"], summary="Compare a company's CSR mix with its peers")
def benchmark(company: str = Query(..., examples=["TATA STEEL LIMITED"]),
              fy: str = Query(LATEST, pattern=r"^\d{4}-\d{2}$"),
              peers: Literal["top100", "all", "psu", "non_psu"] = "top100",
              peer_companies: str | None = Query(None, description="Comma-separated exact names; overrides `peers`")):
    d = _fy(fy)
    sub = _company(company)
    cname = str(sub.company.iloc[0])
    mine = d[d.company == cname]
    if mine.empty:
        raise HTTPException(404, f"{cname} reported no CSR projects in {fy}")
    by_co = d.groupby("company", observed=True).amount_cr.sum().sort_values(ascending=False)
    if peer_companies:
        names = [p.strip().upper() for p in peer_companies.split(",") if p.strip()]
        missing = [n for n in names if n not in by_co.index]
        if missing:
            raise HTTPException(404, f"Not found in {fy}: {missing}. Use /companies/search")
        group, label = names, f"{len(names)} named peers"
    elif peers == "top100":
        group, label = list(by_co.head(100).index), f"top 100 spenders in {fy}"
    elif peers == "psu":
        group, label = list(d[d.psu == "PSU"].company.unique()), f"all PSUs in {fy}"
    elif peers == "non_psu":
        group, label = list(d[d.psu == "Non-PSU"].company.unique()), f"all non-PSUs in {fy}"
    else:
        group, label = list(by_co.index), f"all companies in {fy}"
    group = [g for g in group if g != cname]
    peer = d[d.company.isin(group)]

    def mix(x, col):
        s = x.groupby(col, observed=True).amount_cr.sum()
        return s / s.sum() if s.sum() else s

    m_sec, p_sec = mix(mine, "sector"), mix(peer, "sector")
    secs = sorted(set(m_sec.index) | set(p_sec.index), key=lambda k: -(m_sec.get(k, 0) + p_sec.get(k, 0)))
    sector_cmp = [{"sector": s, "company_share": _r(m_sec.get(s, 0), 4), "peer_share": _r(p_sec.get(s, 0), 4),
                   "difference_pp": _r((m_sec.get(s, 0) - p_sec.get(s, 0)) * 100, 1)} for s in secs]
    over = max(sector_cmp, key=lambda r: r["difference_pp"])
    under = min(sector_cmp, key=lambda r: r["difference_pp"])
    m_st = mix(mine[~mine.state.isin(NON_GEO)], "state")
    total = float(mine.amount_cr.sum())
    peer_totals = by_co[by_co.index.isin(group)]
    return {
        "company": cname, "fy": fy, "peer_group": label, "peer_count": len(group),
        "company_total_cr": _r(total),
        "rank_among_all_companies": int((by_co > total).sum()) + 1,
        "peer_median_cr": _r(peer_totals.median()) if len(peer_totals) else None,
        "sector_comparison": sector_cmp,
        "most_overweight": {"sector": over["sector"], "pp": over["difference_pp"]},
        "most_underweight": {"sector": under["sector"], "pp": under["difference_pp"]},
        "company_sector_concentration_hhi": _r(float((m_sec ** 2).sum()), 3),
        "company_top_states": [{"state": k, "share": _r(v, 4)} for k, v in m_st.sort_values(ascending=False).head(5).items()],
        "not_location_specific_share": _r(float(mine[mine.state.isin(NON_GEO)].amount_cr.sum()) / total, 4) if total else None,
    }


# ------------------------------------------------------------------------------- unspent
@app.get("/unspent", tags=["Unspent CSR"], summary="Curated unspent CSR transfers (Section 135(6))")
def unspent(psu: Literal["PSU", "Non-PSU"] | None = None):
    u = UNSPENT if psu is None else UNSPENT[UNSPENT.psu == psu]
    rows = []
    for r in u.itertuples():
        rows.append({"company": r.company, "fy": r.fy, "sector": r.sector, "psu": r.psu,
                     "obligation_cr": r.obligation_cr, "spent_cr": r.spent_cr,
                     "unspent_transferred_cr": r.unspent_transferred_cr,
                     "unspent_share_of_obligation": _r(r.unspent_transferred_cr / r.obligation_cr, 3),
                     "transfer_date": r.transfer_date, "reason": r.reason,
                     "primary_source": r.primary_source, "source_url": r.report_url})
    rows.sort(key=lambda x: -x["unspent_share_of_obligation"])
    return {
        "count": len(rows),
        "total_unspent_cr": _r(sum(r["unspent_transferred_cr"] for r in rows)),
        "rule": ("Section 135(6): CSR money not spent on an ongoing project by year-end must be moved to an "
                 "Unspent CSR Account within 30 days and spent within 3 years; other unspent money goes to a "
                 "Schedule VII fund within 6 months."),
        "coverage_note": ("MCA publishes no bulk company-wise unspent data. These are individual company "
                          "disclosures, collected from annual reports via India CSR; check each against the "
                          "company's annual report before citing."),
        "items": rows,
    }


# ------------------------------------------------------------------------------- livelihood
def _kpis(opex_cr, trained, placed, seeking=None, inc_before=None, inc_after=None, csr_cr=None):
    out = {
        "placement_rate_of_trained": _r(placed / trained, 4) if trained else None,
        "placement_rate_of_job_seekers": _r(placed / seeking, 4) if seeking else None,
        "cost_per_trainee_inr": _r(opex_cr * 1e7 / trained, 0) if trained else None,
        "cost_per_placement_inr": _r(opex_cr * 1e7 / placed, 0) if placed else None,
    }
    if csr_cr is not None and placed:
        out["csr_cost_per_placement_inr"] = _r(csr_cr * 1e7 / placed, 0)
    if inc_before is not None and inc_after is not None:
        gain = inc_after - inc_before
        out["monthly_income_gain_inr"] = _r(gain, 0)
        out["income_change"] = _r(gain / inc_before, 4) if inc_before else None
        out["annual_income_gain_per_placed_inr"] = _r(gain * 12, 0)
        if placed and gain > 0:
            out["payback_months_on_cost_per_placement"] = _r(opex_cr * 1e7 / placed / gain, 1)
            out["first_year_income_gain_per_rupee_spent"] = _r(gain * 12 * placed / (opex_cr * 1e7), 2)
    return out


@app.get("/livelihood/case", tags=["Livelihood & skilling"],
         summary="Published case: SDI Bhubaneswar (IndianOil-led CSR), outcomes and costs")
def livelihood_case():
    i = CASE["inputs"]
    k = _kpis(i["opex_cr"], i["trained"], i["placed"], i["seeking_job"],
              i["income_before_monthly_inr"], i["income_after_monthly_inr"], i["csr_grant_cr"])
    partners = []
    for p in CASE["partners"]:
        partners.append({**p, "placement_rate_of_job_seekers": _r(p["placed"] / p["seeking_job"], 4),
                         "placement_rate_of_trained": _r(p["placed"] / p["trained"], 4)})
    ret = CASE["retention_working_alumni"]
    over_1y = (ret["1_2y"] + ret["2_3y"] + ret["gt_3y"]) / ret["n"]
    return {
        "programme": CASE["programme"], "funder": CASE["funder"], "location": CASE["location"], "year": CASE["year"],
        "inputs": i, "kpis": k, "partners": partners,
        "retention": {**ret, "share_employed_over_1_year": _r(over_1y, 3)},
        "reading_the_numbers": [
            f"The headline placement rate ({k['placement_rate_of_job_seekers']:.0%}) counts placements against "
            f"trainees who sought jobs; against everyone trained it is {k['placement_rate_of_trained']:.0%}, and "
            f"the alumni survey found {i['alumni_employed_share']:.0%} in salaried work.",
            f"Total cost per placement is Rs {k['cost_per_placement_inr']:,.0f}; the CSR grant alone covered "
            f"Rs {k['csr_cost_per_placement_inr']:,.0f} of it; course fees, other income and gap funding covered the rest.",
            f"At a Rs {k['monthly_income_gain_inr']:,.0f} monthly income gain, cost per placement is recovered "
            f"in about {k['payback_months_on_cost_per_placement']:.0f} months of the trainee's extra earnings.",
            "Cisco courses placed 5 of 23 job-seekers (22%), far below every other partner.",
        ],
        "source": CASE["source"],
    }


class Programme(BaseModel):
    name: str = Field("My skilling programme")
    total_cost_cr: float = Field(..., gt=0, description="Programme cost in INR crore", examples=[2.5])
    csr_contribution_cr: float | None = Field(None, ge=0, examples=[1.5])
    trained: int = Field(..., gt=0, examples=[400])
    placed: int = Field(..., ge=0, examples=[260])
    seeking_job: int | None = Field(None, gt=0, examples=[350])
    income_before_monthly_inr: float | None = Field(None, ge=0, examples=[6000])
    income_after_monthly_inr: float | None = Field(None, ge=0, examples=[14000])


@app.post("/livelihood/evaluate", tags=["Livelihood & skilling"],
          summary="Compute outcome KPIs for any programme and compare with the SDI case")
def livelihood_evaluate(p: Programme):
    if p.placed > p.trained:
        raise HTTPException(422, "placed cannot exceed trained")
    if p.seeking_job and p.placed > p.seeking_job:
        raise HTTPException(422, "placed cannot exceed seeking_job")
    mine = _kpis(p.total_cost_cr, p.trained, p.placed, p.seeking_job,
                 p.income_before_monthly_inr, p.income_after_monthly_inr, p.csr_contribution_cr)
    i = CASE["inputs"]
    ref = _kpis(i["opex_cr"], i["trained"], i["placed"], i["seeking_job"],
                i["income_before_monthly_inr"], i["income_after_monthly_inr"], i["csr_grant_cr"])
    cmp_ = {k: {"yours": v, "sdi_bhubaneswar": ref.get(k)} for k, v in mine.items() if v is not None}
    return {"programme": p.name, "kpis": mine, "vs_reference_case": cmp_,
            "reference": CASE["programme"] + ", " + CASE["year"]}


# ------------------------------------------------------------------------------- CSR + carbon co-funding
from dataclasses import asdict as _asdict  # noqa: E402

from cofunding import SOURCES as CF_SOURCES  # noqa: E402
from cofunding import Params as CFParams  # noqa: E402
from cofunding import run as cf_run  # noqa: E402
from cofunding import scenarios as cf_scenarios  # noqa: E402


class CoFunding(BaseModel):
    """Any field left out uses the default from GET /cofunding/defaults."""
    practice: Literal["awd", "agroforestry"] = "awd"
    hectares: float | None = Field(None, gt=0, examples=[2000])
    farmers: int | None = Field(None, gt=0, examples=[1500])
    years: int | None = Field(None, ge=1, le=30, examples=[10])
    price_usd: float | None = Field(None, ge=0, examples=[15])
    price_growth: float | None = Field(None, ge=-0.5, le=0.5)
    fx_inr_per_usd: float | None = Field(None, gt=0)
    farmer_share: float | None = Field(None, ge=0, le=1, examples=[0.6])
    first_issuance_year: int | None = Field(None, ge=1)
    buffer_share: float | None = Field(None, ge=0, le=1)
    credits_per_ha_override: float | None = Field(None, ge=0, description="Net t/ha/yr, e.g. from a measured baseline")
    baseline_ch4_kg_ha_day: float | None = Field(None, gt=0)
    season_days: int | None = Field(None, gt=0, le=200)
    seasons_per_year: int | None = Field(None, ge=1, le=3)
    adoption_rate: float | None = Field(None, ge=0, le=1)
    trees_per_ha: int | None = Field(None, gt=0, le=2500)
    tco2e_per_tree_yr: float | None = Field(None, ge=0)
    tree_survival: float | None = Field(None, ge=0, le=1)
    upfront_per_ha: float | None = Field(None, ge=0)
    annual_per_ha: float | None = Field(None, ge=0)
    project_development: float | None = Field(None, ge=0)
    validation: float | None = Field(None, ge=0)
    verification_per_event: float | None = Field(None, ge=0)
    csr_budget: float | None = Field(None, ge=0, description="INR; checks whether it covers the CSR need")


def _cf_params(body: CoFunding) -> CFParams:
    given = {k: v for k, v in body.model_dump().items() if v is not None}
    return CFParams(**given)


@app.get("/cofunding/defaults", tags=["CSR + carbon co-funding"],
         summary="Default assumptions for a practice, with sources")
def cofunding_defaults(practice: Literal["awd", "agroforestry"] = "awd"):
    p = CFParams(practice=practice).resolve()
    return {"practice": practice, "params": _asdict(p), "sources": CF_SOURCES,
            "unsourced_assumptions": ["price_growth", "fx_inr_per_usd", "first_issuance_year", "farmer_share",
                                      "season_days", "seasons_per_year", "adoption_rate", "trees_per_ha",
                                      "tree_survival", "years_to_full_sequestration", "buffer_share (agroforestry)",
                                      "upfront/annual costs (AWD; agroforestry fencing)", "project_development",
                                      "validation", "verification_per_event"]}


@app.post("/cofunding/model", tags=["CSR + carbon co-funding"],
          summary="Year-by-year CSR need, carbon revenue and farmer income for a farmer carbon project")
def cofunding_model(body: CoFunding):
    try:
        return cf_run(_cf_params(body))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.get("/cofunding/scenarios", tags=["CSR + carbon co-funding"],
         summary="Sensitivity to carbon price (and, for AWD, credit yield)")
def cofunding_scenarios(practice: Literal["awd", "agroforestry"] = "awd"):
    return cf_scenarios(practice)


from fastapi.responses import HTMLResponse  # noqa: E402

_CALC = (ROOT / "web" / "cofunding_calculator.html").read_text(encoding="utf-8")
_CALC_PAGE = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
              '<style>:root{color-scheme:light dark}body{margin:0;font:14px system-ui,sans-serif}'
              '[hidden]{display:none!important}</style></head><body>' + _CALC + '</body></html>')


_SKILL = (ROOT / "web" / "skilling.html").read_text(encoding="utf-8")
_SKILL_PAGE = _CALC_PAGE.replace(_CALC, _SKILL)


@app.get("/skilling", tags=["Livelihood & skilling"], response_class=HTMLResponse,
         summary="Interactive skilling outcomes page (opens in a browser)")
def skilling_page():
    return _SKILL_PAGE


@app.get("/calculator", tags=["CSR + carbon co-funding"], response_class=HTMLResponse,
         summary="Interactive co-funding calculator (opens in a browser)")
def calculator():
    return _CALC_PAGE


# ------------------------------------------------------------------------------- v2 insights
def _state_match(name: str) -> str:
    cats = [str(c) for c in DF.state.cat.categories] if hasattr(DF.state, "cat") else sorted(DF.state.astype(str).unique())
    for c in cats:
        if c.lower() == name.lower():
            return c
    hits = [c for c in cats if name.lower() in c.lower()]
    if len(hits) == 1:
        return hits[0]
    raise HTTPException(404, {"error": f"No state matching '{name}'", "did_you_mean": hits[:8]})


@app.get("/trends", tags=["Insights"], summary="Year-by-year spend for the top sectors or states",
         description="A year x category matrix, ready for a stacked or line chart. Categories outside the top N are "
                     "summed into 'Others'.")
def trends(by: Literal["sector", "state", "psu"] = "sector", top: int = Query(8, ge=1, le=30),
           psu: Literal["PSU", "Non-PSU"] | None = None):
    d = DF if psu is None else DF[DF.psu == psu]
    keep = list(d.groupby(by, observed=True).amount_cr.sum().sort_values(ascending=False).head(top).index.astype(str))
    piv = d.assign(k=d[by].astype(str).where(d[by].astype(str).isin(keep), "Others")) \
        .pivot_table(index="fy", columns="k", values="amount_cr", aggfunc="sum", observed=True).fillna(0)
    cols = keep + (["Others"] if "Others" in piv.columns else [])
    return {"by": by, "psu": psu or "all", "years": [str(y) for y in piv.index], "categories": cols,
            "series": [{"name": c, "amount_cr": [_r(v) for v in piv[c].tolist()]} for c in cols],
            "unit": "INR crore"}


@app.get("/states/{state}/profile", tags=["Insights"], summary="One state's CSR story in one call",
         description="Total and per-resident spend, trend, sector mix, largest funders (latest year) and PSU share. "
                     "Accepts partial names, e.g. `odisha`.")
def state_profile(state: str):
    st = _state_match(state)
    d = DF[DF.state == st]
    trend = d.groupby("fy", observed=True).amount_cr.sum()
    last = d[d.fy == LATEST]
    nat = DF[~DF.state.isin(NON_GEO)].groupby("state", observed=True).amount_cr.sum().sort_values(ascending=False)
    pop = POP.get(st.lower())
    tot = float(d.amount_cr.sum())
    return {"state": st, "total_cr_all_years": _r(tot),
            "rank_among_states": int(list(nat.index).index(st)) + 1 if st in nat.index else None,
            "inr_per_resident_all_years": _r(tot * 1e7 / pop, 1) if pop else None,
            "psu_share": _r(float(d[d.psu == "PSU"].amount_cr.sum()) / tot, 4) if tot else None,
            "trend": [{"fy": str(k), "amount_cr": _r(v)} for k, v in trend.items()],
            "sectors": _share(d.groupby("sector", observed=True).amount_cr.sum())[:10],
            "top_companies_latest": [{"company": c, "amount_cr": _r(v)} for c, v in
                                     last.groupby("company", observed=True).amount_cr.sum()
                                     .sort_values(ascending=False).head(10).items()],
            "latest_fy": LATEST, "population_2011": int(pop) if pop else None}


@app.get("/psu-vs-private", tags=["Insights"], summary="How PSU and private CSR differ",
         description="Spend, company count and average spend per company by year, plus each group's sector mix.")
def psu_vs_private(fy: str | None = FY):
    years = []
    for y in YEARS:
        g = DF[DF.fy == y]
        row = {"fy": y}
        for p in ("PSU", "Non-PSU"):
            x = g[g.psu == p]
            n = int(x.company.nunique())
            row[p] = {"amount_cr": _r(x.amount_cr.sum()), "companies": n,
                      "avg_per_company_cr": _r(x.amount_cr.sum() / n, 3) if n else None}
        years.append(row)
    d = _fy(fy)
    return {"years": years, "fy_for_mix": fy or "all",
            "sector_mix": {p: _share(d[d.psu == p].groupby("sector", observed=True).amount_cr.sum())
                           for p in ("PSU", "Non-PSU")}}


@app.get("/export/{view}.csv", tags=["Insights"], summary="Download sectors, states, top spenders or overview as CSV",
         description="`view` is one of overview, sectors, states, top. Takes the same filters as that endpoint.")
def export(view: Literal["overview", "sectors", "states", "top"], fy: str | None = FY,
           sector: str | None = None, state: str | None = None, psu: Literal["PSU", "Non-PSU"] | None = None,
           limit: int = Query(200, ge=1, le=5000)):
    if view == "overview":
        rows = overview()["years"]
    elif view == "sectors":
        rows = sectors(fy=fy, level="sector", psu=psu)["items"]
    elif view == "states":
        rows = states(fy=fy, sector=sector)["items"]
    else:
        d = _fy(fy or LATEST)
        if sector:
            d = d[d.sector == sector]
        if state:
            d = d[d.state.astype(str).str.lower() == state.lower()]
        if psu:
            d = d[d.psu == psu]
        s = d.groupby("company", observed=True).amount_cr.sum().sort_values(ascending=False).head(limit)
        rows = [{"rank": i + 1, "company": c, "amount_cr": _r(v), "fy": fy or LATEST} for i, (c, v) in enumerate(s.items())]
    return to_csv_response(rows, f"india-csr-{view}.csv")
