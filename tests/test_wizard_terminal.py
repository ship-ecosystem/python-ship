"""Actual terminal back/cancel behavior and terminal-mode restoration."""
import os
import re
import subprocess
import sys
import time
import unittest

from tests.helpers import ProjectTestCase


@unittest.skipUnless(sys.platform == "linux", "PTY verification uses Linux terminal controls")
class WizardTerminalTests(ProjectTestCase):
    def test_help_colors_command_names_and_respects_no_color(self):
        import pty

        for no_color in (False, True):
            with self.subTest(no_color=no_color):
                master, slave = pty.openpty()
                environment = {**os.environ, "TERM": "xterm-256color"}
                environment.pop("NO_COLOR", None)
                if no_color:
                    environment["NO_COLOR"] = "1"
                try:
                    subprocess.run([sys.executable, "-m", "python_ship", "--help"], stdout=slave, stderr=slave,
                                   env=environment, check=True, timeout=10)
                    os.close(slave)
                    slave = -1
                    output = bytearray()
                    while True:
                        try:
                            chunk = os.read(master, 8192)
                        except OSError as exc:
                            if exc.errno == 5:  # Linux PTYs report EIO at EOF.
                                break
                            raise
                        if not chunk:
                            break
                        output.extend(chunk)
                    self.assertIn(b"check", output)
                    if no_color:
                        self.assertNotIn(b"\x1b[", output)
                    else:
                        self.assertRegex(output, rb"\x1b\[1;36mcheck +\x1b\[0m")
                finally:
                    os.close(master)
                    if slave != -1:
                        os.close(slave)

    def test_back_and_cancel_restore_terminal_and_write_nothing(self):
        import fcntl
        import pty
        import select
        import struct
        import termios
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        before = termios.tcgetattr(slave)
        process = subprocess.Popen([sys.executable, "-m", "python_ship", "--project-directory", str(self.root), "init"],
            stdin=slave, stdout=slave, stderr=slave, env={**os.environ, "TERM": "xterm-256color", "CI": ""})
        output = b""
        def until(fragment, occurrences=1):
            nonlocal output
            deadline = time.monotonic() + 20
            while output.count(fragment) < occurrences:
                if time.monotonic() > deadline:
                    self.fail(f"Terminal did not show {fragment!r}: {output[-2000:]!r}")
                readable, _, _ = select.select([master], [], [], 0.1)
                if readable:
                    output += os.read(master, 65536)
        try:
            until(b"Project name")
            os.write(master, b"\r")
            until(b"Select a framework")
            guide = "↑↓ Move · Enter Choose · Ctrl+U Back"
            until(guide.encode())
            frame = output[output.index(b"Select a framework"):]
            visible = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", frame).decode()
            self.assertIn("\n" + guide.center(80).rstrip(), visible)
            self.assertLess(visible.index("Plain ASGI or WSGI app"), visible.index(guide))
            os.write(master, b"\x15")
            until(b"Project name", 2)
            os.write(master, b"\x03")
            self.assertEqual(130, process.wait(timeout=10))
            self.assertEqual(before, termios.tcgetattr(slave))
            self.assertEqual(["main.py"], [path.name for path in self.root.iterdir()])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            os.close(master)
            os.close(slave)
