"""Local incident accounting over validated rows only."""

from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from watched_kettle.application.logging import (
    execution_environment,
    MAX_LOG_BYTES,
    LOG_BACKUP_COUNT,
)
from watched_kettle.localization import t


def agent(row):
    source = row.get("source")
    if source in ("codex", "claude_code", "antigravity"):
        return source
    component = row["component"]
    for name in ("antigravity", "claude_code", "codex"):
        if name in component:
            return name
    return (
        "codex"
        if component
        in (
            "usage.service",
            "integrations.account_monitor",
            "features.project_metadata",
        )
        else "system"
    )


def incidents(logs):
    # Preserve file order for simultaneous events. Late service responses take
    # precedence over the transport timeout only when their traces match.
    entries: list[tuple[datetime, dict[str, Any]]] = []
    first = last = None
    linked = set()
    restored: dict[int, bool] = {}
    windows = {}
    for rows in logs.values():
        for row in rows:
            stamp = datetime.fromisoformat(row["ts"])
            first = min(first or stamp, stamp)
            last = max(last or stamp, stamp)
            event = row["event"]
            if (
                event
                not in (
                    "metadata_target_selected",
                    "metadata_target_removed",
                    "metadata_discarded",
                    "metadata_failed",
                    "metadata_recovered",
                    "probe_recovered",
                    "request_recovered",
                    "topmost_restored",
                    "connection_replace",
                )
                and row["level"] not in ("WARNING", "ERROR", "CRITICAL")
                and not event.endswith("_failed")
            ):
                continue
            run = row["run_id"]
            window = (run, row.get("window"))
            if row.get("window") and event in (
                "topmost_lost",
                "topmost_sunk",
                "topmost_covered",
            ):
                windows[window] = (stamp, len(entries))
            if event == "topmost_restore_failed":
                windows.pop(window, None)
            if event == "topmost_restored" and window in windows:
                start, index = windows.pop(window)
                if timedelta() <= stamp - start <= timedelta(seconds=2):
                    restored[index] = True
                    continue
            if event in (
                "metadata_failed",
                "request_failed",
                "probe_request_failed",
                "metadata_discarded",
            ) and row.get("trace_id"):
                linked.add((run, row["trace_id"]))
            entries.append((stamp, row))

    output = []
    active: dict = {}
    lookup_targets: dict[tuple, tuple] = {}

    selected = {}
    probes = set()
    for index, (stamp, row) in enumerate(entries):
        event = row["event"]
        run = row["run_id"]
        trace = (run, row.get("trace_id"))
        target = (
            run,
            row.get("thread_ref"),
            row.get("generation"),
            row.get("target_version"),
        )
        if event == "metadata_target_selected":
            selected[target] = row.get("scope")
            continue
        if event == "metadata_target_removed":
            selected.pop(target, None)
            active.pop(target, None)
            continue
        if event == "metadata_discarded":
            continue
        # The transport logs each timeout. Metadata deliberately suppresses
        # unchanged failures for 60s. Match only a known reader and live target.
        reader = (
            run,
            str(row.get("trace_id", "")).partition("-")[0],
            row.get("thread_ref"),
        )
        if event == "metadata_failed" and reader[1] and reader[2]:
            lookup_targets[reader] = target
        if event == "request_timeout":
            if trace in linked or (
                row.get("operation") == "thread/read"
                and lookup_targets.get(reader) in active
            ):
                continue
        if event == "connection_replace":
            if row.get("phase") in ("identity_changed", "auth_file_changed"):
                active = {k: v for k, v in active.items() if k[0] != run}
            continue
        key: tuple[Any, ...] | None = None
        reason = "other"
        if event.startswith("metadata_") and row.get("thread_ref"):
            key = target
            reason = "metadata"
        elif (
            event in ("request_failed", "request_recovered")
            and row.get("operation")
            and "attempt" in row
        ):
            key = (run, "request", row["operation"])
            reason = "request"
        elif (
            row.get("client_role") == "account_probe"
            or event.startswith("probe_")
            or event == "account_check_finished"
        ):
            operation = row.get("operation_id")
            if operation and event != "probe_recovered":
                if (run, operation) in probes:
                    continue
                probes.add((run, operation))
            key = (run, "probe") if operation or event == "probe_recovered" else None
            reason = "account"
        elif event.startswith("topmost_"):
            reason = "window"
        elif event == "request_timeout" or row.get("error_code") == "timeout":
            reason = "timeout"
        elif "usage" in row["component"]:
            reason = "request"
        elif "app_server" in row["component"]:
            reason = "connection"
        if event in (
            "request_recovered",
            "probe_recovered",
            "metadata_recovered",
            "topmost_restored",
        ):
            active.pop(key, None)
            output.append((stamp, "recoveries", agent(row), reason))
            continue
        if index in restored:
            output.append((stamp, "restores", agent(row), reason))
            continue
        if (
            event == "metadata_failed"
            and selected.get(target) == "unknown"
            and row.get("rpc_code") == -32600
        ):
            output.append((stamp, "refusals", agent(row), reason))
            continue
        if event == "metadata_failed" and row.get("error_code") == "closed":
            continue
        if key is not None:
            if key in active and row.get("attempt") != 1:
                continue
            active[key] = stamp
        kind = (
            "errors"
            if row["level"] in ("ERROR", "CRITICAL")
            or event.endswith("_failed")
            or event
            in (
                "request_timeout",
                "probe_finished",
                "account_check_finished",
                "process_error",
            )
            else "warnings"
        )
        output.append((stamp, kind, agent(row), reason))
    return first, last, output


