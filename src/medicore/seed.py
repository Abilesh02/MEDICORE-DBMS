"""Builds medicore.db and loads reproducible synthetic data (no real patient data is used)."""
import datetime as dt
import random
from pathlib import Path

from .db import DEFAULT_DB, connect, init_schema

DEPTS = ["Cardiology", "Orthopaedics", "Paediatrics", "General Medicine", "Dermatology", "ENT", "Gynaecology", "Neurology"]
FEES = {1: 900, 2: 800, 3: 600, 4: 500, 5: 700, 6: 650, 7: 800, 8: 1000}
DIAG = {1: [("I10", "Hypertension"), ("I20", "Angina"), ("I48", "Atrial fibrillation")],
        2: [("M54", "Back pain"), ("M17", "Knee osteoarthritis"), ("S52", "Forearm fracture")],
        3: [("J06", "Upper respiratory infection"), ("A09", "Gastroenteritis"), ("J45", "Asthma")],
        4: [("E11", "Type 2 diabetes"), ("J11", "Influenza"), ("R50", "Fever")],
        5: [("L20", "Atopic dermatitis"), ("L70", "Acne"), ("B35", "Tinea")],
        6: [("J32", "Chronic sinusitis"), ("H66", "Otitis media"), ("J35", "Tonsillitis")],
        7: [("N92", "Menstrual disorder"), ("O09", "Antenatal care"), ("N76", "Vaginitis")],
        8: [("G43", "Migraine"), ("G40", "Epilepsy"), ("G44", "Tension headache")]}
FIRST = ["Aarav", "Vivaan", "Ananya", "Diya", "Rohan", "Isha", "Kabir", "Meera", "Arjun", "Sneha", "Nikhil", "Priya", "Rahul", "Kavya",
         "Sanjay", "Lakshmi", "Imran", "Fatima", "Suresh", "Divya"]
LAST = ["Sharma", "Reddy", "Iyer", "Nair", "Gupta", "Khan", "Patel", "Rao", "Menon", "Das", "Joshi", "Kulkarni"]
CITIES = ["Bengaluru", "Mysuru", "Mangaluru", "Hubballi", "Tumakuru"]
MEDS = ["Paracetamol", "Amoxicillin", "Metformin", "Amlodipine", "Cetirizine", "Ibuprofen", "Pantoprazole", "Salbutamol"]
SLOTS = [f"{h:02d}:{m}" for h in range(9, 17) for m in ("00", "30")]
HOUR_W = {9: .55, 10: .9, 11: .95, 12: .6, 13: .35, 14: .6, 15: .7, 16: .5}
HIST_START, HIST_END = dt.date(2026, 8, 3), dt.date(2026, 10, 30)     # 13 weeks of history
FUT_START, FUT_END = dt.date(2026, 11, 2), dt.date(2026, 11, 13)      # upcoming (Booked) fortnight


def weekdays(a, b):
    return [a + dt.timedelta(days=n) for n in range((b - a).days + 1) if (a + dt.timedelta(days=n)).weekday() < 5]


