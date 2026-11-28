"""Run with:  python -m unittest discover -s tests -v"""
import sqlite3
import unittest
import urllib.error

from medicore import risk, services
from medicore.db import init_schema, QUERIES


def make_db():
    con = sqlite3.connect(":memory:")
    con.execute("PRAGMA foreign_keys = ON")
    init_schema(con)
    con.execute("INSERT INTO departments VALUES (1,'Cardiology',1)")
    con.execute("INSERT INTO doctors VALUES (1,'Dr. A',1,900,'09:00','17:00')")
    con.execute("INSERT INTO doctors VALUES (2,'Dr. B',1,800,'09:00','17:00')")
    con.executemany("INSERT INTO patients VALUES (?,?,?,?,?,?,?)",
                    [(1, "P One", "1990-01-01", "M", "9000000001", "Bengaluru", 1), (2, "P Two", "1985-05-05", "F", "9000000002", "Mysuru", 0)])
    con.execute("INSERT INTO diagnoses VALUES (1,'I10','Hypertension',1)")
    con.commit()
    return con


class TestBooking(unittest.TestCase):
    def setUp(self): self.con = make_db()

    def test_book_ok_and_audit(self):
        a = services.book(self.con, 1, 1, "2026-12-01", "10:00")
        self.assertEqual(services.appointment_history(self.con, a)[0][1:], ("(new)", "Booked"))

    def test_doctor_double_booking_blocked(self):
        services.book(self.con, 1, 1, "2026-12-01", "10:00")
        with self.assertRaisesRegex(services.BookingError, "doctor already"):
            services.book(self.con, 2, 1, "2026-12-01", "10:00")

    def test_patient_double_booking_blocked(self):
        services.book(self.con, 1, 1, "2026-12-01", "10:00")
        with self.assertRaisesRegex(services.BookingError, "patient already"):
            services.book(self.con, 1, 2, "2026-12-01", "10:00")

    def test_invalid_slot_blocked(self):
        for bad in ("10:15", "08:30", "17:00"):
            with self.assertRaisesRegex(services.BookingError, "Invalid slot"):
                services.book(self.con, 1, 1, "2026-12-01", bad)

    def test_leave_day_blocked(self):
        services.add_leave(self.con, 1, "2026-12-02")
        with self.assertRaisesRegex(services.BookingError, "leave"):
            services.book(self.con, 1, 1, "2026-12-02", "10:00")
        self.assertEqual(services.available_slots(self.con, 1, "2026-12-02"), [])

    def test_cancel_frees_slot(self):
        a = services.book(self.con, 1, 1, "2026-12-01", "10:00")
        services.cancel(self.con, a)
        self.assertIn("10:00", services.available_slots(self.con, 1, "2026-12-01"))
        services.book(self.con, 2, 1, "2026-12-01", "10:00")

    def test_reschedule_checks_rules(self):
        a = services.book(self.con, 1, 1, "2026-12-01", "10:00")
        services.book(self.con, 2, 1, "2026-12-01", "10:30")
        with self.assertRaises(services.BookingError):
            services.reschedule(self.con, a, "2026-12-01", "10:30")
        services.reschedule(self.con, a, "2026-12-01", "11:00")

    def test_closed_appointment_is_final(self):
        a = services.book(self.con, 1, 1, "2026-12-01", "10:00")
        services.cancel(self.con, a)
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE appointments SET status='Booked' WHERE appt_id=?", (a,))

    def test_available_slots_count(self):
        self.assertEqual(len(services.available_slots(self.con, 1, "2026-12-01")), 16)
        services.book(self.con, 1, 1, "2026-12-01", "09:00")
        self.assertEqual(len(services.available_slots(self.con, 1, "2026-12-01")), 15)

    def test_next_available_skips_weekend(self):
        d, _ = services.next_available(self.con, 1, "2026-12-05", 1)[0]   # Saturday
        self.assertEqual(d, "2026-12-07")                                 # Monday


