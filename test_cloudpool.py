#!/usr/bin/env python3
"""Small tests for cloudpool, using only the standard library.

Run them with:  python -m unittest -v test_cloudpool

These tests do not need rclone. They do not read or write the real
~/.cloudpool folder, because each test that touches state sets
CLOUDPOOL_HOME to a temporary folder.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

import cloudpool


class ParseSizeTests(unittest.TestCase):
    def test_plain_bytes(self):
        self.assertEqual(cloudpool.parse_size("1024"), 1024)
        self.assertEqual(cloudpool.parse_size("0"), 0)

    def test_units(self):
        self.assertEqual(cloudpool.parse_size("500M"), 500 * 1000 ** 2)
        self.assertEqual(cloudpool.parse_size("500MB"), 500 * 1000 ** 2)
        self.assertEqual(cloudpool.parse_size("2G"), 2 * 1000 ** 3)
        self.assertEqual(cloudpool.parse_size("2gb"), 2 * 1000 ** 3)
        self.assertEqual(cloudpool.parse_size("1T"), 1000 ** 4)

    def test_float_and_spaces(self):
        self.assertEqual(cloudpool.parse_size("1.5g"), 1_500_000_000)
        self.assertEqual(cloudpool.parse_size(" 2 g "), 2_000_000_000)

    def test_bad_input_raises(self):
        for text in ("", "abc", "5X", "G"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    cloudpool.parse_size(text)


class ConfigPrecedenceTests(unittest.TestCase):
    """script folder < user config < CLOUDPOOL_<KEY> environment."""

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="cloudpool-test-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.old_root = cloudpool.ROOT
        self.old_env = {key: os.environ.pop(key) for key in list(os.environ)
                        if key.startswith("CLOUDPOOL_")}
        cloudpool.ROOT = self.temp / "script"
        cloudpool.ROOT.mkdir()
        os.environ["CLOUDPOOL_HOME"] = str(self.temp / "home")
        self.user_config = self.temp / "home" / "config.json"

    def tearDown(self):
        cloudpool.ROOT = self.old_root
        for key in list(os.environ):
            if key.startswith("CLOUDPOOL_"):
                del os.environ[key]
        os.environ.update(self.old_env)

    def write(self, path: Path, data: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data, encoding="utf-8")

    def test_nothing_saved_gives_empty_dict(self):
        self.assertEqual(cloudpool.load_config(), {})

    def test_user_config_beats_script_folder(self):
        self.write(cloudpool.ROOT / "cloudpool.json",
                   '{"default_policy": "mfs", "min_free": "1G"}')
        self.write(self.user_config, '{"default_policy": "lus"}')
        config = cloudpool.load_config()
        self.assertEqual(config["default_policy"], "lus")
        self.assertEqual(config["min_free"], "1G")

    def test_environment_beats_both_files(self):
        self.write(cloudpool.ROOT / "cloudpool.json", '{"default_policy": "mfs"}')
        self.write(self.user_config, '{"default_policy": "lus"}')
        os.environ["CLOUDPOOL_DEFAULT_POLICY"] = "rand"
        os.environ["CLOUDPOOL_BWLIMIT_UP"] = "1M"
        config = cloudpool.load_config()
        self.assertEqual(config["default_policy"], "rand")
        self.assertEqual(config["bwlimit_up"], "1M")

    def test_user_config_beats_script_folder_alone(self):
        self.write(cloudpool.ROOT / "cloudpool.json", '{"cache_mode": "full"}')
        self.assertEqual(cloudpool.load_config()["cache_mode"], "full")
        self.write(self.user_config, '{"cache_mode": "minimal"}')
        self.assertEqual(cloudpool.load_config()["cache_mode"], "minimal")


class PolicyNameTests(unittest.TestCase):
    EXPECTED = {"epmfs", "mfs", "lus", "newest", "rand", "all",
                "cost_aware", "tiered", "quota_guard"}

    def test_names(self):
        self.assertEqual(set(cloudpool.POLICIES), self.EXPECTED)

    def test_each_policy_has_the_fields_the_pool_uses(self):
        for name, policy in cloudpool.POLICIES.items():
            with self.subTest(policy=name):
                self.assertTrue(policy.get("reads"))
                self.assertIn(policy.get("create_policy"),
                              {"epmfs", "mfs", "lus", "newest", "rand", "all"})
                self.assertIn(policy.get("filter"),
                              {None, "free_tier", "tier_order", "quota"})

    def test_pool_remote_names(self):
        self.assertEqual(cloudpool.pool_remote(None), "cloudpool")
        self.assertEqual(cloudpool.pool_remote("default"), "cloudpool")
        self.assertEqual(cloudpool.pool_remote("archive"), "cloudpool-archive")


class ErasureCodingTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="cloudpool-ec-"))
        self.addCleanup(shutil.rmtree, self.temp, True)

    def split(self, data: bytes, k: int = 3, n: int = 5) -> Path:
        source = self.temp / "data.bin"
        source.write_bytes(data)
        code = cloudpool.cmd_ec(Namespace(action="split", file=str(source),
                                         k=k, n=n, dest=str(self.temp / "shards")))
        self.assertEqual(code, 0)
        return self.temp / "shards"

    def join(self, folder: Path) -> int:
        return cloudpool.cmd_ec(Namespace(action="join", folder=str(folder),
                                          manifest=None, k=3, n=5,
                                          output=str(self.temp / "back.bin")))

    def test_round_trip_with_all_shards(self):
        data = bytes(range(256)) * 8
        folder = self.split(data)
        self.assertEqual(self.join(folder), 0)
        self.assertEqual((self.temp / "back.bin").read_bytes(), data)

    def test_round_trip_after_two_lost_shards(self):
        data = os.urandom(2000)
        folder = self.split(data)
        for index in (0, 3):
            (folder / f"data.bin.shard{index}").unlink()
        self.assertEqual(self.join(folder), 0)
        self.assertEqual((self.temp / "back.bin").read_bytes(), data)

    def test_round_trip_across_many_blocks(self):
        data = os.urandom(cloudpool.EC_BLOCK * 3 + 12345)
        folder = self.split(data)
        manifest = json.loads((folder / "data.bin.ec.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["blocks"], 4)
        self.assertEqual(manifest["shard_size"], 4 * manifest["part_size"])
        for index in (1, 4):
            (folder / f"data.bin.shard{index}").unlink()
        self.assertEqual(self.join(folder), 0)
        self.assertEqual((self.temp / "back.bin").read_bytes(), data)

    def test_too_few_shards_fails(self):
        data = os.urandom(900)
        folder = self.split(data)
        for index in (0, 1, 2):
            (folder / f"data.bin.shard{index}").unlink()
        self.assertEqual(self.join(folder), 1)
        self.assertFalse((self.temp / "back.bin").exists())

    def test_bad_k_and_n(self):
        source = self.temp / "data.bin"
        source.write_bytes(b"x" * 10)
        for k, n in ((0, 5), (5, 5), (6, 5)):
            with self.subTest(k=k, n=n):
                code = cloudpool.cmd_ec(Namespace(action="split", file=str(source),
                                                 k=k, n=n, dest=str(self.temp / "s")))
                self.assertEqual(code, 2)


class EmptyStateTests(unittest.TestCase):
    """Commands with no members must stop with exit code 2 and a clear line."""

    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="cloudpool-empty-"))
        self.addCleanup(shutil.rmtree, self.temp, True)
        self.script = Path(__file__).resolve().parent / "cloudpool.py"
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith("CLOUDPOOL_")}
        self.env["CLOUDPOOL_HOME"] = str(self.temp)

    def run_command(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(self.script), *args],
            capture_output=True, text=True, encoding="utf-8",
            errors="replace", env=self.env, cwd=str(self.temp),
        )

    def test_verify_needs_members(self):
        proc = self.run_command("verify")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("empty", proc.stdout.lower())

    def test_trash_needs_members(self):
        proc = self.run_command("trash", "list")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("empty", proc.stdout.lower())

    def test_pool_needs_members(self):
        proc = self.run_command("pool")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("nothing to pool", proc.stdout.lower())

    def test_no_state_file_is_written_by_an_error(self):
        self.run_command("verify")
        self.assertFalse((self.temp / "state.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
