"""Generates two SYNTHETIC smoke-test PRs (seeded bugs) + their ground truth.

These fixtures only prove the harness works end to end. They are NOT part of the real evaluation set;
delete `sample_*` from eval/dataset once real PRs are in (`python -m eval.make_sample --remove`).
"""
import argparse
import csv
import json

from eval.dataset import GROUND_TRUTH_CSV, PRS_DIR

PY = '''import sqlite3
import subprocess


def get_user(conn, name):
    query = "SELECT * FROM users WHERE name = '%s'" % name
    return conn.execute(query).fetchone()


def average(values):
    return sum(values) / len(values)


def run_backup(path):
    subprocess.call("tar czf backup.tgz " + path, shell=True)


def load_config(path):
    f = open(path)
    return f.read()
'''

JS = '''function findUser(users, id) {
  for (var i = 0; i <= users.length; i++) {
    if (users[i].id == id) {
      return users[i];
    }
  }
}

function render(html) {
  document.getElementById("out").innerHTML = html;
}

function calculate(expr) {
  return eval(expr);
}

module.exports = { findUser, render, calculate };
'''

# (pr_id, language, title, filename, content, [(marker substring, category, severity)])
SAMPLES = [
    ("sample_py_01", "python", "Add user lookup and backup helpers", "src/users.py", PY, [
        ("% name", "security", "critical"),
        ("/ len(values)", "bug", "high"),
        ("shell=True", "security", "high"),
        ("f = open(path)", "quality", "medium"),
    ]),
    ("sample_js_01", "javascript", "Add user search and rendering utils", "web/utils.js", JS, [
        ("i <= users.length", "bug", "high"),
        ("innerHTML", "security", "high"),
        ("eval(expr)", "security", "critical"),
        ("== id", "quality", "low"),
    ]),
]


def _added_file_patch(content: str) -> str:
    lines = content.splitlines()
    return f"@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + ln for ln in lines)


def build() -> None:
    PRS_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for pr_id, lang, title, filename, content, markers in SAMPLES:
        pr = {"id": pr_id, "language": lang, "kind": "security", "title": title, "synthetic": True,
              "files": [{"filename": filename, "status": "added", "patch": _added_file_patch(content), "content": content}]}
        (PRS_DIR / f"{pr_id}.json").write_text(json.dumps(pr, indent=1), encoding="utf-8")
        src = content.splitlines()
        for marker, category, severity in markers:
            line = next(i for i, ln in enumerate(src, 1) if marker in ln)
            rows.append([pr_id, filename, line, category, severity])
    existing = []
    if GROUND_TRUTH_CSV.exists():
        with GROUND_TRUTH_CSV.open(newline="", encoding="utf-8") as fh:
            existing = [r for r in csv.reader(fh)][1:]
    existing = [r for r in existing if not r[0].startswith("sample_")]
    with GROUND_TRUTH_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["pr_id", "file", "line", "category", "severity"])
        w.writerows(existing + rows)
    print(f"Wrote {len(SAMPLES)} sample PRs and {len(rows)} ground-truth rows.")


def remove() -> None:
    for p in PRS_DIR.glob("sample_*.json"):
        p.unlink()
    if GROUND_TRUTH_CSV.exists():
        with GROUND_TRUTH_CSV.open(newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.reader(fh)]
        keep = [rows[0]] + [r for r in rows[1:] if not r[0].startswith("sample_")]
        with GROUND_TRUTH_CSV.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(keep)
    print("Sample fixtures removed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--remove", action="store_true")
    remove() if ap.parse_args().remove else build()
