import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest.mock import patch

from python_ship.image_build import build_images
from tests.helpers import captured


class ImageBuildTests(unittest.TestCase):
    command = ["docker", "compose", "--progress", "plain", "build"]
    message = "Building development images for test-app…"

    def run_build(self, code, *, verbose=False, tty=False, ci=False):
        def docker(command, **kwargs):
            self.assertEqual(self.command, command)
            self.assertEqual(subprocess.DEVNULL, kwargs["stdin"])
            if verbose:
                self.assertNotIn("stdout", kwargs)
                self.assertNotIn("stderr", kwargs)
                print("#8 CACHED")
                print("Build details", file=sys.stderr)
            else:
                self.assertEqual(subprocess.STDOUT, kwargs["stderr"])
                kwargs["stdout"].write("#8 CACHED\nBuild details\n")
            if tty and not ci:
                time.sleep(0.1)
            return subprocess.CompletedProcess(command, code)

        with captured() as output, patch("subprocess.run", side_effect=docker), patch.dict(
            os.environ, {"TERM": "xterm"}, clear=True,
        ), patch("sys.stdin.isatty", return_value=tty), patch("sys.stdout.isatty", return_value=tty):
            if ci:
                os.environ["CI"] = "true"
            status = build_images(self.command, Path.cwd(), self.message, verbose=verbose)
            if status == 0:
                print("Container app Starting")
        return status, output

    def test_non_interactive_and_ci_keep_successful_cached_build_logs_hidden(self):
        for tty, ci in [(False, False), (True, True)]:
            with self.subTest(tty=tty, ci=ci):
                status, output = self.run_build(0, tty=tty, ci=ci)
                self.assertEqual(0, status)
                self.assertEqual(self.message + "\nContainer app Starting\n", output.stdout)
                self.assertEqual("", output.stderr)

    def test_failure_replays_output_and_returns_the_exit_code(self):
        status, output = self.run_build(37)
        self.assertEqual(37, status)
        self.assertEqual("#8 CACHED\nBuild details\n", output.stderr)
        self.assertEqual(self.message + "\n", output.stdout)

    def test_verbose_inherits_both_streams_without_animation(self):
        status, output = self.run_build(0, verbose=True, tty=True)
        self.assertEqual(0, status)
        self.assertEqual(self.message + "\n#8 CACHED\nContainer app Starting\n", output.stdout)
        self.assertEqual("Build details\n", output.stderr)

    def test_spinner_finishes_before_container_progress(self):
        status, output = self.run_build(0, tty=True)
        self.assertEqual(0, status)
        self.assertIn("\r\x1b[2K⠋ " + self.message, output.stdout)
        self.assertTrue(output.stdout.endswith("\r\x1b[2K" + self.message + "\nContainer app Starting\n"))
