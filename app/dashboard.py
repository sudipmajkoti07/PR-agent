import html
from typing import Optional
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.auth import require_dashboard_auth
from app.database import get_db
from app.db_service import (
    get_recent_reviews, get_recent_jobs, get_review, get_findings_for_review, count_findings_by_review,
    get_pr_files_for_review,
)
from app.schemas import SEVERITY_ORDER, SEVERITY_ICON

router = APIRouter(dependencies=[Depends(require_dashboard_auth)])

CSS = """
:root{--bg:#0b1020;--card:#131a2e;--line:#232c47;--txt:#e6e9f5;--mut:#8b94b3;--acc:#7c8cff}
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,Segoe UI,sans-serif;background:
radial-gradient(1200px 600px at 10% -10%,#1b2450 0,transparent 60%),var(--bg);color:var(--txt)}
.wrap{max-width:1100px;margin:0 auto;padding:40px 20px}
h1{font-size:28px;margin:0 0 4px}.sub{color:var(--mut);margin-bottom:28px}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden;
box-shadow:0 10px 30px rgba(0,0,0,.25)}
table{width:100%;border-collapse:collapse}th,td{padding:13px 16px;text-align:left;
border-bottom:1px solid var(--line);vertical-align:top;font-size:14px}
th{color:var(--mut);font-weight:600;font-size:12px;text-transform:uppercase;letter-spacing:.06em}
tr:last-child td{border-bottom:none}tbody tr:hover{background:#171f38}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:600;
margin-right:4px;border:1px solid var(--line)}
.critical{background:#3a1520;color:#ff7b8a}.high{background:#3a2315;color:#ffa86b}
.medium{background:#38331a;color:#f2d35c}.low{background:#142a3d;color:#6bb8ff}.info{background:#222838;color:#aab3cf}
.ok{background:#12301f;color:#6be39b}.bad{background:#3a1520;color:#ff7b8a}
.mut{color:var(--mut)}code{background:#0d1328;padding:2px 6px;border-radius:6px;font-size:13px}
.back{display:inline-block;margin-bottom:18px}.sec{margin:26px 0 12px;font-size:18px}
.summary{white-space:pre-wrap;padding:18px;line-height:1.55;font-size:14px}
.snip{margin:6px 0 0;padding:8px 10px;background:#0d1328;border:1px solid var(--line);border-radius:6px;
overflow-x:auto;font-size:12px;line-height:1.45}
.file-details{padding:10px 16px;border-bottom:1px solid var(--line)}
.file-details:last-child{border-bottom:none}
.file-details summary{cursor:pointer;font-size:13px;font-weight:600}
.filters{display:flex;gap:10px;margin-bottom:18px;flex-wrap:wrap}
.filters input,.filters select,.filters button{background:var(--card);color:var(--txt);border:1px solid var(--line);
border-radius:8px;padding:8px 12px;font-size:13px}.filters button{background:#232f5b;cursor:pointer;font-weight:600}
"""


