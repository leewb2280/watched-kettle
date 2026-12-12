import { useEffect, useRef, useState, type ReactNode } from "react";
import { Download, FolderOpen, Trash2 } from "lucide-react";
import { locale, t } from "../../localization.cjs";
import { Section, Switch, Modal } from "../components";
import type { LogReport } from "../protocol.generated";
import "./logs.css";

const PERIOD_LABELS = {
  day: "logs.day",
  week: "logs.week",
} as const;
const METRIC_LABELS = {
  errors: "logs.errors",
  recoveries: "logs.recoveries",
  warnings: "logs.warnings",
  lastError: "logs.lastError",
} as const;
const EXTRA_LABELS = {
  refusals: "logs.refusals",
  restores: "logs.restores",
  excluded: "logs.excluded",
} as const;
const SOURCE_LABELS: Record<string, string> = {
  system: "logs.system",
  codex: "logs.codex",
  claude_code: "logs.claude_code",
  antigravity: "logs.antigravity",
};
const REASON_LABELS: Record<string, string> = {
  metadata: "logs.metadata",
  request: "logs.request",
  account: "logs.account",
  window: "logs.window",
  connection: "logs.connection",
  timeout: "logs.timeout",
  other: "logs.other",
};

function date(value: string, time = false) {
  return value
    ? new Date(value).toLocaleString(locale(), {
        dateStyle: "medium",
        timeStyle: time ? "short" : undefined,
      })
    : t("logs.none");
}
function mib(bytes: number) {
  return (bytes / 1048576).toLocaleString(locale(), {
    maximumFractionDigits: 2,
  });
}
export function LogManagement({
  visible,
  refresh,
  notify,
  children,
}: {
  visible: boolean;
  refresh: number;
  notify: (value: string) => void;
  children: ReactNode;
}) {
  const [data, setData] = useState<LogReport>();
  const [period, setPeriod] = useState<"day" | "week">("day");
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const running = useRef(false);
  const [remaining, setRemaining] = useState(0);
  function update(next: LogReport) {
    setData(next);
    setRemaining(next.remaining);
  }
  async function run(action: () => Promise<void>, automatic = false) {
    if (running.current) return;
    running.current = true;
    setBusy(true);
    if (!automatic) setError("");
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : t("logs.error"));
    } finally {
      running.current = false;
      setBusy(false);
    }
  }
  const request = window.settings!.request;
  function reload() {
    void run(async () => {
      const state = await request("diagnostics.snapshot");
      update(state);
      if (!state.busy) update(await request("diagnostics.refresh"));
    }, true);
  }
  useEffect(() => {
    if (!visible) return;
    reload();
    const timer = window.setInterval(reload, 60000);
    return () => window.clearInterval(timer);
  }, [visible, refresh]);
  useEffect(() => {
    if (!visible || (!data?.remaining && !data?.busy)) return;
    const start = Date.now();
    const timer = window.setInterval(() => {
      const seconds = Math.max(
        0,
        data.remaining - Math.floor((Date.now() - start) / 1000),
      );
      setRemaining(seconds);
      if (!seconds || data.busy)
        void run(
          async () => update(await request("diagnostics.snapshot")),
          true,
        );
    }, 1000);
    return () => window.clearInterval(timer);
  }, [visible, data]);
  const disabled = busy || !!data?.busy || !data;
  const stats = data?.[period];
  const clock = [Math.floor(remaining / 60), remaining % 60]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
  return (
    <Section title={t("logs.title")}>
      <div className="log-panel">
        {error && (
          <div className="error-banner" role="alert">
            {error}
          </div>
        )}
        {data && stats ? (
          <>
            <div className="log-line">
              <strong>{t("logs.size")}</strong>
              <span>
                {t("logs.mib", {
                  used: mib(data.bytes),
                  limit: mib(data.limit),
                })}
              </span>
            </div>
            <progress
              aria-label={t("logs.size")}
              value={data.bytes}
              max={data.limit}
            />
            <div className="log-line">
              <span>{t("logs.period")}</span>
              <span>
                {data.oldest
                  ? [date(data.oldest), date(data.latest)].join(" – ")
                  : t("logs.none")}
              </span>
            </div>
            <p>{t("logs.policy")}</p>
            {(data.writeFailed || data.unavailable) && (
              <div role="alert" className="error-banner">
                {t("logs.access")}
              </div>
            )}
            <div className="log-line log-heading">
              <strong>{t("logs.summary")}</strong>
              <div
                className="segmented"
                role="group"
                aria-label={t("logs.summary")}
              >
                {(["day", "week"] as const).map((key) => (
                  <button
                    key={key}
                    aria-pressed={period === key}
                    onClick={() => setPeriod(key)}
                  >
                    {t(PERIOD_LABELS[key])}
                  </button>
                ))}
              </div>
            </div>
            <dl>
              {(["errors", "recoveries", "warnings", "lastError"] as const).map(
                (key) => (
                  <div key={key}>
                    <dt>{t(METRIC_LABELS[key])}</dt>
                    <dd>
                      {key === "lastError"
                        ? date(stats.lastError, true)
                        : stats[key]}
                    </dd>
                  </div>
                ),
              )}
            </dl>
            {stats.groups.map((row) => (
              <div key={row.source + row.reason} className="log-line">
                <strong>
                  {t(SOURCE_LABELS[row.source] || "logs.system")}
                </strong>
                <span>{t(REASON_LABELS[row.reason] || "logs.other")}</span>
                <span>{row.count}</span>
              </div>
            ))}
            {stats.short && <p>{t("logs.short")}</p>}
            {(["refusals", "restores", "excluded"] as const).map((key) => {
              const count = key === "excluded" ? data.excluded : stats[key];
              return (
                count > 0 && (
                  <div className="log-line" key={key}>
                    <span>{t(EXTRA_LABELS[key])}</span>
                    <span>{count}</span>
                  </div>
                )
              );
            })}
            <div className="setting-row">
              <div className="field-label">
                <label>{t("logs.trace")}</label>
                <p>{t(data.developer ? "logs.developer" : "logs.duration")}</p>
              </div>
              {remaining > 0 && <time>{clock}</time>}
              <Switch
                label={t("logs.trace")}
                disabled={disabled || data.developer}
                value={data.developer || remaining > 0}
                change={(enabled) =>
                  void run(async () =>
                    update(await request("diagnostics.trace", { enabled })),
                  )
                }
              />
            </div>
          </>
        ) : (
          <p>{t("logs.working")}</p>
        )}
        <div className="log-actions">
          <button
            className="button"
            disabled={disabled}
            onClick={() =>
              void run(async () => {
                await request("diagnostics.open_folder");
              })
            }
          >
            <FolderOpen size={15} />
            {t("logs.folder")}
          </button>
          <button
            className="button"
            disabled={disabled}
            onClick={() =>
              void run(async () => {
                const result = await window.settings!.file("export");
                if (!("cancelled" in result)) notify(t("message.0678"));
              })
            }
          >
            <Download size={15} />
            {t("logs.zip")}
          </button>
          <button
            className="button danger"
            disabled={disabled}
            onClick={() => setConfirm(true)}
          >
            <Trash2 size={15} />
            {t("logs.clear")}
          </button>
          {(busy || data?.busy) && (
            <span role="status">{t("logs.working")}</span>
          )}
        </div>
        {children}
        {confirm && (
          <Modal
            title={t("logs.confirm")}
            close={() => setConfirm(false)}
            footer={
              <>
                <button className="button" onClick={() => setConfirm(false)}>
                  {t("logs.cancel")}
                </button>
                <button
                  className="button danger"
                  disabled={disabled}
                  onClick={() => {
                    setConfirm(false);
                    void run(async () => {
                      const result = await request("diagnostics.clear", {
                        confirmed: true,
                      });
                      update(result);
                      if (result.partial) setError(t("logs.partial"));
                      else notify(t("logs.cleared"));
                    });
                  }}
                >
                  {t("logs.clear")}
                </button>
              </>
            }
          >
            <p>{t("logs.warning")}</p>
            <p>{t("logs.preserve")}</p>
          </Modal>
        )}
      </div>
    </Section>
  );
}
