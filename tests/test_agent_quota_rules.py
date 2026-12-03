"""Unit tests for Agent quota rules schema, cache, and ADR 0004 boundaries."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.check_edition_modules import HOOK_BRIDGE_FORBIDDEN, PET_FORBIDDEN
from tests import ISOLATED_LOCAL_APP_DATA
from watched_kettle.integrations import agent_quota_rules, codex_spool
from watched_kettle.integrations.agent_quota_rules import (
    MAX_RULES_BYTES,
    RULES_FILENAME,
    SCHEMA_VERSION,
    default_antigravity_rules,
    default_rules_cache_path,
    load_antigravity_rules,
    save_cached_rules,
    validate_rules_payload,
)


_ALLOWED_STDLIB_IMPORTS = frozenset(
    {"__future__", "json", "os", "pathlib", "re", "sys"}
)
_FORBIDDEN_NETWORK_MODULES = frozenset(
    {"urllib", "http", "socket", "ssl", "ftplib", "asyncio"}
)


class AgentQuotaRulesTests(unittest.TestCase):
    def test_defaults_structure_and_isolation(self):
        defaults = default_antigravity_rules()
        self.assertEqual(defaults["quotaContainerKeys"], ["quota", "quotas"])
        self.assertEqual(
            defaults["remainingFractionKeys"],
            ["remaining_fraction", "remaining_amount"],
        )
        self.assertEqual(
            defaults["remainingPercentKeys"],
            ["remaining_percent", "remaining_percentage"],
        )
        self.assertEqual(
            defaults["usedPercentKeys"],
            ["used_percentage", "used_percent"],
        )
        self.assertIn("3p", defaults["thirdPartyHints"])
        self.assertEqual(
            defaults["groupOrder"],
            ["gemini", "argon", "carbon", "claude_gpt", "claude", "gpt"],
        )
        self.assertEqual(defaults["groupAliases"], {"3p": "claude_gpt"})
        self.assertEqual(defaults["groupLabels"]["gemini"], "Gemini Model")
        self.assertEqual(defaults["widgetShortLabels"]["claude_gpt"], "Claude·GPT")

        defaults["groupOrder"].append("mutated")
        defaults["groupLabels"]["gemini"] = "Mutated"
        fresh = default_antigravity_rules()
        self.assertNotIn("mutated", fresh["groupOrder"])
        self.assertEqual(fresh["groupLabels"]["gemini"], "Gemini Model")

    def test_validate_rules_payload_valid_overlay_merge(self):
        payload = {
            "schemaVersion": SCHEMA_VERSION,
            "revision": 3,
            "codex": {"future": True},
            "antigravity": {
                "groupOrder": ["gemini", "neon", "gemini", "claude_gpt"],
                "groupAliases": {"3p_alias": "claude_gpt"},
                "groupLabels": {"neon": "Gemini 4 Neon"},
                "widgetShortLabels": {"neon": "Neon"},
            },
        }
        validated = validate_rules_payload(payload)
        self.assertIsNotNone(validated)
        assert validated is not None
        self.assertEqual(validated["schemaVersion"], 1)
        self.assertEqual(validated["revision"], 3)

        ag = validated["antigravity"]
        self.assertEqual(ag["quotaContainerKeys"], ["quota", "quotas"])
        self.assertEqual(ag["groupOrder"], ["gemini", "neon", "claude_gpt"])
        self.assertEqual(
            ag["groupAliases"],
            {"3p": "claude_gpt", "3p_alias": "claude_gpt"},
        )
        self.assertEqual(ag["groupLabels"]["gemini"], "Gemini Model")
        self.assertEqual(ag["groupLabels"]["neon"], "Gemini 4 Neon")
        self.assertEqual(ag["widgetShortLabels"]["claude_gpt"], "Claude·GPT")
        self.assertEqual(ag["widgetShortLabels"]["neon"], "Neon")

    def test_validate_rules_payload_rejects_invalid_inputs(self):
        too_many_keys = [f"k{i}" for i in range(20)]
        too_many_labels = {f"g{i}": "Label" for i in range(65)}
        bad_script = "<script>alert(1)</script>"
        invalid_payloads = [
            None,
            [],
            "not a dict",
            {"schemaVersion": 2, "antigravity": {}},
            {"schemaVersion": True, "antigravity": {}},
            {"schemaVersion": "1", "antigravity": {}},
            {"schemaVersion": 1, "revision": 0, "antigravity": {}},
            {"schemaVersion": 1, "revision": True, "antigravity": {}},
            {"schemaVersion": 1, "revision": 1.5, "antigravity": {}},
            {"schemaVersion": 1},
            {"schemaVersion": 1, "antigravity": "bad"},
            {"schemaVersion": 1, "antigravity": {"quotaContainerKeys": []}},
            {"schemaVersion": 1, "antigravity": {"quotaContainerKeys": ["bad key!"]}},
            {"schemaVersion": 1, "antigravity": {"groupOrder": ["BadUpper"]}},
            {"schemaVersion": 1, "antigravity": {"groupOrder": ["has:colon"]}},
            {
                "schemaVersion": 1,
                "antigravity": {"groupAliases": {"bad key": "gemini"}},
            },
            {"schemaVersion": 1, "antigravity": {"groupAliases": {"ok": "bad|pipe"}}},
            {"schemaVersion": 1, "antigravity": {"groupLabels": {"neon": ""}}},
            {"schemaVersion": 1, "antigravity": {"groupLabels": {"neon": "bad\nline"}}},
            {"schemaVersion": 1, "antigravity": {"groupLabels": {"neon": bad_script}}},
            {"schemaVersion": 1, "antigravity": {"groupLabels": {"neon": "x" * 49}}},
            {
                "schemaVersion": 1,
                "antigravity": {"widgetShortLabels": {"neon": "x" * 25}},
            },
            {"schemaVersion": 1, "antigravity": {"quotaContainerKeys": too_many_keys}},
            {"schemaVersion": 1, "antigravity": {"groupLabels": too_many_labels}},
        ]
        for raw in invalid_payloads:
            with self.subTest(raw=raw):
                self.assertIsNone(validate_rules_payload(raw))

    def test_load_antigravity_rules_fail_open_on_missing_corrupt_and_oversized(self):
        defaults = default_antigravity_rules()
        with TemporaryDirectory() as directory:
            root = Path(directory)

            # Missing file
            self.assertEqual(load_antigravity_rules(root / "missing.json"), defaults)

            # Directory instead of file
            dir_path = root / "folder"
            dir_path.mkdir()
            self.assertEqual(load_antigravity_rules(dir_path), defaults)

            # Corrupt JSON
            corrupt = root / "corrupt.json"
            corrupt.write_bytes(b"{not valid json")
            self.assertEqual(load_antigravity_rules(corrupt), defaults)

            # Invalid UTF-8
            bad_utf8 = root / "bad-utf8.json"
            bad_utf8.write_bytes(b"\xff\xfe\x00")
            self.assertEqual(load_antigravity_rules(bad_utf8), defaults)

            # Unsupported JSON constant (NaN)
            nan_file = root / "nan.json"
            nan_file.write_text(
                '{"schemaVersion": 1, "revision": NaN, "antigravity": {}}',
                encoding="utf-8",
            )
            self.assertEqual(load_antigravity_rules(nan_file), defaults)

            # Oversized (> 64KB)
            oversized = root / "oversized.json"
            big_payload = {
                "schemaVersion": 1,
                "revision": 1,
                "antigravity": {"groupLabels": {"neon": "Neon"}},
                "padding": "a" * MAX_RULES_BYTES,
            }
            oversized.write_bytes(json.dumps(big_payload).encode("utf-8"))
            self.assertGreater(oversized.stat().st_size, MAX_RULES_BYTES)
            self.assertEqual(load_antigravity_rules(oversized), defaults)

            # Unsupported schemaVersion
            bad_schema = root / "v99.json"
            bad_schema.write_text(
                json.dumps({"schemaVersion": 99, "antigravity": {}}),
                encoding="utf-8",
            )
            self.assertEqual(load_antigravity_rules(bad_schema), defaults)

    def test_atomic_save_load_reload_and_preserve_existing_on_failure(self):
        with TemporaryDirectory() as directory:
            cache_path = Path(directory) / "nested" / RULES_FILENAME
            payload_v1 = {
                "schemaVersion": 1,
                "revision": 1,
                "antigravity": {
                    "groupLabels": {"neon": "Gemini 4 Neon"},
                    "widgetShortLabels": {"neon": "Neon"},
                },
            }
            raw_v1 = json.dumps(payload_v1).encode("utf-8")
            self.assertTrue(save_cached_rules(raw_v1, cache_path))
            self.assertTrue(cache_path.is_file())
            self.assertEqual(list(cache_path.parent.glob("*.tmp")), [])

            loaded_v1 = load_antigravity_rules(cache_path)
            self.assertEqual(loaded_v1["groupLabels"]["neon"], "Gemini 4 Neon")
            self.assertEqual(loaded_v1["widgetShortLabels"]["neon"], "Neon")
            # Cached copy isolation
            loaded_v1["groupLabels"]["neon"] = "Tampered"
            self.assertEqual(
                load_antigravity_rules(cache_path)["groupLabels"]["neon"],
                "Gemini 4 Neon",
            )

            # Invalid / oversized save must fail and preserve existing file
            oversized_bytes = b"a" * (MAX_RULES_BYTES + 1)
            not_bytes: bytes = "not-bytes"  # type: ignore[assignment]
            self.assertFalse(save_cached_rules(b"{corrupt", cache_path))
            self.assertFalse(save_cached_rules(oversized_bytes, cache_path))
            self.assertFalse(save_cached_rules(not_bytes, cache_path))
            self.assertFalse(save_cached_rules(b"", cache_path))
            self.assertEqual(cache_path.read_bytes(), raw_v1)
            reloaded = load_antigravity_rules(cache_path)
            self.assertEqual(reloaded["groupLabels"]["neon"], "Gemini 4 Neon")

            # Valid overwrite updates cache
            payload_v2 = {
                "schemaVersion": 1,
                "revision": 2,
                "antigravity": {
                    "groupLabels": {"neon": "Gemini 5 Neon"},
                },
            }
            self.assertTrue(
                save_cached_rules(json.dumps(payload_v2).encode("utf-8"), cache_path)
            )
            self.assertEqual(
                load_antigravity_rules(cache_path)["groupLabels"]["neon"],
                "Gemini 5 Neon",
            )

            # If file becomes corrupted on disk, cache invalidates and fails open
            cache_path.write_bytes(b"corrupted-on-disk")
            self.assertEqual(
                load_antigravity_rules(cache_path), default_antigravity_rules()
            )

    def test_default_rules_cache_path_uses_isolated_runtime_root_and_fallbacks(self):
        default_path = default_rules_cache_path()
        self.assertEqual(default_path.name, RULES_FILENAME)
        self.assertEqual(
            default_path, codex_spool.DEFAULT_USER_RUNTIME_ROOT / RULES_FILENAME
        )
        self.assertTrue(default_path.is_relative_to(Path(ISOLATED_LOCAL_APP_DATA)))

        custom_path = Path(ISOLATED_LOCAL_APP_DATA) / "custom.json"
        env_override = {"WATCHED_KETTLE_QUOTA_RULES_PATH": str(custom_path)}
        with patch.dict(os.environ, env_override):
            self.assertEqual(default_rules_cache_path(), custom_path)

        patched_modules = {"watched_kettle.integrations.codex_spool": None}
        expected_fallback = (
            Path(ISOLATED_LOCAL_APP_DATA) / "WatchedKettle" / "runtime" / RULES_FILENAME
        )
        with patch.dict(sys.modules, patched_modules):
            self.assertEqual(default_rules_cache_path(), expected_fallback)

    def test_adr0004_and_edition_forbidden_imports(self):
        source_path = Path(agent_quota_rules.__file__).resolve()
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)

        unexpected = sorted(imported - _ALLOWED_STDLIB_IMPORTS)
        self.assertEqual(unexpected, [])
        for forbidden_prefix in (
            *HOOK_BRIDGE_FORBIDDEN,
            *PET_FORBIDDEN,
            *_FORBIDDEN_NETWORK_MODULES,
        ):
            is_prefix = forbidden_prefix.endswith("_")
            for name in imported:
                matched = (
                    name == forbidden_prefix
                    or name.startswith(forbidden_prefix + ".")
                    or (is_prefix and name.startswith(forbidden_prefix))
                )
                self.assertFalse(matched, f"{name} matched {forbidden_prefix}")

        # Verify in a fresh subprocess that importing the module pulls in zero
        # forbidden hook-bridge or network modules at runtime.
        probe = (
            "import json, sys; "
            "import watched_kettle.integrations.agent_quota_rules; "
            "print(json.dumps(sorted(sys.modules)))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        loaded_modules = json.loads(completed.stdout)
        for forbidden_prefix in (*HOOK_BRIDGE_FORBIDDEN, *_FORBIDDEN_NETWORK_MODULES):
            matches = [
                name
                for name in loaded_modules
                if name == forbidden_prefix or name.startswith(forbidden_prefix + ".")
            ]
            msg = f"forbidden modules for {forbidden_prefix}: {matches}"
            self.assertEqual(matches, [], msg)


if __name__ == "__main__":
    unittest.main()
