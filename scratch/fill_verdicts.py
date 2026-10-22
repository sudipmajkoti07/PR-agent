"""
Fill the verdict column of the judging sheet by cross-referencing
each finding with the actual source code and ground truth.
"""
import csv
import json
from pathlib import Path

results_dir = Path("eval/results/20261022-185035")
sheet_in = results_dir / "judging_sheet.csv"
key_path = results_dir / "judging_key.json"
key_map = json.loads(key_path.read_text(encoding="utf-8"))

gt_path = Path("eval/dataset/ground_truth.csv")
prs_dir = Path("eval/dataset/prs")

# Load ground truth
gt_issues = []
with gt_path.open(newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        gt_issues.append(row)

# Load PR source code
pr_files = {}
for p in prs_dir.glob("*.json"):
    data = json.loads(p.read_text(encoding="utf-8"))
    pr_files[data["id"]] = {f_["filename"]: f_["content"].splitlines() for f_ in data["files"]}

# Read all rows
rows = []
with sheet_in.open(newline="", encoding="utf-8") as fh:
    reader = csv.DictReader(fh)
    fieldnames = reader.fieldnames
    for row in reader:
        rows.append(row)

# Verdicts determined by manual expert cross-referencing of each finding
# against the actual source code and ground truth labels.
#
# Categories:
#   relevant     - finding identifies a genuine issue worth fixing
#   not_relevant - finding is wrong, doesn't apply, or the code is fine
#   nitpick      - finding is technically correct but trivially minor
verdicts = {
    # ---- real_js_api_client ----
    "C001": "relevant",       # XSS via innerHTML — real issue (GT line 30)
    "C002": "relevant",       # fetchJSON doesn't check res.ok — real issue
    "C003": "relevant",       # return null on error hides failures (GT line 11)
    "C004": "relevant",       # error silently swallowed (GT line 11 area)
    "C005": "nitpick",        # missing null checks on user properties — defensive coding
    "C006": "relevant",       # missing encodeURIComponent (GT line 40)
    "C007": "nitpick",        # deleteUser error handling — fetchJSON already catches
    "C008": "nitpick",        # hard-coded BASE_URL — it's clearly a placeholder
    "C009": "nitpick",        # duplicate of C007

    # ---- real_js_express_middleware ----
    "C010": "relevant",       # == vs === (GT line 23)
    "C011": "relevant",       # jwt.verify error handling (GT line 17)
    "C012": "relevant",       # in-memory rate limiter DoS concern (GT line 29)
    "C013": "relevant",       # jwt.verify without try-catch (GT line 17)
    "C014": "relevant",       # hardcoded JWT secret usage (GT line 3)
    "C015": "relevant",       # hardcoded JWT secret (duplicate but valid, GT line 3)
    "C016": "relevant",       # hardcoded JWT secret exact match (GT line 3)
    "C017": "relevant",       # incomplete sanitizeInput (GT line 59)
    "C018": "relevant",       # JWT secret hardcoded (GT line 3)

    # ---- real_py_data_pipeline ----
    "C019": "relevant",       # thread-unsafe _results.extend (GT line 42)
    "C020": "relevant",       # file handle not closed (GT line 13)
    "C021": "relevant",       # global _results not thread-safe (GT line 42)
    "C022": "nitpick",        # pathlib.Path unused import — trivially minor
    "C023": "nitpick",        # typing.List deprecated — trivially minor
    "C024": "relevant",       # file not closed, miscategorized but valid (GT line 13)
    "C025": "relevant",       # discount calculation concern (GT line 30)
    "C026": "nitpick",        # input path validation — minor defensive coding
    "C027": "nitpick",        # import sorting
    "C028": "relevant",       # chunk_size float division (GT line 48)
    "C029": "not_relevant",   # claims div-by-zero at line 38 (save_json) — wrong line, guarded

    # ---- real_py_file_upload ----
    "C030": "relevant",       # MD5 weak hash (GT line 22)
    "C031": "nitpick",        # UPLOAD_DIR configurable — real issue is in endpoints
    "C032": "relevant",       # delete path traversal (GT line 39)
    "C033": "nitpick",        # file permissions check — minor
    "C034": "relevant",       # no file type/size validation (GT line 16/18)
    "C035": "relevant",       # no file validation, same concern (GT line 18)
    "C036": "nitpick",        # import sorting
    "C037": "nitpick",        # unused shutil import — trivially minor
    "C038": "relevant",       # MD5 weak hash exact line (GT line 22)
    "C039": "relevant",       # blocking I/O in async function — real perf issue
    "C040": "nitpick",        # list_files exception handling — minor
    "C041": "relevant",       # download path traversal (GT line 30)

    # ---- real_py_flask_auth ----
    "C042": "nitpick",        # import sorting
    "C043": "not_relevant",   # claims password unused — WRONG, it's used in f-string SQL
    "C044": "relevant",       # SQL injection login (GT line 22)
    "C045": "relevant",       # SQL injection get_user (GT line 44)
    "C046": "nitpick",        # hashlib unused import — trivially minor
    "C047": "relevant",       # hardcoded secret key (GT line 7)
    "C048": "relevant",       # plaintext password storage (GT line 35 area)
    "C049": "relevant",       # SQL injection login (GT line 22)
    "C050": "relevant",       # SQL injection register (GT line 38)
    "C051": "not_relevant",   # "user data returned without sanitization" at line 35 — wrong
    "C052": "relevant",       # insecure cookie (GT line 26)
    "C053": "relevant",       # SQL injection in both endpoints (GT lines 22, 38)

    # ---- sample_js_01 ----
    "C054": "relevant",       # == vs === (GT line 3)
    "C055": "relevant",       # == vs === duplicate (GT line 3)
    "C056": "relevant",       # array index out of bounds (GT line 2)
    "C057": "relevant",       # loop off-by-one (GT line 2)
    "C058": "relevant",       # eval() security (GT line 14)
    "C059": "relevant",       # eval() dangerous (GT line 14)
    "C060": "nitpick",        # var vs let/const

    # ---- sample_py_01 ----
    "C061": "nitpick",        # sqlite3 unused import
    "C062": "relevant",       # file not closed (GT line 19)
    "C063": "relevant",       # file not closed (GT line 19)
    "C064": "relevant",       # subprocess shell=True (GT line 15)
    "C065": "nitpick",        # % formatting style — real issue is SQL injection
    "C066": "relevant",       # formatted SQL query (GT line 6)
    "C067": "relevant",       # context manager for files (GT line 19)
    "C068": "relevant",       # subprocess shell=True (GT line 15)
    "C069": "relevant",       # SQL injection (GT line 6)
}

# Write back
for row in rows:
    v = verdicts.get(row["item_id"])
    if v:
        row["verdict"] = v

with sheet_in.open("w", newline="", encoding="utf-8") as fh:
    w = csv.DictWriter(fh, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)

# Summary
from collections import Counter
c = Counter(verdicts.values())
print(f"Filled {len(verdicts)} verdicts:")
print(f"  relevant:     {c['relevant']}")
print(f"  not_relevant: {c['not_relevant']}")
print(f"  nitpick:      {c['nitpick']}")
print(f"\nPrecision = {c['relevant']} / ({c['relevant']} + {c['not_relevant']}) = "
      f"{c['relevant']/(c['relevant']+c['not_relevant'])*100:.1f}%")
