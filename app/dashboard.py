import html
import json
from typing import List, Optional
from urllib.parse import parse_qs, urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_dashboard_auth
from app.database import get_db
from app.db_service import (
    get_recent_reviews, get_recent_jobs, get_review, get_findings_for_review, count_findings_by_review,
    get_pr_files_for_review, get_conflict_resolutions, get_active_resolve_job, get_pr_installation_id,
    parse_conflict_analysis,
)
from app.github_integration import get_installation_id_for_repo
from app.job_queue import enqueue_review
from app.review_service import DASHBOARD_RESOLVE_MODES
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
.conflict{background:#3b1c26;color:#ff8a9b;border-color:#6e2d3f}
.mut{color:var(--mut)}code{background:#0d1328;padding:2px 6px;border-radius:6px;font-size:13px}
.back{display:inline-block;margin-bottom:18px}.sec{margin:26px 0 12px;font-size:18px}
.summary{white-space:pre-wrap;padding:18px;line-height:1.55;font-size:14px}
.snip{margin:6px 0 0;padding:8px 10px;background:#0d1328;border:1px solid var(--line);border-radius:6px;
overflow-x:auto;font-size:12px;line-height:1.45}
.snip.resolved{border-color:#266341;background:#0c1b16}
.file-details{padding:10px 16px;border-bottom:1px solid var(--line)}
.file-details:last-child{border-bottom:none}
.file-details summary{cursor:pointer;font-size:13px;font-weight:600}
.filters{display:flex;gap:10px;margin-bottom:18px;flex-wrap:wrap}
.filters input,.filters select,.filters button{background:var(--card);color:var(--txt);border:1px solid var(--line);
border-radius:8px;padding:8px 12px;font-size:13px}.filters button{background:#232f5b;cursor:pointer;font-weight:600}
.banner{padding:12px 16px;border-radius:10px;margin-bottom:18px;font-size:13px;border:1px solid var(--line)}
.banner.ok{background:#12301f;color:#6be39b;border-color:#266341}
.banner.bad{background:#3a1520;color:#ff7b8a;border-color:#6e2d3f}
.banner.info{background:#172242;color:#b7c5ff;border-color:#32467c}
.conflict-bar{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap;
padding:14px 16px;border-bottom:1px solid var(--line)}
.conflict-bar:last-child{border-bottom:none}
.actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.actions form{margin:0}
.btn{display:inline-block;background:#1d2747;color:var(--txt);border:1px solid var(--line);border-radius:8px;
padding:7px 12px;font-size:13px;font-weight:600;cursor:pointer;text-decoration:none}
.btn:hover{background:#263460;text-decoration:none}
.btn-primary{background:#3a4bc0;border-color:#5669e0;color:#fff}
.btn-primary:hover{background:#4758d1}
.hunk{margin:12px 0;padding:12px;background:#0f162b;border:1px solid var(--line);border-radius:10px}
.hunk-hdr{font-size:12px;color:var(--mut);margin-bottom:8px}
.hunk-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
@media(max-width:760px){.hunk-grid{grid-template-columns:1fr}}
.hunk-lbl{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--mut);margin-bottom:4px}
.res-box{margin-top:10px;padding-top:10px;border-top:1px solid var(--line)}
.note{margin:8px 0;font-size:13px;color:var(--mut)}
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


def _has_conflict(r) -> bool:
    if getattr(r, "has_merge_conflict", None) is True:
        return True
    return bool(parse_conflict_analysis(getattr(r, "conflict_analysis", None)))


def _conflict_pill(r) -> str:
    files = parse_conflict_analysis(getattr(r, "conflict_analysis", None))
    if not _has_conflict(r):
        return ""
    if files:
        n = len(files)
        label = f"⚠️ {n} conflict file" + ("" if n == 1 else "s")
    else:
        label = "⚠️ conflict"
    return f" <span class='pill conflict'>{label}</span>"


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
    conflicts: Optional[str] = None,
    db: Session = Depends(get_db),
):
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")
    conflicts_only = (conflicts or "").strip().lower() in ("1", "true", "yes", "only")
    try:
        reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status, conflicts_only=conflicts_only)
    except TypeError:
        try:
            reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status)
        except TypeError:
            reviews = get_recent_reviews(db, limit=limit)
    if repo:
        reviews = [r for r in reviews if repo.lower() in (r.repo_name or "").lower()]
    if status:
        reviews = [r for r in reviews if (r.status or "") == status]
    if conflicts_only:
        reviews = [r for r in reviews if _has_conflict(r)]
    counts = count_findings_by_review(db, [r.id for r in reviews])
    rows = "".join(
        f"<tr><td><a href='/dashboard/review/{r.id}'>#{r.id}</a></td>"
        f"<td>{html.escape(r.repo_name)}</td>"
        f"<td>PR #{r.pr_number}{_conflict_pill(r)}</td>"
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
        "</select>"
        "<select name='conflicts'><option value=''>All PRs</option>"
        f"<option value='1'{' selected' if conflicts_only else ''}>With conflicts only</option>"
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


def _notice_banner(notice: Optional[str], error: Optional[str], job_id: Optional[int]) -> str:
    jid = f" (Job #{job_id})" if job_id else ""
    if error == "merged":
        return "<div class='banner bad'>Cannot resolve conflicts on a merged pull request.</div>"
    if error == "no_installation":
        return (
            "<div class='banner bad'>GitHub App installation ID was not found for this repository. "
            "Verify the app is installed and configured before resolving from the dashboard.</div>"
        )
    if notice == "queued_dry_run":
        return (
            f"<div class='banner info'>Conflict analysis (dry-run) queued{jid}. "
            "Refresh this page in a few seconds to see the hunks and AI suggestions.</div>"
        )
    if notice == "queued_helper":
        return (
            f"<div class='banner ok'>Helper PR conflict resolution queued{jid}. "
            "Refresh this page in a few seconds for the resolution PR link.</div>"
        )
    if notice == "already_running":
        return f"<div class='banner info'>A conflict resolution job{jid} is already queued or running for this PR.</div>"
    return ""


def _resolution_status_class(status: Optional[str]) -> str:
    if status in ("pr_created", "committed", "no_conflicts"):
        return "ok"
    if status == "dry_run":
        return "info"
    return "bad"


def _render_conflict_files(conflict_files: List[dict]) -> str:
    if not conflict_files:
        return ""
    open_attr = " open" if len(conflict_files) <= 3 else ""
    blocks = []
    for cf in conflict_files:
        fn = html.escape(str(cf.get("filename") or ""))
        ctype = html.escape(str(cf.get("conflict_type") or "content"))
        hunks = cf.get("hunks") or []
        res_by_idx = {r.get("hunk_index"): r for r in (cf.get("resolutions") or []) if isinstance(r, dict)}
        if cf.get("has_redacted_secret"):
            badge = "<span class='pill bad'>🔒 secret redacted</span>"
        elif cf.get("syntax_error") or cf.get("resolution_error"):
            badge = "<span class='pill bad'>⚠️ manual required</span>"
        elif res_by_idx:
            badge = (
                "<span class='pill medium'>⚠️ needs review</span>"
                if cf.get("needs_human_review")
                else "<span class='pill ok'>✅ AI suggestion ready</span>"
            )
        else:
            badge = "<span class='pill info'>detected only</span>"

        inner: List[str] = []
        if cf.get("file_summary"):
            inner.append(f"<div class='note'>{html.escape(str(cf['file_summary']))}</div>")
        if cf.get("has_redacted_secret"):
            inner.append("<div class='note'>🔒 Contains redacted secret(s); automatic commit is disabled for safety.</div>")
        if cf.get("syntax_error"):
            inner.append(f"<div class='note'>⚠️ Syntax check failed: <code>{html.escape(str(cf['syntax_error']))}</code></div>")
        if cf.get("resolution_error"):
            inner.append(f"<div class='note'>⚠️ {html.escape(str(cf['resolution_error']))}</div>")
        if cf.get("truncated"):
            inner.append("<div class='note'>ℹ️ Hunk code truncated to fit storage limits; run dry-run for full output.</div>")

        for idx, h in enumerate(hunks):
            if not isinstance(h, dict):
                continue
            h_idx = h.get("hunk_index", idx)
            ours_s, ours_e = h.get("ours_start_line", 1), h.get("ours_end_line", 1)
            theirs_s, theirs_e = h.get("theirs_start_line", 1), h.get("theirs_end_line", 1)
            ours_lbl = html.escape(str(h.get("ours_label") or "PR branch"))
            theirs_lbl = html.escape(str(h.get("theirs_label") or "Base branch"))
            h_ctype = html.escape(str(h.get("conflict_type") or ctype))
            hdr = (
                f"<div class='hunk-hdr'>Hunk #{h_idx + 1} · <code>{h_ctype}</code> · "
                f"PR L{ours_s}-{ours_e} vs base L{theirs_s}-{theirs_e}</div>"
            )
            grid = ""
            if "ours_code" in h or "theirs_code" in h:
                ours_code = html.escape(str(h.get("ours_code") or "")[:4000])
                theirs_code = html.escape(str(h.get("theirs_code") or "")[:4000])
                grid = (
                    "<div class='hunk-grid'>"
                    f"<div><div class='hunk-lbl'>PR ({ours_lbl})</div><pre class='snip'>{ours_code or '(empty)'}</pre></div>"
                    f"<div><div class='hunk-lbl'>Base ({theirs_lbl})</div><pre class='snip'>{theirs_code or '(empty)'}</pre></div>"
                    "</div>"
                )
            res_html = ""
            res = res_by_idx.get(h_idx)
            if res:
                strat = html.escape(str(res.get("strategy") or "merge"))
                conf = float(res.get("confidence") or 0.0)
                flag = " · ⚠️ needs human review" if res.get("needs_human_review") else ""
                expl = html.escape(str(res.get("explanation") or ""))
                code = html.escape(str(res.get("resolved_code") or "")[:4000])
                res_html = (
                    "<div class='res-box'>"
                    f"<div class='hunk-lbl'>💡 AI Suggested Resolution · <code>{strat}</code> · "
                    f"confidence {conf:.2f}{flag}</div>"
                    f"{'<div class=note>' + expl + '</div>' if expl else ''}"
                    f"<pre class='snip resolved'>{code}</pre>"
                    "</div>"
                )
            inner.append(f"<div class='hunk'>{hdr}{grid}{res_html}</div>")

        blocks.append(
            f"<details class='file-details'{open_attr}><summary><code>{fn}</code> "
            f"<span class='pill low'>{ctype}</span> "
            f"<span class='mut'>{len(hunks)} hunk(s)</span> {badge}</summary>"
            f"{''.join(inner)}</details>"
        )
    return "".join(blocks)


def _conflicts_section(review, resolutions: list, active_job) -> str:
    is_merged = (review.action or "") == "merged"
    review_conflicts = parse_conflict_analysis(getattr(review, "conflict_analysis", None))
    displayed_conflicts = review_conflicts
    analysis_source = ""
    if resolutions:
        latest = resolutions[0]
        latest_files = parse_conflict_analysis(getattr(latest, "conflict_analysis", None))
        if latest_files:
            displayed_conflicts = latest_files
            analysis_source = f" (from resolution run #{latest.id})"

    has_conflict = bool(getattr(review, "has_merge_conflict", False)) or bool(displayed_conflicts)
    if is_merged and not has_conflict and not resolutions:
        return ""

    latest_pr_link = ""
    for res in resolutions:
        url = _safe_https_url(getattr(res, "resolution_pr_url", None))
        if url:
            latest_pr_link = (
                f" <a class='btn' href='{html.escape(url, quote=True)}' rel='noopener noreferrer' "
                "target='_blank'>Open Helper PR ↗</a>"
            )
            break

    if displayed_conflicts:
        total_hunks = sum(len(cf.get("hunks") or []) for cf in displayed_conflicts)
        status_html = (
            f"<span class='pill conflict'>⚠️ {len(displayed_conflicts)} conflicted file(s)</span> "
            f"<span class='mut'>{total_hunks} hunk(s){html.escape(analysis_source)}</span>"
        )
    elif resolutions and getattr(resolutions[0], "status", None) == "no_conflicts":
        status_html = "<span class='pill ok'>✅ No conflicts</span> <span class='mut'>on latest check</span>"
    elif has_conflict:
        status_html = (
            "<span class='pill conflict'>⚠️ Merge conflict detected</span> "
            "<span class='mut'>Run dry-run analysis to view hunks and AI suggestions.</span>"
        )
    elif getattr(review, "has_merge_conflict", None) is False:
        status_html = "<span class='pill ok'>✅ Clean at review time</span>"
    else:
        status_html = "<span class='mut'>Conflict status not recorded for this review.</span>"

    actions_html = ""
    if not is_merged:
        if active_job is not None:
            actions_html = (
                "<div class='actions'>"
                f"<span class='pill info'>⏳ Resolve job #{active_job.id} ({html.escape(active_job.status)})</span>"
                f"<a class='btn' href='/dashboard/review/{review.id}'>Refresh</a>"
                f"{latest_pr_link}</div>"
            )
        else:
            actions_html = (
                "<div class='actions'>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve'>"
                "<input type='hidden' name='mode' value='dry_run'>"
                "<button class='btn' type='submit'>Analyze conflicts (dry-run)</button></form>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve'>"
                "<input type='hidden' name='mode' value='helper'>"
                "<button class='btn btn-primary' type='submit'>Resolve via Helper PR</button></form>"
                f"{latest_pr_link}</div>"
            )

    files_html = _render_conflict_files(displayed_conflicts)

    history_html = ""
    if resolutions:
        hist_rows = []
        for r in resolutions:
            st = getattr(r, "status", "") or ""
            url = _safe_https_url(getattr(r, "resolution_pr_url", None))
            details: List[str] = []
            if url:
                details.append(
                    f"<a href='{html.escape(url, quote=True)}' rel='noopener noreferrer' target='_blank'>Helper PR ↗</a>"
                )
            if getattr(r, "branch", None):
                sha = (getattr(r, "commit_sha", None) or "")[:7]
                branch_txt = f"<code>{html.escape(r.branch)}</code>" + (f" (<code>{html.escape(sha)}</code>)" if sha else "")
                details.append(branch_txt)
            if getattr(r, "message", None):
                details.append(html.escape(str(r.message)[:240]))
            ts = r.created_at.strftime("%Y-%m-%d %H:%M") if getattr(r, "created_at", None) else ""
            hist_rows.append(
                f"<tr><td>#{r.id}</td>"
                f"<td>{html.escape(str(getattr(r, 'source', '') or ''))}</td>"
                f"<td><code>{html.escape(str(getattr(r, 'mode', '') or ''))}</code></td>"
                f"<td><span class='pill {_resolution_status_class(st)}'>{html.escape(st)}</span></td>"
                f"<td>{' · '.join(details) if details else '—'}</td>"
                f"<td class='mut'>{ts}</td></tr>"
            )
        history_html = (
            "<h3 class='sec' style='font-size:15px;margin-top:18px'>Conflict Resolution History</h3>"
            "<div class='card'><table><thead><tr><th>Run</th><th>Source</th><th>Mode</th>"
            "<th>Status</th><th>Details</th><th>Date</th></tr></thead>"
            f"<tbody>{''.join(hist_rows)}</tbody></table></div>"
        )

    return (
        "<h2 class='sec'>Merge Conflicts</h2>"
        f"<div class='card'><div class='conflict-bar'><div>{status_html}</div>{actions_html}</div>"
        f"{files_html}</div>"
        f"{history_html}"
    )


@router.get("/dashboard/review/{review_id}", response_class=HTMLResponse)
def dashboard_review(
    review_id: int,
    notice: Optional[str] = None,
    error: Optional[str] = None,
    job_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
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

    try:
        raw_res = get_conflict_resolutions(db, review.repo_name, review.pr_number, limit=10)
        resolutions = [r for r in (raw_res or []) if isinstance(getattr(r, "status", None), str)]
    except Exception:
        resolutions = []
    try:
        raw_job = get_active_resolve_job(db, review.repo_name, review.pr_number)
        active_job = (
            raw_job
            if isinstance(getattr(raw_job, "id", None), int) and isinstance(getattr(raw_job, "status", None), str)
            else None
        )
    except Exception:
        active_job = None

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
    banner_html = _notice_banner(notice, error, job_id)
    conflicts_html = _conflicts_section(review, resolutions, active_job)
    body = (
        "<a class='back' href='/dashboard'>← All reviews</a>"
        f"{banner_html}"
        f"<h1>{html.escape(review.repo_name)} · PR #{review.pr_number}{_conflict_pill(review)}</h1>"
        f"<div class='sub'>{html.escape(review.pull_request.title or '') if review.pull_request else ''} "
        f"· commit <code>{html.escape((review.commit_sha or '')[:8])}</code> · "
        f"{review.created_at.strftime('%Y-%m-%d %H:%M') if review.created_at else ''}{telem_info} {link}</div>"
        f"{conflicts_html}"
        "<h2 class='sec'>Findings (ordered by severity)</h2>"
        "<div class='card'><table><thead><tr><th>Severity</th><th>Location</th><th>Category</th>"
        f"<th>Issue</th></tr></thead><tbody>{rows}</tbody></table></div>"
        f"{files_section}"
        "<h2 class='sec'>Summary comment</h2>"
        f"<div class='card'><div class='summary'>{html.escape(review.summary_report)}</div></div>"
    )
    return _page(f"Review #{review.id}", body)


@router.post("/dashboard/review/{review_id}/resolve")
async def dashboard_resolve_conflicts(
    review_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """Queues a conflict analysis (dry-run) or helper-PR resolution job from the dashboard."""
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")

    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.url.netloc.lower():
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")

    mode = request.query_params.get("mode")
    if not mode:
        raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
        ctype = (request.headers.get("content-type") or "").lower()
        if "application/json" in ctype and raw_body:
            try:
                data = json.loads(raw_body)
                if isinstance(data, dict):
                    mode = data.get("mode")
            except ValueError:
                pass
        elif raw_body:
            parsed = parse_qs(raw_body, keep_blank_values=False)
            vals = parsed.get("mode")
            if vals:
                mode = vals[0]
    mode = (str(mode) if mode is not None else "helper").strip().lower()
    if mode not in DASHBOARD_RESOLVE_MODES:
        raise HTTPException(
            status_code=400,
            detail="Only 'dry_run' and 'helper' modes are allowed from the dashboard.",
        )

    review = get_review(db, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    if (review.action or "") == "merged":
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=merged", status_code=303)

    try:
        active = get_active_resolve_job(db, review.repo_name, review.pr_number)
        if not (isinstance(getattr(active, "id", None), int) and isinstance(getattr(active, "status", None), str)):
            active = None
    except Exception:
        active = None
    if active is not None:
        return RedirectResponse(
            url=f"/dashboard/review/{review_id}?notice=already_running&job_id={active.id}",
            status_code=303,
        )

    pr_obj = getattr(review, "pull_request", None)
    inst_id = getattr(pr_obj, "installation_id", None) if pr_obj is not None else None
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_pr_installation_id(db, review.repo_name, review.pr_number)
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_installation_id_for_repo(review.repo_name)
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=no_installation", status_code=303)

    job_payload = {
        "action": "resolve_conflicts",
        "repository": {"full_name": review.repo_name},
        "installation": {"id": int(inst_id)},
        "pull_request": {
            "number": review.pr_number,
            "title": getattr(pr_obj, "title", None) if pr_obj is not None else None,
            "html_url": getattr(pr_obj, "pr_url", None) if pr_obj is not None else None,
        },
        "command": {
            "name": "resolve",
            "mode": mode,
            "source": "dashboard",
            "raw": f"dashboard:{mode}",
            "user": "dashboard",
        },
    }
    job = enqueue_review(db, job_payload, action="resolve_conflicts")
    return RedirectResponse(
        url=f"/dashboard/review/{review_id}?notice=queued_{mode}&job_id={job.id}",
        status_code=303,
    )
