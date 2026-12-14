import logging
from typing import Dict, List, Optional

from app.agents.orchestrator import _get_llm, load_repo_config, run_pr_review
from app.conflict_resolver import (
    ConflictFile,
    analyze_and_resolve_conflicts,
    extract_committed_conflicts,
    format_resolution_comment,
    three_way_merge,
)
from app.database import SessionLocal
from app.db_service import save_conflict_resolution, save_pr_review, save_findings, has_posted_review
from app.findings import has_merge_conflict
from app.github_integration import (
    check_commenter_write_access,
    commit_conflict_resolution,
    fetch_conflict_context,
    fetch_pr_files,
    fetch_pull_request_payload,
    post_check_run,
    post_pr_comment,
    post_pr_review,
    get_head_sha,
    github_review_session,
)

logger = logging.getLogger(__name__)

# Modes the dashboard may request. Direct pushes onto the PR branch stay comment-only (`/pragent resolve --direct`).
DASHBOARD_RESOLVE_MODES = ("dry_run", "helper")
# Outcomes of a dashboard run that are also worth a PR comment (others are shown in the dashboard only).
_DASHBOARD_COMMENT_STATUSES = ("pr_created", "committed")


def _record_resolution(payload: dict, outcome: dict, mode: Optional[str], conflict_files: List[ConflictFile]) -> None:
    """Stores a resolution outcome for the dashboard (never raises)."""
    if not SessionLocal:
        return
    cmd = payload.get("command") or {}
    repo_name = (payload.get("repository") or {}).get("full_name")
    pr_number = (payload.get("pull_request") or {}).get("number")
    if not repo_name or pr_number is None:
        return
    db = SessionLocal()
    try:
        save_conflict_resolution(
            db, repo_name, pr_number, outcome,
            source=cmd.get("source") or "comment",
            requested_by=cmd.get("user"),
            mode=mode,
            conflict_analysis=[cf.to_dict() for cf in conflict_files if cf.is_conflicted],
        )
    except Exception:
        db.rollback()
        logger.exception("Could not store conflict resolution outcome for %s#%s", repo_name, pr_number)
    finally:
        db.close()


