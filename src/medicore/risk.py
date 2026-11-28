"""No-show risk scoring and load forecasting (pure pandas/numpy, no ML library needed)."""
import numpy as np
import pandas as pd

HIST_SQL = ("SELECT appt_id, appt_date, patient_id, patient, doctor, dept_name, slot_time, status, lead_days "
            "FROM v_appointment_details WHERE status IN ('Completed','No-Show')")
BOOKED_SQL = ("SELECT appt_id, appt_date, patient_id, patient, doctor, dept_name, slot_time, status, lead_days "
              "FROM v_appointment_details WHERE status = 'Booked'")


def _logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def _prep(df):
    df = df.copy()
    df["dow"] = pd.to_datetime(df["appt_date"]).dt.dayofweek
    df["lead_b"] = pd.cut(df["lead_days"], [-1, 1, 7, 14, 10_000], labels=False)
    return df


class RiskModel:
    """Naive-Bayes-style score: start from the overall no-show rate and add the log-odds shift of
    patient history (smoothed), weekday, booking lead time and department."""

    def __init__(self, k=5):
        self.k = k

    def fit(self, hist):
        h = _prep(hist)
        h["y"] = (h["status"] == "No-Show").astype(int)
        self.p = h["y"].mean()
        self.pat = h.groupby("patient_id")["y"].agg(["sum", "count"])
        self.dow = h.groupby("dow")["y"].mean()
        self.lead = h.groupby("lead_b")["y"].mean()
        self.dept = h.groupby("dept_name")["y"].mean()
        return self

    def score(self, df):
        d = _prep(df)
        base = _logit(self.p)
        pat = d["patient_id"].map(lambda i: (self.pat.loc[i, "sum"] + self.k * self.p) / (self.pat.loc[i, "count"] + self.k)
                                  if i in self.pat.index else self.p)
        s = base + sum(_logit(c) - base for c in (
            pat, d["dow"].map(self.dow).astype(float).fillna(self.p),
            d["lead_b"].map(self.lead).astype(float).fillna(self.p), d["dept_name"].map(self.dept).fillna(self.p)))
        return 1 / (1 + np.exp(-s))


def _auc(y, score):
    r = pd.Series(score).rank().to_numpy()
    n1 = int(y.sum()); n0 = len(y) - n1
    return (r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0)


def evaluate(con, split="2026-10-05"):
    """Train on visits before `split`, test on visits after. Returns AUC and top-decile lift."""
    h = pd.read_sql_query(HIST_SQL, con)
    train, test = h[h["appt_date"] < split], h[h["appt_date"] >= split].copy()
    m = RiskModel().fit(train)
    test["risk"] = m.score(test)
    y = (test["status"] == "No-Show").astype(int).to_numpy()
    top = test.nlargest(max(1, len(test) // 10), "risk")
    return {"train_visits": len(train), "test_visits": len(test), "auc": round(float(_auc(y, test["risk"].to_numpy())), 3),
            "base_rate_pct": round(float(100 * y.mean()), 1), "top_decile_rate_pct": round(float(100 * (top["status"] == "No-Show").mean()), 1)}


def upcoming_risk(con, top=15):
    h = pd.read_sql_query(HIST_SQL, con)
    b = pd.read_sql_query(BOOKED_SQL, con)
    if b.empty:
        return b
    b["risk_pct"] = (RiskModel().fit(h).score(b) * 100).round(1)
    return b.sort_values("risk_pct", ascending=False).head(top)[
        ["appt_id", "appt_date", "slot_time", "patient", "doctor", "dept_name", "lead_days", "risk_pct"]]


def forecast_vs_booked(con, weeks=4):
    """Forecast = same-weekday average of the last `weeks` weeks. Compared with bookings made so far."""
    h = pd.read_sql_query("SELECT appt_date, COUNT(*) n FROM appointments WHERE status IN ('Completed','No-Show') GROUP BY appt_date", con)
    h["dow"] = pd.to_datetime(h["appt_date"]).dt.dayofweek
    recent = h[h["appt_date"] >= (pd.to_datetime(h["appt_date"]).max() - pd.Timedelta(weeks=weeks)).strftime("%Y-%m-%d")]
    avg = recent.groupby("dow")["n"].mean()
    b = pd.read_sql_query("SELECT appt_date, COUNT(*) booked FROM appointments WHERE status='Booked' GROUP BY appt_date ORDER BY appt_date", con)
    b["weekday"] = pd.to_datetime(b["appt_date"]).dt.strftime("%a")
    b["forecast"] = pd.to_datetime(b["appt_date"]).dt.dayofweek.map(avg).round(0)
    b["booked_pct_of_forecast"] = (100 * b["booked"] / b["forecast"]).round(0)
    return b
