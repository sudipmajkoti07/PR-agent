import html
import json
import re
from typing import Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlencode, urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_dashboard_auth
from app.dashboard_ui import (
    BODY_SCRIPT,
    CSS,
    HEAD_SCRIPT,
    ICO_ALERT,
    ICO_BACK,
    ICO_BRAND,
    ICO_CHECK,
    ICO_CHEVRON,
    ICO_CHEVRON_DOWN,
    ICO_COMMENT,
    ICO_COPY,
    ICO_EXT,
    ICO_FILE,
    ICO_INFO,
    ICO_LOCK,
    ICO_MERGE,
    ICO_MOON,
    ICO_REFRESH,
    ICO_SEARCH,
    ICO_SLIDERS,
    ICO_SPARK,
    ICO_SUN,
    diff_line_stats,
    format_inline_markdown,
    render_diff_html,
    render_markdown,
    render_numbered_code,
    safe_https_url,
)
from app.database import get_db
from app.db_service import (
    get_recent_reviews,
    get_recent_jobs,
    get_review,
    get_findings_for_review,
    count_findings_by_review,
    get_pr_files_for_review,
    get_conflict_resolutions,
    get_active_resolve_job,
    get_pr_installation_id,
    get_static_results,
    has_merged_review,
    parse_conflict_analysis,
)
from app.github_integration import (
    VALID_MERGE_METHODS,
    get_installation_id_for_repo,
    merge_pull_request,
)
from app.job_queue import enqueue_review
from app.review_service import DASHBOARD_RESOLVE_MODES
from app.schemas import SEVERITY_ORDER, SEVERITY_ICON  # noqa: F401

router = APIRouter(dependencies=[Depends(require_dashboard_auth)])

_safe_https_url = safe_https_url
_HEX_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_MERGE_METHOD_LABELS = {
    "merge": "merge commit",
    "squash": "squash and merge",
    "rebase": "rebase and merge",
}


def _safe_sha(value: Optional[str]) -> Optional[str]:
    if not value or not isinstance(value, str):
        return None
    cleaned = value.strip()
    return cleaned if _HEX_SHA_RE.match(cleaned) else None


