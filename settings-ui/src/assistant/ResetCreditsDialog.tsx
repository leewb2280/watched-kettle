import { locale, t } from "../../localization.cjs";
import { Modal } from "../components";
import type { ResetCredit } from "../types";

const DAY_MS = 86400000;

const monthDay = (value: string) =>
  new Date(value).toLocaleDateString(locale(), {
    month: "long",
    day: "numeric",
  });

function expiry(credit: ResetCredit) {
  if (!credit.expires_at) return t("usage.reset_credit_no_expiry");
  const days = Math.max(
    0,
    Math.ceil((new Date(credit.expires_at).getTime() - Date.now()) / DAY_MS),
  );
  return t("usage.reset_credit_expires", {
    date: monthDay(credit.expires_at),
    days,
  });
}

// Built on use so the labels follow the active language pack.
const statusLabel = (status: ResetCredit["status"]) =>
  status === "redeeming"
    ? t("usage.reset_credit_redeeming")
    : status === "redeemed"
      ? t("usage.reset_credit_redeemed")
      : "";

// Read-only: redeeming a credit changes the account, so the app never does it.
export function ResetCreditsDialog({
  count,
  credits,
  close,
}: {
  count: number;
  credits: ResetCredit[] | null;
  close: () => void;
}) {
  return (
    <Modal
      title={t("usage.reset_credits_title")}
      className="reset-credits-modal"
      close={close}
      footer={
        <button className="button primary" onClick={close}>
          {t("message.0970")}
        </button>
      }
    >
      <p className="reset-credits-count">
        {t("usage.codex_reset_credits", { count })}
      </p>
      {!credits?.length ? (
        <p className="field-description">{t("usage.reset_credit_pending")}</p>
      ) : (
        <ul className="reset-credit-list">
          {credits.map((credit, index) => (
            <li className="reset-credit-row" key={index}>
              <div className="reset-credit-head">
                {/* Backend text is shown as sent in every language; the app's
                    fallback title stays in the language check. */}
                <strong
                  data-user-text={credit.title ? "" : undefined}
                  title={credit.description || undefined}
                >
                  {credit.title || t("usage.reset_credits_title")}
                </strong>
                {statusLabel(credit.status) && (
                  <span className="pill">{statusLabel(credit.status)}</span>
                )}
              </div>
              <div className="reset-credit-dates">
                <span>{expiry(credit)}</span>
                {credit.granted_at && (
                  <span className="muted">
                    {t("usage.reset_credit_granted", {
                      date: monthDay(credit.granted_at),
                    })}
                  </span>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Modal>
  );
}
