import { t } from "../../localization.cjs";
import type { Option } from "../types";

// Built on use so the labels follow the active language pack.
export function doubleClickOptions(): Option[] {
  return [
    { value: "settings_home", label: t("double_click.settings_home") },
    { value: "claude", label: t("double_click.claude") },
    { value: "codex", label: t("double_click.codex") },
    { value: "claude_desktop", label: t("double_click.claude_desktop") },
    { value: "antigravity", label: t("double_click.antigravity") },
    { value: "wave_only", label: t("double_click.wave_only") },
  ];
}