def _is_truthy(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _resolve_installation_id(db: Session, review) -> Optional[int]:
    pr_obj = getattr(review, "pull_request", None)
    inst_id = getattr(pr_obj, "installation_id", None) if pr_obj is not None else None
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_pr_installation_id(db, review.repo_name, review.pr_number)
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_installation_id_for_repo(review.repo_name)
    if isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0:
        return int(inst_id)
    return None


async def _read_request_params(request: Request) -> Dict[str, str]:
    """Parses parameters from query string, JSON object body, or form-urlencoded body."""
    params: Dict[str, str] = {}
    raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype and raw_body:
        try:
            data = json.loads(raw_body)
            if isinstance(data, dict):
                for k, v in data.items():
                    if v is not None:
                        params[str(k)] = v if isinstance(v, str) else ("true" if v is True else ("false" if v is False else str(v)))
        except ValueError:
            pass
    elif raw_body:
        parsed = parse_qs(raw_body, keep_blank_values=False)
        for k, vals in parsed.items():
            if vals:
                params[str(k)] = vals[0]
    for k, v in request.query_params.items():
        if k not in params and v is not None:
            params[str(k)] = v
    return params


def _sev_class(severity: Optional[str]) -> str:
    return severity if severity in SEVERITY_ORDER else "info"


def _safe_str(value) -> str:
    """Safely extracts a real string attribute (guards against MagicMock attributes in unit tests)."""
    return value if isinstance(value, str) else ""


def _page(
    title: str,
    body: str,
    active_nav: str = "reviews",
    queue_dot: str = "",
) -> HTMLResponse:
    reviews_cls = "nav-link active" if active_nav in ("reviews", "detail") else "nav-link"
    queue_href = "#queue" if active_nav == "reviews" else "/dashboard#queue"
    topbar = (
        "<header class='topbar-shell'>"
        "<nav class='topbar' aria-label='Primary'>"
        "<div class='nav-left'>"
        "<a class='brand' href='/dashboard'>"
        f"<span class='brand-mark'>{ICO_BRAND}</span>"
        "<span>PR Agent</span>"
        "</a>"
        "<div class='nav-links'>"
        f"<a class='{reviews_cls}' href='/dashboard'>Reviews</a>"
        f"<a class='nav-link' href='{queue_href}'>Queue{queue_dot}</a>"
        "</div>"
        "</div>"
        "<div class='nav-right'>"
        f"<a class='nav-text-link' href='/reviews' target='_blank' rel='noopener noreferrer'>API {ICO_EXT}</a>"
        f"<button id='theme-toggle' class='icon-btn' type='button' title='Toggle theme (t)' aria-label='Toggle theme'>{ICO_MOON}{ICO_SUN}</button>"
        "</div>"
        "</nav>"
        "</header>"
    )
    shortcuts_modal = (
        "<div id='shortcuts-modal' class='modal-backdrop' hidden role='dialog' aria-modal='true' aria-label='Keyboard shortcuts'>"
        "<div class='modal-card'>"
        "<div class='modal-head'><span>Keyboard Shortcuts</span>"
        "<button id='shortcuts-close' class='btn btn-xs btn-ghost' type='button'>Esc</button></div>"
        "<div class='shortcut-list'>"
        "<div class='shortcut-row'><span>Focus search</span><kbd class='kbd'>/</kbd></div>"
        "<div class='shortcut-row'><span>Toggle theme</span><kbd class='kbd'>t</kbd></div>"
        "<div class='shortcut-row'><span>Show shortcuts</span><kbd class='kbd'>?</kbd></div>"
        "<div class='shortcut-row'><span>Close / unfocus</span><kbd class='kbd'>Esc</kbd></div>"
        "</div></div></div>"
    )
    footer = (
        "<footer class='foot'>"
        "<span>PR Agent</span>"
        "<div class='foot-links'>"
        "<a href='/health' target='_blank' rel='noopener noreferrer'>Health</a>"
        "<a href='/reviews' target='_blank' rel='noopener noreferrer'>API</a>"
        "<button id='shortcuts-btn' type='button'>Shortcuts</button>"
        "</div>"
        "</footer>"
    )
    return HTMLResponse(
        f"<!doctype html><html lang='en' data-theme='light'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='theme-color' content='#ffffff'>"
        f"<meta name='description' content='PR Agent code review dashboard'>"
        f"<title>{html.escape(title)} · PR Agent</title>"
        "<link rel='preconnect' href='https://fonts.googleapis.com'>"
        "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
        "<link href='https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&display=swap' rel='stylesheet'>"
        f"<script>{HEAD_SCRIPT}</script>"
        f"<style>{CSS}</style></head>"
        f"<body>{topbar}<main class='wrap'>{body}{footer}</main>{shortcuts_modal}"
        f"<script>{BODY_SCRIPT}</script></body></html>"
    )


def _sev_pills(counts: dict) -> str:
    if not counts:
        return "<span class='clean-label'>no findings</span>"
    inner = "".join(
        f"<span class='sev-item {s}'><span class='dot'></span>{counts[s]} {s}</span>"
        for s in SEVERITY_ORDER if s in counts
    )
    return f"<div class='sev-list'>{inner}</div>"


def _severity_bar_html(sev_totals: Dict[str, int], neutral_when_empty: bool = False) -> str:
    """Proportional stacked severity hairline bar for the review detail summary."""
    total = sum(sev_totals.values())
    if total <= 0:
        seg_cls = "seg-neutral" if neutral_when_empty else "seg-ok"
        return f"<div class='kpi-bar' aria-hidden='true'><div class='kpi-bar-seg {seg_cls}' style='width:100%'></div></div>"
    segs = []
    for s in SEVERITY_ORDER:
        val = sev_totals.get(s, 0)
        if val > 0:
            pct = max(4.0, (val / total) * 100.0)
            segs.append(
                f"<div class='kpi-bar-seg seg-{s}' style='width:{pct:.1f}%' title='{val} {s}'></div>"
            )
    return f"<div class='kpi-bar' role='img' aria-label='Severity distribution'>{''.join(segs)}</div>"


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
        label = f"{n} conflict file" + ("" if n == 1 else "s")
    else:
        label = "conflict"
    return f"<span class='pill conflict'><span class='dot'></span>{label}</span>"


def _status_html(status: Optional[str]) -> str:
    st = status or ""
    if st == "posted":
        return "<span class='status-inline ok'><span class='dot'></span>posted</span>"
    return f"<span class='pill bad'><span class='dot'></span>{html.escape(st)}</span>"


def _job_status_html(status: str) -> str:
    if status == "done":
        return "<span class='status-inline ok'><span class='dot'></span>done</span>"
    if status == "failed":
        return "<span class='pill bad'><span class='dot'></span>failed</span>"
    if status == "running":
        return "<span class='status-inline low'><span class='dot'></span>running</span>"
    return f"<span class='status-inline'><span class='dot'></span>{html.escape(status or 'queued')}</span>"


def _telemetry_cell(r) -> str:
    elapsed = getattr(r, "elapsed_seconds", None)
    in_tok = getattr(r, "input_tokens", None)
    out_tok = getattr(r, "output_tokens", None)
    calls = getattr(r, "llm_calls", None)
    parts = []
    if isinstance(elapsed, (int, float)):
        parts.append(f"{elapsed:.1f}s")
    if isinstance(in_tok, int) or isinstance(out_tok, int):
        parts.append(f"{(in_tok or 0) + (out_tok or 0):,} tok")
    elif isinstance(calls, int):
        parts.append(f"{calls} calls")
    return " · ".join(parts) if parts else ""


def _telemetry_tooltip(r) -> str:
    parts = []
    calls = getattr(r, "llm_calls", None)
    in_tok = getattr(r, "input_tokens", None)
    out_tok = getattr(r, "output_tokens", None)
    if isinstance(calls, int):
        parts.append(f"{calls} LLM call" + ("" if calls == 1 else "s"))
    if isinstance(in_tok, int) or isinstance(out_tok, int):
        parts.append(f"{in_tok or 0:,} in / {out_tok or 0:,} out")
    return " · ".join(parts)


def _build_kpi_strip(reviews: list, counts: Dict[int, dict], jobs: list, conflicts_only: bool) -> str:
    total_reviews = len(reviews)
    posted_reviews = sum(1 for r in reviews if (r.status or "") == "posted")
    failed_reviews = total_reviews - posted_reviews
    unique_repos = len({r.repo_name for r in reviews if getattr(r, "repo_name", None)})

    if total_reviews:
        delivery_pct = int(round((posted_reviews / total_reviews) * 100))
        repo_txt = f" · {unique_repos} repo" + ("" if unique_repos == 1 else "s") if unique_repos else ""
        rate_note = f"{delivery_pct}% posted" + (f" · {failed_reviews} failed" if failed_reviews else "") + repo_txt
        rate_cls = "kpi-sub bad" if failed_reviews else "kpi-sub"
    else:
        rate_note = "No reviews yet"
        rate_cls = "kpi-sub"

    sev_totals: Dict[str, int] = {}
    for c in counts.values():
        for s, v in c.items():
            sev_totals[s] = sev_totals.get(s, 0) + v
    total_findings = sum(sev_totals.values())
    if total_findings == 0:
        findings_note = "All clean"
    else:
        findings_note = " · ".join(f"{sev_totals[s]} {s}" for s in SEVERITY_ORDER if sev_totals.get(s, 0) > 0)

    conflict_prs = sum(1 for r in reviews if _has_conflict(r))
    conflict_files_total = sum(
        len(parse_conflict_analysis(getattr(r, "conflict_analysis", None))) for r in reviews
    )
    conflict_href = "/dashboard" if conflicts_only else "/dashboard?conflicts=1"
    conflict_card_cls = "kpi kpi-active" if conflicts_only else "kpi"
    if conflicts_only:
        conflict_note = "Showing conflicts only"
        conflict_sub_cls = "kpi-sub"
    elif conflict_prs:
        file_part = f" · {conflict_files_total} file{'s' if conflict_files_total != 1 else ''}" if conflict_files_total else ""
        conflict_note = f"{conflict_prs} open{file_part}"
        conflict_sub_cls = "kpi-sub warn"
    else:
        conflict_note = "None open"
        conflict_sub_cls = "kpi-sub"

    latencies = [
        getattr(r, "elapsed_seconds", None)
        for r in reviews
        if isinstance(getattr(r, "elapsed_seconds", None), (int, float))
    ]
    total_tokens = sum(
        (getattr(r, "input_tokens", 0) or 0) + (getattr(r, "output_tokens", 0) or 0)
        for r in reviews
    )
    failed_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") == "failed")
    perf_val = f"{(sum(latencies) / len(latencies)):.1f}s" if latencies else "—"
    if failed_jobs:
        err_part = f"<span class='txt-bad'>{failed_jobs} failed job{'s' if failed_jobs != 1 else ''}</span>"
        perf_sub_html = f"{total_tokens:,} tokens · {err_part}" if total_tokens else err_part
        perf_sub_title = f"{total_tokens:,} tokens · {failed_jobs} failed jobs"
    elif total_tokens:
        perf_sub_html = f"{total_tokens:,} tokens"
        perf_sub_title = perf_sub_html
    else:
        perf_sub_html = "No telemetry yet"
        perf_sub_title = perf_sub_html

    return (
        "<section class='kpi-strip' aria-label='Summary metrics'>"
        "<div class='kpi'>"
        "<span class='kpi-label'>Reviews</span>"
        f"<span class='kpi-val'>{total_reviews}</span>"
        f"<span class='{rate_cls}' title='{html.escape(rate_note, quote=True)}'>{html.escape(rate_note)}</span>"
        "</div>"
        "<div class='kpi'>"
        "<span class='kpi-label'>Total Findings</span>"
        f"<span class='kpi-val'>{total_findings}</span>"
        f"<span class='kpi-sub' title='{html.escape(findings_note, quote=True)}'>{html.escape(findings_note)}</span>"
        "</div>"
        f"<a class='{conflict_card_cls}' href='{conflict_href}'>"
        "<span class='kpi-label'>Merge Conflicts</span>"
        f"<span class='kpi-val'>{conflict_prs}</span>"
        f"<span class='{conflict_sub_cls}'>{html.escape(conflict_note)}</span>"
        "</a>"
        "<div class='kpi'>"
        "<span class='kpi-label'>Avg Latency</span>"
        f"<span class='kpi-val'>{html.escape(perf_val)}</span>"
        f"<span class='kpi-sub' title='{html.escape(perf_sub_title, quote=True)}'>{perf_sub_html}</span>"
        "</div>"
        "</section>"
    )


def _render_job_error_cell(job) -> str:
    err = _safe_str(getattr(job, "last_error", None)).strip()
    if not err:
        return "<span class='mut'>—</span>"
    esc_full = html.escape(err)
    preview = html.escape(err[:76] + ("…" if len(err) > 76 else ""))
    box_id = f"job-err-{getattr(job, 'id', 'x')}"
    return (
        "<details class='err-details'>"
        f"<summary title='{html.escape(err, quote=True)}'>"
        f"<span class='err-preview'>{preview}</span>"
        "<span class='err-toggle-lbl'>Details</span>"
        "</summary>"
        f"<div id='{box_id}' class='err-full-box'>{esc_full}</div>"
        "<div class='err-actions'>"
        f"<button type='button' class='btn btn-xs' data-copy-target='{box_id}'>{ICO_COPY}<span class='copy-lbl'>Copy error</span></button>"
        "</div>"
        "</details>"
    )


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

    review_rows_list: List[str] = []
    for r in reviews:
        pr_obj = getattr(r, "pull_request", None)
        pr_title = _safe_str(getattr(pr_obj, "title", None)) if pr_obj is not None else ""
        pr_author = _safe_str(getattr(pr_obj, "author", None)) if pr_obj is not None else ""
        sha = _safe_str(getattr(r, "commit_sha", None))[:7]
        repo_esc = html.escape(r.repo_name or "")

        title_span = (
            f"<span class='pr-title' title='{html.escape(pr_title, quote=True)}'>{html.escape(pr_title)}</span>"
            if pr_title else ""
        )
        meta_bits = [f"<span>{repo_esc}</span>"]
        if r.action:
            meta_bits.append(f"<span class='sep'>·</span><span>{html.escape(r.action)}</span>")
        if pr_author:
            meta_bits.append(f"<span class='sep'>·</span><span>@{html.escape(pr_author)}</span>")
        if sha:
            meta_bits.append(f"<span class='sep'>·</span><span class='mono'>{html.escape(sha)}</span>")
        c_pill = _conflict_pill(r)
        if c_pill:
            meta_bits.append(c_pill)

        telem_text = _telemetry_cell(r)
        telem_tip = _telemetry_tooltip(r)
        telem_title_attr = f" title='{html.escape(telem_tip, quote=True)}'" if telem_tip else ""
        telem_sub = f"<div class='ts-sub'{telem_title_attr}>{telem_text}</div>" if telem_text else ""
        created_str = r.created_at.strftime("%Y-%m-%d %H:%M") if getattr(r, "created_at", None) else ""

        review_rows_list.append(
            f"<tr class='clickable-row' data-href='/dashboard/review/{r.id}'>"
            "<td class='pr-cell'>"
            f"<div class='pr-top'><a class='pr-link' href='/dashboard/review/{r.id}'>PR #{r.pr_number}</a>{title_span}</div>"
            f"<div class='pr-meta'>{''.join(meta_bits)}</div>"
            "</td>"
            f"<td>{_sev_pills(counts.get(r.id, {}))}</td>"
            f"<td>{_status_html(r.status)}</td>"
            f"<td class='col-num'><div class='ts'>{created_str}</div>{telem_sub}</td>"
            "</tr>"
        )

    rows = "".join(review_rows_list) or (
        "<tr><td colspan='4'><div class='empty-state'>"
        "<div class='empty-title'>No reviews yet.</div>"
        "<div class='empty-desc'>Triggered pull request reviews will appear here automatically.</div>"
        "</div></td></tr>"
    )

    try:
        try:
            jobs = get_recent_jobs(db, limit=10, repo=repo)
        except TypeError:
            jobs = get_recent_jobs(db, limit=10)
        if repo:
            jobs = [j for j in jobs if repo.lower() in (j.repo_name or "").lower()]
    except Exception:
        jobs = []

    active_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") in ("queued", "running"))
    failed_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") == "failed")
    done_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") == "done")

    job_rows_list: List[str] = []
    for j in jobs:
        j_status = _safe_str(getattr(j, "status", None))
        j_repo_esc = html.escape(_safe_str(getattr(j, "repo_name", None)))
        j_action = html.escape(_safe_str(getattr(j, "action", None)))
        j_attempts = getattr(j, "attempts", 0) or 0
        j_created = getattr(j, "created_at", None)
        j_ts = j_created.strftime("%m-%d %H:%M") if hasattr(j_created, "strftime") else ""
        sub_parts = [j_repo_esc, f"#{j.id}", f"{j_attempts} attempt{'s' if j_attempts != 1 else ''}"]
        if j_ts:
            sub_parts.append(j_ts)
        job_rows_list.append(
            f"<tr data-job-status='{html.escape(j_status)}'>"
            "<td class='pr-cell'>"
            f"<div class='pr-top'><strong style='font-weight:600'>PR #{j.pr_number or ''}</strong></div>"
            f"<div class='pr-meta'>{' <span class=\"sep\">·</span> '.join(sub_parts)}</div>"
            "</td>"
            f"<td><span class='mut'>{j_action}</span></td>"
            f"<td>{_job_status_html(j_status)}</td>"
            f"<td class='job-err-cell'>{_render_job_error_cell(j)}</td>"
            "</tr>"
        )

    if job_rows_list:
        job_rows = "".join(job_rows_list) + (
            "<tr id='jobs-filter-empty' hidden><td colspan='4'><div class='empty-state'>"
            "<div class='empty-title'>No jobs match this filter.</div>"
            "<div class='empty-desc'>Switch back to All to view all queue jobs.</div>"
            "</div></td></tr>"
        )
    else:
        job_rows = (
            "<tr><td colspan='4'><div class='empty-state'>"
            "<div class='empty-title'>No queued jobs recorded.</div>"
            "<div class='empty-desc'>Background jobs will appear here automatically.</div>"
            "</div></td></tr>"
        )

    has_filters = bool(repo or status or conflicts_only or limit != 50)
    limit_opts = "".join(
        f"<option value='{n}'{' selected' if limit == n else ''}>{n} rows</option>"
        for n in (25, 50, 100, 200)
    )
    filter_chips: List[str] = []
    if repo:
        filter_chips.append(f"<span class='filter-chip'>repo: {html.escape(repo)}</span>")
    if status:
        filter_chips.append(f"<span class='filter-chip'>status: {html.escape(status)}</span>")
    if conflicts_only:
        filter_chips.append("<span class='filter-chip'>conflicts only</span>")
    if limit != 50:
        filter_chips.append(f"<span class='filter-chip'>limit: {limit}</span>")

    active_filters_html = ""
    if filter_chips:
        active_filters_html = (
            "<div class='active-filters-row'>"
            f"{''.join(filter_chips)}"
            "<a class='btn btn-xs btn-ghost' href='/dashboard'>Reset</a>"
            "</div>"
        )

    all_tab_cls = "view-tab active" if (not conflicts_only and not status) else "view-tab"
    conf_tab_cls = "view-tab active" if conflicts_only else "view-tab"
    fail_tab_cls = "view-tab active" if status == "failed_to_post" else "view-tab"

    hidden_inputs = ""
    if status:
        hidden_inputs += f"<input type='hidden' name='status' value='{html.escape(status, quote=True)}'>"
    if conflicts_only:
        hidden_inputs += "<input type='hidden' name='conflicts' value='1'>"
    if limit != 50:
        hidden_inputs += f"<input type='hidden' name='limit' value='{limit}'>"

    queue_tabs = ""
    if jobs:
        queue_tabs = (
            "<div class='seg-group' role='tablist' aria-label='Filter queue jobs'>"
            f"<button type='button' class='seg-btn active' data-job-filter='all'>All ({len(jobs)})</button>"
            f"<button type='button' class='seg-btn' data-job-filter='active'>Active ({active_jobs})</button>"
            f"<button type='button' class='seg-btn' data-job-filter='failed'>Failed ({failed_jobs})</button>"
            f"<button type='button' class='seg-btn' data-job-filter='done'>Done ({done_jobs})</button>"
            "</div>"
        )

    queue_dot = ""
    if active_jobs:
        queue_dot = "<span class='nav-dot live' aria-hidden='true'></span>"
    elif failed_jobs:
        queue_dot = "<span class='nav-dot' aria-hidden='true'></span>"

    kpi_strip = _build_kpi_strip(reviews, counts, jobs, conflicts_only)
    showing_label = f"{len(reviews)} review" + ("" if len(reviews) == 1 else "s")

    body = (
        "<div class='page-head'>"
        "<h1>PR Review History</h1>"
        f"<span class='head-sub'>{showing_label}</span>"
        "</div>"
        f"{kpi_strip}"
        "<div class='controls-bar'>"
        "<div class='controls-left'>"
        "<div class='tab-pills' role='navigation' aria-label='Review views'>"
        f"<a class='{all_tab_cls}' href='/dashboard'>All</a>"
        f"<a class='{conf_tab_cls}' href='/dashboard?conflicts=1'>Conflicts</a>"
        f"<a class='{fail_tab_cls}' href='/dashboard?status=failed_to_post'>Failed</a>"
        "</div>"
        "</div>"
        "<div class='controls-right'>"
        "<form class='quick-search' method='get' action='/dashboard'>"
        f"{hidden_inputs}"
        f"<div class='search-wrap'>{ICO_SEARCH}"
        f"<input id='repo-filter' class='ctrl-input' type='text' name='repo' placeholder='Search repository...' value='{html.escape(repo or '')}'>"
        "<kbd class='search-kbd' aria-hidden='true'>/</kbd>"
        "</div>"
        "</form>"
        "<details id='more-filters' class='more-filters'>"
        f"<summary>{ICO_SLIDERS}<span>Filters</span></summary>"
        "<form class='filter-popover' method='get' action='/dashboard'>"
        "<div class='filter-field'><label for='pop-repo'>Repository</label>"
        f"<input id='pop-repo' class='ctrl-input' style='padding:0 10px' type='text' name='repo' placeholder='org/repo' value='{html.escape(repo or '')}'></div>"
        "<div class='filter-field'><label for='pop-status'>Status</label><span class='select-wrap'>"
        "<select id='pop-status' name='status'><option value=''>All statuses</option>"
        f"<option value='posted'{' selected' if status == 'posted' else ''}>posted</option>"
        f"<option value='failed_to_post'{' selected' if status == 'failed_to_post' else ''}>failed_to_post</option>"
        f"</select><span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span></div>"
        "<div class='filter-field'><label for='pop-conf'>Merge Conflicts</label><span class='select-wrap'>"
        "<select id='pop-conf' name='conflicts'><option value=''>All pull requests</option>"
        f"<option value='1'{' selected' if conflicts_only else ''}>With conflicts only</option>"
        f"</select><span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span></div>"
        "<div class='filter-field'><label for='pop-limit'>Rows</label><span class='select-wrap'>"
        f"<select id='pop-limit' name='limit'>{limit_opts}</select>"
        f"<span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span></div>"
        "<div class='filter-pop-actions'>"
        + ("<a class='btn btn-sm btn-ghost' href='/dashboard'>Reset</a>" if has_filters else "")
        + "<button class='btn btn-sm btn-ink' type='submit'>Apply</button>"
        "</div>"
        "</form>"
        "</details>"
        "</div>"
        "</div>"
        f"{active_filters_html}"
        "<section class='card' aria-label='Pull request reviews'>"
        "<div class='table-scroll'><table class='data-table'><thead><tr>"
        "<th>Pull Request</th><th>Findings</th><th>Status</th><th class='col-num'>Updated</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
        "</section>"
        "<section id='queue' class='sec-wrap' aria-label='Job Queue'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Job Queue</h2>"
        f"<span class='count-chip'>{len(jobs)}</span>"
        "</div>"
        f"{queue_tabs}"
        "</div>"
        "<div class='table-scroll'><table class='data-table queue-table'><thead><tr>"
        "<th>Pull Request</th><th>Action</th><th>Status</th><th>Last Error</th>"
        f"</tr></thead><tbody>{job_rows}</tbody></table></div>"
        "</div>"
        "</section>"
    )
    return _page(
        "PR Review History",
        body,
        active_nav="reviews",
        queue_dot=queue_dot,
    )


def _snippet_html(pf, line: Optional[int], window: int = 2) -> str:
    if not pf or not line or not getattr(pf, "content", None):
        return ""
    src_lines = pf.content.splitlines()
    if line < 1 or line > len(src_lines):
        return ""
    start = max(1, line - window)
    end = min(len(src_lines), line + window)
    rendered_lines = []
    for idx in range(start, end + 1):
        prefix = "&gt;" if idx == line else " "
        text = f"{prefix} {idx:4d} | {html.escape(src_lines[idx - 1])}"
        cls = "snip-line snip-hl" if idx == line else "snip-line"
        rendered_lines.append(f"<span class='{cls}'>{text}</span>")
    block = "".join(rendered_lines)
    return f"<pre class='snip'>{block}</pre>"


def _notice_banner(
    notice: Optional[str],
    error: Optional[str],
    job_id: Optional[int],
    merge_sha: Optional[str] = None,
    merge_method: Optional[str] = None,
    live_sha: Optional[str] = None,
) -> str:
    jid = f" (Job #{job_id})" if job_id else ""
    safe_msha = _safe_sha(merge_sha)
    safe_lsha = _safe_sha(live_sha)
    method_label = _MERGE_METHOD_LABELS.get((merge_method or "").strip().lower())

    if error == "merged":
        return f"<div class='banner bad'>{ICO_ALERT}<div>Cannot resolve conflicts on a merged pull request.</div></div>"
    if error == "already_merged":
        return f"<div class='banner info'>{ICO_INFO}<div>This pull request is already merged on GitHub.</div></div>"
    if error == "closed":
        return f"<div class='banner bad'>{ICO_ALERT}<div>Cannot merge a closed pull request.</div></div>"
    if error == "draft":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Cannot merge a draft pull request. "
            "Mark it ready for review on GitHub before merging.</div></div>"
        )
    if error == "conflict":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Cannot merge: this pull request has merge conflicts on GitHub. "
            "Resolve conflicts before merging.</div></div>"
        )
    if error == "head_mismatch":
        sha_note = f" (live head is now <code>{html.escape(safe_lsha[:7])}</code>)" if safe_lsha else ""
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Cannot merge: new commits were pushed to this PR after this review{sha_note}. "
            "Open the latest review before merging.</div></div>"
        )
    if error == "blocking_findings":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Merge blocked: this review reported critical or high findings. "
            "Open the Merge PR dialog and acknowledge the warning to merge anyway.</div></div>"
        )
    if error == "check_failed":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Merge blocked: the PR Agent Check Run failed on this commit. "
            "Open the Merge PR dialog and acknowledge the warning to merge anyway.</div></div>"
        )
    if error == "resolve_running":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Cannot merge while conflict resolution job{jid} is queued or running for this PR.</div></div>"
        )
    if error == "merge_forbidden":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub rejected the merge (HTTP 403). "
            "Verify the GitHub App has <code>Pull requests: write</code> and <code>Contents: write</code> permissions "
            "and is permitted by branch protection rules.</div></div>"
        )
    if error == "merge_not_allowed":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub blocked the merge (HTTP 405). "
            "Branch protection rules, required status checks/reviews, or repository merge settings may be preventing this merge.</div></div>"
        )
    if error == "merge_conflict_409":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub rejected the merge (HTTP 409): "
            "the pull request head changed or has merge conflicts. Refresh and try again.</div></div>"
        )
    if error == "merge_invalid_422":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub rejected the merge request (HTTP 422). "
            "Verify the selected merge method and commit fields.</div></div>"
        )
    if error == "merge_failed":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>Could not merge pull request via GitHub API. "
            "Check server logs or merge directly on GitHub.</div></div>"
        )
    if error == "no_installation":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub App installation ID was not found for this repository. "
            "Verify the app is installed and configured before acting from the dashboard.</div></div>"
        )
    if notice == "merged":
        method_part = f" via {html.escape(method_label)}" if method_label else ""
        sha_part = f" (commit <code>{html.escape(safe_msha[:7])}</code>)" if safe_msha else ""
        return (
            f"<div class='banner ok'>{ICO_CHECK}<div>Pull request merged{method_part}{sha_part}. "
            "A post-merge review will be recorded automatically once GitHub delivers the webhook.</div></div>"
        )
    if notice == "queued_dry_run":
        return (
            f"<div class='banner info'>{ICO_INFO}<div>Conflict analysis (dry-run) queued{jid}. "
            "Refresh this page in a few seconds to inspect the hunks and AI suggestions.</div></div>"
        )
    if notice == "queued_helper":
        return (
            f"<div class='banner ok'>{ICO_CHECK}<div>Helper PR conflict resolution queued{jid}. "
            "Refresh this page in a few seconds for the resolution PR link.</div></div>"
        )
    if notice == "already_running":
        return (
            f"<div class='banner info'>{ICO_INFO}<div>A conflict resolution job{jid} is already queued or running for this PR.</div></div>"
        )
    return ""


