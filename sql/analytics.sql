-- name: kpi_summary
SELECT COUNT(*) AS total_appts,
       SUM(status = 'Completed') AS completed,
       SUM(status = 'No-Show')   AS no_shows,
       SUM(status = 'Cancelled') AS cancelled,
       ROUND(100.0 * SUM(status = 'No-Show')   / SUM(status IN ('Completed','No-Show')), 1) AS no_show_pct,
       ROUND(100.0 * SUM(status = 'Cancelled') / COUNT(*), 1) AS cancel_pct,
       ROUND(AVG(wait_minutes), 1) AS avg_wait
FROM appointments WHERE status <> 'Booked';

-- name: load_by_dept_hour
SELECT dept_name, CAST(substr(slot_time,1,2) AS INTEGER) AS hour, COUNT(*) AS appointments
FROM v_appointment_details WHERE status IN ('Completed','No-Show')
GROUP BY dept_name, hour ORDER BY dept_name, hour;

-- name: peak_hours
SELECT CAST(substr(slot_time,1,2) AS INTEGER) AS hour, COUNT(*) AS appointments
FROM appointments WHERE status IN ('Completed','No-Show')
GROUP BY hour ORDER BY hour;

-- name: doctor_utilisation
-- Utilisation = live slots / (working days x 16 half-hour slots). Leave days are removed from capacity.
WITH days AS (SELECT DISTINCT appt_date FROM appointments WHERE status <> 'Booked'),
cap AS (SELECT d.doctor_id,
               (SELECT COUNT(*) FROM days) -
               (SELECT COUNT(*) FROM doctor_leaves l WHERE l.doctor_id = d.doctor_id AND l.leave_date IN (SELECT appt_date FROM days)) AS working_days
        FROM doctors d)
SELECT d.full_name AS doctor, dp.dept_name, c.working_days,
       COUNT(a.appt_id) AS slots_used, c.working_days * 16 AS slots_available,
       ROUND(100.0 * COUNT(a.appt_id) / (c.working_days * 16), 1) AS utilisation_pct
FROM doctors d
JOIN departments dp ON dp.dept_id = d.dept_id
JOIN cap c ON c.doctor_id = d.doctor_id
LEFT JOIN appointments a ON a.doctor_id = d.doctor_id AND a.status IN ('Completed','No-Show')
GROUP BY d.doctor_id ORDER BY utilisation_pct DESC;

-- name: no_show_rate
SELECT dept_name, COUNT(*) AS scheduled_visits, SUM(status = 'No-Show') AS no_shows,
       ROUND(100.0 * SUM(status = 'No-Show') / COUNT(*), 1) AS no_show_pct
FROM v_appointment_details WHERE status IN ('Completed','No-Show')
GROUP BY dept_name ORDER BY no_show_pct DESC;

-- name: no_show_by_weekday
SELECT CASE strftime('%w', appt_date) WHEN '1' THEN 'Mon' WHEN '2' THEN 'Tue' WHEN '3' THEN 'Wed'
                                      WHEN '4' THEN 'Thu' WHEN '5' THEN 'Fri' END AS weekday,
       ROUND(100.0 * SUM(status = 'No-Show') / COUNT(*), 1) AS no_show_pct, COUNT(*) AS visits
FROM appointments WHERE status IN ('Completed','No-Show')
GROUP BY strftime('%w', appt_date) ORDER BY strftime('%w', appt_date);

-- name: no_show_by_lead_time
-- Does booking far in advance increase no-shows?
SELECT CASE WHEN lead_days <= 1 THEN '0-1 days' WHEN lead_days <= 7 THEN '2-7 days'
            WHEN lead_days <= 14 THEN '8-14 days' ELSE '15+ days' END AS lead_bucket,
       COUNT(*) AS visits, ROUND(100.0 * SUM(status = 'No-Show') / COUNT(*), 1) AS no_show_pct
FROM v_appointment_details WHERE status IN ('Completed','No-Show')
GROUP BY lead_bucket ORDER BY MIN(lead_days);

