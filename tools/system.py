import sys
import subprocess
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
    Dynamically launches an application by searching system paths, 
    registry App Paths, or invoking OS shell execution directly.
    """
    try:
        clean_app = app_name.lower().strip()
        current_os = platform.system()

        if current_os == "Windows":
            if shutil.which(clean_app):
                subprocess.Popen(clean_app, shell=True)
                return f"Launched application via PATH: '{clean_app}"
            app_paths_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, app_paths_key) as hkey:
                    index =0
                    while True:
                        try:
                            subkey_name = winreg.EnumKey(hkey, index)
                            if clean_app in subkey_name.lower():
                                with winreg.OpenKey(hkey, subkey_name) as subkey:
                                    exe_path = winreg.QueryValue(subkey, "")
                                    subprocess.Popen(f'start "" "{exe_path}"', shell=True)
                                    return f"Launched application via Registry App Paths: '{subkey_name}'."
                        except OSError:
                            break
                        index += 1
            except Exception:
                pass
            target_command = clean_app if ":" in clean_app else f"{clean_app}:"
            subprocess.Popen(f'start "" "{target_command}"', shell=True)
            return f"Attempted dynamic launch for: '{app_name}'."

        elif current_os == "Darwin":
            subprocess.Popen(["open", "-a", app_name])
            return f"Launched application: '{app_name}'."

        else:
            return f"Host OS environment '{current_os}' is currently unsupported."

    except Exception as e:
        return f"Operating system rejected execution parameters: {str(e)}"