def _merge_modal_html(
    review,
    crit_count: int,
    high_count: int,
    commit_sha: str,
    check_failed: bool = False,
) -> str:
    pr_title = _safe_str(getattr(review.pull_request, "title", None)) if review.pull_request else ""
    sha_note = (
        f" Only merges if the PR head is still at <code>{html.escape(commit_sha[:8])}</code> with no conflicts."
        if commit_sha else " Verifies live mergeability and conflict state on GitHub before merging."
    )
    pr_desc = f" — {html.escape(pr_title)}" if pr_title else ""

    warning_html = ""
    if crit_count or high_count:
        parts = []
        if crit_count:
            parts.append(f"{crit_count} critical")
        if high_count:
            parts.append(f"{high_count} high")
        summary_txt = " and ".join(parts)
        warning_html = (
            "<label class='merge-check-row'>"
            "<input type='checkbox' name='allow_with_findings' value='1' required>"
            f"<span><strong>Blocking findings detected ({summary_txt}).</strong> "
            "Check this box to acknowledge these findings and merge anyway.</span>"
            "</label>"
        )
    elif check_failed:
        warning_html = (
            "<label class='merge-check-row'>"
            "<input type='checkbox' name='allow_with_findings' value='1' required>"
            "<span><strong>PR Agent Check Run failed on this commit.</strong> "
            "Check this box to acknowledge the failed check and merge anyway.</span>"
            "</label>"
        )

    return (
        "<div id='merge-modal' class='modal-backdrop' hidden role='dialog' aria-modal='true' aria-label='Merge pull request'>"
        "<div class='modal-card modal-card-md'>"
        f"<div class='modal-head'><span>Merge PR #{review.pr_number}</span>"
        "<button id='merge-modal-close' class='btn btn-xs btn-ghost' type='button'>Esc</button></div>"
        f"<form method='post' action='/dashboard/review/{review.id}/merge' data-merge-form='1'>"
        "<div class='modal-body'>"
        f"<div class='merge-meta'><strong>{html.escape(review.repo_name or '')} #{review.pr_number}</strong>{pr_desc}.<br>{sha_note}</div>"
        f"{warning_html}"
        "<div class='merge-methods' role='radiogroup' aria-label='Merge method'>"
        "<label class='merge-opt'>"
        "<input type='radio' name='merge_method' value='merge' checked>"
        "<span><span class='merge-opt-title'>Create a merge commit</span>"
        "<span class='merge-opt-desc'>All commits from this branch will be added via a merge commit.</span></span>"
        "</label>"
        "<label class='merge-opt'>"
        "<input type='radio' name='merge_method' value='squash'>"
        "<span><span class='merge-opt-title'>Squash and merge</span>"
        "<span class='merge-opt-desc'>Combine all commits from this branch into a single commit.</span></span>"
        "</label>"
        "<label class='merge-opt'>"
        "<input type='radio' name='merge_method' value='rebase'>"
        "<span><span class='merge-opt-title'>Rebase and merge</span>"
        "<span class='merge-opt-desc'>Rebase commits from this branch onto the base branch.</span></span>"
        "</label>"
        "</div>"
        "<div class='merge-field'>"
        "<label for='merge-commit-title'>Commit title (optional)</label>"
        "<input id='merge-commit-title' class='ctrl-input' style='padding:0 10px' type='text' name='commit_title' "
        "maxlength='255' placeholder='Leave blank for GitHub default'>"
        "</div>"
        "<div class='merge-field'>"
        "<label for='merge-commit-message'>Commit message (optional)</label>"
        "<textarea id='merge-commit-message' class='merge-textarea' name='commit_message' "
        "maxlength='4000' placeholder='Optional extended description'></textarea>"
        "<span id='merge-rebase-hint' class='merge-note' hidden>GitHub uses the PR commit messages directly for rebase merges.</span>"
        "</div>"
        "<div class='merge-note'>Executed via the installed GitHub App (requires <code>Pull requests: write</code> and <code>Contents: write</code>).</div>"
        "</div>"
        "<div class='modal-foot'>"
        "<button id='merge-modal-cancel' class='btn btn-sm btn-ghost' type='button'>Cancel</button>"
        f"<button class='btn btn-sm btn-merge' type='submit'>{ICO_MERGE}Confirm Merge</button>"
        "</div>"
        "</form>"
        "</div></div>"
    )


