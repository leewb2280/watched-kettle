import { useState } from "react";
import { t } from "../../localization.cjs";
import type { UsageLimitOption, UsageResponse } from "../types";
import { isStale, number, quotaTone, time } from "./presentation";
import { ResetCreditsDialog } from "./ResetCreditsDialog";

const ROW_ONE_IDS = new Set(["antigravity", "antigravity:gemini"]);
const ROW_THREE_IDS = new Set([
  "antigravity:claude_gpt",
  "antigravity:claude",
  "antigravity:gpt",
]);

function antigravityRows(limits: UsageLimitOption[]) {
  const gemini: UsageLimitOption[] = [];
  const models: UsageLimitOption[] = [];
  const claudeGpt: UsageLimitOption[] = [];
  for (const limit of limits) {
    if (ROW_ONE_IDS.has(limit.limit_id)) gemini.push(limit);
    else if (ROW_THREE_IDS.has(limit.limit_id)) claudeGpt.push(limit);
    else models.push(limit);
  }
  return [
    { key: "gemini", limits: gemini },
    { key: "models", limits: models },
    { key: "claude_gpt", limits: claudeGpt },
  ].filter((row) => row.limits.length > 0);
}

export function QuotaGroups({
  usage,
  compact = false,
}: {
  usage: UsageResponse;
  compact?: boolean;
}) {
  const [creditsOpen, setCreditsOpen] = useState(false);
  return (
    <div className="quota-groups">
      {!(usage.limit_groups || []).length && (
        <p className="quiet-row">{t("message.0898")}</p>
      )}
      {(usage.limit_groups || []).map((group) => {
        // Account-wide, so it sits beside the provider name, not under a card.
        const resetCredits =
          !compact &&
          group.key === "codex" &&
          usage.enabled &&
          !usage.data.account_checking &&
          typeof usage.data.reset_credit_count === "number"
            ? usage.data.reset_credit_count
            : null;
        const agRows =
          group.key === "antigravity" ? antigravityRows(group.limits) : [];
        const orderedLimits =
          group.key === "antigravity"
            ? agRows.flatMap((row) => row.limits)
            : group.limits;
        const renderCard = (limit: UsageLimitOption) => {
          const remaining = limit.window.remaining_percent;
          const displayRemaining =
            typeof remaining === "number" ? Math.round(remaining) : remaining;
          const [tone, quotaLabel] = quotaTone(remaining);
          // Past its reset with no new sample (claude_code_limits.bucket).
          const estimated = !!limit.window.estimated;
          const toneLabel = estimated ? t("message.0899") : quotaLabel;
          return (
            <article
              className={
                compact
                  ? `home-limit tone-${tone}`
                  : `quota-card card tone-${tone}`
              }
              key={limit.key}
            >
              {compact ? (
                <>
                  <span>{limit.label}</span>
                  <strong>
                    {number(displayRemaining)}
                    {typeof remaining === "number" && "%"}
                  </strong>
                  <span className="pill">{toneLabel}</span>
                </>
              ) : (
                <>
                  <div className="quota-heading">
                    <span>{limit.label}</span>
                    <span className="pill">{toneLabel}</span>
                  </div>
                  <div className="quota-value">
                    {number(displayRemaining)}
                    {typeof remaining === "number" && <span>%</span>}
                    <small>{t("message.0900")}</small>
                  </div>
                </>
              )}
              <div className="meter">
                <i
                  style={{
                    width: `${Math.max(0, Math.min(100, remaining || 0))}%`,
                  }}
                />
              </div>
              {!compact && (
                <>
                  <p>
                    {limit.window.resets_at
                      ? t("message.0901", {
                          value0: time(limit.window.resets_at),
                          value1: estimated ? " " + t("widget.estimated") : "",
                        })
                      : estimated
                        ? t("message.0902")
                        : t("message.0903")}
                  </p>
                  {group.key === "claude_code" &&
                    usage.claude_code?.data?.limits_observed_at && (
                      <p className="quota-source">
                        {time(usage.claude_code.data.limits_observed_at)}{" "}
                        {t("message.0904")}
                        {isStale(usage.claude_code.data.limits_observed_at)
                          ? t("message.0905")
                          : ""}
                      </p>
                    )}
                  {group.key === "antigravity" &&
                    usage.antigravity?.data?.limits_observed_at && (
                      <p className="quota-source">
                        {time(usage.antigravity.data.limits_observed_at)}{" "}
                        {t("message.0904")}
                        {isStale(usage.antigravity.data.limits_observed_at)
                          ? t("message.0905")
                          : ""}
                      </p>
                    )}
                </>
              )}
            </article>
          );
        };
        return (
          <section
            className="quota-provider"
            data-provider={group.key}
            key={group.key}
          >
            <div className="quota-provider-heading">
              <h3>{group.label}</h3>
              {resetCredits !== null && (
                <button
                  type="button"
                  className={`pill codex-reset-credits${resetCredits === 0 ? " is-empty" : ""}`}
                  disabled={resetCredits === 0}
                  aria-haspopup="dialog"
                  onClick={() => setCreditsOpen(true)}
                >
                  {t("usage.codex_reset_credits", { count: resetCredits })}
                </button>
              )}
            </div>
            {orderedLimits.length ? (
              compact ? (
                <div>{orderedLimits.map(renderCard)}</div>
              ) : group.key === "antigravity" ? (
                <div className="quota-row-stack">
                  {agRows.map((row) => (
                    <div
                      className="quota-grid"
                      data-ag-row={row.key}
                      key={row.key}
                    >
                      {row.limits.map(renderCard)}
                    </div>
                  ))}
                  <p className="quota-note">
                    {!usage.antigravity?.cli_detected
                      ? t("antigravity.quota_note_cli_missing")
                      : (usage.antigravity?.quota_poll_minutes ?? 5) === 0
                        ? t("antigravity.quota_note_poll_off")
                        : t("antigravity.quota_note")}
                  </p>
                </div>
              ) : (
                <div className="quota-grid">
                  {orderedLimits.map(renderCard)}
                  {group.key === "claude_code" && (
                    <p className="quota-note">{t("message.0906")}</p>
                  )}
                </div>
              )
            ) : (
              <p className="quiet-row">
                {group.key === "claude_code"
                  ? usage.claude_code?.status_line === "installed"
                    ? t("message.0907")
                    : t("message.0908")
                  : group.key === "antigravity"
                    ? !usage.antigravity?.cli_detected
                      ? t("antigravity.quota_note_cli_missing")
                      : (usage.antigravity?.quota_poll_minutes ?? 5) > 0
                        ? usage.antigravity.data?.quota_poll_failed
                          ? t("antigravity.quota_fetch_failed")
                          : t("antigravity.quota_waiting")
                        : usage.antigravity?.status_line === "installed"
                          ? t("antigravity.quota_note_poll_off")
                          : t("antigravity.quota_waiting_disconnected")
                    : t("message.0909")}
              </p>
            )}
          </section>
        );
      })}
      {creditsOpen &&
        !compact &&
        typeof usage.data.reset_credit_count === "number" && (
          <ResetCreditsDialog
            count={usage.data.reset_credit_count}
            credits={usage.data.reset_credits ?? null}
            close={() => setCreditsOpen(false)}
          />
        )}
    </div>
  );
}
