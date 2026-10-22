from unittest.mock import patch
from dotenv import load_dotenv
load_dotenv()

from app.diff_utils import valid_right_lines, snap_line
from app.security import redact_secrets
from app.agents.context import resolve_related

# --- unit checks
patch_txt = "@@ -1,2 +1,4 @@\n a\n-b\n+c\n+d\n e\n@@ -10,1 +12,2 @@\n x\n+y"
v = valid_right_lines(patch_txt)
assert v == {1, 2, 3, 4, 12, 13}, v
assert snap_line(5, v) == 4 and snap_line(8, v) is None
red = redact_secrets('key = "sk-proj-abcdefghijklmnopqrstuvwxyz0123"\npassword = "hunter22pass"\nurl=postgresql://u:pw123@h/db\n-----BEGIN RSA PRIVATE KEY-----\nAAA\n-----END RSA PRIVATE KEY-----\nx=1')
assert "hunter22pass" not in red and "sk-proj" not in red and "pw123" not in red and "AAA" not in red, red
assert red.count("\n") == 6, red
tree = {"app/db.py", "app/utils/helpers.py", "web/lib/api.js", "web/app.js"}
assert resolve_related("app/main.py", "from app.db import x\nfrom app.utils import helpers", tree) == {"app/db.py", "app/utils/helpers.py"}
assert resolve_related("web/app.js", "import api from './lib/api'", tree) == {"web/lib/api.js"}
print("unit checks OK")

# --- e2e
from app.database import SessionLocal  # run `alembic upgrade head` first
import app.agents.orchestrator as o
import app.review_service as rs
import app.main as m

py = ("import os\nimport sqlite3\n\ndef get_user(db, name):\n    q = \"SELECT * FROM users WHERE name='%s'\" % name\n"
      "    return db.execute(q)\n\ndef run(code):\n    return eval(code)\n\nTOKEN = \"ghp_" + "a" * 36 + "\"\n")
js = "var a = 1;\nfunction f(x) {\n  if (x == 2) { return eval(x); }\n}\n"
def mk(content):
    n = len(content.splitlines())
    return "@@ -0,0 +1,%d @@\n" % n + "\n".join("+" + l for l in content.splitlines())
files = [
    {"filename": "src/app.py", "status": "added", "patch": mk(py), "content": py},
    {"filename": "web/util.js", "status": "added", "patch": mk(js), "content": js},
]
payload = {"action": "opened", "repository": {"full_name": "test/repo"},
           "pull_request": {"number": 998, "title": "demo", "user": {"login": "u"},
                            "html_url": "https://github.com/test/repo/pull/998", "head": {"sha": "abc123def"}}}
posted = {}
def fake_post(payload, summary, inline, **kwargs):
    posted["summary"], posted["inline"] = summary, inline
    return True
with patch.object(o, "fetch_pr_files", return_value=files), \
     patch.object(o, "fetch_related_files", return_value=[]), \
     patch.object(rs, "post_pr_review", side_effect=fake_post):
    rs.process_pr_review(payload)

print(posted["summary"])
print("INLINE:", len(posted["inline"]))
for c in posted["inline"]:
    print(" -", c["path"], c["line"], c["body"].splitlines()[0])
assert "ghp_" not in posted["summary"] and all("ghp_" not in c["body"] for c in posted["inline"])

from fastapi.testclient import TestClient
client = TestClient(m.app)
r = client.get("/dashboard"); print("dashboard", r.status_code)
from app.models import PRReview, PullRequest, StaticAnalysisResult
db = SessionLocal()
rev = db.query(PRReview).filter_by(repo_name="test/repo").order_by(PRReview.id.desc()).first()
r2 = client.get(f"/dashboard/review/{rev.id}"); print("review page", r2.status_code)
for t in ("ruff", "eslint", "semgrep"):
    s = db.query(StaticAnalysisResult).filter_by(repo_name="test/repo", tool=t).first()
    print(t, "->", (s.output or "")[:160].replace("\n", " | "))
db.query(PullRequest).filter_by(repo_name="test/repo").delete(); db.commit()
print("cleaned")