def report(data, size, excluded, unavailable, now=None):
    now = now or datetime.now(timezone.utc)
    first, last, events = data

    def period(days):
        since = now - timedelta(days=days)
        stats = dict(errors=0, warnings=0, recoveries=0, restores=0, refusals=0)
        counts: Counter = Counter()
        latest = None
        for stamp, kind, source, reason in events:
            if since <= stamp <= now:
                stats[kind] += 1
                if kind == "errors":
                    latest = max(latest or stamp, stamp)
                    counts[source, reason] += 1
        return dict(
            **stats,
            short=not first or first > since,
            lastError=latest.isoformat() if latest else "",
            groups=[
                dict(source=s, reason=r, count=n) for (s, r), n in counts.most_common()
            ],
        )

    return dict(
        bytes=size,
        limit=MAX_LOG_BYTES * (LOG_BACKUP_COUNT + 1),
        oldest=first.isoformat() if first else "",
        latest=last.isoformat() if last else "",
        unavailable=unavailable,
        excluded=excluded,
        day=period(1),
        week=period(7),
    )


_SUMMARY_LABELS = {
    "oldest": "logs.oldest",
    "latest": "logs.latest",
    "excluded": "logs.excluded",
    "day": "logs.day",
    "week": "logs.week",
    "errors": "logs.errors",
    "warnings": "logs.warnings",
    "recoveries": "logs.recoveries",
    "lastError": "logs.lastError",
    "refusals": "logs.refusals",
    "restores": "logs.restores",
}
_SOURCE_LABELS = {
    "system": "logs.system",
    "codex": "logs.codex",
    "claude_code": "logs.claude_code",
    "antigravity": "logs.antigravity",
}
_REASON_LABELS = {
    "metadata": "logs.metadata",
    "request": "logs.request",
    "account": "logs.account",
    "window": "logs.window",
    "connection": "logs.connection",
    "timeout": "logs.timeout",
    "other": "logs.other",
}


def summary_files(stats, *, detailed=False):
    environment = execution_environment()
    if detailed:
        environment["mode"] = "detailed"
    summary = dict(environment=environment, **stats)
    lines = [t("logs.title")]
    for k, v in summary["environment"].items():
        lines.append(f"{k} = {v}")
    for key in ("oldest", "latest", "excluded"):
        lines.append(f"{t(_SUMMARY_LABELS[key])} = {stats[key]}")
    for key in ("day", "week"):
        lines.append(t(_SUMMARY_LABELS[key]))
        for metric in (
            "errors",
            "warnings",
            "recoveries",
            "lastError",
            "refusals",
            "restores",
        ):
            lines.append(f"{t(_SUMMARY_LABELS[metric])} = {stats[key][metric]}")
        if stats[key]["short"]:
            lines.append(t("logs.short"))
        for group in stats[key]["groups"]:
            source = t(_SOURCE_LABELS.get(group["source"], "logs.system"))
            reason = t(_REASON_LABELS.get(group["reason"], "logs.other"))
            lines.append(f"{source} / {reason} = {group['count']}")
    return summary, "\n".join(lines) + "\n"
