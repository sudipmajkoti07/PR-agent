import html
import json
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request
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
    ICO_CLOCK,
    ICO_COMMENT,
    ICO_COPY,
    ICO_EXT,
    ICO_FILE,
    ICO_GIT_COMMIT,
    ICO_INFO,
    ICO_KEYBOARD,
    ICO_LOCK,
    ICO_MOON,
    ICO_QUEUE,
    ICO_REFRESH,
    ICO_REVIEWS,
    ICO_SEARCH,
    ICO_SPARK,
    ICO_SUN,
    ICO_USER,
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
    parse_conflict_analysis,
)
from app.github_integration import get_installation_id_for_repo
from app.job_queue import enqueue_review
from app.review_service import DASHBOARD_RESOLVE_MODES
from app.schemas import SEVERITY_ORDER, SEVERITY_ICON  # noqa: F401

router = APIRouter(dependencies=[Depends(require_dashboard_auth)])

_safe_https_url = safe_https_url


def _sev_class(severity: Optional[str]) -> str:
    return severity if severity in SEVERITY_ORDER else "info"


def _safe_str(value) -> str:
    """Safely extracts a real string attribute (guards against MagicMock attributes in unit tests)."""
    return value if isinstance(value, str) else ""


def _page(
    title: str,
    body: str,
    active_nav: str = "reviews",
    nav_extra: str = "",
    env_label: str = "Code Review",
    queue_dot: str = "",
    health_html: str = "",
) -> HTMLResponse:
    reviews_cls = "nav-link active" if active_nav in ("reviews", "detail") else "nav-link"
    queue_href = "#queue" if active_nav == "reviews" else "/dashboard#queue"
    topbar = (
        "<header class='topbar-shell'>"
        "<nav class='topbar' aria-label='Primary'>"
        "<div class='nav-left'>"
        "<div class='brand-group'>"
        "<a class='brand' href='/dashboard'>"
        f"<span class='brand-mark'>{ICO_BRAND}</span>"
        "<span>PR Agent</span>"
        "</a>"
        "<span class='brand-divider' aria-hidden='true'>/</span>"
        f"<span class='brand-env' title='{html.escape(env_label, quote=True)}'>{html.escape(env_label)}</span>"
        "</div>"
        "<div class='nav-links'>"
        f"<a class='{reviews_cls}' href='/dashboard'>{ICO_REVIEWS}<span>Reviews</span></a>"
        f"<a class='nav-link' href='{queue_href}'>{ICO_QUEUE}<span>Job Queue</span>{queue_dot}</a>"
        "</div>"
        "</div>"
        "<div class='nav-right'>"
        f"{health_html}"
        f"{nav_extra}"
        f"<button id='shortcuts-btn' class='icon-btn' type='button' title='Keyboard shortcuts (?)' aria-label='Keyboard shortcuts'>{ICO_KEYBOARD}</button>"
        f"<button id='theme-toggle' class='icon-btn' type='button' title='Toggle light / dark theme (t)' aria-label='Toggle theme'>{ICO_MOON}{ICO_SUN}</button>"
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
        "<div class='shortcut-row'><span>Focus search filter</span><kbd class='kbd'>/</kbd></div>"
        "<div class='shortcut-row'><span>Toggle light / dark theme</span><kbd class='kbd'>t</kbd></div>"
        "<div class='shortcut-row'><span>Show / hide shortcuts</span><kbd class='kbd'>?</kbd></div>"
        "<div class='shortcut-row'><span>Clear focus / close modal</span><kbd class='kbd'>Esc</kbd></div>"
        "</div></div></div>"
    )
    footer = (
        "<footer class='foot'>"
        "<span>PR Agent · Automated Code Review &amp; Conflict Resolution</span>"
        "<div class='foot-links'>"
        "<a href='/health' target='_blank' rel='noopener noreferrer'>Health</a>"
        "<a href='/reviews' target='_blank' rel='noopener noreferrer'>Reviews API</a>"
        "</div>"
        "</footer>"
    )
    return HTMLResponse(
        f"<!doctype html><html lang='en' data-theme='light'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='theme-color' content='#ffffff'>"
        f"<meta name='description' content='PR Agent automated pull request code review console'>"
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
        return "<span class='status-inline ok muted'><span class='dot'></span>no findings</span>"
    inner = "".join(
        f"<span class='pill {s}'><span class='dot'></span>{counts[s]} {s}</span>"
        for s in SEVERITY_ORDER if s in counts
    )
    return f"<div class='pill-group'>{inner}</div>"


def _severity_bar_html(sev_totals: Dict[str, int], neutral_when_empty: bool = False) -> str:
    """Proportional stacked severity hairline bar across critical/high/medium/low/info."""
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
    return f"<span class='status-inline info muted'><span class='dot'></span>{html.escape(status or 'queued')}</span>"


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
    return " · ".join(parts) if parts else "—"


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
        delivery_delta = f"{delivery_pct}% posted"
        delivery_delta_cls = "kpi-delta ok" if failed_reviews == 0 else "kpi-delta bad"
        repo_txt = f" · {unique_repos} repo" + ("" if unique_repos == 1 else "s") if unique_repos else ""
        rate_note = f"{posted_reviews} posted" + (f" · {failed_reviews} failed" if failed_reviews else "") + repo_txt
        ok_w = (posted_reviews / total_reviews) * 100.0
        bad_w = (failed_reviews / total_reviews) * 100.0
        delivery_bar = (
            "<div class='kpi-bar' aria-hidden='true'>"
            + (f"<div class='kpi-bar-seg seg-ok' style='width:{ok_w:.1f}%'></div>" if posted_reviews else "")
            + (f"<div class='kpi-bar-seg seg-critical' style='width:{bad_w:.1f}%'></div>" if failed_reviews else "")
            + "</div>"
        )
    else:
        delivery_delta = "Idle"
        delivery_delta_cls = "kpi-delta"
        rate_note = "No reviews recorded"
        delivery_bar = "<div class='kpi-bar' aria-hidden='true'><div class='kpi-bar-seg seg-neutral' style='width:100%'></div></div>"

    sev_totals: Dict[str, int] = {}
    for c in counts.values():
        for s, v in c.items():
            sev_totals[s] = sev_totals.get(s, 0) + v
    total_findings = sum(sev_totals.values())
    crit_count = sev_totals.get("critical", 0)
    high_count = sev_totals.get("high", 0)

    if total_findings == 0:
        findings_note = "No issues across visible PRs"
        findings_delta = "Clean"
        findings_delta_cls = "kpi-delta ok"
    else:
        parts = [f"{sev_totals[s]} {s}" for s in SEVERITY_ORDER if sev_totals.get(s, 0) > 0]
        findings_note = " · ".join(parts)
        if crit_count:
            findings_delta = f"{crit_count} critical"
            findings_delta_cls = "kpi-delta bad"
        elif high_count:
            findings_delta = f"{high_count} high"
            findings_delta_cls = "kpi-delta bad"
        else:
            findings_delta = "0 crit/high"
            findings_delta_cls = "kpi-delta ok"

    conflict_prs = sum(1 for r in reviews if _has_conflict(r))
    conflict_files_total = sum(
        len(parse_conflict_analysis(getattr(r, "conflict_analysis", None))) for r in reviews
    )
    conflict_href = "/dashboard" if conflicts_only else "/dashboard?conflicts=1"
    conflict_card_cls = "kpi kpi-active" if conflicts_only else "kpi"
    conflict_hint = "Clear filter" if conflicts_only else ("Filter →" if conflict_prs else "")
    conflict_delta = "Filtered" if conflicts_only else (f"{conflict_prs} open" if conflict_prs else "None")
    conflict_delta_cls = "kpi-delta accent" if conflicts_only else ("kpi-delta warn" if conflict_prs else "kpi-delta ok")

    if conflict_prs and total_reviews:
        file_part = f" · {conflict_files_total} file{'s' if conflict_files_total != 1 else ''}" if conflict_files_total else ""
        conflict_note = f"{conflict_prs} of {total_reviews} review{'s' if total_reviews != 1 else ''}{file_part}"
        c_pct = max(6.0, (conflict_prs / total_reviews) * 100.0)
        conflict_bar = (
            "<div class='kpi-bar' aria-hidden='true'>"
            f"<div class='kpi-bar-seg seg-conflict' style='width:{c_pct:.1f}%'></div>"
            "</div>"
        )
    else:
        conflict_note = "No active merge conflicts"
        conflict_bar = "<div class='kpi-bar' aria-hidden='true'><div class='kpi-bar-seg seg-neutral' style='width:100%'></div></div>"

    latencies = [
        getattr(r, "elapsed_seconds", None)
        for r in reviews
        if isinstance(getattr(r, "elapsed_seconds", None), (int, float))
    ]
    total_tokens = sum(
        (getattr(r, "input_tokens", 0) or 0) + (getattr(r, "output_tokens", 0) or 0)
        for r in reviews
    )
    active_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") in ("queued", "running"))
    failed_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") == "failed")
    done_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") == "done")

    if latencies:
        perf_val = f"{(sum(latencies) / len(latencies)):.1f}s"
        perf_sub = f"{total_tokens:,} tokens · {active_jobs} active job" + ("" if active_jobs == 1 else "s")
    else:
        perf_val = "—"
        perf_sub = f"{active_jobs} active queue job" + ("" if active_jobs == 1 else "s")

    if failed_jobs:
        perf_delta = f"{failed_jobs} failed"
        perf_delta_cls = "kpi-delta bad"
    elif active_jobs:
        perf_delta = f"{active_jobs} running"
        perf_delta_cls = "kpi-delta accent"
    else:
        perf_delta = "Queue healthy"
        perf_delta_cls = "kpi-delta ok"

    total_jobs = len(jobs)
    if total_jobs:
        j_segs = []
        if done_jobs:
            j_segs.append(f"<div class='kpi-bar-seg seg-ok' style='width:{(done_jobs / total_jobs) * 100.0:.1f}%'></div>")
        if active_jobs:
            j_segs.append(f"<div class='kpi-bar-seg seg-low' style='width:{(active_jobs / total_jobs) * 100.0:.1f}%'></div>")
        if failed_jobs:
            j_segs.append(f"<div class='kpi-bar-seg seg-critical' style='width:{(failed_jobs / total_jobs) * 100.0:.1f}%'></div>")
        queue_bar = f"<div class='kpi-bar' aria-hidden='true'>{''.join(j_segs)}</div>"
    else:
        queue_bar = "<div class='kpi-bar' aria-hidden='true'><div class='kpi-bar-seg seg-neutral' style='width:100%'></div></div>"

    return (
        "<section class='kpi-strip' aria-label='Summary metrics'>"
        "<div class='kpi'>"
        "<div class='kpi-top'><span class='kpi-label'>Reviews</span></div>"
        f"<div class='kpi-val-row'><span class='kpi-val'>{total_reviews}</span><span class='{delivery_delta_cls}'>{html.escape(delivery_delta)}</span></div>"
        f"<div class='kpi-foot'>{delivery_bar}<div class='kpi-sub' title='{html.escape(rate_note, quote=True)}'>{html.escape(rate_note)}</div></div>"
        "</div>"
        "<div class='kpi'>"
        "<div class='kpi-top'><span class='kpi-label'>Total Findings</span></div>"
        f"<div class='kpi-val-row'><span class='kpi-val'>{total_findings}</span><span class='{findings_delta_cls}'>{html.escape(findings_delta)}</span></div>"
        f"<div class='kpi-foot'>{_severity_bar_html(sev_totals, neutral_when_empty=True)}<div class='kpi-sub' title='{html.escape(findings_note, quote=True)}'>{html.escape(findings_note)}</div></div>"
        "</div>"
        f"<a class='{conflict_card_cls}' href='{conflict_href}'>"
        f"<div class='kpi-top'><span class='kpi-label'>Merge Conflicts</span>"
        + (f"<span class='kpi-link-hint'>{html.escape(conflict_hint)}</span>" if conflict_hint else "")
        + "</div>"
        f"<div class='kpi-val-row'><span class='kpi-val'>{conflict_prs}</span><span class='{conflict_delta_cls}'>{html.escape(conflict_delta)}</span></div>"
        f"<div class='kpi-foot'>{conflict_bar}<div class='kpi-sub' title='{html.escape(conflict_note, quote=True)}'>{html.escape(conflict_note)}</div></div>"
        "</a>"
        "<div class='kpi'>"
        "<div class='kpi-top'><span class='kpi-label'>Avg Latency</span></div>"
        f"<div class='kpi-val-row'><span class='kpi-val'>{html.escape(perf_val)}</span><span class='{perf_delta_cls}'>{html.escape(perf_delta)}</span></div>"
        f"<div class='kpi-foot'>{queue_bar}<div class='kpi-sub' title='{html.escape(perf_sub, quote=True)}'>{html.escape(perf_sub)}</div></div>"
        "</div>"
        "</section>"
    )


def _render_job_error_cell(job) -> str:
    err = _safe_str(getattr(job, "last_error", None)).strip()
    if not err:
        return "<span class='mut'>—</span>"
    esc_full = html.escape(err)
    preview = html.escape(err[:86] + ("…" if len(err) > 86 else ""))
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
            f"<span class='pr-title-snippet' title='{html.escape(pr_title, quote=True)}'>{html.escape(pr_title)}</span>"
            if pr_title else ""
        )
        sub_bits = [f"<span class='repo-name' title='{repo_esc}'>{repo_esc}</span>"]
        if pr_author:
            sub_bits.append(f"<span class='sub-sep'>·</span><span>@{html.escape(pr_author)}</span>")
        if sha:
            sub_bits.append(f"<span class='sub-sep'>·</span><span class='sha-mini'>{html.escape(sha)}</span>")
        c_pill = _conflict_pill(r)
        if c_pill:
            sub_bits.append(c_pill)

        telem_tip = _telemetry_tooltip(r)
        telem_title_attr = f" title='{html.escape(telem_tip, quote=True)}'" if telem_tip else ""
        created_str = r.created_at.strftime("%Y-%m-%d %H:%M") if getattr(r, "created_at", None) else ""

        review_rows_list.append(
            f"<tr class='clickable-row' data-href='/dashboard/review/{r.id}'>"
            f"<td class='num'><a class='rev-link' href='/dashboard/review/{r.id}'>#{r.id}</a></td>"
            "<td class='pr-primary-cell'>"
            f"<div class='pr-top-line'><a class='pr-link' href='/dashboard/review/{r.id}'>PR #{r.pr_number}</a>"
            f"{title_span}</div>"
            f"<div class='pr-sub-line'>{''.join(sub_bits)}</div>"
            "</td>"
            f"<td><span class='event-chip'>{html.escape(r.action or '')}</span></td>"
            f"<td>{_sev_pills(counts.get(r.id, {}))}</td>"
            f"<td class='telem col-num hide-md'{telem_title_attr}>{_telemetry_cell(r)}</td>"
            f"<td>{_status_html(r.status)}</td>"
            f"<td class='ts col-num'>{created_str}</td>"
            f"<td class='num'><span class='row-arrow' aria-hidden='true'>{ICO_CHEVRON}</span></td>"
            "</tr>"
        )

    rows = "".join(review_rows_list) or (
        "<tr><td colspan='8'><div class='empty-state'>"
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
        j_created = getattr(j, "created_at", None)
        j_ts = j_created.strftime("%m-%d %H:%M") if hasattr(j_created, "strftime") else ""
        job_rows_list.append(
            f"<tr data-job-status='{html.escape(j_status)}'>"
            f"<td class='num'><span class='rev-link'>#{j.id}</span></td>"
            f"<td><span class='repo-name' title='{j_repo_esc}'>{j_repo_esc}</span></td>"
            f"<td class='num'><strong style='font-weight:600'>PR #{j.pr_number or ''}</strong></td>"
            f"<td><span class='event-chip'>{html.escape(_safe_str(getattr(j, 'action', None)))}</span></td>"
            f"<td>{_job_status_html(j_status)}</td>"
            f"<td class='num col-num'>{getattr(j, 'attempts', 0) or 0}</td>"
            f"<td class='ts col-num hide-md'>{j_ts or '—'}</td>"
            f"<td class='job-err-cell'>{_render_job_error_cell(j)}</td>"
            "</tr>"
        )

    if job_rows_list:
        job_rows = "".join(job_rows_list) + (
            "<tr id='jobs-filter-empty' hidden><td colspan='8'><div class='empty-state'>"
            "<div class='empty-title'>No jobs match this filter.</div>"
            "<div class='empty-desc'>Switch back to All to view all recorded queue jobs.</div>"
            "</div></td></tr>"
        )
    else:
        job_rows = (
            "<tr><td colspan='8'><div class='empty-state'>"
            "<div class='empty-title'>No queued jobs recorded.</div>"
            "<div class='empty-desc'>Background review and conflict resolution jobs will appear here.</div>"
            "</div></td></tr>"
        )

    has_filters = bool(repo or status or conflicts_only or limit != 50)
    reset_btn = "<a class='btn btn-sm btn-ghost' href='/dashboard'>Reset</a>" if has_filters else ""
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
    active_chips_html = f"<div class='filter-chips'>{''.join(filter_chips)}</div>" if filter_chips else ""

    all_tab_cls = "view-tab active" if (not conflicts_only and not status) else "view-tab"
    conf_tab_cls = "view-tab active" if conflicts_only else "view-tab"
    fail_tab_cls = "view-tab active" if status == "failed_to_post" else "view-tab"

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

    # Single unified queue health signal (never duplicated across nav badge + right pill)
    queue_dot = ""
    health_html = "<a class='health-pill' href='#queue'><span class='health-dot'></span>Operational</a>"
    if active_jobs:
        queue_dot = "<span class='nav-dot live' aria-hidden='true'></span>"
        health_html = f"<a class='health-pill busy' href='#queue'><span class='health-dot'></span>{active_jobs} running</a>"
    elif failed_jobs:
        queue_dot = "<span class='nav-dot' aria-hidden='true'></span>"
        health_html = f"<a class='health-pill degraded' href='#queue'><span class='health-dot'></span>{failed_jobs} failed job{'s' if failed_jobs != 1 else ''}</a>"

    kpi_strip = _build_kpi_strip(reviews, counts, jobs, conflicts_only)
    nav_refresh = f"<a class='btn btn-sm' href='/dashboard'>{ICO_REFRESH}Refresh</a>"
    showing_label = f"{len(reviews)} review" + ("" if len(reviews) == 1 else "s")

    body = (
        "<div class='page-head'>"
        "<div class='page-title-col'>"
        "<h1>PR Review History</h1>"
        "<div class='sub'>Automated pull request reviews, static analysis findings, and merge conflict resolution.</div>"
        "</div>"
        "<div class='head-meta'>"
        f"<span class='head-count'>{showing_label}</span>"
        f"<a class='btn btn-sm' href='/reviews' target='_blank' rel='noopener noreferrer'>JSON API {ICO_EXT}</a>"
        "</div>"
        "</div>"
        f"{kpi_strip}"
        "<section class='card' aria-label='Pull request reviews'>"
        "<div class='card-head tabs-head'>"
        "<div class='view-tabs' role='navigation' aria-label='Review views'>"
        f"<a class='{all_tab_cls}' href='/dashboard'>All Reviews</a>"
        f"<a class='{conf_tab_cls}' href='/dashboard?conflicts=1'>Merge Conflicts</a>"
        f"<a class='{fail_tab_cls}' href='/dashboard?status=failed_to_post'>Failed to Post</a>"
        "</div>"
        "<div class='tabs-head-right'>"
        f"{active_chips_html}"
        f"{reset_btn}"
        f"<span class='count-chip'>{len(reviews)}</span>"
        "</div>"
        "</div>"
        "<div class='filter-bar'>"
        "<form class='filters' method='get' action='/dashboard'>"
        f"<div class='search-wrap'>{ICO_SEARCH}"
        f"<input id='repo-filter' type='text' name='repo' placeholder='Filter by repository (e.g. org/repo)' value='{html.escape(repo or '')}'>"
        "<kbd class='search-kbd' aria-hidden='true'>/</kbd>"
        "</div>"
        "<span class='select-wrap'>"
        "<select name='status' aria-label='Filter by status'><option value=''>All statuses</option>"
        f"<option value='posted'{' selected' if status == 'posted' else ''}>posted</option>"
        f"<option value='failed_to_post'{' selected' if status == 'failed_to_post' else ''}>failed_to_post</option>"
        f"</select><span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span>"
        "<span class='select-wrap'>"
        "<select name='conflicts' aria-label='Filter by conflicts'><option value=''>All PRs</option>"
        f"<option value='1'{' selected' if conflicts_only else ''}>With conflicts only</option>"
        f"</select><span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span>"
        "<span class='select-wrap'>"
        f"<select name='limit' aria-label='Row limit'>{limit_opts}</select>"
        f"<span class='select-chev' aria-hidden='true'>{ICO_CHEVRON_DOWN}</span></span>"
        "<button class='btn btn-ink' type='submit'>Filter</button>"
        "</form>"
        "</div>"
        "<div class='table-scroll'><table class='data-table'><thead><tr>"
        "<th>Review</th><th>Pull Request</th><th>Event</th>"
        "<th>Findings</th><th class='col-num hide-md'>Telemetry</th><th>Status</th><th class='col-num'>Date</th><th></th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
        "</section>"
        "<section id='queue' class='sec-wrap' aria-label='Job Queue Status'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Job Queue Status</h2>"
        f"<span class='count-chip'>{len(jobs)}</span>"
        "</div>"
        f"{queue_tabs or '<span class=\"card-meta\">Recent background jobs</span>'}"
        "</div>"
        "<div class='table-scroll'><table class='data-table'><thead><tr>"
        "<th>Job</th><th>Repository</th><th>PR</th><th>Action</th>"
        "<th>Status</th><th class='col-num'>Attempts</th><th class='col-num hide-md'>Queued</th><th>Last Error</th>"
        f"</tr></thead><tbody>{job_rows}</tbody></table></div>"
        "</div>"
        "</section>"
    )
    return _page(
        "PR Review History",
        body,
        active_nav="reviews",
        nav_extra=nav_refresh,
        queue_dot=queue_dot,
        health_html=health_html,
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


def _notice_banner(notice: Optional[str], error: Optional[str], job_id: Optional[int]) -> str:
    jid = f" (Job #{job_id})" if job_id else ""
    if error == "merged":
        return f"<div class='banner bad'>{ICO_ALERT}<div>Cannot resolve conflicts on a merged pull request.</div></div>"
    if error == "no_installation":
        return (
            f"<div class='banner bad'>{ICO_ALERT}<div>GitHub App installation ID was not found for this repository. "
            "Verify the app is installed and configured before resolving from the dashboard.</div></div>"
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
                f"<code>{h_ctype}</code></div>"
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
                    f"<div class='hunk-pane-head ours'><span class='hunk-pane-tag'>PR Branch</span>"
                    f"<span class='hunk-branch-code'>{ours_lbl}</span></div>"
                    f"{ours_block}</div>"
                    "<div class='hunk-pane'>"
                    f"<div class='hunk-pane-head theirs'><span class='hunk-pane-tag'>Base Branch</span>"
                    f"<span class='hunk-branch-code'>{theirs_lbl}</span></div>"
                    f"{theirs_block}</div>"
                    "</div>"
                )
            res_html = ""
            res = res_by_idx.get(h_idx)
            if res:
                strat = html.escape(str(res.get("strategy") or "merge"))
                conf = float(res.get("confidence") or 0.0)
                conf_pct = max(0, min(100, int(round(conf * 100))))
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
                    f"<span class='conf-inline'><span class='conf-txt'>confidence {conf:.2f}</span>"
                    f"<span class='conf-bar'><span class='conf-fill' style='width:{conf_pct}%'></span></span></span>"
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
            f"<span class='event-chip'>{ctype}</span>"
            f"<span class='mut' style='font-size:12px'>{len(hunks)} hunk{'s' if len(hunks) != 1 else ''}</span></div>"
            f"<div class='file-sum-right'>{badge}"
            f"<button type='button' class='btn-icon-xs' data-copy-text='{html.escape(raw_fn, quote=True)}' title='Copy file path' aria-label='Copy file path'>{ICO_COPY}</button>"
            "</div>"
            "</summary>"
            f"<div class='file-body'>{''.join(inner)}</div></details>"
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
        status_html = (
            "<span class='status-inline ok'><span class='dot'></span>No conflicts</span>"
            "<span class='mut' style='font-size:12.5px'>on latest check</span>"
        )
    elif has_conflict:
        status_html = (
            "<span class='pill conflict'><span class='dot'></span>Merge conflict detected</span>"
            "<span class='mut' style='font-size:12.5px'>Run dry-run analysis to inspect hunks and AI suggestions.</span>"
        )
    elif getattr(review, "has_merge_conflict", None) is False:
        status_html = "<span class='status-inline ok'><span class='dot'></span>Clean at review time</span>"
    else:
        status_html = "<span class='mut' style='font-size:12.5px'>Conflict status not recorded for this review.</span>"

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
                f"<tr><td class='num'><span class='rev-link'>#{r.id}</span></td>"
                f"<td><span class='event-chip'>{html.escape(str(getattr(r, 'source', '') or ''))}</span></td>"
                f"<td><code>{html.escape(str(getattr(r, 'mode', '') or ''))}</code></td>"
                f"<td><span class='pill {_resolution_status_class(st)}'><span class='dot'></span>{html.escape(st)}</span></td>"
                f"<td>{' · '.join(details) if details else '—'}</td>"
                f"<td class='ts col-num'>{ts}</td></tr>"
            )
        history_html = (
            "<div class='sec-wrap'>"
            "<div class='card'>"
            "<div class='card-head'>"
            "<div class='card-title-row'>"
            "<h3 class='card-title'>Conflict Resolution History</h3>"
            f"<span class='count-chip'>{len(resolutions)}</span>"
            "</div>"
            "</div>"
            "<div class='table-scroll'><table class='data-table'><thead><tr><th>Run</th><th>Source</th><th>Mode</th>"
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
    """Collapsible engineering audit drawer for raw per-agent feedback and static analysis outputs."""
    panels: List[tuple] = []
    agent_fields = [
        ("code_quality", "Code Quality Agent", _safe_str(getattr(review, "code_quality_feedback", None))),
        ("bug_logic", "Bug & Logic Agent", _safe_str(getattr(review, "bug_logic_feedback", None))),
        ("security", "Security Agent", _safe_str(getattr(review, "security_feedback", None))),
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
        "<span class='card-meta'>Per-agent &amp; tool outputs</span>"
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
        f"<button id='human-review-toggle' type='button' class='sev-tab' title='Show only findings flagged for human review'>"
        f"Human review ({human_review_count})</button>"
        if human_review_count else ""
    )

    finding_cards: List[str] = []
    for f in findings:
        sev_cls = _sev_class(f.severity)
        conf_val = getattr(f, "confidence", None)
        conf_html = ""
        if isinstance(conf_val, (int, float)):
            pct = max(0, min(100, int(round(float(conf_val) * 100))))
            conf_html = (
                "<span class='conf-inline'>"
                f"<span class='conf-txt'>confidence: {conf_val:.2f}</span>"
                f"<span class='conf-bar'><span class='conf-fill' style='width:{pct}%'></span></span>"
                "</span>"
            )
        inline_html = (
            f"<span class='inline-tag' title='Posted as an inline GitHub PR comment'>{ICO_COMMENT}<span>Inline</span></span>"
            if f.posted_inline else ""
        )
        human_flag = bool(getattr(f, "needs_human_review", False))
        sugg_html = (
            "<div class='remediation-box'>"
            f"<span class='remediation-label'>Recommended fix:</span>{format_inline_markdown(f.suggestion)}"
            "</div>"
            if f.suggestion else ""
        )

        # Quiet consolidated metadata strip at card footer (avoids loud stacked banners)
        footer_parts: List[str] = []
        if human_flag:
            footer_parts.append(f"<span class='human-flag-inline'>{ICO_ALERT}<span>Needs human review</span></span>")
        agents_list = [a.strip() for a in (f.agent or "").split(",") if a.strip()]
        if agents_list:
            chips = "".join(f"<span class='agent-chip'>{html.escape(a)}</span>" for a in agents_list)
            footer_parts.append(f"<span class='meta-kv'><span class='meta-kv-lbl'>Agents</span><span class='agent-chips'>{chips}</span></span>")
        if f.tool_ref:
            footer_parts.append(f"<span class='meta-kv'><span class='meta-kv-lbl'>Rule</span><code>{html.escape(f.tool_ref)}</code></span>")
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
                footer_parts.append(f"<span class='meta-kv'><span class='meta-kv-lbl'>Note</span><span>{note_esc}</span></span>")
        footer_html = f"<div class='finding-meta-row'>{''.join(footer_parts)}</div>" if footer_parts else ""

        loc_str = f"{f.file or ''}{':' + str(f.line) if f.line else ''}"
        search_hay = " ".join(
            p for p in (f.file, f.category, f.agent, f.message, f.suggestion, f.tool_ref, f.resolution_note) if p
        )

        finding_cards.append(
            f"<article class='finding-item sev-{sev_cls}' data-severity='{sev_cls}' "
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
            "<div class='finding-body'>"
            f"<div class='issue-msg'>{format_inline_markdown(f.message or '')}</div>"
            f"{sugg_html}"
            f"{_snippet_html(files_by_name.get(f.file), f.line)}"
            f"{footer_html}"
            "</div>"
            "</article>"
        )

    findings_body = (
        f"<div class='findings-list'>{''.join(finding_cards)}</div>"
        "<div id='findings-filter-empty' class='empty-state' hidden>"
        "<div class='empty-title'>No findings match the current filter.</div>"
        "<div class='empty-desc'>Clear the search filter or switch back to All severities.</div>"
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
        "<input id='finding-search' class='ctrl-input' type='text' placeholder='Filter findings... (/)' aria-label='Filter findings'>"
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
            f"<span class='meta-item'>{ICO_GIT_COMMIT}commit <code>{html.escape(short_sha)}</code>"
            f"<button type='button' class='btn-icon-xs' data-copy-text='{html.escape(commit_sha, quote=True)}' title='Copy full SHA' aria-label='Copy commit SHA'>{ICO_COPY}</button></span>"
        )
    if review.created_at:
        meta_items.append(f"<span class='meta-item'>{ICO_CLOCK}{review.created_at.strftime('%Y-%m-%d %H:%M')} UTC</span>")
    author = _safe_str(getattr(review.pull_request, "author", None)) if review.pull_request else ""
    if author:
        meta_items.append(f"<span class='meta-item'>{ICO_USER}author <code>{html.escape(author)}</code></span>")
    elapsed = getattr(review, "elapsed_seconds", None)
    if isinstance(elapsed, (int, float)):
        meta_items.append(f"<span class='meta-item'>latency <code>{elapsed:.1f}s</code></span>")
    llm_calls = getattr(review, "llm_calls", None)
    if isinstance(llm_calls, int):
        meta_items.append(f"<span class='meta-item'>LLM calls <code>{llm_calls}</code></span>")
    in_t = getattr(review, "input_tokens", None)
    out_t = getattr(review, "output_tokens", None)
    if isinstance(in_t, int) or isinstance(out_t, int):
        in_v = in_t or 0
        out_v = out_t or 0
        meta_items.append(f"<span class='meta-item'>tokens <code>{in_v:,} in / {out_v:,} out</code></span>")

    pr_title = html.escape(_safe_str(getattr(review.pull_request, "title", None))) if review.pull_request else ""
    pr_title_html = f"<div class='hero-pr-title'>{pr_title}</div>" if pr_title else ""

    # Executive verdict & coverage stats for hero summary strip
    has_conflict_now = _has_conflict(review)
    if has_conflict_now:
        verdict_pill = "<span class='pill conflict'><span class='dot'></span>Conflicts Detected</span>"
        verdict_sub = "Resolve merge conflicts before merging"
    elif sev_tally.get("critical") or sev_tally.get("high"):
        verdict_pill = "<span class='pill critical'><span class='dot'></span>Attention Required</span>"
        verdict_sub = f"{sev_tally.get('critical', 0)} critical · {sev_tally.get('high', 0)} high severity"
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
        if pr_files else "No file snapshots stored"
    )

    total_tok_val = (in_t or 0) + (out_t or 0) if (isinstance(in_t, int) or isinstance(out_t, int)) else None
    telem_val = f"{elapsed:.1f}s" if isinstance(elapsed, (int, float)) else "—"
    telem_sub_parts = []
    if total_tok_val is not None:
        telem_sub_parts.append(f"{total_tok_val:,} total tokens")
    if isinstance(llm_calls, int):
        telem_sub_parts.append(f"{llm_calls} LLM call{'s' if llm_calls != 1 else ''}")
    telem_sub = " · ".join(telem_sub_parts) or "Telemetry unavailable"

    # Avoid misleading green bar under "0 issues" when merge conflicts exist
    findings_bar = _severity_bar_html(sev_tally, neutral_when_empty=has_conflict_now)

    hero_summary_strip = (
        "<div class='hero-summary-grid'>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Merge Readiness</span>"
        f"<div class='hero-stat-val'>{verdict_pill}</div>"
        f"<span class='hero-stat-sub'>{html.escape(verdict_sub)}</span>"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Findings</span>"
        f"<div class='hero-stat-val'>{len(findings)} issue{'s' if len(findings) != 1 else ''}</div>"
        f"{findings_bar}"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Snapshot Coverage</span>"
        f"<div class='hero-stat-val'>{coverage_val}</div>"
        f"<span class='hero-stat-sub'>{coverage_sub}</span>"
        "</div>"
        "<div class='hero-stat'>"
        "<span class='hero-stat-lbl'>Pipeline Telemetry</span>"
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

    banner_html = _notice_banner(notice, error, job_id)
    conflicts_html = _conflicts_section(review, resolutions, active_job)
    diagnostics_html = _diagnostics_section(review, static_results)

    status_badge = _status_html(review.status)
    action_pill = f"<span class='event-chip'>{html.escape(review.action or '')}</span>" if review.action else ""

    jump_items = []
    if conflicts_html:
        jump_items.append("<a class='jump-link' href='#conflicts'>Merge Conflicts</a>")
    jump_items.append(f"<a class='jump-link' href='#findings'>Findings <span class='count-chip'>{len(findings)}</span></a>")
    if files_section:
        jump_items.append(f"<a class='jump-link' href='#files'>Files <span class='count-chip'>{len(pr_files)}</span></a>")
    if diagnostics_html:
        jump_items.append("<a class='jump-link' href='#diagnostics'>Diagnostics</a>")
    jump_items.append("<a class='jump-link' href='#summary'>Summary Comment</a>")
    jump_bar = f"<nav class='jump-nav' aria-label='Review sections'>{''.join(jump_items)}</nav>"

    raw_summary = review.summary_report or ""
    rendered_summary_html = render_markdown(raw_summary)

    env_ctx = f"{review.repo_name or ''} · PR #{review.pr_number}"
    nav_refresh = f"<a class='btn btn-sm' href='/dashboard/review/{review.id}'>{ICO_REFRESH}Refresh</a>"

    conflict_header_pill = _conflict_pill(review)
    body = (
        "<div class='detail-top-bar'>"
        "<div class='breadcrumb-trail'>"
        f"<a class='breadcrumb' href='/dashboard'>{ICO_BACK}All reviews</a>"
        f"<span class='bc-sep'>/</span><span>{html.escape(review.repo_name or '')}</span>"
        f"<span class='bc-sep'>/</span><strong style='font-weight:600;color:var(--fg)'>PR #{review.pr_number}</strong>"
        f"<span class='bc-sep'>/</span><span class='rev-link'>Review #{review.id}</span>"
        "</div>"
        "</div>"
        f"{banner_html}"
        "<section class='hero-card' aria-label='Review overview'>"
        "<div class='hero-body'>"
        "<div class='hero-main'>"
        "<div class='hero-title-row'>"
        f"<h1>{html.escape(review.repo_name or '')} · PR #{review.pr_number}</h1>"
        f"{conflict_header_pill}{status_badge}{action_pill}"
        "</div>"
        f"{pr_title_html}"
        "</div>"
        f"<div class='hero-actions'>{link}</div>"
        "</div>"
        f"<div class='meta-strip'>{''.join(meta_items)}</div>"
        f"{hero_summary_strip}"
        "</section>"
        f"{jump_bar}"
        f"{conflicts_html}"
        "<section id='findings' class='sec-wrap' aria-label='Findings'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Findings</h2>"
        f"<span id='findings-visible-count' class='count-chip'>{len(findings)}</span>"
        "</div>"
        "<span class='card-meta'>Ordered by severity &amp; confidence</span>"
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
    )
    return _page(f"Review #{review.id}", body, active_nav="detail", nav_extra=nav_refresh, env_label=env_ctx)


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
