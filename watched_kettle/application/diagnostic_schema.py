"""Strict projections for the settings window and shareable diagnostics."""

from datetime import datetime, timezone
import math
import re

from watched_kettle.application.logging import _EVENT_FIELDS, LOG_SCHEMA_VERSION

_COMPONENTS = frozenset(
    """
application.app application.integrations application.logging application.paths application.runtime
application.startup application.update hotkeys integrations.account_monitor integrations.antigravity_cli_usage
integrations.codex_app_server integrations.codex_turn_status pet.window settings.language storage.database
update.rules usage.antigravity usage.claude_code usage.service usage.widget usage.worker
features.project_activity integrations.codex_ipc features.project_metadata ui.actionable_bubbles
features.notification_actions integrations.codex_app_server_hub
""".split()
)
_EVENTS = frozenset(
    """
probe_summary request_recovered probe_recovered connection_replace connection_retained account_check_finished account_checking active_limits_started active_limits_stopped activity_diagnostics_enabled
activity_trace_enabled announced auth_file_changed auth_file_changed_during_probe auto_check_failed auto_check_started
auto_update_staged auto_update_started auto_update_stopped backdrop_fallback client_error client_ready_changed
closed closing command_rejected completion_limits_requested component_close_failed component_closed component_start_failed
component_started configured connection_alert copy_failed download_finished fallback fetch_failed fetch_skipped
import_failed index_unavailable initialize_failed initialize_sent initialize_started initialize_succeeded initialized
install_started installed_announced legacy_data_root legacy_entry_failed legacy_entry_migrated limits_load_failed
limits_save_failed maintenance_deferred operation_failed partial_update_result probe_connection_failed probe_finished
probe_invalid_response probe_request_failed probe_request_rejected probe_started process_error process_finished
process_start process_start_failed qml_load_failed queue_overflow quit_requested ready_changed refresh_finished
refresh_started registered request_failed request_rejected request_timeout restart_failed restart_scheduled
rules_sync_failed rules_sync_saved rules_sync_skipped staged_announced staging_finished started thread_stop_timeout
tool_activation_migrated tool_switched topmost_covered topmost_lost topmost_restore_failed topmost_restored topmost_sunk
uninstall_version_updated activity_aggregated activity_changed activity_input bubble_card_visibility scope_corrected
turn_status_discarded turn_status_failed turn_status_resolved event_received event_observed activity_reset
bubble_card_removed bubble_row_membership completion_removed metadata_connection metadata_delivery_discarded
metadata_discarded metadata_invalidated metadata_target_selected navigation_context navigation_requested
navigation_result stored_turn_resolution metadata_failed metadata_recovered metadata_relation metadata_requested
metadata_resolved metadata_response metadata_target_registered metadata_target_removed activity_expired
activity_inactive activity_restored activity_stale completion_confirmation_expired completion_confirmed
completion_deferred conversation_classified conversation_discarded metadata_applied recovery_dropped
""".split()
)
# Never admit arbitrary strings just because they look like identifiers.
_TOKENS = _EVENTS | frozenset(
    """
codex claude_code antigravity system schedule unknown main internal subagent minimal detailed
same_account identity_changed connection_recovery initial shared account_probe source packaged pet-only pet-assistant private-beta public antigravity_transcript
named_pipe workspace_queue codex_jsonl claude_code_transcript
account/read account/rateLimits/read account/usage/read thread/read thread/list project/list
app-server initialize other periodic manual auth_file_changed startup shutdown start stop
ready offline online idle running waiting done failed cancelled ended active inactive
prompt task_start tool_start tool_end session_end session_start permission question compacted
compaction turn_mode approval user auto none error success ok pending restored failed_to_start
timeout rpc_error id_mismatch invalid_response request_invalidated old_generation stale_registration_or_epoch
stale_relation stale_delivery stale_timing resolved discarded stale_probe unavailable available signed_out
connection_closed connection_failed request_rejected executable_not_found server_error app_server_request_limit
Crashed FailedToStart ReadError WriteError UnknownError Timedout OSError ValueError TypeError RuntimeError
DesktopPet ActionableBubbleWindow QuickUsageWindow timer attached updated removed
confirmed identity_evidence identity_pending result_expired completion_expired confirmation_deadline
new_activity no_longer_in_cards dismissed project projectless unassigned thread assigned
accepted ignored rejected duplicate dispatch_accepted dispatch_rejected antigravity_target
claude_code_target invalid_id detected shown named queued requested responded loaded
click_through pet_actions connection_watch tray usage_companion center bubbles turn_status_monitor
conversation_metadata usage_service app_server_hub codex_server claude_code_transcript_monitor
antigravity_transcript_monitor codex_log_monitor account metadata_applied title_updated tool_wait
""".split()
)
_FIELDS_NUMERIC = frozenset(
    """
omitted failure_ms recovery_ms duration_ms delay_ms attempt queue_size bytes linked copied extracted member_count idle_s error_count
reads found_version supported_version request_id log_schema refresh_id exit_code generation epoch
target_version request_generation request_epoch request_version rpc_code lookup_epoch lookup_generation
lookup_version lookup_request_id active completed
""".split()
)
_FIELDS_BOOL = frozenset(
    """
ready enabled uncertain project_known title_present information_retained active completed compacting visible
included context_available hidden shown codex claude_code antigravity
""".split()
)
_HASH = re.compile("[0-9a-f]{10}")
_RUN = re.compile("[0-9a-f]{32}")
_VERSION = re.compile(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}")
_GROUPS = frozenset(
    """
codex_environment hooks_feature hook_trust global_hook_trust hook_health hook_config global_hook_config
jsonl_monitor claude_code antigravity project_activity hook_installs turn_end_monitor codex
claude_code_status_line antigravity_status_line
""".split()
)
_FLAGS = frozenset(
    """
pipe_listening queue_receiver_active exists valid enabled explicit deprecated_alias possibly_stale
codex_enabled detected config_exists sessions_root_exists active attached
""".split()
)
_COUNTS = frozenset(
    """
queued_events event_count pipe_event_count queue_event_count jsonl_event_count received_pipe_event_count
received_queue_event_count received_jsonl_event_count suppressed_duplicate_count schedule_event_count
codex_hook_event_count disabled_source_drop_count hook_event_count status_line_count tracked_files
active_turns detected_count approved_count expected_count installed_events expected_events
stale_expired_count uncertain_recovered_count
""".split()
)
_DATES = frozenset(
    """
last_received_at last_hook_received_at last_jsonl_received_at last_schedule_received_at last_status_line_at
last_detected_at recorded_at
""".split()
)