def _resolution_status_class(status: Optional[str]) -> str:
    if status in ("pr_created", "committed", "no_conflicts"):
        return "ok"
    if status == "dry_run":
        return "low"
    return "bad"


def _render_conflict_files(conflict_files: List[dict]) -> str:
    if not conflict_files:
        return ""
    open_attr = " open" if len(conflict_files) <= 3 else ""
    blocks = []
    for f_i, cf in enumerate(conflict_files):
        raw_fn = str(cf.get("filename") or "")
        fn = html.escape(raw_fn)
        ctype = html.escape(str(cf.get("conflict_type") or "content"))
        hunks = cf.get("hunks") or []
        res_by_idx = {r.get("hunk_index"): r for r in (cf.get("resolutions") or []) if isinstance(r, dict)}
        if cf.get("has_redacted_secret"):
            badge = f"<span class='pill bad'>{ICO_LOCK}secret redacted</span>"
        elif cf.get("syntax_error") or cf.get("resolution_error"):
            badge = "<span class='pill bad'><span class='dot'></span>manual required</span>"
        elif res_by_idx:
            badge = (
                "<span class='pill medium'><span class='dot'></span>needs review</span>"
                if cf.get("needs_human_review")
                else "<span class='pill ok'><span class='dot'></span>AI suggestion ready</span>"
            )
        else:
            badge = "<span class='pill info'><span class='dot'></span>detected only</span>"

        inner: List[str] = []
        if cf.get("file_summary"):
            inner.append(f"<div class='note'>{format_inline_markdown(str(cf['file_summary']))}</div>")
        if cf.get("has_redacted_secret"):
            inner.append(
                f"<div class='callout callout-warn'>{ICO_LOCK}"
                "<span>Contains redacted secret(s); automatic commit is disabled for safety.</span></div>"
            )
        if cf.get("syntax_error"):
            inner.append(
                f"<div class='callout callout-warn'>{ICO_ALERT}"
                f"<span>Syntax check failed: <code>{html.escape(str(cf['syntax_error']))}</code></span></div>"
            )
        if cf.get("resolution_error"):
            inner.append(
                f"<div class='callout callout-warn'>{ICO_ALERT}"
                f"<span>{html.escape(str(cf['resolution_error']))}</span></div>"
            )
        if cf.get("truncated"):
            inner.append(
                f"<div class='callout callout-tip'>{ICO_INFO}"
                "<span>Hunk code truncated to fit storage limits; run dry-run for full output.</span></div>"
            )

        for idx, h in enumerate(hunks):
            if not isinstance(h, dict):
                continue
            h_idx = h.get("hunk_index", idx)
            ours_s = int(h.get("ours_start_line") or 1)
            ours_e = int(h.get("ours_end_line") or ours_s)
            theirs_s = int(h.get("theirs_start_line") or 1)
            theirs_e = int(h.get("theirs_end_line") or theirs_s)
            ours_lbl = html.escape(str(h.get("ours_label") or "PR branch"))
            theirs_lbl = html.escape(str(h.get("theirs_label") or "Base branch"))
            h_ctype = html.escape(str(h.get("conflict_type") or ctype))
            hdr = (
                "<div class='hunk-hdr'>"
                f"<div class='hunk-hdr-left'><strong>Hunk #{h_idx + 1}</strong>"
                f"<span class='mut'>{h_ctype}</span></div>"
                f"<span>PR L{ours_s}–{ours_e} vs Base L{theirs_s}–{theirs_e}</span>"
                "</div>"
            )
            grid = ""
            if "ours_code" in h or "theirs_code" in h:
                ours_block = render_numbered_code(str(h.get("ours_code") or ""), start_line=ours_s)
                theirs_block = render_numbered_code(str(h.get("theirs_code") or ""), start_line=theirs_s)
                grid = (
                    "<div class='hunk-grid'>"
                    "<div class='hunk-pane'>"
                    f"<div class='hunk-pane-head ours'><span>PR Branch</span>"
                    f"<span class='hunk-branch-code'>{ours_lbl}</span></div>"
                    f"{ours_block}</div>"
                    "<div class='hunk-pane'>"
                    f"<div class='hunk-pane-head theirs'><span>Base Branch</span>"
                    f"<span class='hunk-branch-code'>{theirs_lbl}</span></div>"
                    f"{theirs_block}</div>"
                    "</div>"
                )
            res_html = ""
            res = res_by_idx.get(h_idx)
            if res:
                strat = html.escape(str(res.get("strategy") or "merge"))
                conf = float(res.get("confidence") or 0.0)
                flag = "<span class='pill medium'>needs human review</span>" if res.get("needs_human_review") else ""
                expl = format_inline_markdown(str(res.get("explanation") or ""))
                res_code_id = f"res-code-{f_i}-{h_idx}"
                res_code_block = render_numbered_code(
                    str(res.get("resolved_code") or ""),
                    start_line=ours_s,
                    extra_cls="resolved",
                    code_id=res_code_id,
                )
                expl_html = f"<div class='note'>{expl}</div>" if expl else ""
                res_html = (
                    "<div class='res-box'>"
                    "<div class='res-head'>"
                    f"<div class='res-meta'>{ICO_SPARK}<span>AI Suggested Resolution</span>"
                    f"<code>{strat}</code>"
                    f"<span class='conf-txt'>confidence {conf:.2f}</span>"
                    f"{flag}</div>"
                    f"<button type='button' class='btn btn-xs' data-copy-target='{res_code_id}'>{ICO_COPY}<span class='copy-lbl'>Copy code</span></button>"
                    "</div>"
                    f"{expl_html}"
                    f"{res_code_block}"
                    "</div>"
                )
            inner.append(f"<div class='hunk'>{hdr}<div class='hunk-body'>{grid}{res_html}</div></div>")

        blocks.append(
            f"<details class='file-details'{open_attr}><summary>"
            f"<div class='file-sum-left'>{ICO_CHEVRON}{ICO_FILE}<code>{fn}</code>"
            f"<span class='mut' style='font-size:12px'>{ctype} · {len(hunks)} hunk{'s' if len(hunks) != 1 else ''}</span></div>"
            f"<div class='file-sum-right'>{badge}"
            f"<button type='button' class='btn-icon-xs' data-copy-text='{html.escape(raw_fn, quote=True)}' title='Copy file path' aria-label='Copy file path'>{ICO_COPY}</button>"
            "</div>"
            "</summary>"
            f"<div class='file-body'>{''.join(inner)}</div></details>"
        )
    return "".join(blocks)


