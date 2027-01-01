"""Admission checks for architecture and fresh offline installation."""

import unittest
from unittest.mock import patch

import release_kit as kit


class CleanInstall(unittest.TestCase):
    def test_preexisting_images_are_never_deleted(self):
        with patch.object(kit, "docker", return_value="sha256:old") as docker:
            with self.assertRaisesRegex(ValueError, "пустым"):
                kit.build_report("saved.tar", clean=True)
            docker.assert_called_once_with("image", "ls", "-aq")

    def test_matching_existing_tag_fails_required_import(self):
        with (
            patch.object(kit, "manifest", return_value="sha256:same"),
            patch.object(kit, "docker", return_value="sha256:same") as docker,
        ):
            with self.assertRaisesRegex(ValueError, "уже установлен"):
                kit.install("saved.tar", require_import=True)
            self.assertEqual(docker.call_count, 1)

    def test_architecture_and_live_process_must_agree(self):
        with (
            patch.object(kit, "install", return_value="sha256:arm"),
            patch.object(kit, "docker", return_value="arm64"),
            patch.object(kit, "smoke", return_value="x86_64") as smoke,
        ):
            with self.assertRaisesRegex(ValueError, "ожидалась"):
                kit.build_report("saved.tar", platform="amd64")
            smoke.assert_not_called()
            with self.assertRaisesRegex(ValueError, "Процесс"):
                kit.build_report("saved.tar", platform="arm64")

    def test_empty_machine_imports_before_smoke(self):
        with (
            patch.object(kit, "manifest", return_value="sha256:arm"),
            patch.object(
                kit, "docker", side_effect=["", "", "", "sha256:arm", "arm64", "", "26"]
            ) as docker,
            patch.object(kit, "smoke", return_value="aarch64") as smoke,
        ):
            report = kit.build_report("saved.tar", clean=True, platform="arm64")
            self.assertTrue(report["clean_store_verified"] and report["import_required"])
            self.assertEqual(report["machine"], "aarch64")
            self.assertEqual(
                docker.call_args_list[2].args,
                ("image", "load", "--input", "saved.tar"),
            )
            smoke.assert_called_once_with("sha256:arm")
