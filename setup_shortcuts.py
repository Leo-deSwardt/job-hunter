"""Creates the Job Hunter shortcuts (run by install.bat, or by hand):

  Desktop\\Job Hunter.lnk    opens the Job Hunter window
  Startup\\Job Hunter.lnk    starts Job Hunter hidden in the tray when you log in

Both run the venv's pythonw.exe on app.pyw, so there is no console window
and no .exe to build. Edits to the code take effect on the next launch.

Usage:
    .venv\\Scripts\\python setup_shortcuts.py
"""
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
PYTHONW = os.path.join(HERE, ".venv", "Scripts", "pythonw.exe")
SCRIPT = os.path.join(HERE, "app.pyw")
ICON = os.path.join(HERE, "web", "icon.ico")
NAME = "Job Hunter"

if not os.path.isfile(PYTHONW):
    raise SystemExit(f"Could not find {PYTHONW}\nRun install.bat first.")


def run_ps(script):
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                            capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"PowerShell step failed:\n{result.stderr}")
    return result.stdout.strip()


def ps_quote(text):
    return text.replace("'", "''")


def make_shortcut(path, extra_args=""):
    icon = ICON if os.path.isfile(ICON) else PYTHONW
    run_ps(f"""
$shell = New-Object -ComObject WScript.Shell
$s = $shell.CreateShortcut('{ps_quote(path)}')
$s.TargetPath = '{ps_quote(PYTHONW)}'
$s.Arguments = '"{ps_quote(SCRIPT)}"{extra_args}'
$s.WorkingDirectory = '{ps_quote(HERE)}'
$s.IconLocation = '{ps_quote(icon)}'
$s.Description = 'Job Hunter: job listings, easy apply and application tracker'
$s.Save()
""")
    print(f"Created: {path}")


startup_dir = os.path.join(os.environ["APPDATA"], r"Microsoft\Windows\Start Menu\Programs\Startup")
desktop_dir = run_ps("[Environment]::GetFolderPath('Desktop')")

make_shortcut(os.path.join(desktop_dir, f"{NAME}.lnk"))
make_shortcut(os.path.join(startup_dir, f"{NAME}.lnk"), " --tray")

print()
print("Job Hunter will now start in the tray every time you log in.")
print("Open it with the Desktop icon or the hotkey (ctrl+alt+j by default).")
