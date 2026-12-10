# -*- coding: utf-8 -*-
"""WP3 配置与密钥：优先级、迁移、密钥不落盘。

运行：python -m unittest tests.test_config -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import config, secrets


class ConfigCase(unittest.TestCase):
    """所有用例都在临时目录里跑，不碰真实的 %APPDATA% 与 data/llm.json。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="growth-config-")
        self.home = os.path.join(self.tmp, "home")
        self.path = os.path.join(self.tmp, "config.json")
        self.legacy = os.path.join(self.tmp, "llm.json")
        os.makedirs(self.home, exist_ok=True)
        # 开发机上的 GROWTH_* 会干扰断言：先清掉，再指向临时目录
        cleaned = {key: value for key, value in os.environ.items()
                   if not key.startswith("GROWTH_") and key != "GROWTH_LLM_API_KEY"
                   and key != "DSH_HOME"}
        cleaned.update({
            config.CONFIG_ENV: self.path,
            config.LEGACY_ENV: self.legacy,
            "GROWTH_HOME": self.home,
        })
        patcher = mock.patch.dict(os.environ, cleaned, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_legacy(self, **values):
        with open(self.legacy, "w", encoding="utf-8") as handle:
            json.dump(values, handle, ensure_ascii=False)

    def read_config_file(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)


class PathTest(ConfigCase):
    def test_config_path_follows_env(self):
        self.assertEqual(config.config_path(), os.path.abspath(self.path))

    def test_config_path_follows_home(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            del os.environ[config.CONFIG_ENV]
            path = config.config_path(home=self.home)
        self.assertEqual(path, os.path.join(os.path.abspath(self.home), "config.json"))

    def test_config_path_env_beats_home(self):
        """GROWTH_CONFIG 是显式的整体改位置，优先于 home 推导。"""
        self.assertEqual(config.config_path(home=self.home), os.path.abspath(self.path))

    def test_config_path_explicit_wins(self):
        explicit = os.path.join(self.tmp, "other.json")
        self.assertEqual(config.config_path(explicit, home=self.home), os.path.abspath(explicit))


class LoadSaveTest(ConfigCase):
    def test_defaults_when_nothing_saved(self):
        current = config.load()
        self.assertEqual(current["schema"], config.SCHEMA_VERSION)
        self.assertEqual(current["model"], config.DEFAULT_MODEL)
        self.assertEqual(current["provider"], config.DEFAULT_PROVIDER)
        self.assertEqual(current["timeout"], config.DEFAULT_TIMEOUT)
        self.assertFalse(os.path.exists(self.path))

    def test_save_then_load_roundtrip(self):
        config.save({"model": "model-x", "timeout": 30}, path=self.path)
        current = config.load(self.path)
        self.assertEqual(current["model"], "model-x")
        self.assertEqual(current["timeout"], 30)
        self.assertEqual(current["provider"], config.DEFAULT_PROVIDER)

    def test_save_ignores_unknown_and_secret_keys(self):
        config.save({"model": "m1", "api_key": "sk-should-not-land",
                     "llm_api_key": "sk-nope", "garbage": 1}, path=self.path)
        saved = self.read_config_file()
        self.assertEqual(saved["model"], "m1")
        self.assertNotIn("api_key", saved)
        self.assertNotIn("llm_api_key", saved)
        self.assertNotIn("garbage", saved)

    def test_empty_string_falls_back_to_default(self):
        config.save({"model": "m1"}, path=self.path)
        config.save({"model": ""}, path=self.path)
        self.assertEqual(config.load(self.path)["model"], config.DEFAULT_MODEL)

    def test_broken_file_falls_back_to_defaults(self):
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("{not json")
        self.assertEqual(config.load(self.path)["model"], config.DEFAULT_MODEL)

    def test_analysis_settings_roundtrip(self):
        """管理页的分析段（联网/检索后端/固定框架）能读写、类型不丢。"""
        current = config.load(self.path)
        self.assertEqual(current["analysis"]["web"], True)
        self.assertEqual(current["analysis"]["search_backend"], "so")
        self.assertEqual(current["analysis"]["fixed_codes"], [])
        config.save({"analysis": {"web": False, "search_backend": "ddgs",
                                   "fixed_codes": [{"tag": "产品经理"}]}}, path=self.path)
        saved = config.load(self.path)["analysis"]
        self.assertFalse(saved["web"])
        self.assertEqual(saved["search_backend"], "ddgs")
        self.assertEqual(saved["fixed_codes"], [{"tag": "产品经理"}])

    def test_legacy_fills_only_missing_keys(self):
        self.write_legacy(provider="siliconflow", model="legacy-model",
                          base_url="https://legacy.example/v1")
        config.save({"model": "file-model"}, path=self.path)
        current = config.load(self.path)
        self.assertEqual(current["model"], "file-model")       # 文件里写过，不被旧版覆盖
        self.assertEqual(current["provider"], "siliconflow")   # 文件里没写，沿用旧版
        self.assertEqual(current["base_url"], "https://legacy.example/v1")


class EffectiveTest(ConfigCase):
    def test_precedence_runtime_over_file_over_env(self):
        config.save({"model": "file-model", "base_url": "https://file.example/v1"}, path=self.path)
        os.environ["GROWTH_LLM_MODEL"] = "env-model"
        os.environ["GROWTH_LLM_BASE_URL"] = "https://env.example/v1"
        # 运行时参数最高
        self.assertEqual(config.effective(model="cli-model", path=self.path)["model"], "cli-model")
        # 没有运行时参数时，文件高于环境变量
        self.assertEqual(config.effective(path=self.path)["model"], "file-model")
        self.assertEqual(config.effective(path=self.path)["base_url"], "https://file.example/v1")

    def test_env_used_when_file_is_silent(self):
        os.environ["GROWTH_LLM_MODEL"] = "env-model"
        self.assertEqual(config.effective(home=self.home, path=self.path)["model"], "env-model")

    def test_source_reports_where_values_came_from(self):
        self.assertEqual(config.effective(home=self.home, path=self.path)["source"], "default")
        self.write_legacy(model="legacy-model")
        self.assertEqual(config.effective(home=self.home, path=self.path)["source"], "legacy")
        config.save({"model": "file-model"}, path=self.path)
        self.assertEqual(config.effective(home=self.home, path=self.path)["source"], "file")


class KeySourceTest(ConfigCase):
    def test_explicit_key_wins(self):
        resolved = config.effective(api_key="sk-explicit", home=self.home, path=self.path)
        self.assertEqual(resolved["api_key"], "sk-explicit")
        self.assertIn("--api-key", resolved["key_source"])

    def test_keychain_beats_environment(self):
        secrets.set(config.SECRET_LLM, "sk-from-store", home=self.home)
        os.environ["GROWTH_LLM_API_KEY"] = "sk-from-env"
        resolved = config.effective(home=self.home, path=self.path)
        self.assertEqual(resolved["api_key"], "sk-from-store")


    def test_client_key_beats_keychain_and_env(self):
        secrets.set(config.SECRET_LLM, "sk-from-store", home=self.home)
        os.environ["GROWTH_LLM_API_KEY"] = "sk-from-env"
        os.environ["GROWTH_LLM_CLIENT_API_KEY"] = "sk-client"
        resolved = config.effective(home=self.home, path=self.path)
        self.assertEqual(resolved["api_key"], "sk-client")
        self.assertIn("GROWTH_LLM_CLIENT_API_KEY", resolved["key_source"])

    def test_environment_used_when_store_is_empty(self):
        os.environ["GROWTH_LLM_API_KEY"] = "sk-from-env"
        resolved = config.effective(home=self.home, path=self.path)
        self.assertEqual(resolved["api_key"], "sk-from-env")
        self.assertIn("GROWTH_LLM_API_KEY", resolved["key_source"])

    def test_legacy_key_used_as_fallback(self):
        self.write_legacy(api_key="sk-legacy")
        self.assertEqual(config.effective(home=self.home, path=self.path)["api_key"], "sk-legacy")


class MigrateTest(ConfigCase):
    def test_migrate_moves_key_and_strips_plaintext(self):
        self.write_legacy(provider="siliconflow", base_url="https://api.siliconflow.cn/v1",
                          model="deepseek-ai/DeepSeek-V4.1-Flash", api_key="sk-live-1234567890")
        result = config.migrate(path=self.path, home=self.home)
        self.assertTrue(result["migrated"])
        self.assertTrue(result["moved_key"])
        self.assertTrue(result["removed_plaintext"])

        saved = self.read_config_file()
        self.assertEqual(saved["provider"], "siliconflow")
        self.assertEqual(saved["model"], "deepseek-ai/DeepSeek-V4.1-Flash")
        self.assertFalse(any("sk-live" in str(value) for value in saved.values()))

        self.assertEqual(secrets.get(config.SECRET_LLM, home=self.home), "sk-live-1234567890")

        with open(self.legacy, encoding="utf-8") as handle:
            leftover = json.load(handle)
        self.assertNotIn("api_key", leftover)

        # 密钥从文件里消失，但解析出来还能用
        self.assertEqual(config.effective(home=self.home, path=self.path)["api_key"],
                         "sk-live-1234567890")

    def test_migrate_is_idempotent(self):
        self.write_legacy(model="m1", api_key="sk-once")
        config.migrate(path=self.path, home=self.home)
        again = config.migrate(path=self.path, home=self.home)
        self.assertFalse(again["removed_plaintext"])

    def test_describe_never_returns_the_key(self):
        self.write_legacy(api_key="sk-secret-value")
        described = config.describe(path=self.path, home=self.home)
        self.assertTrue(described["has_key"])
        self.assertNotIn("sk-secret-value", json.dumps(described, ensure_ascii=False))
        self.assertTrue(described["key"].startswith("sk-"))
        self.assertIn("…", described["key"])


class SecretStoreTest(ConfigCase):
    def test_roundtrip_in_temp_home(self):
        secrets.set("demo", "value-1", home=self.home)
        self.assertEqual(secrets.get("demo", home=self.home), "value-1")
        self.assertIn("demo", secrets.describe(home=self.home)["names"])

    def test_delete(self):
        secrets.set("demo", "value-1", home=self.home)
        self.assertTrue(secrets.delete("demo", home=self.home))
        self.assertIsNone(secrets.get("demo", home=self.home))

    def test_missing_returns_none(self):
        self.assertIsNone(secrets.get("nobody", home=self.home))

    def test_file_backend_does_not_store_plaintext(self):
        """dpapi 档：文件里不能出现明文；file 档（非 win/mac）本来就只能是明文。"""
        secrets.set("demo", "value-plain-check", home=self.home)
        path = secrets.secret_path(home=self.home)
        with open(path, encoding="utf-8") as handle:
            raw = handle.read()
        if secrets.backend(home=self.home) == "dpapi":
            self.assertNotIn("value-plain-check", raw)


class LlmResolveTest(ConfigCase):
    def test_resolve_config_reads_new_source(self):
        from app import llm

        config.save({"provider": "custom", "base_url": "https://gw.example/v1",
                     "model": "gw-model", "timeout": 42}, path=self.path)
        cfg = llm.resolve_config(path=self.path)
        self.assertEqual(cfg.model, "gw-model")
        self.assertEqual(cfg.base_url, "https://gw.example/v1")
        self.assertEqual(cfg.provider, "custom")
        self.assertEqual(cfg.timeout, 42)

    def test_save_settings_routes_secret_to_store(self):
        from app import llm

        llm.save_settings({"provider": "custom", "model": "gw-model",
                           "api_key": "sk-via-web"})
        described = config.describe(path=self.path, home=self.home)
        self.assertEqual(described["model"], "gw-model")
        self.assertNotIn("sk-via-web", json.dumps(self.read_config_file(), ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
