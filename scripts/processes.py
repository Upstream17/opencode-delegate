"""Process creation, liveness and termination."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Optional

# The worker runs detached, so it has no console to inherit. Without this flag every console
# child (the OpenCode CLI, its short helper calls, taskkill) is handed a fresh visible console
# window by Windows, which flashes black windows at the user for the life of each turn.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def pid_alive(pid: Optional[int]) -> bool:
    """Return True if the process id is alive. Never signals or terminates the process."""
    if not pid or pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    process_query_limited_information = 0x1000
    still_active = 259
    handle = kernel32.OpenProcess(process_query_limited_information, False, int(pid))
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return False
        return code.value == still_active
    finally:
        kernel32.CloseHandle(handle)


def kill_tree(process: subprocess.Popen) -> None:
    """Terminate a process tree, preferring taskkill on Windows."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           capture_output=True, timeout=30, creationflags=NO_WINDOW)
        else:
            if getattr(process, '_delegate_process_group', False):
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                process.kill()
    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def reap(process: subprocess.Popen) -> None:
    """Reap a child process without blocking indefinitely."""
    try:
        process.wait(timeout=30)
    except Exception:
        pass


def run_blocking(command: list, cwd: str, timeout: float, env: Optional[dict] = None) -> tuple:
    """Run a short command to completion, returning (code, stdout, stderr, timed_out)."""
    if os.name != 'nt':
        with subprocess.Popen(command, cwd=cwd, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              encoding='utf-8', errors='replace', start_new_session=True, env=env) as process:
            process._delegate_process_group = True
            try:
                output, error = process.communicate(timeout=timeout)
                return process.returncode, output, error, False
            except subprocess.TimeoutExpired:
                kill_tree(process)
                output, error = process.communicate()
                return -1, output, error, True
            except BaseException:
                kill_tree(process)
                process.communicate()
                raise
    try:
        result = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace",
                                timeout=timeout, creationflags=NO_WINDOW, env=env)
        return result.returncode, result.stdout, result.stderr, False
    except subprocess.TimeoutExpired as expired:
        return -1, expired.stdout or "", expired.stderr or "", True


def reap_later(proc, on_exit=None):
    # Keep the Popen handle until the detached child exits; never terminate it on MCP shutdown.
    def _wait():
        proc.wait()
        if on_exit is not None:
            try:
                on_exit()
            except Exception:
                pass
    threading.Thread(target=_wait, daemon=True, name='delegate-reaper').start()
    return proc


def child_env():
    env = dict(os.environ)
    env.update(PYTHONIOENCODING='utf-8', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1')
    return env


def process_identity(pid):
    """PID plus OS creation time and image path; PID existence alone never authorizes killing."""
    if not pid_alive(pid):
        return None
    if os.name != 'nt':
        if sys.platform == 'darwin':
            try:
                completed = subprocess.run(
                    ['ps', '-p', str(pid), '-o', 'lstart=,comm='],
                    capture_output=True, encoding='utf-8', errors='replace', timeout=5,
                )
                line = (completed.stdout or '').strip()
                if completed.returncode != 0 or not line:
                    return None
                parts = line.split()
                if len(parts) < 6:
                    return None
                return {'pid': pid, 'created': ' '.join(parts[:5]), 'image': ' '.join(parts[5:])}
            except (OSError, subprocess.SubprocessError):
                return None
        try:
            return {'pid': pid, 'created': Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[19],
                    'image': os.readlink(f'/proc/{pid}/exe')}
        except OSError:
            return None
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        size = wintypes.DWORD(32768)
        image = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, image, ctypes.byref(size)):
            return None
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return {'pid': pid, 'created': str(created), 'image': os.path.normcase(image.value)}
    finally:
        kernel.CloseHandle(handle)


def _tree_members(pid, parents):
    children = {}
    for child, parent in parents.items():
        children.setdefault(parent, []).append(child)
    seen = {pid}
    pending = [pid]
    while pending:
        current = pending.pop()
        yield current
        for child in children.get(current, ()):
            if child not in seen:
                seen.add(child)
                pending.append(child)


