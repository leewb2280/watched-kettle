import { t } from "../../localization.cjs";
import { useState } from "react";
import { LogManagement } from "./LogManagement";
import { RotateCcw } from "lucide-react";
import { Empty, Heading, Section } from "../components";
import type { IntegrationSetting } from "../types";
import {
  AntigravitySection,
  CheckList,
  ClaudeCodeSection,
  CodexSection,
  ToolOffSection,
  appChecks,
} from "./Connections";
import type { AssistantSettingsState } from "./useAssistantSettings";
export function AssistantIntegrationPage({
  setIntegration,
  reportError,
  integration,
  hero,
  codexActive,
  preview,
  claudeActive,
  antigravityActive,
  call,
  setTerminalHelp,
  shell,
  notify,
}: Pick<
  AssistantSettingsState,
  | "setIntegration"
  | "reportError"
  | "integration"
  | "hero"
  | "codexActive"
  | "preview"
  | "claudeActive"
  | "antigravityActive"
  | "call"
  | "setTerminalHelp"
  | "shell"
  | "notify"
>) {
  const [refresh, setRefresh] = useState(0);
  return (
    <div className="page">
      <Heading title={t("message.0594")}>
        <button
          className="button compact"
          onClick={() => {
            setRefresh((value) => value + 1);
            window
              .settings!.request("integration.snapshot")
              .then(setIntegration)
              .catch(reportError);
          }}
        >
          <RotateCcw size={14} />
          {t("message.0667")}
        </button>
      </Heading>
      {!integration || !hero ? (
        <Empty>{t("message.0668")}</Empty>
      ) : (
        <>
          {codexActive ? (
            <CodexSection
              integration={integration}
              hero={hero}
              preview={(operation) => preview(operation, "codex")}
            />
          ) : (
            <ToolOffSection
              name="Codex"
              detected={!!integration.codex_detected}
              preview={(operation) => preview(operation, "codex")}
            />
          )}
          {integration.claude_code && !claudeActive && (
            <ToolOffSection
              name="Claude Code"
              detected={!!integration.claude_code!.install?.detected}
              preview={(operation) => preview(operation, "claude_code")}
            />
          )}
          {claudeActive && (
            <ClaudeCodeSection
              claude={integration.claude_code!}
              diagnostics={integration.diagnostics.claude_code || {}}
              preview={(operation) => preview(operation, "claude_code")}
              previewStatusLine={(operation) =>
                preview(operation, "claude_code_status_line")
              }
              setMinutes={(key, value) =>
                call("integration.set", { key, value } as IntegrationSetting)
              }
              saveLayout={(layout) =>
                call("integration.set", {
                  key: "status_line_layout",
                  value: layout,
                })
              }
              openHelp={() => setTerminalHelp("claude_code")}
            />
          )}
          {integration.antigravity && !antigravityActive && (
            <ToolOffSection
              name="Antigravity"
              detected={!!integration.antigravity!.install?.detected}
              preview={(operation) => preview(operation, "antigravity")}
            />
          )}
          {antigravityActive && integration.antigravity && (
            <AntigravitySection
              antigravity={integration.antigravity}
              diagnostics={integration.diagnostics.antigravity || {}}
              preview={(operation) => preview(operation, "antigravity")}
              previewStatusLine={(operation) =>
                preview(operation, "antigravity_status_line")
              }
              setSetting={(key, value) =>
                call("integration.set", { key, value } as IntegrationSetting)
              }
              openHelp={() => setTerminalHelp("antigravity")}
            />
          )}
          <Section title={t("message.0669")}>
            <CheckList
              checks={appChecks(
                integration.diagnostics,
                integration.storage || {},
              )}
            />
          </Section>
          <LogManagement
            visible={shell.visible}
            refresh={refresh}
            notify={notify}
          >
            <details className="diagnostics">
              <summary>{t("message.0679")}</summary>
              <pre>{JSON.stringify(integration.diagnostics, null, 2)}</pre>
            </details>
          </LogManagement>
          <details className="advanced card">
            <summary>{t("message.0670")}</summary>
            {(
              [
                ...(codexActive ? [["Codex", "codex"]] : []),
                ...(claudeActive ? [["Claude Code", "claude_code"]] : []),
                ...(antigravityActive ? [["Antigravity", "antigravity"]] : []),
              ] as [string, string][]
            ).map(([name, provider]) => (
              <div className="setting-row" key={provider}>
                <div className="field-label">
                  <label>{t("connection.repair_title", { name })}</label>
                </div>
                <button
                  className="button"
                  aria-label={t("message.0674", { value0: name })}
                  onClick={() => preview("repair", provider)}
                >
                  {t("message.0675")}
                </button>
              </div>
            ))}
          </details>
        </>
      )}
    </div>
  );
}