def process_conflict_resolution(payload: dict) -> dict:
    """Handles `/pragent resolve`, `/pragent conflicts` and dashboard "Resolve" requests on a pull request."""
    cmd = payload.get("command") or {}
    requested_mode = (cmd.get("mode") or "default").lower()
    commenter = cmd.get("user")
    author_assoc = cmd.get("author_association")
    from_dashboard = cmd.get("source") == "dashboard"
    pr_number = (payload.get("pull_request") or {}).get("number")
    repo_name = (payload.get("repository") or {}).get("full_name")

    logger.info("Conflict resolution requested on %s#%s by %s (mode=%s, source=%s).",
                repo_name, pr_number, commenter, requested_mode, cmd.get("source") or "comment")

    effective_mode: Optional[str] = requested_mode

    def finish(outcome: dict, conflict_files: List[ConflictFile], base_ref: str) -> dict:
        _record_resolution(payload, outcome, effective_mode, conflict_files)
        if not from_dashboard or outcome.get("status") in _DASHBOARD_COMMENT_STATUSES:
            try:
                post_pr_comment(payload, format_resolution_comment(conflict_files, base_ref, outcome))
            except Exception:
                logger.exception("Error posting conflict resolution comment for %s#%s", repo_name, pr_number)
                if outcome.get("status") not in _DASHBOARD_COMMENT_STATUSES:
                    raise
        return outcome

    if from_dashboard and requested_mode not in DASHBOARD_RESOLVE_MODES:
        return finish({"status": "error", "message": f"Mode `{requested_mode}` is not allowed from the dashboard."},
                      [], "main")

    with github_review_session():
        pr_dict = fetch_pull_request_payload(payload)
        cfg = load_repo_config(payload)
        base_ref = (pr_dict.get("base") or {}).get("ref") or "main"
        head_ref = (pr_dict.get("head") or {}).get("ref") or "HEAD"
        pr_author = (pr_dict.get("user") or {}).get("login")

        if pr_dict.get("merged") is True or pr_dict.get("state") == "closed":
            outcome = {"status": "error", "message": "Cannot resolve conflicts on a closed or already-merged pull request."}
            return finish(outcome, [], base_ref)

        effective_mode = cfg.resolve_target if requested_mode == "default" else requested_mode
        is_dry_run = effective_mode == "dry_run"

        # Dashboard requests are already authenticated with DASHBOARD_TOKEN (and limited to dry-run / helper PR).
        has_write = from_dashboard or check_commenter_write_access(payload, commenter, author_assoc)
        if not has_write and not (is_dry_run and commenter and pr_author and commenter.lower() == pr_author.lower()):
            outcome = {
                "status": "unauthorized",
                "message": (
                    f"@{commenter or 'user'} does not have write access to `{repo_name}` to run "
                    f"`{cmd.get('raw') or '/pragent resolve'}`."
                    + (" PR authors can run `/pragent resolve --dry-run` for read-only suggestions." if not is_dry_run else "")
                ),
            }
            return finish(outcome, [], base_ref)

        # 1. Fetch PR files (for committed conflict markers + content cache) and 3-way conflict context
        try:
            pr_files = fetch_pr_files(payload)
        except Exception as e:
            logger.warning("Could not fetch PR files for conflict resolution: %s", e)
            pr_files = []

        conflict_ctx = fetch_conflict_context(payload, pr_files=pr_files)
        conflict_files: List[ConflictFile] = []
        clean_merged_files: Dict[str, Optional[str]] = {}
        seen_names = set()
        has_branch_conflict = False

        if conflict_ctx:
            for cand in conflict_ctx.get("candidates") or ():
                cf = three_way_merge(
                    cand["filename"],
                    cand.get("ancestor"),
                    cand.get("ours"),
                    cand.get("theirs"),
                    ours_label=head_ref,
                    theirs_label=base_ref,
                )
                seen_names.add(cf.filename)
                if cf.is_conflicted:
                    conflict_files.append(cf)
                    has_branch_conflict = True
                else:
                    clean_merged_files[cf.filename] = cf.clean_merged_content

        # Also check for accidentally committed conflict markers (`<<<<<<<` / `>>>>>>>`)
        for pf in pr_files:
            fn = pf.get("filename")
            if not fn or fn in seen_names or pf.get("status") == "removed":
                continue
            committed_cf = extract_committed_conflicts(fn, pf.get("content"))
            if committed_cf:
                conflict_files.append(committed_cf)
                seen_names.add(fn)

        if not conflict_files:
            skipped_overlap = (conflict_ctx or {}).get("skipped_overlap") or []
            if skipped_overlap:
                outcome = {
                    "status": "blocked",
                    "message": (
                        "Only binary/lockfile(s) conflict with `" + base_ref + "`: "
                        + ", ".join(f"`{p}`" for p in skipped_overlap[:5])
                        + ". Resolve these files manually."
                    ),
                }
            else:
                head_sha = (pr_dict.get("head") or {}).get("sha") or ""
                sha_note = f" on `{head_sha[:7]}`" if head_sha else ""
                outcome = {"status": "no_conflicts", "message": f"No merge conflicts detected against `{base_ref}`{sha_note}."}
            return finish(outcome, [], base_ref)

        # 2. Generate AI resolutions for every conflicted file
        analyze_and_resolve_conflicts(
            conflict_files,
            llm_factory=_get_llm,
            base_ref=base_ref,
            head_ref=head_ref,
            suggest=True,
        )

        # 3. Either post dry-run suggestions or commit safely (direct vs helper PR)
        if is_dry_run:
            outcome = {"status": "dry_run"}
            return finish(outcome, conflict_files, base_ref)

        unsafe = [cf for cf in conflict_files if not cf.safe_to_commit]
        if unsafe:
            reasons = []
            for cf in unsafe:
                if cf.has_redacted_secret:
                    reasons.append(f"`{cf.filename}` (contains redacted secret)")
                elif cf.syntax_error:
                    reasons.append(f"`{cf.filename}` ({cf.syntax_error})")
                elif cf.conflict_type == "modify_delete":
                    reasons.append(f"`{cf.filename}` (modify/delete conflict)")
                elif cf.resolution_error:
                    reasons.append(f"`{cf.filename}` ({cf.resolution_error})")
                else:
                    reasons.append(f"`{cf.filename}` (incomplete resolution)")
            outcome = {
                "status": "blocked",
                "message": "Cannot auto-commit: " + "; ".join(reasons) + ". Review the proposed resolutions below.",
            }
            return finish(outcome, conflict_files, base_ref)

        # If any hunk is low-confidence / flagged needs_human_review, prefer a helper PR over direct push
        fallback_reason = None
        commit_target = effective_mode
        if commit_target == "pr" and any(cf.needs_human_review for cf in conflict_files):
            commit_target = "helper"
            fallback_reason = (
                "One or more conflict hunks had low confidence or were flagged for human review; "
                "opened a helper resolution PR instead of pushing directly to the PR branch."
            )

        resolved_map = {cf.filename: cf.resolved_content for cf in conflict_files if cf.resolved_content is not None}
        outcome = commit_conflict_resolution(
            payload,
            conflict_context=conflict_ctx,
            resolved_files=resolved_map,
            clean_merged_files=clean_merged_files,
            target=commit_target,
            pr_number=pr_number,
            is_merge_commit=has_branch_conflict,
        )
        if fallback_reason and outcome.get("status") == "pr_created" and not outcome.get("fallback_reason"):
            outcome["fallback_reason"] = fallback_reason

        return finish(outcome, conflict_files, base_ref)


