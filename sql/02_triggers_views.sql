-- MediCore v2: business-rule triggers and reporting views.

-- 1. Double booking (doctor or patient) ---------------------------------------------------
CREATE TRIGGER trg_no_double_booking_ins BEFORE INSERT ON appointments
WHEN NEW.status <> 'Cancelled'
BEGIN
    SELECT RAISE(ABORT, 'Double booking: doctor already has an appointment in this slot')
    WHERE EXISTS (SELECT 1 FROM appointments WHERE doctor_id = NEW.doctor_id AND appt_date = NEW.appt_date
                  AND slot_time = NEW.slot_time AND status <> 'Cancelled');
    SELECT RAISE(ABORT, 'Double booking: patient already has an appointment in this slot')
    WHERE EXISTS (SELECT 1 FROM appointments WHERE patient_id = NEW.patient_id AND appt_date = NEW.appt_date
                  AND slot_time = NEW.slot_time AND status <> 'Cancelled');
END;

CREATE TRIGGER trg_no_double_booking_upd BEFORE UPDATE OF doctor_id, patient_id, appt_date, slot_time, status ON appointments
WHEN NEW.status <> 'Cancelled'
BEGIN
    SELECT RAISE(ABORT, 'Double booking: doctor already has an appointment in this slot')
    WHERE EXISTS (SELECT 1 FROM appointments WHERE appt_id <> NEW.appt_id AND doctor_id = NEW.doctor_id
                  AND appt_date = NEW.appt_date AND slot_time = NEW.slot_time AND status <> 'Cancelled');
    SELECT RAISE(ABORT, 'Double booking: patient already has an appointment in this slot')
    WHERE EXISTS (SELECT 1 FROM appointments WHERE appt_id <> NEW.appt_id AND patient_id = NEW.patient_id
                  AND appt_date = NEW.appt_date AND slot_time = NEW.slot_time AND status <> 'Cancelled');
END;

-- 2. No bookings on a doctor's leave day ----------------------------------------------------
CREATE TRIGGER trg_block_leave_ins BEFORE INSERT ON appointments
WHEN NEW.status <> 'Cancelled'
BEGIN
    SELECT RAISE(ABORT, 'Doctor is on leave on this date')
    WHERE EXISTS (SELECT 1 FROM doctor_leaves WHERE doctor_id = NEW.doctor_id AND leave_date = NEW.appt_date);
END;

CREATE TRIGGER trg_block_leave_upd BEFORE UPDATE OF doctor_id, appt_date ON appointments
WHEN NEW.status <> 'Cancelled'
BEGIN
    SELECT RAISE(ABORT, 'Doctor is on leave on this date')
    WHERE EXISTS (SELECT 1 FROM doctor_leaves WHERE doctor_id = NEW.doctor_id AND leave_date = NEW.appt_date);
END;

-- 3. A completed visit must carry a diagnosis and a waiting time ---------------------------
CREATE TRIGGER trg_complete_needs_data_ins BEFORE INSERT ON appointments
WHEN NEW.status = 'Completed' AND (NEW.diag_id IS NULL OR NEW.wait_minutes IS NULL)
BEGIN SELECT RAISE(ABORT, 'A completed visit needs a diagnosis and a waiting time'); END;

CREATE TRIGGER trg_complete_needs_data_upd BEFORE UPDATE OF status ON appointments
WHEN NEW.status = 'Completed' AND (NEW.diag_id IS NULL OR NEW.wait_minutes IS NULL)
BEGIN SELECT RAISE(ABORT, 'A completed visit needs a diagnosis and a waiting time'); END;

-- 4. Closed appointments cannot be re-opened --------------------------------------------------
CREATE TRIGGER trg_closed_is_final BEFORE UPDATE OF status ON appointments
WHEN OLD.status IN ('Completed','Cancelled','No-Show') AND NEW.status <> OLD.status
BEGIN SELECT RAISE(ABORT, 'Completed, cancelled and no-show appointments cannot change status'); END;

-- 5. Only completed visits can be billed ----------------------------------------------------
CREATE TRIGGER trg_bill_only_completed BEFORE INSERT ON bills
WHEN (SELECT status FROM appointments WHERE appt_id = NEW.appt_id) <> 'Completed'
BEGIN SELECT RAISE(ABORT, 'Only completed appointments can be billed'); END;

-- 6. Audit trail of every status change --------------------------------------------------
CREATE TRIGGER trg_audit_ins AFTER INSERT ON appointments
BEGIN INSERT INTO appointment_audit (appt_id, old_status, new_status) VALUES (NEW.appt_id, NULL, NEW.status); END;

CREATE TRIGGER trg_audit_upd AFTER UPDATE OF status ON appointments
WHEN OLD.status <> NEW.status
BEGIN INSERT INTO appointment_audit (appt_id, old_status, new_status) VALUES (NEW.appt_id, OLD.status, NEW.status); END;

-- ======================================= VIEWS ==============================================
CREATE VIEW v_appointment_details AS
SELECT a.appt_id, a.appt_date, a.slot_time, a.status, a.visit_type, a.booked_at, a.wait_minutes,
       CAST(julianday(a.appt_date) - julianday(date(a.booked_at)) AS INTEGER) AS lead_days,
       p.patient_id, p.full_name AS patient, p.gender, p.insured,
       CAST((julianday(a.appt_date) - julianday(p.dob)) / 365.25 AS INTEGER) AS age,
       d.doctor_id, d.full_name AS doctor, dp.dept_id, dp.dept_name,
       g.description AS diagnosis, b.amount, b.paid_amount, b.pay_status
FROM appointments a
JOIN patients p     ON p.patient_id = a.patient_id
JOIN doctors d      ON d.doctor_id  = a.doctor_id
JOIN departments dp ON dp.dept_id   = d.dept_id
LEFT JOIN diagnoses g ON g.diag_id  = a.diag_id
LEFT JOIN bills b     ON b.appt_id  = a.appt_id;

CREATE VIEW v_daily_load AS
SELECT appt_date, dept_name, COUNT(*) AS appointments
FROM v_appointment_details WHERE status <> 'Cancelled'
GROUP BY appt_date, dept_name;

CREATE VIEW v_doctor_kpi AS
SELECT d.doctor_id, d.full_name AS doctor, dp.dept_name,
       SUM(a.status IN ('Completed','No-Show')) AS scheduled_visits,
       SUM(a.status = 'Completed') AS completed,
       SUM(a.status = 'No-Show') AS no_shows,
       ROUND(100.0 * SUM(a.status = 'No-Show') / NULLIF(SUM(a.status IN ('Completed','No-Show')), 0), 1) AS no_show_pct,
       ROUND(AVG(a.wait_minutes), 1) AS avg_wait,
       ROUND(COALESCE(SUM(b.amount), 0), 0) AS billed
FROM doctors d
JOIN departments dp ON dp.dept_id = d.dept_id
LEFT JOIN appointments a ON a.doctor_id = d.doctor_id
LEFT JOIN bills b ON b.appt_id = a.appt_id
GROUP BY d.doctor_id;
