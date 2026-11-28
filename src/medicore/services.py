"""Service layer: the 'stored procedures' of MediCore. Each function is one transaction and
translates database errors (triggers, CHECKs) into a readable BookingError."""
import datetime as dt
import sqlite3


class BookingError(Exception):
    """Raised when a business rule is violated."""


def _clean(e):
    msg = str(e)
    if "CHECK constraint failed" in msg and "slot_time" in msg:
        return "Invalid slot: use 30-minute slots between 09:00 and 16:30"
    if "FOREIGN KEY" in msg:
        return "Unknown patient, doctor or diagnosis"
    return msg


def book(con, patient_id, doctor_id, date, slot, visit_type="New", booked_at=None):
    try:
        with con:
            cur = con.execute(
                "INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, visit_type, booked_at) "
                "VALUES (?,?,?,?,?, COALESCE(?, datetime('now')))", (patient_id, doctor_id, date, slot, visit_type, booked_at))
        return cur.lastrowid
    except sqlite3.DatabaseError as e:
        raise BookingError(_clean(e)) from e


def reschedule(con, appt_id, new_date, new_slot):
    try:
        with con:
            cur = con.execute("UPDATE appointments SET appt_date=?, slot_time=? WHERE appt_id=? AND status='Booked'",
                              (new_date, new_slot, appt_id))
            if cur.rowcount == 0:
                raise BookingError("Only an existing Booked appointment can be rescheduled")
    except sqlite3.DatabaseError as e:
        raise BookingError(_clean(e)) from e


def cancel(con, appt_id):
    with con:
        cur = con.execute("UPDATE appointments SET status='Cancelled' WHERE appt_id=? AND status='Booked'", (appt_id,))
        if cur.rowcount == 0:
            raise BookingError("Only an existing Booked appointment can be cancelled")


def complete(con, appt_id, wait_minutes, diag_id, extras=0.0):
    """Mark a visit completed and raise its bill in the same transaction."""
    try:
        with con:
            cur = con.execute("UPDATE appointments SET status='Completed', wait_minutes=?, diag_id=? WHERE appt_id=? AND status='Booked'",
                              (wait_minutes, diag_id, appt_id))
            if cur.rowcount == 0:
                raise BookingError("Only an existing Booked appointment can be completed")
            con.execute("INSERT INTO bills (appt_id, amount, paid_amount, pay_status, bill_date) "
                        "SELECT a.appt_id, d.consult_fee + ?, 0, 'Pending', a.appt_date "
                        "FROM appointments a JOIN doctors d ON d.doctor_id = a.doctor_id WHERE a.appt_id = ?", (extras, appt_id))
    except sqlite3.DatabaseError as e:
        raise BookingError(_clean(e)) from e


def record_payment(con, appt_id, amount):
    try:
        with con:
            cur = con.execute("UPDATE bills SET paid_amount = paid_amount + ?, "
                              "pay_status = CASE WHEN paid_amount + ? >= amount THEN 'Paid' ELSE 'Partial' END WHERE appt_id = ?",
                              (amount, amount, appt_id))
            if cur.rowcount == 0:
                raise BookingError("No bill found for this appointment")
    except sqlite3.DatabaseError as e:
        raise BookingError("Payment exceeds the billed amount" if "CHECK" in str(e) else _clean(e)) from e


def mark_no_shows(con, today=None):
    """Turn unattended past bookings into No-Show. Returns how many were changed."""
    today = today or dt.date.today().isoformat()
    with con:
        return con.execute("UPDATE appointments SET status='No-Show' WHERE status='Booked' AND appt_date < ?", (today,)).rowcount


def add_leave(con, doctor_id, date, reason="Leave"):
    try:
        with con:
            con.execute("INSERT INTO doctor_leaves (doctor_id, leave_date, reason) VALUES (?,?,?)", (doctor_id, date, reason))
    except sqlite3.IntegrityError as e:
        raise BookingError("Leave already recorded or unknown doctor") from e


_SLOTS_SQL = """
WITH RECURSIVE slots(t) AS (SELECT '09:00' UNION ALL SELECT substr(time(t, '+30 minutes'), 1, 5) FROM slots WHERE t < '16:30')
SELECT t FROM slots
WHERE NOT EXISTS (SELECT 1 FROM appointments WHERE doctor_id = :doc AND appt_date = :d AND slot_time = t AND status <> 'Cancelled')
  AND NOT EXISTS (SELECT 1 FROM doctor_leaves WHERE doctor_id = :doc AND leave_date = :d)
ORDER BY t"""


def available_slots(con, doctor_id, date):
    """Free 30-minute slots for a doctor on a date (recursive CTE; empty on leave days)."""
    return [r[0] for r in con.execute(_SLOTS_SQL, {"doc": doctor_id, "d": date})]


def next_available(con, doctor_id, from_date, n=5, max_days=30):
    day, out = dt.date.fromisoformat(from_date), []
    for _ in range(max_days):
        if day.weekday() < 5:
            for s in available_slots(con, doctor_id, day.isoformat()):
                out.append((day.isoformat(), s))
                if len(out) == n:
                    return out
        day += dt.timedelta(days=1)
    return out


def day_schedule(con, doctor_id, date):
    return con.execute("SELECT a.slot_time, p.full_name, a.visit_type, a.status FROM appointments a "
                       "JOIN patients p ON p.patient_id = a.patient_id WHERE a.doctor_id=? AND a.appt_date=? AND a.status <> 'Cancelled' "
                       "ORDER BY a.slot_time", (doctor_id, date)).fetchall()


def appointment_history(con, appt_id):
    return con.execute("SELECT changed_at, COALESCE(old_status,'(new)'), new_status FROM appointment_audit WHERE appt_id=? ORDER BY audit_id",
                       (appt_id,)).fetchall()
