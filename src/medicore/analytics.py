"""Runs the named SQL reports, draws charts and builds the HTML dashboard."""
import base64
import html
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from . import risk
from .db import IMAGES_DIR, OUTPUT_DIR, QUERIES

TEAL, MINT, AMBER, RED, SOFT, INK = "#028090", "#02C39A", "#F4A340", "#D1495B", "#9CC9CE", "#0E2F3A"
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False, "axes.titleweight": "bold", "axes.titlesize": 12})


def q(con, name, **kw):
    """Run a named query from sql/analytics.sql and return a DataFrame."""
    return pd.read_sql_query(QUERIES[name], con, **kw)


def _save(fig, outdir, name):
    path = Path(outdir) / name
    fig.tight_layout(); fig.savefig(path, dpi=140); plt.close(fig)
    return path


def make_charts(con, outdir=IMAGES_DIR):
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True)
    out = {}

    load = q(con, "load_by_dept_hour").pivot(index="dept_name", columns="hour", values="appointments").fillna(0)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    im = ax.imshow(load.values, cmap="YlGnBu", aspect="auto")
    ax.set_xticks(range(len(load.columns)), [f"{h}:00" for h in load.columns]); ax.set_yticks(range(len(load.index)), load.index)
    for (y, x), v in pd.DataFrame(load.values).stack().items():
        ax.text(x, y, int(v), ha="center", va="center", fontsize=7, color="white" if v > load.values.max() * .55 else INK)
    ax.set_title("Department load by hour of day"); fig.colorbar(im, label="appointments")
    out["load_heatmap"] = _save(fig, outdir, "01_dept_load_heatmap.png")

    ma = q(con, "daily_load_ma"); ma["appt_date"] = pd.to_datetime(ma["appt_date"])
    fig, ax = plt.subplots(figsize=(8, 3.8))
    ax.bar(ma["appt_date"], ma["n"], color=SOFT, width=.8, label="daily appointments")
    ax.plot(ma["appt_date"], ma["ma_5day"], color=TEAL, lw=2.5, label="5-day moving average")
    ax.set_title("Daily patient load"); ax.legend(frameon=False); fig.autofmt_xdate()
    out["daily_load"] = _save(fig, outdir, "02_daily_load.png")

    w = q(con, "weekly_wait"); w["week_start"] = pd.to_datetime(w["week_start"])
    ov = q(con, "weekly_wait_overall"); ov["week_start"] = pd.to_datetime(ov["week_start"])
    fig, ax = plt.subplots(figsize=(8, 4))
    for _, g in w.groupby("dept_name"):
        ax.plot(g["week_start"], g["avg_wait"], lw=1, alpha=.45, color=SOFT)
    ax.plot(ov["week_start"], ov["avg_wait"], color=TEAL, lw=3, marker="o", label="hospital average")
    ax.set_title("Average waiting time per week (minutes)"); ax.set_ylabel("minutes"); ax.legend(frameon=False); fig.autofmt_xdate()
    out["waiting_trend"] = _save(fig, outdir, "03_waiting_time_trend.png")

    wd, ld, dn = q(con, "no_show_by_weekday"), q(con, "no_show_by_lead_time"), q(con, "no_show_rate")
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.8))
    axes[0].bar(wd["weekday"], wd["no_show_pct"], color=[RED if v > 14 else SOFT for v in wd["no_show_pct"]]); axes[0].set_title("No-show % by weekday")
    axes[1].bar(ld["lead_bucket"], ld["no_show_pct"], color=[RED if v == ld["no_show_pct"].max() else SOFT for v in ld["no_show_pct"]]); axes[1].set_title("No-show % by booking lead time")
    axes[1].tick_params(axis="x", labelsize=8)
    d2 = dn.sort_values("no_show_pct"); axes[2].barh(d2["dept_name"], d2["no_show_pct"], color=SOFT); axes[2].set_title("No-show % by department")
    for ax in axes:
        for p in ax.patches:
            v = p.get_width() if ax is axes[2] else p.get_height()
            ax.annotate(f"{v:.1f}", (p.get_x() + (p.get_width() if ax is axes[2] else p.get_width() / 2), p.get_y() + (p.get_height() / 2 if ax is axes[2] else p.get_height())),
                        ha="left" if ax is axes[2] else "center", va="center" if ax is axes[2] else "bottom", fontsize=8, xytext=(2, 0) if ax is axes[2] else (0, 2), textcoords="offset points")
    out["no_show"] = _save(fig, outdir, "04_no_show_analysis.png")

    ut = q(con, "doctor_utilisation").sort_values("utilisation_pct")
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.barh(ut["doctor"] + " (" + ut["dept_name"] + ")", ut["utilisation_pct"], color=TEAL)
    ax.set_title("Doctor utilisation (% of available slots filled)"); ax.set_xlabel("%")
    out["utilisation"] = _save(fig, outdir, "05_doctor_utilisation.png")

    rv = q(con, "monthly_revenue")
    fig, ax = plt.subplots(figsize=(6.5, 3.8)); x = range(len(rv))
    ax.bar([i - .2 for i in x], rv["billed"] / 1e5, .4, color=TEAL, label="billed"); ax.bar([i + .2 for i in x], rv["collected"] / 1e5, .4, color=AMBER, label="collected")
    ax.set_xticks(list(x), rv["month"]); ax.set_ylabel("₹ lakh"); ax.set_ylim(0, 33); ax.set_title("Monthly revenue"); ax.legend(frameon=False, ncol=2, loc="upper left")
    out["revenue"] = _save(fig, outdir, "06_monthly_revenue.png")

    fc = risk.forecast_vs_booked(con)
    fig, ax = plt.subplots(figsize=(8, 3.8)); lab = fc["appt_date"].str[5:] + " " + fc["weekday"]
    ax.bar(lab, fc["forecast"], color=SOFT, label="forecast (same-weekday average)"); ax.bar(lab, fc["booked"], color=TEAL, width=.5, label="booked so far")
    ax.set_ylim(0, 150); ax.set_title("Upcoming load: forecast vs bookings so far"); ax.legend(frameon=False, loc="upper left", ncol=2); plt.setp(ax.get_xticklabels(), rotation=45, ha="right")
    out["forecast"] = _save(fig, outdir, "07_forecast_vs_booked.png")

    dg = q(con, "top_diagnoses").sort_values("cases")
    fig, ax = plt.subplots(figsize=(7, 4)); ax.barh(dg["description"], dg["cases"], color=MINT); ax.set_title("Top 10 diagnoses")
    out["diagnoses"] = _save(fig, outdir, "08_top_diagnoses.png")
    return out


