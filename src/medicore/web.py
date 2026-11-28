"""Live dashboard: a small web server (Python standard library only) that reads the database on every request.
The page polls /api/snapshot every few seconds, so bookings made from the page, the CLI or `medicore simulate`
show up in the charts almost immediately."""
import json
import random
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pandas as pd

from . import risk, services
from .db import QUERIES, connect

STATIC = Path(__file__).parent / "static"
ACTIVITY_SQL = """
SELECT au.audit_id, au.changed_at, COALESCE(au.old_status, '(new)') AS old_status, au.new_status,
       a.appt_id, a.status AS current_status, p.full_name AS patient, d.full_name AS doctor, a.appt_date, a.slot_time
FROM appointment_audit au
JOIN appointments a ON a.appt_id = au.appt_id
JOIN patients p ON p.patient_id = a.patient_id
JOIN doctors d ON d.doctor_id = a.doctor_id
ORDER BY au.audit_id DESC LIMIT 12"""


def _rows(con, sql):
    return json.loads(pd.read_sql_query(sql, con).to_json(orient="records"))


def snapshot(db_path):
    """Everything the page needs, in one JSON-able dict (computed fresh from the database)."""
    con = connect(db_path)
    try:
        q = lambda name: _rows(con, QUERIES[name])
        fc = risk.forecast_vs_booked(con)
        rk = risk.upcoming_risk(con, 8)
        return {
            "server_time": time.strftime("%H:%M:%S"),
            "kpis": q("kpi_summary")[0],
            "upcoming_booked": con.execute("SELECT COUNT(*) FROM appointments WHERE status='Booked'").fetchone()[0],
            "peak": q("peak_hours"), "weekday": q("no_show_by_weekday"), "lead": q("no_show_by_lead_time"),
            "wait": q("weekly_wait_overall"), "util": q("doctor_utilisation"),
            "forecast": json.loads(fc.to_json(orient="records")),
            "risk": json.loads(rk.to_json(orient="records")),
            "activity": _rows(con, ACTIVITY_SQL),
            "doctors": _rows(con, "SELECT d.doctor_id, d.full_name, dp.dept_name FROM doctors d JOIN departments dp ON dp.dept_id=d.dept_id ORDER BY dp.dept_name, d.full_name"),
        }
    finally:
        con.close()


def make_handler(db_path):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):          # keep the terminal quiet
            pass

        def _send(self, body, ctype="application/json", code=200):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith("text") or ctype == "application/json" else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urlparse(self.path)
            if u.path in ("/", "/index.html"):
                return self._send((STATIC / "index.html").read_bytes(), "text/html")
            if u.path == "/static/chart.umd.js":
                return self._send((STATIC / "chart.umd.js").read_bytes(), "application/javascript")
            if u.path == "/api/snapshot":
                return self._send(json.dumps(snapshot(db_path)))
            if u.path == "/api/slots":
                a = parse_qs(u.query)
                try:
                    con = connect(db_path)
                    try:
                        slots = services.available_slots(con, int(a["doctor"][0]), a["date"][0])
                    finally:
                        con.close()
                    return self._send(json.dumps({"slots": slots}))
                except (KeyError, ValueError):
                    return self._send(json.dumps({"slots": [], "error": "doctor and date are required"}), code=400)
            self._send(json.dumps({"error": "not found"}), code=404)

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length", 0))
                body = json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return self._send(json.dumps({"ok": False, "error": "invalid JSON"}), code=400)
            con = connect(db_path)
            try:
                if self.path == "/api/book":
                    aid = services.book(con, int(body["patient"]), int(body["doctor"]), body["date"], body["slot"], body.get("visit_type", "New"))
                    return self._send(json.dumps({"ok": True, "appt_id": aid}))
                if self.path == "/api/cancel":
                    services.cancel(con, int(body["appt"]))
                    return self._send(json.dumps({"ok": True}))
                self._send(json.dumps({"ok": False, "error": "not found"}), code=404)
            except services.BookingError as e:
                self._send(json.dumps({"ok": False, "error": str(e)}), code=409)
            except (KeyError, ValueError, TypeError):
                self._send(json.dumps({"ok": False, "error": "missing or invalid fields"}), code=400)
            finally:
                con.close()
    return Handler


def serve(db_path, host="127.0.0.1", port=8000):
    server = ThreadingHTTPServer((host, port), make_handler(db_path))
    print(f"MediCore live dashboard: http://{host}:{port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()


def simulate(db_path, interval=2.0, count=0, patients=1500, seed=None):
    """Generate live traffic: books random free slots on upcoming days and sometimes cancels a booking."""
    rnd = random.Random(seed)
    con = connect(db_path)
    days = [r[0] for r in con.execute("SELECT DISTINCT appt_date FROM appointments WHERE status='Booked' ORDER BY appt_date")]
    doctors = [r[0] for r in con.execute("SELECT doctor_id FROM doctors")]
    done = 0
    print(f"Simulating traffic every {interval}s (Ctrl+C to stop)")
    try:
        while count == 0 or done < count:
            if rnd.random() < .25:
                row = con.execute("SELECT appt_id FROM appointments WHERE status='Booked' ORDER BY RANDOM() LIMIT 1").fetchone()
                if row:
                    try:
                        services.cancel(con, row[0]); print(f"cancelled appointment {row[0]}")
                    except services.BookingError:
                        pass
            else:
                doc, day = rnd.choice(doctors), rnd.choice(days)
                slots = services.available_slots(con, doc, day)
                if slots:
                    slot = rnd.choice(slots)
                    try:
                        aid = services.book(con, rnd.randint(1, patients), doc, day, slot, rnd.choice(["New", "Follow-up"]))
                        print(f"booked appointment {aid}: doctor {doc}, {day} {slot}")
                    except services.BookingError as e:
                        print("rejected:", e)
            done += 1
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        con.close()