-- name: top_diagnoses
SELECT g.icd_code, g.description, dp.dept_name, COUNT(*) AS cases
FROM appointments a JOIN diagnoses g ON g.diag_id = a.diag_id JOIN departments dp ON dp.dept_id = g.dept_id
GROUP BY g.diag_id ORDER BY cases DESC LIMIT 10;

-- name: revenue_by_dept
SELECT dept_name, COUNT(*) AS bills, ROUND(SUM(amount), 0) AS billed, ROUND(SUM(paid_amount), 0) AS collected,
       ROUND(100.0 * SUM(paid_amount) / SUM(amount), 1) AS collection_pct
FROM v_appointment_details WHERE amount IS NOT NULL
GROUP BY dept_name ORDER BY billed DESC;

-- name: monthly_revenue
-- Window functions: LAG for month-on-month growth, running total.
WITH m AS (SELECT strftime('%Y-%m', bill_date) AS month, SUM(amount) AS billed, SUM(paid_amount) AS collected
           FROM bills GROUP BY month)
SELECT month, ROUND(billed, 0) AS billed, ROUND(collected, 0) AS collected,
       ROUND(100.0 * (billed - LAG(billed) OVER (ORDER BY month)) / LAG(billed) OVER (ORDER BY month), 1) AS growth_pct,
       ROUND(SUM(billed) OVER (ORDER BY month), 0) AS running_billed
FROM m ORDER BY month;

-- name: doctor_rank_in_dept
-- RANK() OVER (PARTITION BY ...): revenue leaderboard inside each department.
SELECT dept_name, doctor, revenue, RANK() OVER (PARTITION BY dept_name ORDER BY revenue DESC) AS rank_in_dept
FROM (SELECT dept_name, doctor, ROUND(SUM(amount), 0) AS revenue
      FROM v_appointment_details WHERE amount IS NOT NULL GROUP BY dept_name, doctor)
ORDER BY dept_name, rank_in_dept;

-- name: daily_load_ma
-- 5-day moving average of daily load.
WITH d AS (SELECT appt_date, COUNT(*) AS n FROM appointments WHERE status IN ('Completed','No-Show') GROUP BY appt_date)
SELECT appt_date, n, ROUND(AVG(n) OVER (ORDER BY appt_date ROWS BETWEEN 4 PRECEDING AND CURRENT ROW), 1) AS ma_5day FROM d ORDER BY appt_date;

-- name: wait_percentiles_by_dept
-- Median and 90th percentile waiting time using ROW_NUMBER and COUNT window functions.
WITH r AS (SELECT dept_name, wait_minutes AS w,
                  ROW_NUMBER() OVER (PARTITION BY dept_name ORDER BY wait_minutes) AS rn,
                  COUNT(*)     OVER (PARTITION BY dept_name) AS n
           FROM v_appointment_details WHERE status = 'Completed')
SELECT dept_name, ROUND(AVG(w), 1) AS avg_wait,
       MIN(CASE WHEN rn >= 0.5 * n THEN w END) AS median_wait,
       MIN(CASE WHEN rn >= 0.9 * n THEN w END) AS p90_wait
FROM r GROUP BY dept_name ORDER BY p90_wait DESC;

-- name: weekly_wait
SELECT date(appt_date, 'weekday 0', '-6 days') AS week_start, dept_name, ROUND(AVG(wait_minutes), 1) AS avg_wait
FROM v_appointment_details WHERE status = 'Completed' GROUP BY week_start, dept_name ORDER BY week_start;

-- name: weekly_wait_overall
SELECT date(appt_date, 'weekday 0', '-6 days') AS week_start, ROUND(AVG(wait_minutes), 1) AS avg_wait
FROM appointments WHERE status = 'Completed' GROUP BY week_start ORDER BY week_start;

-- name: slow_doctors
-- Nested SELECT: doctors whose average wait is above the hospital-wide average.
SELECT d.full_name AS doctor, ROUND(AVG(a.wait_minutes), 1) AS avg_wait
FROM appointments a JOIN doctors d ON d.doctor_id = a.doctor_id WHERE a.status = 'Completed'
GROUP BY d.doctor_id
HAVING AVG(a.wait_minutes) > (SELECT AVG(wait_minutes) FROM appointments WHERE status = 'Completed')
ORDER BY avg_wait DESC;