def build(db_path=DEFAULT_DB, seed=42, patients=1500):
    random.seed(seed)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(db_path).exists():
        Path(db_path).unlink()
    con = connect(db_path)
    init_schema(con)

    con.executemany("INSERT INTO departments VALUES (?,?,?)", [(i + 1, n, 1 + i % 4) for i, n in enumerate(DEPTS)])
    diag_rows, did = [], 1
    for d, lst in DIAG.items():
        for code, desc in lst:
            diag_rows.append((did, code, desc, d)); did += 1
    con.executemany("INSERT INTO diagnoses VALUES (?,?,?,?)", diag_rows)

    names, doctors, i = set(), [], 1
    for d in range(1, 9):
        for k in range(2):
            while True:
                nm = f"Dr. {random.choice(FIRST)} {random.choice(LAST)}"
                if nm not in names:
                    names.add(nm); break
            doctors.append((i, nm, d, FEES[d] + k * 100, "09:00", "17:00")); i += 1
    con.executemany("INSERT INTO doctors VALUES (?,?,?,?,?,?)", doctors)

    pats = [(p, f"{random.choice(FIRST)} {random.choice(LAST)}",
             (dt.date(2026, 1, 1) - dt.timedelta(days=random.randint(200, 30000))).isoformat(),
             random.choice("MMFFO"), str(9000000000 + p * 7919), random.choice(CITIES), int(random.random() < .7))
            for p in range(1, patients + 1)]
    con.executemany("INSERT INTO patients VALUES (?,?,?,?,?,?,?)", pats)

    hist, fut = weekdays(HIST_START, HIST_END), weekdays(FUT_START, FUT_END)
    leaves = {d[0]: set(random.sample(hist, 2)) | set(random.sample(fut, 1)) for d in doctors}
    con.executemany("INSERT INTO doctor_leaves (doctor_id, leave_date, reason) VALUES (?,?,?)",
                    [(doc, day.isoformat(), "Leave") for doc, ds in leaves.items() for day in sorted(ds)])

    frail = set(random.sample(range(1, patients + 1), patients // 10))   # habitual no-showers
    pop = {d[0]: random.uniform(.55, 1.0) for d in doctors}
    used, appts, bills, rx = set(), [], [], []
    aid = bid = pid = 1
    for day in hist + fut:
        is_hist = day <= HIST_END
        trend = 1 + (day - HIST_START).days / 180
        for doc in doctors:
            if day in leaves[doc[0]]:
                continue
            for s in SLOTS:
                h = int(s[:2])
                if random.random() > HOUR_W[h] * pop[doc[0]] * (1 if is_hist else .55):
                    continue
                pat = random.randint(1, patients)
                if (pat, day, s) in used:
                    continue
                used.add((pat, day, s))
                lead = min(30, int(random.expovariate(1 / 6)))
                booked_at = f"{(day - dt.timedelta(days=lead)).isoformat()} {random.randint(8, 20):02d}:{random.randint(0, 59):02d}:00"
                vtype = "New" if random.random() < .6 else "Follow-up"
                status, wait, dg = "Booked", None, None
                if is_hist:
                    ns = .06 + (.05 if day.weekday() in (0, 4) else 0) + lead * .004 + (.14 if pat in frail else 0)
                    r = random.random()
                    status = "No-Show" if r < ns else "Cancelled" if r < ns + .08 else "Completed"
                    if status == "Completed":
                        wait = max(0, int(random.gauss(8 + (h - 9) * 3 + doc[2] * 1.5, 6) * trend))
                        dg = random.choice([x for x in diag_rows if x[3] == doc[2]])[0]
                appts.append((aid, pat, doc[0], day.isoformat(), s, status, vtype, booked_at, wait, dg))
                if status == "Completed":
                    amt = doc[3] + random.choice([0, 0, 250, 500, 1200])
                    insured = pats[pat - 1][6]
                    paid = random.choice([amt, amt, amt, amt, amt / 2, 0] if insured else [amt, amt, amt / 2, 0, 0])
                    ps = "Paid" if paid == amt else "Partial" if paid else "Pending"
                    bills.append((bid, aid, amt, paid, ps, day.isoformat())); bid += 1
                    if random.random() < .7:
                        rx.append((pid, aid, random.choice(MEDS), random.choice(["1-0-1", "0-0-1", "1-1-1"]), random.choice([3, 5, 7, 14]))); pid += 1
                aid += 1
    con.executemany("INSERT INTO appointments (appt_id,patient_id,doctor_id,appt_date,slot_time,status,visit_type,booked_at,wait_minutes,diag_id) VALUES (?,?,?,?,?,?,?,?,?,?)", appts)
    con.executemany("INSERT INTO bills VALUES (?,?,?,?,?,?)", bills)
    con.executemany("INSERT INTO prescriptions VALUES (?,?,?,?,?)", rx)
    con.commit()
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in
              ["departments", "doctors", "doctor_leaves", "patients", "diagnoses", "appointments", "prescriptions", "bills", "appointment_audit"]}
    con.close()
    return counts
