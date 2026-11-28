"""MongoDB side: builds lab reports and clinical notes from real SQL appointment IDs, validates, indexes and aggregates.
Every function takes a pymongo Database object, so it also works with a mock for testing."""
import datetime as dt
import random

TESTS = {  # dept -> [(test, unit, low, high)]
    "Cardiology": [("Total Cholesterol", "mg/dL", 120, 200), ("LDL", "mg/dL", 50, 130), ("Troponin I", "ng/mL", 0, 0.04)],
    "Orthopaedics": [("Vitamin D", "ng/mL", 30, 100), ("Calcium", "mg/dL", 8.5, 10.5), ("CRP", "mg/L", 0, 5)],
    "Paediatrics": [("Hemoglobin", "g/dL", 11, 14), ("WBC", "x10^3/uL", 5, 15)],
    "General Medicine": [("HbA1c", "%", 4, 5.6), ("Fasting Glucose", "mg/dL", 70, 100), ("Creatinine", "mg/dL", 0.6, 1.3)],
    "Dermatology": [("IgE", "IU/mL", 0, 100), ("Eosinophils", "%", 1, 6)],
    "ENT": [("WBC", "x10^3/uL", 4, 11), ("ESR", "mm/hr", 0, 20)],
    "Gynaecology": [("Hemoglobin", "g/dL", 12, 15.5), ("TSH", "mIU/L", 0.4, 4)],
    "Neurology": [("Vitamin B12", "pg/mL", 200, 900), ("Fasting Glucose", "mg/dL", 70, 100)]}

LAB_SCHEMA = {"$jsonSchema": {"bsonType": "object", "required": ["patient_id", "appt_id", "dept", "report_date", "tests"],
              "properties": {"patient_id": {"bsonType": "int"}, "appt_id": {"bsonType": "int"}, "dept": {"bsonType": "string"},
                             "report_date": {"bsonType": "date"}, "tests": {"bsonType": "array", "minItems": 1}}}}


def get_db(uri="mongodb://localhost:27017", name="medicore"):
    from pymongo import MongoClient
    return MongoClient(uri, serverSelectionTimeoutMS=4000)[name]


def _flag(v, lo, hi):
    return "HIGH" if v > hi else "LOW" if v < lo else "NORMAL"


def build_documents(con, seed=7, lab_share=.55):
    """One lab report for ~55% of completed visits, plus a clinical note for every report."""
    rnd = random.Random(seed)
    rows = con.execute("SELECT appt_id, patient_id, doctor_id, dept_name, appt_date, diagnosis FROM v_appointment_details WHERE status='Completed'").fetchall()
    labs, notes = [], []
    for appt_id, pid, did, dept, date, diag in rows:
        if rnd.random() > lab_share:
            continue
        when = dt.datetime.fromisoformat(date)
        tests = []
        for name, unit, lo, hi in TESTS[dept]:
            v = rnd.uniform(lo, hi) if rnd.random() > .3 else (hi * rnd.uniform(1.05, 1.5) if rnd.random() < .6 else lo * rnd.uniform(.6, .95))
            tests.append({"name": name, "value": round(v, 2), "unit": unit, "ref": [lo, hi], "flag": _flag(v, lo, hi)})
        doc = {"patient_id": pid, "appt_id": appt_id, "dept": dept, "report_date": when, "lab": "CoreLab", "tests": tests}
        if rnd.random() < .12:
            doc["imaging"] = {"type": "Chest X-ray", "finding": "No acute abnormality"}   # field only some reports have
        labs.append(doc)
        notes.append({"patient_id": pid, "appt_id": appt_id, "doctor_id": did, "dept": dept, "date": when, "diagnosis": diag,
                      "note": f"{diag}: reviewed history and examination; investigations ordered and treatment plan explained.",
                      "tags": [diag.lower().split()[0]], "vitals": {"pulse": rnd.randint(60, 100), "weight_kg": rnd.randint(8, 95)}})
    return labs, notes


def setup(db):
    for c in ("lab_reports", "clinical_notes"):
        db[c].drop()
    try:
        db.create_collection("lab_reports", validator=LAB_SCHEMA)       # reject malformed reports
    except Exception:
        pass
    db.lab_reports.create_index([("patient_id", 1), ("report_date", -1)])
    db.lab_reports.create_index([("dept", 1), ("report_date", 1)])
    db.lab_reports.create_index([("tests.name", 1), ("tests.flag", 1)])
    db.clinical_notes.create_index([("patient_id", 1), ("date", -1)])


def load(con, db):
    labs, notes = build_documents(con)
    setup(db)
    db.lab_reports.insert_many(labs); db.clinical_notes.insert_many(notes)
    return {"lab_reports": db.lab_reports.count_documents({}), "clinical_notes": db.clinical_notes.count_documents({})}


def tests_by_dept_month(db):
    return list(db.lab_reports.aggregate([
        {"$unwind": "$tests"},
        {"$group": {"_id": {"dept": "$dept", "month": {"$dateToString": {"format": "%Y-%m", "date": "$report_date"}}},
                    "tests_done": {"$sum": 1}, "abnormal": {"$sum": {"$cond": [{"$ne": ["$tests.flag", "NORMAL"]}, 1, 0]}}}},
        {"$addFields": {"abnormal_pct": {"$round": [{"$multiply": [{"$divide": ["$abnormal", "$tests_done"]}, 100]}, 1]}}},
        {"$sort": {"_id.dept": 1, "_id.month": 1}}]))


def abnormal_by_test(db, top=8):
    return list(db.lab_reports.aggregate([
        {"$unwind": "$tests"},
        {"$group": {"_id": "$tests.name", "n": {"$sum": 1}, "abnormal": {"$sum": {"$cond": [{"$ne": ["$tests.flag", "NORMAL"]}, 1, 0]}},
                    "avg_value": {"$avg": "$tests.value"}}},
        {"$addFields": {"abnormal_pct": {"$round": [{"$multiply": [{"$divide": ["$abnormal", "$n"]}, 100]}, 1]}}},
        {"$sort": {"abnormal_pct": -1}}, {"$limit": top}]))


def patients_with_most_abnormal(db, top=5):
    return list(db.lab_reports.aggregate([
        {"$unwind": "$tests"}, {"$match": {"tests.flag": {"$in": ["HIGH", "LOW"]}}},
        {"$group": {"_id": "$patient_id", "abnormal_results": {"$sum": 1}, "reports": {"$addToSet": "$appt_id"}}},
        {"$project": {"abnormal_results": 1, "report_count": {"$size": "$reports"}}},
        {"$sort": {"abnormal_results": -1}}, {"$limit": top}]))


def patient_history(db, patient_id):
    return list(db.lab_reports.find({"patient_id": patient_id}, {"_id": 0}).sort("report_date", -1))


def report(db):
    print("Documents:", db.lab_reports.count_documents({}), "lab reports,", db.clinical_notes.count_documents({}), "notes")
    for title, rows in (("Abnormal share by test", abnormal_by_test(db)), ("Patients with most abnormal results", patients_with_most_abnormal(db)),
                        ("First rows: tests by department and month", tests_by_dept_month(db)[:8])):
        print(f"\n== {title} ==")
        for r in rows:
            print(r)