def _safe_https_url(url: Optional[str]) -> Optional[str]:
    """Allows only `https://` URLs with a host (blocks `javascript:`, `data:`, `http:`, protocol-relative)."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    return cleaned


def _sev_class(severity: Optional[str]) -> str:
    return severity if severity in SEVERITY_ORDER else "info"


def _page(title: str, body: str) -> HTMLResponse:
    return HTMLResponse(
        f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='description' content='PR Agent review history dashboard'>"
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head>"
        f"<body><main class='wrap'>{body}</main></body></html>"
    )


def _sev_pills(counts: dict) -> str:
    if not counts:
        return "<span class='pill ok'>no findings</span>"
    return "".join(
        f"<span class='pill {s}'>{counts[s]} {s}</span>" for s in SEVERITY_ORDER if s in counts
    )


def _telemetry_cell(r) -> str:
    elapsed = getattr(r, "elapsed_seconds", None)
    in_tok = getattr(r, "input_tokens", None)
    out_tok = getattr(r, "output_tokens", None)
    calls = getattr(r, "llm_calls", None)
    parts = []
    if elapsed is not None:
        parts.append(f"{elapsed:.1f}s")
    if in_tok is not None or out_tok is not None:
        parts.append(f"{(in_tok or 0) + (out_tok or 0):,} tok")
    elif calls is not None:
        parts.append(f"{calls} calls")
    return " · ".join(parts) if parts else "—"


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(
    limit: int = Query(50, ge=1, le=500),
    repo: Optional[str] = None,
    status: Optional[str] = None,
    db: Session = Depends(get_db),
):
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")
    try:
        reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status)
    except TypeError:
        reviews = get_recent_reviews(db, limit=limit)
    if repo:
        reviews = [r for r in reviews if repo.lower() in (r.repo_name or "").lower()]
    if status:
        reviews = [r for r in reviews if (r.status or "") == status]
    counts = count_findings_by_review(db, [r.id for r in reviews])
    rows = "".join(
        f"<tr><td><a href='/dashboard/review/{r.id}'>#{r.id}</a></td>"
        f"<td>{html.escape(r.repo_name)}</td>"
        f"<td>PR #{r.pr_number}</td>"
        f"<td>{html.escape(r.action or '')}</td>"
        f"<td>{_sev_pills(counts.get(r.id, {}))}</td>"
        f"<td class='mut'>{_telemetry_cell(r)}</td>"
        f"<td><span class='pill {'ok' if r.status == 'posted' else 'bad'}'>{html.escape(r.status or '')}</span></td>"
        f"<td class='mut'>{r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else ''}</td></tr>"
        for r in reviews
    ) or "<tr><td colspan='8' class='mut'>No reviews yet.</td></tr>"

    try:
        try:
            jobs = get_recent_jobs(db, limit=10, repo=repo)
        except TypeError:
            jobs = get_recent_jobs(db, limit=10)
        if repo:
            jobs = [j for j in jobs if repo.lower() in (j.repo_name or "").lower()]
    except Exception:
        jobs = []
    job_rows = "".join(
        f"<tr><td>#{j.id}</td><td>{html.escape(j.repo_name or '')}</td><td>PR #{j.pr_number or ''}</td>"
        f"<td>{html.escape(j.action or '')}</td>"
        f"<td><span class='pill {'ok' if j.status == 'done' else ('bad' if j.status == 'failed' else 'info')}'>"
        f"{html.escape(j.status or '')}</span></td>"
        f"<td>{j.attempts or 0}</td>"
        f"<td class='mut'>{html.escape((j.last_error or '')[:80])}</td></tr>"
        for j in jobs
    ) or "<tr><td colspan='7' class='mut'>No queued jobs recorded.</td></tr>"

    filter_bar = (
        "<form class='filters' method='get' action='/dashboard'>"
        f"<input type='text' name='repo' placeholder='Filter by repo (e.g. org/repo)' value='{html.escape(repo or '')}'>"
        "<select name='status'><option value=''>All statuses</option>"
        f"<option value='posted'{' selected' if status == 'posted' else ''}>posted</option>"
        f"<option value='failed_to_post'{' selected' if status == 'failed_to_post' else ''}>failed_to_post</option>"
        "</select><button type='submit'>Filter</button></form>"
    )
    body = (
        "<h1>PR Review History</h1><div class='sub'>Multi-agent reviews stored in PostgreSQL</div>"
        f"{filter_bar}"
        "<div class='card'><table><thead><tr><th>Review</th><th>Repository</th><th>PR</th><th>Event</th>"
        f"<th>Findings</th><th>Telemetry</th><th>Status</th><th>Date</th></tr></thead><tbody>{rows}</tbody></table></div>"
        "<h2 class='sec'>Job Queue Status</h2>"
        "<div class='card'><table><thead><tr><th>Job</th><th>Repository</th><th>PR</th><th>Action</th>"
        f"<th>Status</th><th>Attempts</th><th>Last Error</th></tr></thead><tbody>{job_rows}</tbody></table></div>"
    )
    return _page("PR Review History", body)


def _snippet_html(pf, line: Optional[int], window: int = 2) -> str:
    if not pf or not line or not getattr(pf, "content", None):
        return ""
    src_lines = pf.content.splitlines()
    if line < 1 or line > len(src_lines):
        return ""
    start = max(1, line - window)
    end = min(len(src_lines), line + window)
    block = "\n".join(
        f"{'>' if idx == line else ' '} {idx:4d} | {html.escape(src_lines[idx - 1])}"
        for idx in range(start, end + 1)
    )
    return f"<pre class='snip'>{block}</pre>"


@router.get("/dashboard/review/{review_id}", response_class=HTMLResponse)
def dashboard_review(review_id: int, db: Session = Depends(get_db)):
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")
    review = get_review(db, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")
    try:
        raw_files = get_pr_files_for_review(db, review.repo_name, review.pr_number, getattr(review, "commit_sha", None))
        pr_files = [pf for pf in (raw_files or []) if isinstance(getattr(pf, "filename", None), str)]
    except Exception:
        pr_files = []
    files_by_name = {pf.filename: pf for pf in pr_files}

    findings = sorted(
        get_findings_for_review(db, review_id),
        key=lambda f: (
            SEVERITY_ORDER.get(f.severity, 9),
            -(getattr(f, "confidence", None) if getattr(f, "confidence", None) is not None else 0.0),
            f.file,
            f.line or 0,
        ),
    )
    rows = "".join(
        f"<tr><td><span class='pill {_sev_class(f.severity)}'>{SEVERITY_ICON.get(f.severity, '')} {html.escape(f.severity or '')}</span></td>"
        f"<td><code>{html.escape(f.file)}{':' + str(f.line) if f.line else ''}</code>"
        f"{' 💬' if f.posted_inline else ''}</td>"
        f"<td>{html.escape(f.category or '')}<div class='mut'>{html.escape(f.agent or '')}</div>"
        f"{'<div class=mut>confidence: ' + f'{f.confidence:.2f}' + '</div>' if getattr(f, 'confidence', None) is not None else ''}"
        f"</td>"
        f"<td>{html.escape(f.message)}"
        f"{'<div class=mut>⚠️ needs human review</div>' if getattr(f, 'needs_human_review', False) else ''}"
        f"{'<div class=mut>💡 ' + html.escape(f.suggestion) + '</div>' if f.suggestion else ''}"
        f"{'<div class=mut>tool: ' + html.escape(f.tool_ref) + '</div>' if f.tool_ref else ''}"
        f"{'<div class=mut>note: ' + html.escape(f.resolution_note) + '</div>' if f.resolution_note else ''}"
        f"{_snippet_html(files_by_name.get(f.file), f.line)}"
        f"</td></tr>"
        for f in findings
    ) or "<tr><td colspan='4' class='mut'>No findings stored for this review.</td></tr>"
    safe_url = _safe_https_url(review.pull_request.pr_url) if review.pull_request else None
    link = (
        f"<a href='{html.escape(safe_url, quote=True)}' rel='noopener noreferrer' target='_blank'>open on GitHub</a>"
        if safe_url else ""
    )
    telem_parts = []
    if getattr(review, "elapsed_seconds", None) is not None:
        telem_parts.append(f"latency <code>{review.elapsed_seconds:.1f}s</code>")
    if getattr(review, "llm_calls", None) is not None:
        telem_parts.append(f"LLM calls <code>{review.llm_calls}</code>")
    if getattr(review, "input_tokens", None) is not None or getattr(review, "output_tokens", None) is not None:
        in_t = getattr(review, "input_tokens", 0) or 0
        out_t = getattr(review, "output_tokens", 0) or 0
        telem_parts.append(f"tokens <code>{in_t:,} in / {out_t:,} out</code>")
    telem_info = (" · " + " · ".join(telem_parts)) if telem_parts else ""
    files_section = ""
    if pr_files:
        file_items = "".join(
            f"<details class='file-details'><summary><code>{html.escape(pf.filename)}</code> "
            f"<span class='pill {'info' if pf.status == 'context' else 'low'}'>"
            f"{html.escape(pf.status or 'modified')}</span></summary>"
            f"<pre class='snip'>{html.escape((pf.patch or pf.content or '')[:4000])}</pre></details>"
            for pf in pr_files
        )
        files_section = (
            "<h2 class='sec'>Stored PR &amp; Context Files</h2>"
            f"<div class='card'>{file_items}</div>"
        )
    body = (
        "<a class='back' href='/dashboard'>← All reviews</a>"
        f"<h1>{html.escape(review.repo_name)} · PR #{review.pr_number}</h1>"
        f"<div class='sub'>{html.escape(review.pull_request.title or '') if review.pull_request else ''} "
        f"· commit <code>{html.escape((review.commit_sha or '')[:8])}</code> · "
        f"{review.created_at.strftime('%Y-%m-%d %H:%M') if review.created_at else ''}{telem_info} {link}</div>"
        "<h2 class='sec'>Findings (ordered by severity)</h2>"
        "<div class='card'><table><thead><tr><th>Severity</th><th>Location</th><th>Category</th>"
        f"<th>Issue</th></tr></thead><tbody>{rows}</tbody></table></div>"
        f"{files_section}"
        "<h2 class='sec'>Summary comment</h2>"
        f"<div class='card'><div class='summary'>{html.escape(review.summary_report)}</div></div>"
    )
    return _page(f"Review #{review.id}", body)