def _conflicts_section(review, resolutions: list, active_job, is_merged: Optional[bool] = None) -> str:
    is_merged = (review.action or "") == "merged" if is_merged is None else bool(is_merged)
    review_conflicts = parse_conflict_analysis(getattr(review, "conflict_analysis", None))
    displayed_conflicts = review_conflicts
    analysis_source = ""
    if resolutions:
        latest = resolutions[0]
        latest_files = parse_conflict_analysis(getattr(latest, "conflict_analysis", None))
        if latest_files:
            displayed_conflicts = latest_files
            analysis_source = f" (run #{latest.id})"

    has_conflict = bool(getattr(review, "has_merge_conflict", False)) or bool(displayed_conflicts)
    if is_merged and not has_conflict and not resolutions:
        return ""

    latest_pr_link = ""
    for res in resolutions:
        url = _safe_https_url(getattr(res, "resolution_pr_url", None))
        if url:
            latest_pr_link = (
                f"<a class='btn btn-sm' href='{html.escape(url, quote=True)}' rel='noopener noreferrer' "
                f"target='_blank'>Open Helper PR {ICO_EXT}</a>"
            )
            break

    if displayed_conflicts:
        total_hunks = sum(len(cf.get("hunks") or []) for cf in displayed_conflicts)
        status_html = (
            f"<span class='pill conflict'><span class='dot'></span>{len(displayed_conflicts)} conflicted file(s)</span>"
            f"<span class='mut' style='font-size:12.5px'>{total_hunks} hunk(s){html.escape(analysis_source)}</span>"
        )
    elif resolutions and getattr(resolutions[0], "status", None) == "no_conflicts":
        status_html = "<span class='status-inline ok'><span class='dot'></span>No conflicts on latest check</span>"
    elif has_conflict:
        status_html = (
            "<span class='pill conflict'><span class='dot'></span>Merge conflict detected</span>"
            "<span class='mut' style='font-size:12.5px'>Run dry-run to inspect hunks.</span>"
        )
    elif getattr(review, "has_merge_conflict", None) is False:
        status_html = "<span class='status-inline ok'><span class='dot'></span>Clean at review time</span>"
    else:
        status_html = "<span class='mut' style='font-size:12.5px'>Conflict status not recorded.</span>"

    actions_html = ""
    if not is_merged:
        if active_job is not None:
            actions_html = (
                "<div class='actions'>"
                f"<span class='pill low'><span class='dot'></span>Resolve job #{active_job.id} ({html.escape(active_job.status)})</span>"
                f"<a class='btn btn-sm' href='/dashboard/review/{review.id}'>{ICO_REFRESH}Refresh</a>"
                f"{latest_pr_link}</div>"
            )
        else:
            actions_html = (
                "<div class='actions'>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve' data-resolve-form='1'>"
                "<input type='hidden' name='mode' value='dry_run'>"
                "<button class='btn btn-sm' type='submit'>Analyze conflicts (dry-run)</button></form>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve' data-resolve-form='1'>"
                "<input type='hidden' name='mode' value='helper'>"
                "<button class='btn btn-sm btn-primary' type='submit'>Resolve via Helper PR</button></form>"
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
                details.append(format_inline_markdown(str(r.message)[:280]))
            ts = r.created_at.strftime("%Y-%m-%d %H:%M") if getattr(r, "created_at", None) else ""
            hist_rows.append(
                f"<tr><td class='mono mut'>#{r.id}</td>"
                f"<td class='mut'>{html.escape(str(getattr(r, 'source', '') or ''))} · <code>{html.escape(str(getattr(r, 'mode', '') or ''))}</code></td>"
                f"<td><span class='pill {_resolution_status_class(st)}'><span class='dot'></span>{html.escape(st)}</span></td>"
                f"<td>{' · '.join(details) if details else '—'}</td>"
                f"<td class='ts col-num'>{ts}</td></tr>"
            )
        history_html = (
            "<div class='sec-wrap'>"
            "<div class='card'>"
            "<div class='card-head'>"
            "<div class='card-title-row'>"
            "<h3 class='card-title'>Resolution History</h3>"
            f"<span class='count-chip'>{len(resolutions)}</span>"
            "</div>"
            "</div>"
            "<div class='table-scroll'><table class='data-table'><thead><tr><th>Run</th><th>Source</th>"
            "<th>Status</th><th>Details</th><th class='col-num'>Date</th></tr></thead>"
            f"<tbody>{''.join(hist_rows)}</tbody></table></div></div></div>"
        )

    return (
        "<section id='conflicts' class='sec-wrap' aria-label='Merge Conflicts'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'><h2 class='card-title'>Merge Conflicts</h2></div>"
        "</div>"
        f"<div class='conflict-bar'><div class='conflict-status'>{status_html}</div>{actions_html}</div>"
        f"{files_html}</div>"
        f"{history_html}"
        "</section>"
    )


def _diagnostics_section(review, static_results: Dict[str, str]) -> str:
    """Collapsible drawer for per-agent feedback and static analysis outputs."""
    panels: List[tuple] = []
    agent_fields = [
        ("code_quality", "Code Quality", _safe_str(getattr(review, "code_quality_feedback", None))),
        ("bug_logic", "Bug & Logic", _safe_str(getattr(review, "bug_logic_feedback", None))),
        ("security", "Security", _safe_str(getattr(review, "security_feedback", None))),
        ("dep_audit", "Dependency Audit", _safe_str(getattr(review, "dependency_audit_feedback", None))),
    ]
    for key, label, text in agent_fields:
        if text.strip():
            panels.append((key, label, "md", text))
    for tool, out in sorted(static_results.items()):
        if isinstance(out, str) and out.strip():
            panels.append((f"tool_{tool}", f"Static: {tool}", "raw", out))
    if not panels:
        return ""

    tabs = []
    bodies = []
    for idx, (key, label, kind, content) in enumerate(panels):
        act = " active" if idx == 0 else ""
        hid = "" if idx == 0 else " hidden"
        tabs.append(
            f"<button type='button' class='seg-btn{act}' data-diag-tab='{html.escape(key)}'>{html.escape(label)}</button>"
        )
        inner = (
            f"<div class='summary-rendered' style='padding:0'>{render_markdown(content)}</div>"
            if kind == "md"
            else f"<pre class='snip' style='margin-top:0'>{html.escape(content[:12000])}</pre>"
        )
        bodies.append(f"<div class='diag-panel' data-diag-panel='{html.escape(key)}'{hid}>{inner}</div>")

    return (
        "<section id='diagnostics' class='sec-wrap' aria-label='Agent and Static Diagnostics'>"
        "<div class='card'>"
        "<details class='file-details'>"
        "<summary>"
        f"<div class='file-sum-left'>{ICO_CHEVRON}"
        "<span style='font-weight:600'>Agent &amp; Static Analysis Diagnostics</span>"
        f"<span class='count-chip'>{len(panels)}</span></div>"
        "<span class='card-meta'>Raw outputs</span>"
        "</summary>"
        f"<div class='diag-tabs'><div class='seg-group'>{''.join(tabs)}</div></div>"
        f"{''.join(bodies)}"
        "</details>"
        "</div>"
        "</section>"
    )


@router.get("/dashboard/review/{review_id}", response_class=HTMLResponse)
def dashboard_review(
    review_id: int,
    notice: Optional[str] = None,
    error: Optional[str] = None,
    job_id: Optional[int] = None,
    merge_sha: Optional[str] = None,
    merge_method: Optional[str] = None,
    live_sha: Optional[str] = None,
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
    try:
        raw_static = get_static_results(db, review.repo_name, review.pr_number, getattr(review, "commit_sha", None))
        static_results = (
            {k: v for k, v in raw_static.items() if isinstance(k, str) and isinstance(v, str)}
            if isinstance(raw_static, dict)
            else {}
        )
    except Exception:
        static_results = {}

    findings = sorted(
        get_findings_for_review(db, review_id),
        key=lambda f: (
            SEVERITY_ORDER.get(f.severity, 9),
            -(getattr(f, "confidence", None) if isinstance(getattr(f, "confidence", None), (int, float)) else 0.0),
            f.file or "",
            f.line or 0,
        ),
    )

    sev_tally: Dict[str, int] = {}
    human_review_count = 0
    for f in findings:
        sc = _sev_class(f.severity)
        sev_tally[sc] = sev_tally.get(sc, 0) + 1
        if getattr(f, "needs_human_review", False):
            human_review_count += 1

    sev_tabs_html = ""
    if findings:
        tab_buttons = [f"<button type='button' class='sev-tab active' data-sev='all'>All ({len(findings)})</button>"]
        for s in SEVERITY_ORDER:
            if s in sev_tally:
                tab_buttons.append(
                    f"<button type='button' class='sev-tab' data-sev='{s}'>{s.capitalize()} ({sev_tally[s]})</button>"
                )
        sev_tabs_html = f"<div class='sev-tabs' role='tablist' aria-label='Filter findings by severity'>{''.join(tab_buttons)}</div>"

    human_toggle_html = (
        f"<button id='human-review-toggle' type='button' class='sev-tab' title='Show findings flagged for human review'>"
        f"Human review ({human_review_count})</button>"
        if human_review_count else ""
    )

    finding_cards: List[str] = []
    for f in findings:
        sev_cls = _sev_class(f.severity)
        conf_val = getattr(f, "confidence", None)
        conf_html = f"<span class='conf-txt'>confidence: {conf_val:.2f}</span>" if isinstance(conf_val, (int, float)) else ""
        inline_html = (
            f"<span class='inline-tag' title='Posted as an inline GitHub PR comment'>{ICO_COMMENT}<span>Inline</span></span>"
            if f.posted_inline else ""
        )
        human_flag = bool(getattr(f, "needs_human_review", False))
        sugg_html = (
            "<div class='remediation-box'>"
            f"<span class='remediation-label'>Fix:</span>{format_inline_markdown(f.suggestion)}"
            "</div>"
            if f.suggestion else ""
        )

        footer_parts: List[str] = []
        if human_flag:
            footer_parts.append(f"<span class='human-flag-inline'>{ICO_ALERT}<span>Needs human review</span></span>")
        agents_list = [a.strip() for a in (f.agent or "").split(",") if a.strip()]
        if agents_list:
            footer_parts.append(f"<span class='mono'>{html.escape(', '.join(agents_list))}</span>")
        if f.tool_ref:
            footer_parts.append(f"<code>{html.escape(f.tool_ref)}</code>")
        if f.resolution_note:
            note_esc = html.escape(f.resolution_note)
            if len(f.resolution_note) > 85:
                footer_parts.append(
                    "<details class='arb-details'>"
                    "<summary>Arbitration note</summary>"
                    f"<div class='arb-note-text'>{note_esc}</div>"
                    "</details>"
                )
            else:
                footer_parts.append(f"<span>{note_esc}</span>")
        footer_html = f"<div class='finding-meta-row'>{''.join(footer_parts)}</div>" if footer_parts else ""

        loc_str = f"{f.file or ''}{':' + str(f.line) if f.line else ''}"
        search_hay = " ".join(
            p for p in (f.file, f.category, f.agent, f.message, f.suggestion, f.tool_ref, f.resolution_note) if p
        )

        finding_cards.append(
            f"<article class='finding-item' data-severity='{sev_cls}' "
            f"data-human='{'1' if human_flag else '0'}' data-search='{html.escape(search_hay, quote=True)}'>"
            "<div class='finding-head'>"
            "<div class='finding-head-left'>"
            f"<span class='pill {sev_cls}'><span class='dot'></span>{html.escape(f.severity or '')}</span>"
            f"<span class='finding-loc'><code>{html.escape(loc_str)}</code>"
            f"<button type='button' class='btn-icon-xs' data-copy-text='{html.escape(loc_str, quote=True)}' title='Copy file path' aria-label='Copy file path'>{ICO_COPY}</button>"
            "</span>"
            f"<span class='cat-badge'>{html.escape(f.category or 'general')}</span>"
            "</div>"
            "<div class='finding-head-right'>"
            f"{inline_html}{conf_html}"
            "</div>"
            "</div>"
            f"<div class='issue-msg'>{format_inline_markdown(f.message or '')}</div>"
            f"{sugg_html}"
            f"{_snippet_html(files_by_name.get(f.file), f.line)}"
            f"{footer_html}"
            "</article>"
        )

    findings_body = (
        f"<div class='findings-list'>{''.join(finding_cards)}</div>"
        "<div id='findings-filter-empty' class='empty-state' hidden>"
        "<div class='empty-title'>No findings match the current filter.</div>"
        "<div class='empty-desc'>Clear the search filter or switch back to All.</div>"
        "</div>"
        if finding_cards
        else (
            "<div class='empty-state'>"
            "<div class='empty-title'>No findings stored for this review.</div>"
            "<div class='empty-desc'>No actionable issues were reported on this pull request.</div>"
            "</div>"
        )
    )

    findings_toolbar = (
        "<div class='findings-toolbar'>"
        f"{sev_tabs_html}"
        "<div class='findings-controls'>"
        f"{human_toggle_html}"
        f"<div class='finding-search-wrap'>{ICO_SEARCH}"
        "<input id='finding-search' class='ctrl-input' type='text' placeholder='Filter findings...' aria-label='Filter findings'>"
        "</div>"
        "</div>"
        "</div>"
        if findings else ""
    )

    safe_url = _safe_https_url(review.pull_request.pr_url) if review.pull_request else None
    link = (
        f"<a class='btn btn-sm' href='{html.escape(safe_url, quote=True)}' rel='noopener noreferrer' "
        f"target='_blank'>open on GitHub {ICO_EXT}</a>"
        if safe_url else ""
    )

    meta_items = []
    commit_sha = _safe_str(getattr(review, "commit_sha", None))
    if commit_sha:
        short_sha = commit_sha[:8]
        meta_items.append(
            f"<span class='meta-item'><span class='mono'>{html.escape(short_sha)}</span>"
            f"<button type='button' class='btn-icon-xs' data-copy-text='{html.escape(commit_sha, quote=True)}' title='Copy commit SHA' aria-label='Copy commit SHA'>{ICO_COPY}</button></span>"
        )
    if review.created_at:
        meta_items.append(f"<span class='meta-item'>{review.created_at.strftime('%Y-%m-%d %H:%M')} UTC</span>")
    author = _safe_str(getattr(review.pull_request, "author", None)) if review.pull_request else ""
    if author:
        meta_items.append(f"<span class='meta-item'>@{html.escape(author)}</span>")
    elapsed = getattr(review, "elapsed_seconds", None)
    if isinstance(elapsed, (int, float)):
        meta_items.append(f"<span class='meta-item'>{elapsed:.1f}s</span>")
    llm_calls = getattr(review, "llm_calls", None)
    if isinstance(llm_calls, int):
        meta_items.append(f"<span class='meta-item'>{llm_calls} LLM call{'s' if llm_calls != 1 else ''}</span>")
    in_t = getattr(review, "input_tokens", None)
    out_t = getattr(review, "output_tokens", None)
    if isinstance(in_t, int) or isinstance(out_t, int):
        meta_items.append(f"<span class='meta-item'>{in_t or 0:,} in / {out_t or 0:,} out</span>")

    pr_title_raw = _safe_str(getattr(review.pull_request, "title", None)) if review.pull_request else ""
    heading_text = (
        f"PR #{review.pr_number} — {pr_title_raw}" if pr_title_raw else f"PR #{review.pr_number}"
    )

    has_conflict_now = _has_conflict(review)
    if has_conflict_now:
        verdict_pill = "<span class='pill conflict'><span class='dot'></span>Conflicts Detected</span>"
        verdict_sub = "Resolve before merging"
    elif sev_tally.get("critical") or sev_tally.get("high"):
        verdict_pill = "<span class='pill critical'><span class='dot'></span>Attention Required</span>"
        verdict_sub = f"{sev_tally.get('critical', 0)} critical · {sev_tally.get('high', 0)} high"
    elif findings:
        verdict_pill = "<span class='pill medium'><span class='dot'></span>Advisory Findings</span>"
        verdict_sub = "No critical or high blockers"
    else:
        verdict_pill = "<span class='status-inline ok'><span class='dot'></span>Clean Review</span>"
        verdict_sub = "No issues reported"

    changed_files_count = sum(1 for pf in pr_files if pf.status != "context")
    context_files_count = sum(1 for pf in pr_files if pf.status == "context")
    coverage_val = f"{len(pr_files)} file{'s' if len(pr_files) != 1 else ''}" if pr_files else "—"
    coverage_sub = (
        f"{changed_files_count} changed · {context_files_count} context"
        if pr_files else "No snapshots stored"
    )

    total_tok_val = (in_t or 0) + (out_t or 0) if (isinstance(in_t, int) or isinstance(out_t, int)) else None
    telem_val = f"{elapsed:.1f}s" if isinstance(elapsed, (int, float)) else "—"
    telem_sub_parts = []
    if total_tok_val is not None:
        telem_sub_parts.append(f"{total_tok_val:,} tokens")
    if isinstance(llm_calls, int):
        telem_sub_parts.append(f"{llm_calls} calls")
    telem_sub = " · ".join(telem_sub_parts) or "Unavailable"

    findings_bar = _severity_bar_html(sev_tally, neutral_when_empty=has_conflict_now)

    hero_summary_strip = (
        "<div class='hero-summary-grid'>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Readiness</span>"
        f"<div class='hero-stat-val'>{verdict_pill}</div>"
        f"<span class='hero-stat-sub'>{html.escape(verdict_sub)}</span>"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Findings</span>"
        f"<div class='hero-stat-val'>{len(findings)} issue{'s' if len(findings) != 1 else ''}</div>"
        f"{findings_bar}"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Files</span>"
        f"<div class='hero-stat-val'>{coverage_val}</div>"
        f"<span class='hero-stat-sub'>{coverage_sub}</span>"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Telemetry</span>"
        f"<div class='hero-stat-val'>{html.escape(telem_val)}</div>"
        f"<span class='hero-stat-sub'>{html.escape(telem_sub)}</span>"
        "</div>"
        "</div>"
    )

    files_section = ""
    if pr_files:
        file_items_list = []
        for pf in pr_files:
            pf_status = pf.status or "modified"
            st_cls = (
                "info" if pf_status == "context"
                else ("ok" if pf_status == "added" else ("bad" if pf_status == "removed" else "low"))
            )
            adds, dels = diff_line_stats(pf.patch)
            stats_html = (
                f"<span class='diff-stats'><span class='stat-add'>+{adds}</span><span class='stat-del'>-{dels}</span></span>"
                if (adds or dels) else ""
            )
            code_view = (
                render_diff_html(pf.patch, max_chars=12000, is_patch=True)
                if pf.patch
                else render_diff_html(pf.content, max_chars=12000, is_patch=False)
            )
            file_items_list.append(
                "<details class='file-details'><summary>"
                f"<div class='file-sum-left'>{ICO_CHEVRON}{ICO_FILE}<code>{html.escape(pf.filename)}</code>"
                f"<span class='pill {st_cls}'>{html.escape(pf_status)}</span></div>"
                f"<div class='file-sum-right'>{stats_html}</div>"
                "</summary>"
                f"<div class='file-body'>{code_view}</div></details>"
            )
        files_section = (
            "<section id='files' class='sec-wrap' aria-label='Stored PR and Context Files'>"
            "<div class='card'>"
            "<div class='card-head'>"
            "<div class='card-title-row'>"
            "<h2 class='card-title'>Stored PR &amp; Context Files</h2>"
            f"<span class='count-chip'>{len(pr_files)}</span>"
            "</div>"
            f"<span class='card-meta'>{changed_files_count} changed · {context_files_count} context</span>"
            "</div>"
            f"{''.join(file_items_list)}</div></section>"
        )

    try:
        pr_already_merged = has_merged_review(db, review.repo_name, review.pr_number) is True
    except Exception:
        pr_already_merged = False
    is_pr_merged = (review.action or "") == "merged" or pr_already_merged or notice == "merged"

    banner_html = _notice_banner(
        notice, error, job_id, merge_sha=merge_sha, merge_method=merge_method, live_sha=live_sha
    )
    conflicts_html = _conflicts_section(review, resolutions, active_job, is_merged=is_pr_merged)
    diagnostics_html = _diagnostics_section(review, static_results)

    latest_no_conflicts = bool(resolutions and getattr(resolutions[0], "status", None) == "no_conflicts")
    has_unresolved_conflict = has_conflict_now and not latest_no_conflicts
    merge_modal_html = ""
    if is_pr_merged:
        merge_action_html = "<span class='pill ok'><span class='dot'></span>Merged</span>"
    elif has_unresolved_conflict:
        merge_action_html = (
            f"<button class='btn btn-sm' type='button' disabled "
            f"title='Resolve merge conflicts before merging'>{ICO_MERGE}Merge PR</button>"
        )
    elif active_job is not None:
        merge_action_html = (
            f"<button class='btn btn-sm' type='button' disabled "
            f"title='Wait for active conflict resolution job to finish'>{ICO_MERGE}Merge PR</button>"
        )
    else:
        merge_action_html = (
            f"<button id='merge-pr-open' class='btn btn-sm btn-merge' type='button'>{ICO_MERGE}Merge PR</button>"
        )
        merge_modal_html = _merge_modal_html(
            review,
            crit_count=sev_tally.get("critical", 0),
            high_count=sev_tally.get("high", 0),
            commit_sha=commit_sha,
            check_failed=(error == "check_failed"),
        )

    jump_items = []
    if conflicts_html:
        jump_items.append("<a class='jump-link' href='#conflicts'>Conflicts</a>")
    jump_items.append(f"<a class='jump-link' href='#findings'>Findings ({len(findings)})</a>")
    if files_section:
        jump_items.append(f"<a class='jump-link' href='#files'>Files ({len(pr_files)})</a>")
    if diagnostics_html:
        jump_items.append("<a class='jump-link' href='#diagnostics'>Diagnostics</a>")
    jump_items.append("<a class='jump-link' href='#summary'>Summary</a>")
    jump_bar = f"<nav class='jump-nav' aria-label='Review sections'>{''.join(jump_items)}</nav>"

    raw_summary = review.summary_report or ""
    rendered_summary_html = render_markdown(raw_summary)

    eyebrow_parts = [f"<span>{html.escape(review.repo_name or '')}</span>", f"<span class='mono'>Review #{review.id}</span>", _status_html(review.status)]
    if review.action:
        eyebrow_parts.append(f"<span>{html.escape(review.action)}</span>")
    c_badge = _conflict_pill(review)
    if c_badge:
        eyebrow_parts.append(c_badge)

    body = (
        f"<a class='detail-back' href='/dashboard'>{ICO_BACK}<span>All reviews</span></a>"
        f"{banner_html}"
        "<div class='detail-header'>"
        "<div class='detail-header-main'>"
        f"<div class='detail-eyebrow'>{' <span class=\"sep\">·</span> '.join(eyebrow_parts)}</div>"
        f"<h1>{html.escape(heading_text)}</h1>"
        f"<div class='detail-meta-row'>{' <span class=\"sep\">·</span> '.join(meta_items)}</div>"
        "</div>"
        f"<div class='detail-actions'>{merge_action_html}{link}</div>"
        "</div>"
        f"{hero_summary_strip}"
        f"{jump_bar}"
        f"{conflicts_html}"
        "<section id='findings' class='sec-wrap' aria-label='Findings'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Findings</h2>"
        f"<span id='findings-visible-count' class='count-chip'>{len(findings)}</span>"
        "</div>"
        "</div>"
        f"{findings_toolbar}"
        f"{findings_body}"
        "</div>"
        "</section>"
        f"{files_section}"
        f"{diagnostics_html}"
        "<section id='summary' class='sec-wrap' aria-label='Summary comment'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'><h2 class='card-title'>Summary comment</h2></div>"
        "<div class='actions'>"
        "<div class='seg-group' role='tablist' aria-label='Summary format'>"
        "<button type='button' class='seg-btn active' data-summary-view='rendered'>Rendered</button>"
        "<button type='button' class='seg-btn' data-summary-view='raw'>Raw Markdown</button>"
        "</div>"
        f"<button id='copy-summary-btn' class='btn btn-sm' type='button'>{ICO_COPY}<span class='copy-lbl'>Copy</span></button>"
        "</div>"
        "</div>"
        f"<div id='summary-rendered' class='summary-rendered'>{rendered_summary_html}</div>"
        f"<pre id='summary-text' class='summary-raw' hidden>{html.escape(raw_summary)}</pre>"
        "</div>"
        "</section>"
        f"{merge_modal_html}"
    )
    return _page(f"Review #{review.id}", body, active_nav="detail")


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

    params = await _read_request_params(request)
    raw_mode = params.get("mode")
    mode = (str(raw_mode) if raw_mode is not None else "helper").strip().lower()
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

    inst_id = _resolve_installation_id(db, review)
    if inst_id is None:
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=no_installation", status_code=303)

    pr_obj = getattr(review, "pull_request", None)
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


@router.post("/dashboard/review/{review_id}/merge")
async def dashboard_merge_pr(
    review_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """Merges an open pull request on GitHub from the dashboard with safety guards."""
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")

    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.url.netloc.lower():
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")

    params = await _read_request_params(request)
    raw_method = params.get("merge_method") or params.get("method") or "merge"
    merge_method = str(raw_method).strip().lower()
    if merge_method not in VALID_MERGE_METHODS:
        raise HTTPException(
            status_code=400,
            detail="Invalid merge_method; expected one of 'merge', 'squash', or 'rebase'.",
        )

    commit_title = (params.get("commit_title") or "").strip() or None
    commit_message = (params.get("commit_message") or "").strip() or None
    allow_with_findings = _is_truthy(params.get("allow_with_findings"))

    review = get_review(db, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    try:
        pr_already_merged = has_merged_review(db, review.repo_name, review.pr_number) is True
    except Exception:
        pr_already_merged = False
    if (review.action or "") == "merged" or pr_already_merged:
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=already_merged", status_code=303)

    try:
        active = get_active_resolve_job(db, review.repo_name, review.pr_number)
        if not (isinstance(getattr(active, "id", None), int) and isinstance(getattr(active, "status", None), str)):
            active = None
    except Exception:
        active = None
    if active is not None:
        return RedirectResponse(
            url=f"/dashboard/review/{review_id}?error=resolve_running&job_id={active.id}",
            status_code=303,
        )

    findings = get_findings_for_review(db, review_id)
    has_blocking_findings = any(
        getattr(f, "severity", None) in ("critical", "high")
        for f in (findings or ())
    )
    if has_blocking_findings and not allow_with_findings:
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=blocking_findings", status_code=303)

    inst_id = _resolve_installation_id(db, review)
    if inst_id is None:
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=no_installation", status_code=303)

    pr_obj = getattr(review, "pull_request", None)
    payload = {
        "repository": {"full_name": review.repo_name},
        "installation": {"id": int(inst_id)},
        "pull_request": {
            "number": review.pr_number,
            "title": getattr(pr_obj, "title", None) if pr_obj is not None else None,
            "html_url": getattr(pr_obj, "pr_url", None) if pr_obj is not None else None,
        },
    }
    expected_sha = _safe_str(getattr(review, "commit_sha", None)).strip() or None

    outcome = await run_in_threadpool(
        merge_pull_request,
        payload,
        merge_method=merge_method,
        expected_head_sha=expected_sha,
        commit_title=commit_title,
        commit_message=commit_message,
        allow_failed_check=allow_with_findings,
    )

    if outcome.get("status") == "merged":
        qs: Dict[str, str] = {
            "notice": "merged",
            "merge_method": outcome.get("merge_method") or merge_method,
        }
        msha = _safe_sha(outcome.get("merge_sha"))
        if msha:
            qs["merge_sha"] = msha
        return RedirectResponse(url=f"/dashboard/review/{review_id}?{urlencode(qs)}", status_code=303)

    err_code = str(outcome.get("code") or "merge_failed")
    qs = {"error": err_code}
    if err_code == "head_mismatch":
        lsha = _safe_sha(outcome.get("live_sha"))
        if lsha:
            qs["live_sha"] = lsha
    return RedirectResponse(url=f"/dashboard/review/{review_id}?{urlencode(qs)}", status_code=303)