def _tree_total(pid, parents, cputime):
    measured = [cputime[member] for member in _tree_members(pid, parents) if member in cputime]
    return sum(measured) if measured else None


def _windows_tree_cpu_seconds(pid: int) -> Optional[float]:
    """Sum CPU seconds across one Windows process tree, or None when it cannot be measured."""
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return None
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]

    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snapshot or snapshot == INVALID_HANDLE_VALUE:
            return None
        parents: dict = {}
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
            while more:
                parents[entry.th32ProcessID] = entry.th32ParentProcessID
                more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snapshot)
        total = 0.0
        measured = False
        for member in _tree_members(pid, parents):
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, member)
            if not handle:
                continue
            try:
                created = wintypes.FILETIME()
                exited = wintypes.FILETIME()
                kernel = wintypes.FILETIME()
                user = wintypes.FILETIME()
                if kernel32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                            ctypes.byref(kernel), ctypes.byref(user)):
                    for value in (kernel, user):
                        total += (value.dwHighDateTime << 32 | value.dwLowDateTime) / 1e7
                    measured = True
            finally:
                kernel32.CloseHandle(handle)
        return total if measured else None
    except Exception:
        return None


def _posix_tree_cpu_seconds(pid: int) -> Optional[float]:
    """Sum CPU seconds across one Linux process tree, or None when /proc is unavailable."""
    try:
        ticks = float(os.sysconf("SC_CLK_TCK"))
        names = os.listdir("/proc")
    except (AttributeError, ValueError, OSError):
        return None
    parents: dict = {}
    cputime: dict = {}
    for name in names:
        if not name.isdigit():
            continue
        try:
            fields = Path("/proc", name, "stat").read_text(encoding="utf-8", errors="replace")
            fields = fields.rsplit(")", 1)[1].split()
            parents[int(name)] = int(fields[1])
            cputime[int(name)] = (int(fields[11]) + int(fields[12])) / ticks
        except (OSError, IndexError, ValueError):
            continue
    return _tree_total(pid, parents, cputime)


def _parse_ps_cputime(token: str) -> Optional[float]:
    """Convert a ps(1) cputime token (M:SS.hh or H:MM:SS.hh) to seconds."""
    try:
        total = 0.0
        for piece in token.split(":"):
            total = total * 60.0 + float(piece)
        return total
    except ValueError:
        return None


def _ps_tree_cpu_from_output(output: str, pid: int) -> Optional[float]:
    """Sum CPU seconds for one process tree from `ps -axo pid=,ppid=,cputime=` output."""
    parents: dict = {}
    cputime: dict = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            child, parent = int(parts[0]), int(parts[1])
        except ValueError:
            continue
        parents[child] = parent
        value = _parse_ps_cputime(parts[2])
        if value is not None:
            cputime[child] = value
    return _tree_total(pid, parents, cputime)


def _ps_tree_cpu_seconds(pid: int) -> Optional[float]:
    """Sum CPU seconds across a process tree using ps(1), for platforms without /proc."""
    try:
        completed = subprocess.run(["ps", "-axo", "pid=,ppid=,cputime="],
                                   capture_output=True, encoding="utf-8", errors="replace",
                                   timeout=15, creationflags=NO_WINDOW)
    except Exception:
        return None
    if completed.returncode != 0:
        return None
    return _ps_tree_cpu_from_output(completed.stdout or "", pid)


def tree_cpu_seconds(pid: int) -> Optional[float]:
    """Total CPU seconds used by a process tree, or None when this platform cannot report it."""
    if not pid or not pid_alive(pid):
        return None
    if os.name == "nt":
        return _windows_tree_cpu_seconds(pid)
    if sys.platform.startswith("linux"):
        return _posix_tree_cpu_seconds(pid)
    return _ps_tree_cpu_seconds(pid)