def _table(df):
    return df.to_html(index=False, border=0, classes="t", escape=True)


def build_dashboard(con, path=OUTPUT_DIR / "dashboard.html", charts=None):
    charts = charts or make_charts(con)
    k = q(con, "kpi_summary").iloc[0]
    rv = q(con, "revenue_by_dept")
    billed, coll = rv["billed"].sum(), rv["collected"].sum()
    ev = risk.evaluate(con)
    cards = [("Appointments", f"{int(k.total_appts):,}"), ("No-show rate", f"{k.no_show_pct}%"), ("Cancel rate", f"{k.cancel_pct}%"),
             ("Avg wait", f"{k.avg_wait} min"), ("Billed", f"₹{billed / 1e5:.1f} lakh"), ("Collected", f"{100 * coll / billed:.0f}%")]
    img = lambda key: f'<img src="data:image/png;base64,{base64.b64encode(Path(charts[key]).read_bytes()).decode()}" alt="{key}">'
    risky = risk.upcoming_risk(con, 10)
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>MediCore Dashboard</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{{--bg:#f4f8f8;--card:#fff;--ink:#0e2f3a;--mute:#5b7c99;--teal:#028090}}
@media (prefers-color-scheme: dark){{:root{{--bg:#0b1d23;--card:#12303a;--ink:#eaf4f4;--mute:#9cc9ce;--teal:#02c39a}}}}
body{{margin:0;font-family:Calibri,Segoe UI,Arial,sans-serif;background:var(--bg);color:var(--ink)}}
header{{background:#0e2f3a;color:#fff;padding:28px 40px}} header h1{{margin:0;font-family:Cambria,Georgia,serif}} header p{{margin:6px 0 0;color:#9cc9ce}}
main{{max-width:1180px;margin:auto;padding:24px}} .kpis{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:14px}}
.kpi,.card{{background:var(--card);border-radius:12px;padding:16px;box-shadow:0 1px 3px rgba(0,0,0,.12)}} .kpi b{{display:block;font-size:26px;color:var(--teal);font-family:Cambria,Georgia,serif}}
.kpi span{{color:var(--mute);font-size:13px}} .grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:16px;margin-top:16px}}
img{{max-width:100%;border-radius:8px;background:#fff}} h2{{font-family:Cambria,Georgia,serif;margin:28px 0 4px}} .t{{border-collapse:collapse;width:100%;font-size:13px}}
.t th{{text-align:left;color:var(--mute);border-bottom:1px solid var(--mute);padding:6px}} .t td{{padding:6px;border-bottom:1px solid rgba(128,128,128,.2)}} .wide{{grid-column:1/-1}}
</style></head><body><header><h1>MediCore Hospital Dashboard</h1><p>Synthetic data, 13 weeks of history + 2 weeks of upcoming bookings</p></header><main>
<div class="kpis">{''.join(f'<div class="kpi"><b>{v}</b><span>{html.escape(t)}</span></div>' for t, v in cards)}</div>
<h2>Load and waiting</h2><div class="grid"><div class="card">{img('load_heatmap')}</div><div class="card">{img('daily_load')}</div><div class="card">{img('waiting_trend')}</div><div class="card">{img('utilisation')}</div></div>
<h2>No-shows</h2><div class="grid"><div class="card wide">{img('no_show')}</div></div>
<h2>Revenue and diagnoses</h2><div class="grid"><div class="card">{img('revenue')}</div><div class="card">{img('diagnoses')}</div></div>
<h2>Forecast and no-show risk</h2><div class="grid"><div class="card">{img('forecast')}</div>
<div class="card"><b>Risk model back-test</b><p>Trained on visits before 5 Oct, tested on the rest: AUC <b>{ev['auc']}</b>. The top-risk 10% of visits had a {ev['top_decile_rate_pct']}% no-show rate against a {ev['base_rate_pct']}% base rate.</p>
<b>Highest-risk upcoming bookings</b>{_table(risky)}</div></div>
<h2>Doctor scorecard</h2><div class="card">{_table(q(con, 'doctor_kpi'))}</div></main></body></html>"""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(page, encoding="utf-8")
    return Path(path)
