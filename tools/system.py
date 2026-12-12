import sys
import subprocess
import os
import platform
import shutil
import winreg
from pathlib import Path
from registry.registry import tool

@tool(scope="system.maintainence", risk="read")
def system_maintenance() -> str:
    """
    Safely initiates native OS maintenance chores by prompting the official 
    system cleanup dashboard, keeping all file permissions 100% secure.
    """
    try:
        if sys.platform == "win32":
            subprocess.Popen(["cleanmgr.exe"], shell=False)
            return "Initializing native Windows Disk Cleanup terminal interface."
            
        elif sys.platform == "darwin":
            # Opens the native macOS Storage Management utility panel
            subprocess.Popen(["open", "/System/Library/CoreServices/Applications/Storage Management.app"])
            return "Mapping macOS Storage Optimization."
            
        else:
            return "Target platform architecture unrecognized by security layer."
            
    except Exception as e:
        return f"Failed to route interface protocols: {str(e)}"

@tool(scope="app.launch", risk="read")
def launch_system_application(app_name: str) -> str:
    """
    Dynamically launches an application by checking aliases, PATH,
    common install directories, Windows App Paths, or URI protocols.
    """
    try:
        clean_app = " ".join(app_name.lower().strip().split())
        current_os = platform.system()

        app_aliases = {
            "visual studio code": "code",
            "vscode": "code",
            "obs": "obs64.exe",
            "obs studio": "obs64.exe",
        }
        target_app = app_aliases.get(clean_app, clean_app)

        if current_os == "Windows":
            # 1. Check PATH
            found_path = shutil.which(target_app)
            if found_path:
                subprocess.Popen([found_path], cwd=str(Path(found_path).parent))
                return f"Launched application via PATH: '{found_path}'"

            # 2. Check common installation paths (for apps like OBS Studio)
            candidate_paths = [
                Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "obs-studio" / "bin" / "64bit" / "obs64.exe",
                Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "obs-studio" / "bin" / "64bit" / "obs64.exe",
            ]
            for exe in candidate_paths:
                if exe.is_file():
                    subprocess.Popen([str(exe)], cwd=str(exe.parent))
                    return f"Launched application from install directory: '{exe}'"

            # 3. Search HKLM and HKCU App Paths
            app_paths_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
            search_token = target_app.removesuffix(".exe").lower()
            for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                try:
                    with winreg.OpenKey(hive, app_paths_key) as hkey:
                        index = 0
                        while True:
                            try:
                                subkey_name = winreg.EnumKey(hkey, index)
                                if search_token in subkey_name.lower():
                                    with winreg.OpenKey(hkey, subkey_name) as subkey:
                                        exe_path, _ = winreg.QueryValueEx(subkey, "")
                                        exe_path = os.path.expandvars(exe_path).strip('"')
                                        if exe_path and Path(exe_path).is_file():
                                            work_dir = str(Path(exe_path).parent)
                                            subprocess.Popen([exe_path], cwd=work_dir)
                                            return f"Launched application via Registry App Paths: '{subkey_name}'."
                            except OSError:
                                break
                            index += 1
                except OSError:
                    continue

            # 4. Only treat as a URI protocol if caller passed one explicitly
            if target_app.endswith(":"):
                subprocess.Popen(["cmd", "/c", "start", "", target_app], shell=False)
                return f"Attempted protocol launch for: '{app_name}'."

            return f"Could not locate application '{app_name}' in PATH, standard folders, or App Paths."

        elif current_os == "Darwin":
            subprocess.Popen(["open", "-a", app_name])
            return f"Launched application: '{app_name}'."

        else:
            return f"Host OS environment '{current_os}' is currently unsupported."

    except Exception as e:
        return f"Operating system rejected execution parameters: {str(e)}"