def process_pr_review(payload: dict) -> None:
    """Runs a full PR review (or `/pragent resolve` command): agents -> post to GitHub -> store in DB.

    Raises if the agent run itself fails (so the job queue can retry). Posting/DB errors are
    logged but not raised, because retrying after a posted review would duplicate comments.
    """
    if payload.get("action") == "resolve_conflicts":
        process_conflict_resolution(payload)
        return
    pr_data = payload.get("pull_request", {})
    action = payload.get("action")
    if action == "closed" and pr_data.get("merged"):
        action = "merged"
    pr_title = pr_data.get("title")
    pr_number = pr_data.get("number")
    repo_name = payload.get("repository", {}).get("full_name")
    pr_author = pr_data.get("user", {}).get("login")
    pr_url = pr_data.get("html_url")
    commit_sha = pr_data.get("head", {}).get("sha")

    logger.info("Review started for PR %s: #%s - %s on %s", action, pr_number, pr_title, repo_name)

    is_merged_review = action == "merged"

    # Idempotency 1: this exact commit was already reviewed and posted (webhook redelivery,
    # `reopened` without new commits, a job re-queued after the review had been posted).
    if SessionLocal and commit_sha and repo_name and pr_number is not None:
        db = SessionLocal()
        try:
            already = has_posted_review(db, repo_name, pr_number, commit_sha, merged=is_merged_review)
        except Exception:
            db.rollback()
            logger.exception("Could not check for an existing review; continuing.")
            already = False
        finally:
            db.close()
        if already:
            logger.info("PR #%s commit %s already has a posted %s review; skipping.",
                        pr_number, commit_sha[:7], action)
            return

    with github_review_session():
        # Run the review process (LangGraph)
        review_result = run_pr_review(payload)

        # Idempotency 2: the author pushed again while this review was running. A newer job exists for the
        # new head, so posting this one would only add stale comments.
        if not is_merged_review and commit_sha:
            current_head = get_head_sha(payload)
            if current_head and current_head != commit_sha:
                logger.info("PR #%s moved on (%s -> %s) during the review; not posting the stale result.",
                            pr_number, commit_sha[:7], current_head[:7])
                return

        summary_report = review_result.get("final_summary", "Review failed to generate.")
        if action == "merged":
            summary_report = "**Post-merge review** (this PR has been merged)\n\n" + summary_report
        code_quality = review_result.get("code_quality_feedback")
        bug_logic = review_result.get("bug_logic_feedback")
        security = review_result.get("security_feedback")
        dependency_audit = review_result.get("dependency_audit_feedback")
        final_findings = review_result.get("final_findings", [])
        inline_comments = review_result.get("inline_comments", [])
        elapsed_seconds = review_result.get("elapsed_seconds")
        usage = review_result.get("usage") or {}
        conflict_analysis = list(review_result.get("conflict_analysis") or [])
        merge_conflict = (
            False if is_merged_review
            else bool(has_merge_conflict(review_result.get("pr_data") or pr_data) or conflict_analysis)
        )

        logger.info("Generated report for PR #%s:\n%s", pr_number, summary_report)

        # Post inline comments + summary review back to GitHub
        review_status = "posted"
        posted_inline = False
        try:
            posted_inline = post_pr_review(
                payload, summary_report, inline_comments,
                summary_key="merged" if is_merged_review else "review",
            )
        except Exception:
            logger.exception("Error posting PR review for #%s", pr_number)
            review_status = "failed_to_post"

        if not is_merged_review and review_status == "posted":
            try:
                post_check_run(
                    payload,
                    final_findings,
                    summary_report,
                    fail_on=review_result.get("fail_on", "high"),
                    skipped=bool(review_result.get("skipped_on_conflict")),
                )
            except Exception as e:
                logger.warning("Skipping Check Run for PR #%s: %s", pr_number, e)

    # Save review, findings and PR metadata into PostgreSQL
    if SessionLocal:
        db = SessionLocal()
        try:
            review = save_pr_review(
                db=db,
                repo_name=repo_name,
                pr_number=pr_number,
                action=action,
                title=pr_title,
                author=pr_author,
                pr_url=pr_url,
                commit_sha=commit_sha,
                code_quality_feedback=code_quality,
                bug_logic_feedback=bug_logic,
                security_feedback=security,
                dependency_audit_feedback=dependency_audit,
                summary_report=summary_report,
                status=review_status,
                elapsed_seconds=elapsed_seconds,
                llm_calls=usage.get("llm_calls"),
                input_tokens=usage.get("input_tokens"),
                output_tokens=usage.get("output_tokens"),
                reviewed_files=review_result.get("reviewed_files"),
                has_merge_conflict=merge_conflict,
                conflict_analysis=conflict_analysis,
                installation_id=(payload.get("installation") or {}).get("id"),
            )
            save_findings(db, review.id, final_findings, posted_inline)
            logger.info("Saved review and %d findings to database for PR #%s.", len(final_findings), pr_number)
        except Exception:
            db.rollback()
            logger.exception("Database error saving review for PR #%s", pr_number)
        finally:
            db.close()
