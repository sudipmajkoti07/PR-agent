import logging

from app.agents.orchestrator import run_pr_review
from app.database import SessionLocal
from app.db_service import save_pr_review, save_findings, has_posted_review
from app.github_integration import post_check_run, post_pr_review, get_head_sha, github_review_session

logger = logging.getLogger(__name__)


def process_pr_review(payload: dict) -> None:
    """Runs a full PR review: agents -> post to GitHub -> store in the database.

    Raises if the agent run itself fails (so the job queue can retry). Posting/DB errors are
    logged but not raised, because retrying after a posted review would duplicate comments.
    """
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
            )
            save_findings(db, review.id, final_findings, posted_inline)
            logger.info("Saved review and %d findings to database for PR #%s.", len(final_findings), pr_number)
        except Exception:
            db.rollback()
            logger.exception("Database error saving review for PR #%s", pr_number)
        finally:
            db.close()