class TestBilling(unittest.TestCase):
    def setUp(self):
        self.con = make_db()
        self.a = services.book(self.con, 1, 1, "2026-12-01", "10:00")

    def test_complete_creates_bill(self):
        services.complete(self.con, self.a, 20, 1, extras=250)
        self.assertEqual(self.con.execute("SELECT amount, pay_status FROM bills").fetchone(), (1150.0, "Pending"))

    def test_complete_requires_diagnosis(self):
        with self.assertRaises(services.BookingError):
            services.complete(self.con, self.a, 20, None)
        self.assertEqual(self.con.execute("SELECT status FROM appointments").fetchone()[0], "Booked")   # rolled back

    def test_cannot_bill_uncompleted(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("INSERT INTO bills (appt_id, amount, paid_amount, pay_status, bill_date) VALUES (?,500,0,'Pending','2026-12-01')", (self.a,))

    def test_payments(self):
        services.complete(self.con, self.a, 20, 1)
        services.record_payment(self.con, self.a, 400)
        self.assertEqual(self.con.execute("SELECT pay_status FROM bills").fetchone()[0], "Partial")
        services.record_payment(self.con, self.a, 500)
        self.assertEqual(self.con.execute("SELECT pay_status FROM bills").fetchone()[0], "Paid")
        with self.assertRaisesRegex(services.BookingError, "exceeds"):
            services.record_payment(self.con, self.a, 1)

    def test_mark_no_shows(self):
        self.assertEqual(services.mark_no_shows(self.con, "2026-12-31"), 1)
        self.assertEqual(self.con.execute("SELECT status FROM appointments").fetchone()[0], "No-Show")


class TestSeededDatabase(unittest.TestCase):
    """Builds a small seeded database and checks every named report runs and the risk model beats chance."""
    @classmethod
    def setUpClass(cls):
        import tempfile, os
        from medicore.seed import build
        from medicore.db import connect
        cls.path = os.path.join(tempfile.mkdtemp(), "t.db")
        build(cls.path, patients=800)
        cls.con = connect(cls.path)

    def test_all_queries_run(self):
        import pandas as pd
        for name, sql in QUERIES.items():
            self.assertGreater(len(pd.read_sql_query(sql, self.con)), 0, name)

    def test_no_double_bookings_in_data(self):
        n = self.con.execute("SELECT COUNT(*) FROM (SELECT 1 FROM appointments WHERE status<>'Cancelled' GROUP BY doctor_id, appt_date, slot_time HAVING COUNT(*)>1)").fetchone()[0]
        self.assertEqual(n, 0)

    def test_foreign_keys_clean(self):
        self.assertEqual(self.con.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_live_dashboard_api(self):
        import json, threading, urllib.request
        from http.server import ThreadingHTTPServer
        from medicore.web import make_handler
        srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.path))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        get = lambda u: json.load(urllib.request.urlopen(base + u))
        def post(u, body):
            req = urllib.request.Request(base + u, json.dumps(body).encode(), {"Content-Type": "application/json"})
            try:
                return json.load(urllib.request.urlopen(req))
            except urllib.error.HTTPError as e:
                return json.load(e)
        try:
            before = get("/api/snapshot")["upcoming_booked"]
            slot = get("/api/slots?doctor=3&date=2026-11-16")["slots"][0]
            r = post("/api/book", {"patient": 5, "doctor": 3, "date": "2026-11-16", "slot": slot})
            self.assertTrue(r["ok"])
            self.assertEqual(get("/api/snapshot")["upcoming_booked"], before + 1)
            dup = post("/api/book", {"patient": 6, "doctor": 3, "date": "2026-11-16", "slot": slot})
            self.assertFalse(dup["ok"]); self.assertIn("Double booking", dup["error"])
            self.assertTrue(post("/api/cancel", {"appt": r["appt_id"]})["ok"])
            self.assertEqual(get("/api/snapshot")["upcoming_booked"], before)
            self.assertIn(b"MediCore Live Dashboard", urllib.request.urlopen(base + "/").read())
        finally:
            srv.shutdown(); srv.server_close()

    def test_risk_model_beats_chance(self):
        self.assertGreater(risk.evaluate(self.con)["auc"], 0.5)


if __name__ == "__main__":
    unittest.main()
