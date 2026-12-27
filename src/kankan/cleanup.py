"""Removing what previews left behind. Healthy previews are never touched."""

from dataclasses import dataclass, field
from pathlib import Path

from kankan import logs, previews, statuses
from kankan.errors import PreviewError
from kankan.registry import Preview, Registry, open_registry
from kankan.statuses import Status


@dataclass
class Report:
    """What was done, or would be in a dry run, and what could not be."""

    done: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def cleanup(state_dir: Path, dry_run: bool = False, report: Report | None = None) -> Report:
    """Clean up after orphaned, crashed and cut-off previews, and tidy the logs.

    A problem with one preview doesn't keep the others from being cleaned. A caller that passes
    its own report still has what was done when this is interrupted.
    """
    report = report or Report()
    with open_registry(state_dir) as registry:
        for seen in statuses.look(registry.all()):
            preview = seen.preview
            if _leftover(preview, seen.status) or _long_logs(state_dir, preview):
                try:
                    # Another command may be changing it, so look again once that is done.
                    with previews.alone(registry, preview.worktree):
                        _clean(registry, preview.worktree, dry_run, report)
                except PreviewError as error:
                    report.problems.append(f"{preview.id}: {error}")
        try:
            _delete_stray_logs(registry, dry_run, report)
        except PreviewError as error:
            report.problems.append(str(error))
    return report


def _leftover(preview: Preview, status: Status) -> str | None:
    """Why a preview needs cleaning, as the end of a sentence about it. None if it doesn't."""
    if status == "orphaned":
        return f"whose worktree {preview.worktree} is gone"
    if status == "crashed":
        return "which had crashed"
    if status == "stopped" and preview.state != "stopped":
        return "which ended when the Mac restarted"
    if preview.is_only_reserved:
        # Only true with its lock held, as _clean does: a start in progress looks the same.
        return "whose start was cut off"
    return None


def _long_logs(state_dir: Path, preview: Preview) -> list[Path]:
    return [log for log in logs.of(state_dir, preview.id) if logs.is_over_limit(log)]


def _clean(registry: Registry, worktree: str, dry_run: bool, report: Report) -> None:
    preview = registry.by_worktree(worktree)
    if preview is None:
        return  # another cleanup was first
    status = statuses.of(preview)
    reason = _leftover(preview, status)
    if reason:
        # A signal that came while the server was being ended would act before this is reported.
        with previews.uninterrupted():
            _clear(registry, preview, status, reason, dry_run, report)
    if status != "orphaned":
        for log in _long_logs(registry.state_dir, preview):
            if not dry_run:
                logs.trim(log)
            report.done.append(f"{'Would trim' if dry_run else 'Trimmed'} the log {log}.")


def _clear(
    registry: Registry, preview: Preview, status: Status, reason: str, dry_run: bool, report: Report
) -> None:
    """End what is left of a preview, remove it if it is orphaned, and report that."""
    ended, warning = False, None
    if preview.state != "stopped":
        end = previews.check_end if dry_run else previews.end
        ended, warning = end(registry, preview)
    if status == "orphaned":
        if not dry_run:
            for log in logs.of(registry.state_dir, preview.id):
                logs.delete(log)
            registry.delete(preview.id)
        verb = "Would remove" if dry_run else "Removed"
    else:
        verb = "Would clear what is left of" if dry_run else "Cleared what was left of"
    stopped = f", and {'stop' if dry_run else 'stopped'} its processes" if ended else ""
    report.done.append(f"{verb} {preview.id}, {reason}{stopped}.")
    if warning:
        report.warnings.append(warning)


def _delete_stray_logs(registry: Registry, dry_run: bool, report: Report) -> None:
    """Delete logs that belong to no preview."""
    # A start records its preview before it creates the log, and can't do so in the meantime.
    with registry.transaction():
        known = {
            log for preview in registry.all() for log in logs.of(registry.state_dir, preview.id)
        }
        for log in sorted(logs.folder(registry.state_dir).glob("*.log")):
            if log not in known:
                if not dry_run:
                    logs.delete(log)
                verb = "Would delete" if dry_run else "Deleted"
                report.done.append(f"{verb} the log {log}, which belongs to no preview.")