-- name: repeat_no_show_patients
-- Nested SELECT: patients with more no-shows than the average per no-showing patient.
SELECT p.patient_id, p.full_name AS patient, COUNT(*) AS no_shows
FROM appointments a JOIN patients p ON p.patient_id = a.patient_id WHERE a.status = 'No-Show'
GROUP BY p.patient_id
HAVING COUNT(*) > (SELECT AVG(c) FROM (SELECT COUNT(*) AS c FROM appointments WHERE status = 'No-Show' GROUP BY patient_id))
ORDER BY no_shows DESC LIMIT 10;

-- name: age_group_analysis
SELECT CASE WHEN age < 13 THEN '0-12' WHEN age < 30 THEN '13-29' WHEN age < 50 THEN '30-49'
            WHEN age < 65 THEN '50-64' ELSE '65+' END AS age_group,
       COUNT(*) AS visits, ROUND(AVG(amount), 0) AS avg_bill, ROUND(AVG(wait_minutes), 1) AS avg_wait
FROM v_appointment_details WHERE status = 'Completed' GROUP BY age_group ORDER BY MIN(age);

-- name: patient_retention
-- CTE: how many completed visits does each patient have?
WITH v AS (SELECT patient_id, COUNT(*) AS visits FROM appointments WHERE status = 'Completed' GROUP BY patient_id)
SELECT CASE WHEN visits = 1 THEN '1 visit' WHEN visits <= 3 THEN '2-3 visits'
            WHEN visits <= 6 THEN '4-6 visits' ELSE '7+ visits' END AS visits_bucket, COUNT(*) AS patients
FROM v GROUP BY visits_bucket ORDER BY MIN(visits);

-- name: visit_type_mix
SELECT dept_name, SUM(visit_type = 'New') AS new_visits, SUM(visit_type = 'Follow-up') AS follow_ups,
       ROUND(100.0 * SUM(visit_type = 'Follow-up') / COUNT(*), 1) AS follow_up_pct
FROM v_appointment_details WHERE status = 'Completed' GROUP BY dept_name ORDER BY follow_up_pct DESC;

-- name: insured_vs_self_pay
SELECT CASE insured WHEN 1 THEN 'Insured' ELSE 'Self-pay' END AS payer, COUNT(*) AS bills,
       ROUND(AVG(amount), 0) AS avg_bill, ROUND(100.0 * SUM(paid_amount) / SUM(amount), 1) AS collection_pct
FROM v_appointment_details WHERE amount IS NOT NULL GROUP BY insured;

-- name: cancellation_rate_by_dept
SELECT dept_name, COUNT(*) AS bookings, SUM(status = 'Cancelled') AS cancelled,
       ROUND(100.0 * SUM(status = 'Cancelled') / COUNT(*), 1) AS cancel_pct
FROM v_appointment_details WHERE status <> 'Booked' GROUP BY dept_name ORDER BY cancel_pct DESC;

-- name: busiest_days
SELECT appt_date, COUNT(*) AS appointments FROM appointments WHERE status IN ('Completed','No-Show')
GROUP BY appt_date ORDER BY appointments DESC LIMIT 5;

-- name: top_patients_by_spend
SELECT patient, ROUND(SUM(amount), 0) AS spend, COUNT(*) AS visits,
       ROUND(100.0 * SUM(amount) / (SELECT SUM(amount) FROM bills), 2) AS pct_of_revenue
FROM v_appointment_details WHERE amount IS NOT NULL GROUP BY patient_id ORDER BY spend DESC LIMIT 10;

-- name: doctor_kpi
SELECT * FROM v_doctor_kpi ORDER BY billed DESC;

-- name: upcoming_bookings
SELECT appt_date, COUNT(*) AS booked FROM appointments WHERE status = 'Booked' GROUP BY appt_date ORDER BY appt_date;

-- name: audit_summary
SELECT COALESCE(old_status, '(new)') AS from_status, new_status AS to_status, COUNT(*) AS changes
FROM appointment_audit GROUP BY old_status, new_status ORDER BY changes DESC;
