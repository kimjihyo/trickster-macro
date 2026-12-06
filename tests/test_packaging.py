import json
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401

PACKAGE = Path(__file__).resolve().parents[1] / "client" / "package.json"


class InstallerConfigTests(unittest.TestCase):
    def setUp(self):
        self.package = json.loads(PACKAGE.read_text(encoding="utf-8"))
        self.nsis = self.package["build"]["nsis"]

    def test_running_setup_again_restores_a_missing_desktop_shortcut(self):
        # With true, a one-click installer run over an existing install keeps
        # the shortcut state as it is, so a missing desktop shortcut was never
        # made again (reported 2026-12-06). "always" makes it again on a
        # manual Setup.exe run; auto-updates (--updated) still leave it alone.
        self.assertEqual(self.nsis["createDesktopShortcut"], "always")
        self.assertEqual(self.nsis["shortcutName"], "TricksterHelper")

    def test_install_folder_name_is_fixed_for_registered_mcp_paths(self):
        self.assertEqual(self.package["name"], "trickster-helper-client")

    def test_mcp_exe_ships_with_the_app(self):
        shipped = {r["to"] for r in self.package["build"]["extraResources"]}
        self.assertIn("TricksterMCP.exe", shipped)
        self.assertIn("TricksterDaemon.exe", shipped)


if __name__ == "__main__":
    unittest.main()
