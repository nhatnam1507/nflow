"""The one error type of the nflow scripts: a refusal with a catalog code, a message, an optional hint and an optional result."""

CODES = frozenset({
    "usage", "old_layout", "unknown_task", "unknown_workspace", "unknown_status", "unknown_commit",
    "invalid_argument",
    "no_tasks", "prd_missing", "not_approved", "invalid_prd", "invalid_task", "invalid_plan",
    "archive_exists", "task_live", "uncovered_commits", "no_prompt", "seal_mismatch",
    "worktree_conflict", "worktree_failed",
    "invalid_transition", "note_required", "evidence_required", "review_required", "check_failed",
    "attempt_cap", "open_tasks",
    "wrong_branch", "wrong_repo", "not_a_checkout", "no_workspace", "waiting_on_tasks",
    "waiting_on_base", "not_claimable",
    "generated_file", "frozen_archive", "journal_protected", "seal_protected", "live_prd",
    "registered_task", "other_workspace", "misplaced_plan",
    "user_only", "leader_held", "worker_held", "not_leader", "claude_failed", "launch_failed", "no_worker", "clean_incomplete",
    "git_failed", "journal_corrupt", "io_failed", "internal",
    "leader_routes", "workspace_removed", "use_bash",
})


class NflowError(ValueError):
    """A known refusal. `result` (dict, list or str) is printed to stdout before the error text.
    A ValueError subclass so callers that catch ValueError keep working."""

    def __init__(self, code, message, hint=None, result=None):
        if code not in CODES:
            raise KeyError(code)
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.result = result


class Block(NflowError):
    """A hook refusal: the tool call must not go ahead."""
