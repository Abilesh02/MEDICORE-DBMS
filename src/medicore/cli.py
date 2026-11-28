"""Command line interface:  medicore <command> [options]   (or python -m medicore ...)"""
import argparse
import sys

import pandas as pd

from . import analytics, risk, services
from .db import DEFAULT_DB, QUERIES, connect, OUTPUT_DIR
from .seed import build

pd.set_option("display.width", 160); pd.set_option("display.max_columns", 30)
REPORTS = ["kpi_summary", "peak_hours", "doctor_utilisation", "no_show_rate", "no_show_by_weekday", "no_show_by_lead_time", "top_diagnoses",
           "revenue_by_dept", "monthly_revenue", "doctor_rank_in_dept", "wait_percentiles_by_dept", "slow_doctors", "repeat_no_show_patients",
           "age_group_analysis", "patient_retention", "visit_type_mix", "insured_vs_self_pay", "cancellation_rate_by_dept", "busiest_days",
           "top_patients_by_spend", "doctor_kpi", "audit_summary"]


def main(argv=None):
    p = argparse.ArgumentParser(prog="medicore", description="MediCore Hospital analytics")
    p.add_argument("--db", default=str(DEFAULT_DB), help="path to the SQLite database")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create the database and load synthetic data")
    r = sub.add_parser("report", help="print an analytics report"); r.add_argument("name", nargs="?", default="all", choices=["all"] + REPORTS)
    s = sub.add_parser("slots", help="show free slots for a doctor"); s.add_argument("doctor", type=int); s.add_argument("date")
    n = sub.add_parser("next", help="next free slots for a doctor"); n.add_argument("doctor", type=int); n.add_argument("from_date"); n.add_argument("-n", type=int, default=5)
    b = sub.add_parser("book", help="book an appointment"); [b.add_argument(a) for a in ("patient", "doctor", "date", "slot")]; b.add_argument("--follow-up", action="store_true")
    rs = sub.add_parser("reschedule", help="move a booked appointment"); [rs.add_argument(a) for a in ("appt", "date", "slot")]
    c = sub.add_parser("cancel", help="cancel a booked appointment"); c.add_argument("appt")
    co = sub.add_parser("complete", help="complete a visit and raise the bill"); [co.add_argument(a) for a in ("appt", "wait", "diag")]; co.add_argument("--extras", type=float, default=0)
    pay = sub.add_parser("pay", help="record a payment"); pay.add_argument("appt"); pay.add_argument("amount", type=float)
    sc = sub.add_parser("schedule", help="a doctor's day"); sc.add_argument("doctor", type=int); sc.add_argument("date")
    h = sub.add_parser("history", help="status history of an appointment"); h.add_argument("appt", type=int)
    lv = sub.add_parser("leave", help="record a doctor leave day"); lv.add_argument("doctor", type=int); lv.add_argument("date")
    sub.add_parser("risk", help="no-show risk of upcoming bookings + model back-test")
    sub.add_parser("forecast", help="forecast vs booked load")
    sub.add_parser("charts", help="draw all charts to docs/images")
    sub.add_parser("dashboard", help="build output/dashboard.html")
    sv = sub.add_parser("serve", help="start the live web dashboard"); sv.add_argument("--host", default="127.0.0.1"); sv.add_argument("--port", type=int, default=8000)
    sm = sub.add_parser("simulate", help="generate live bookings/cancellations for the dashboard"); sm.add_argument("--interval", type=float, default=2.0); sm.add_argument("--count", type=int, default=0, help="0 = run until Ctrl+C")
    for name in ("mongo-load", "mongo-report"):
        m = sub.add_parser(name); m.add_argument("--uri", default="mongodb://localhost:27017"); m.add_argument("--dbname", default="medicore")
    a = p.parse_args(argv)

    if a.cmd == "init":
        print("Database built:", build(a.db)); return 0
    if a.cmd == "serve":
        from . import web; web.serve(a.db, a.host, a.port); return 0
    if a.cmd == "simulate":
        from . import web; web.simulate(a.db, a.interval, a.count); return 0
    con = connect(a.db)
    try:
        if a.cmd == "report":
            for name in (REPORTS if a.name == "all" else [a.name]):
                print(f"\n== {name} ==\n{analytics.q(con, name).to_string(index=False)}")
        elif a.cmd == "slots":
            print(services.available_slots(con, a.doctor, a.date) or "No free slots (fully booked or on leave)")
        elif a.cmd == "next":
            for d, t in services.next_available(con, a.doctor, a.from_date, a.n): print(d, t)
        elif a.cmd == "book":
            print("Booked appointment", services.book(con, int(a.patient), int(a.doctor), a.date, a.slot, "Follow-up" if a.follow_up else "New"))
        elif a.cmd == "reschedule":
            services.reschedule(con, int(a.appt), a.date, a.slot); print("Rescheduled")
        elif a.cmd == "cancel":
            services.cancel(con, int(a.appt)); print("Cancelled")
        elif a.cmd == "complete":
            services.complete(con, int(a.appt), int(a.wait), int(a.diag), a.extras); print("Completed and billed")
        elif a.cmd == "pay":
            services.record_payment(con, int(a.appt), a.amount); print("Payment recorded")
        elif a.cmd == "schedule":
            for row in services.day_schedule(con, a.doctor, a.date): print(*row, sep="  ")
        elif a.cmd == "history":
            for row in services.appointment_history(con, a.appt): print(*row, sep="  ")
        elif a.cmd == "leave":
            services.add_leave(con, a.doctor, a.date); print("Leave recorded")
        elif a.cmd == "risk":
            print("Back-test:", risk.evaluate(con)); print(risk.upcoming_risk(con).to_string(index=False))
        elif a.cmd == "forecast":
            print(risk.forecast_vs_booked(con).to_string(index=False))
        elif a.cmd == "charts":
            for k, v in analytics.make_charts(con).items(): print(k, "->", v)
        elif a.cmd == "dashboard":
            print("Wrote", analytics.build_dashboard(con))
        elif a.cmd in ("mongo-load", "mongo-report"):
            from . import mongo_tools
            db = mongo_tools.get_db(a.uri, a.dbname)
            if a.cmd == "mongo-load":
                print(mongo_tools.load(con, db))
            else:
                mongo_tools.report(db)
    except services.BookingError as e:
        print("Rejected:", e); return 1
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