def timestamp(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if (
        not isinstance(value, str)
        or len(value) > 40
        or not re.fullmatch(r"[0-9T:Z+. -]+", value)
    ):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except ValueError, OverflowError:
        return None


def _number(value):
    return (
        type(value) in (int, float)
        and -(2**63) <= value < 2**63
        and math.isfinite(value)
    )


def safe_snapshot(value, depth=0):
    result: dict = {}
    if not isinstance(value, dict) or depth > 4:
        return result
    for k, v in value.items():
        if k in _GROUPS and isinstance(v, dict):
            result[k] = safe_snapshot(v, depth + 1)
        elif (
            k in _FLAGS
            and type(v) is bool
            or k in _COUNTS
            and type(v) is int
            and _number(v)
        ):
            result[k] = v
        elif k in _DATES and (stamp := timestamp(v)):
            result[k] = stamp.isoformat()
        elif (
            k in ("last_transport", "last_event", "state")
            and isinstance(v, str)
            and v in _TOKENS
        ):
            result[k] = v
        elif k == "last_error":
            result[k] = "connection_failed" if v else ""
        elif k == "latency" and isinstance(v, dict):
            result[k] = {
                ref: {
                    stage: n
                    for stage, n in times.items()
                    if stage
                    in (
                        "detected",
                        "queued",
                        "requested",
                        "responded",
                        "named",
                        "shown",
                        "restored",
                    )
                    and _number(n)
                }
                for ref, times in list(v.items())[:512]
                if isinstance(ref, str)
                and _HASH.fullmatch(ref)
                and isinstance(times, dict)
            }
    return result


def safe_row(record):
    if (
        not isinstance(record, dict)
        or type(record.get("schema")) is not int
        or record["schema"] != LOG_SCHEMA_VERSION
    ):
        return None
    stamp = timestamp(record.get("ts"))
    if not stamp or not all(
        isinstance(record.get(k), str)
        for k in ("component", "event", "run_id", "level")
    ):
        return None
    if (
        record["component"] not in _COMPONENTS
        or record["event"] not in _EVENTS
        or record["level"] not in ("INFO", "WARNING", "ERROR", "CRITICAL", "DEBUG")
        or not _RUN.fullmatch(record["run_id"])
    ):
        return None
    row = {k: record[k] for k in ("component", "schema", "run_id", "level", "event")}
    row["ts"] = stamp.isoformat().replace("+00:00", "Z")
    for k, v in record.items():
        if k not in _EVENT_FIELDS:
            continue
        if k == "source":
            if isinstance(v, str) and v in (
                "codex",
                "claude_code",
                "antigravity",
                "system",
                "schedule",
                "unknown",
            ):
                row[k] = v
        elif k == "transport":
            if isinstance(v, str) and v in (
                "codex_jsonl",
                "named_pipe",
                "workspace_queue",
                "claude_code_transcript",
                "antigravity_transcript",
            ):
                row[k] = v
        elif k == "trace_id":
            if isinstance(v, str) and re.fullmatch(r"[hp][0-9]{1,16}-[0-9]{1,16}", v):
                row[k] = v
        elif k.endswith("_ref"):
            if isinstance(v, str) and (not v or _HASH.fullmatch(v)):
                row[k] = v
        elif (
            k in _FIELDS_NUMERIC and _number(v) or k in _FIELDS_BOOL and type(v) is bool
        ):
            row[k] = v
        elif isinstance(v, str) and (
            k == "operation_id"
            and _RUN.fullmatch(v)
            or k in ("version", "python_version")
            and _VERSION.fullmatch(v)
            or k not in ("version", "python_version", "operation_id")
            and k not in _FIELDS_BOOL
            and k not in _FIELDS_NUMERIC
            and v in _TOKENS
        ):
            row[k] = v
    return row
