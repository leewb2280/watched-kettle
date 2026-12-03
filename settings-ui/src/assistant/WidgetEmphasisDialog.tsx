import { useState } from "react";
import { t } from "../../localization.cjs";
import { Modal } from "../components";
import type {
  ProviderWidgetEmphasis,
  ProviderWidgetEmphasisUpdate,
  WidgetEmphasisDetail,
} from "../types";

export function WidgetEmphasisDialog({
  detail,
  change,
  close,
}: {
  detail: WidgetEmphasisDetail;
  change: (value: ProviderWidgetEmphasisUpdate) => void;
  close: () => void;
}) {
  const [expandedAuto, setExpandedAuto] = useState<Record<string, boolean>>({});

  const toggleTarget = (
    item: ProviderWidgetEmphasis,
    targetKey: string,
    checked: boolean,
  ) => {
    const excluded = new Set(item.auto_excluded);
    if (checked) {
      excluded.delete(targetKey);
    } else {
      const remainingCount = item.options.filter(
        (opt) => opt.key !== targetKey && !excluded.has(opt.key),
      ).length;
      if (remainingCount < 1) return;
      excluded.add(targetKey);
    }
    change({
      provider: item.provider,
      mode: item.mode,
      auto_excluded: item.options
        .map((opt) => opt.key)
        .filter((key) => excluded.has(key)),
    });
  };

  return (
    <Modal
      title={t("widget.emphasis_modal_title")}
      className="widget-emphasis-modal"
      close={close}
      footer={
        <button className="button primary" onClick={close}>
          {t("message.0970")}
        </button>
      }
    >
      <div className="emphasis-provider-list">
        {detail.providers.map((item) => {
          const isAuto = item.mode === "auto";
          const autoOpen = expandedAuto[item.provider] ?? isAuto;
          const excludedSet = new Set(item.auto_excluded);
          const includedCount = item.options.filter(
            (opt) => !excludedSet.has(opt.key),
          ).length;
          const hasKnownOption =
            item.mode === "auto" ||
            item.mode === "five_hour" ||
            item.mode === "seven_day" ||
            item.options.some((opt) => opt.key === item.mode);

          return (
            <section
              className={`emphasis-provider-card${item.enabled ? "" : " is-off"}`}
              key={item.provider}
            >
              <div className="emphasis-provider-head">
                <div className="emphasis-provider-title">
                  <h3>{item.label}</h3>
                  {!item.enabled && (
                    <span className="pill">
                      {t("widget.emphasis_provider_off")}
                    </span>
                  )}
                </div>
                <div className="emphasis-provider-controls">
                  <select
                    aria-label={`${item.label} ${t("widget.emphasis_provider_select")}`}
                    value={item.mode}
                    onChange={(event) =>
                      change({
                        provider: item.provider,
                        mode: event.target.value,
                      })
                    }
                  >
                    <option value="auto">{t("message.0506")}</option>
                    {item.mode === "five_hour" && (
                      <option value="five_hour">{t("message.0333")}</option>
                    )}
                    {item.mode === "seven_day" && (
                      <option value="seven_day">{t("message.0334")}</option>
                    )}
                    {!hasKnownOption && (
                      <option value={item.mode}>{item.mode}</option>
                    )}
                    {item.options.map((opt) => (
                      <option key={opt.key} value={opt.key}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    className="button compact"
                    disabled={!isAuto}
                    aria-expanded={isAuto && autoOpen}
                    onClick={() =>
                      setExpandedAuto((prev) => ({
                        ...prev,
                        [item.provider]: !autoOpen,
                      }))
                    }
                  >
                    {t("widget.emphasis_auto_pool")} ({includedCount}/
                    {item.options.length})
                  </button>
                </div>
              </div>

              {isAuto && autoOpen && (
                <div className="emphasis-auto-panel">
                  <div className="emphasis-auto-head">
                    <span className="field-description">
                      {t("widget.emphasis_auto_pool_hint")}
                    </span>
                    {item.auto_excluded.length > 0 && (
                      <button
                        type="button"
                        className="text-button"
                        onClick={() =>
                          change({
                            provider: item.provider,
                            mode: item.mode,
                            auto_excluded: [],
                          })
                        }
                      >
                        {t("widget.emphasis_select_all")}
                      </button>
                    )}
                  </div>
                  <div className="emphasis-option-grid">
                    {item.options.map((opt) => {
                      const checked = !excludedSet.has(opt.key);
                      const isLastChecked = checked && includedCount <= 1;
                      return (
                        <label
                          key={opt.key}
                          className={`emphasis-option-item${checked ? " is-checked" : ""}`}
                        >
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={isLastChecked}
                            onChange={(event) =>
                              toggleTarget(item, opt.key, event.target.checked)
                            }
                          />
                          <span className="emphasis-option-label">
                            {opt.label}
                          </span>
                          <span
                            className={`emphasis-option-badge${opt.observed ? " is-observed" : ""}`}
                          >
                            {opt.observed
                              ? t("widget.emphasis_observed")
                              : t("widget.emphasis_unobserved")}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </div>
              )}
            </section>
          );
        })}
      </div>
    </Modal>
  );
}
