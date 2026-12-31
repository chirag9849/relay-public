import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import server

# The window's own Show-Plan and Show-Rows, with every control faked: no window is opened.
WINDOW = r"""
$ast = [System.Management.Automation.Language.Parser]::ParseFile('@APP@', [ref]$null, [ref]$null)
foreach ($f in $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }, $false)) {
    if ($f.Name -in 'Show-Plan', 'Show-Rows') { Invoke-Expression $f.Extent.Text }
}
$ui = @{}; foreach ($n in 'PlanCard', 'PlanLine', 'PlanDot', 'PlanSwitch', 'PlanWho', 'PlanSign', 'PlanAccount') { $ui[$n] = [pscustomobject]@{ Visibility = ''; Text = ''; Fill = ''; Content = ''; IsEnabled = $true } }
$ui.Rows = [pscustomobject]@{ Children = New-Object System.Collections.ArrayList }
function Get-Brush($c) { $c }
function Test-Paused { $false }
function Test-PartOn($p) { $false }
function Test-DeskHelper { $false }
function Start-Checks { Write-Output 'checks' }
function Add-Row($Id, $Label, $Word, $Color, $Note, $Button) { if ($Id -eq 'plan') { Write-Host ('row=' + $Button) } }
$names = @{}; $good = @{}; $Shot = $true; $script:planState = ''; $script:planSigns = $false
$script:checks = @([pscustomobject]@{ id = 'plan'; label = 'Claude plan'; status = 'NOT YET'; note = 'no'; fix = 'x' })
Show-Plan '{"on":true,"state":"signed_out","button":"Sign in to Claude"}'
Show-Plan '{"on":true,"state":"ready"}'
Show-Plan '{"on":true,"state":"ready"}'
"""


@unittest.skipUnless(sys.platform == "win32", "Windows PowerShell")
class PlanLine(unittest.TestCase):
    def test_one_sign_in_button_and_a_new_check_once_signed_in(self):
        app = Path(__file__).resolve().parents[1] / "app" / "RelayApp.ps1"
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / "window.ps1"
            script.write_text(WINDOW.replace("@APP@", str(app)), encoding="utf-8-sig")
            p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                               capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        # signed out: no Fix in the row; signed in: Fix is back until the one new check says OK
        self.assertEqual(p.stdout.split(), ["row=", "row=Fix", "checks"], p.stdout + p.stderr)


class NotStarted(unittest.TestCase):
    def test_a_shown_box_ends_with_0_so_keep_does_not_show_it_again(self):
        with mock.patch.object(server.tray, "say"):
            self.assertEqual(server._not_started(True, "why"), 0)
        self.assertEqual(server._not_started(False, "why"), 1)
        with mock.patch.object(server.tray, "say", side_effect=OSError):
            self.assertEqual(server._not_started(True, "why"), 1)
        with mock.patch.object(server.tray.sys, "platform", "linux"):      # no box there: the line in the terminal is enough
            self.assertEqual(server._not_started(True, "why"), 1)


if __name__ == "__main__":
    unittest.main()
