-- Reference DML (src/medicore/services.py runs these with bound parameters).

-- Book
INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, visit_type)
VALUES (:patient_id, :doctor_id, :appt_date, :slot_time, :visit_type);

-- Reschedule (Booked only; triggers re-check double booking and leave)
UPDATE appointments SET appt_date = :new_date, slot_time = :new_slot
WHERE appt_id = :appt_id AND status = 'Booked';

-- Cancel (soft delete keeps history; frees the slot)
UPDATE appointments SET status = 'Cancelled' WHERE appt_id = :appt_id AND status = 'Booked';

-- Complete a visit and create its bill (one transaction)
UPDATE appointments SET status = 'Completed', wait_minutes = :wait, diag_id = :diag_id
WHERE appt_id = :appt_id AND status = 'Booked';
INSERT INTO bills (appt_id, amount, paid_amount, pay_status, bill_date)
SELECT a.appt_id, d.consult_fee + :extras, 0, 'Pending', a.appt_date
FROM appointments a JOIN doctors d ON d.doctor_id = a.doctor_id WHERE a.appt_id = :appt_id;

-- Record a payment
UPDATE bills SET paid_amount = paid_amount + :amount,
       pay_status = CASE WHEN paid_amount + :amount >= amount THEN 'Paid' ELSE 'Partial' END
WHERE appt_id = :appt_id;

-- Mark unattended bookings as no-shows
UPDATE appointments SET status = 'No-Show' WHERE status = 'Booked' AND appt_date < :today;

-- Doctor leave
INSERT INTO doctor_leaves (doctor_id, leave_date, reason) VALUES (:doctor_id, :leave_date, :reason);
