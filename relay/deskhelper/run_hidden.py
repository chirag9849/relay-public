"""Runs the desk helper tests on a separate Windows desktop that is never shown, so no test window can take his
keyboard focus or receive his typing (28 Nov 2026: an unseen test window received two of his keypresses, although it
was built not to take focus). A program started here, and everything it starts, lives on that desktop.

Usage, from this folder:  python run_hidden.py [--timeout MIN] [unittest names]   (no names: all of test_deskhelper)

The tests' output is copied here as it arrives (3 Dec 2026: the whole run printed nothing for 14 minutes and was taken for
a hang; a full run takes 20 minutes or more). The run is stopped, with its own child processes only, after QUIET_S with no
new output or after the overall limit (default TIMEOUT_MIN), and then exits with code 3.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

NAME = "RelayDeskTests"
HERE = Path(__file__).resolve().parent
GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x100
UOI_NAME = 2
TIMEOUT_MIN = 120          # the whole run; --timeout MIN changes it
QUIET_S = 600              # no new output for this long: taken as a hang (one test takes about 2 minutes at most)
TIMED_OUT = 3


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


def _dll(name):
    return ctypes.WinDLL(name, use_last_error=True)


def desktop_name() -> str:
    """The name of the desktop this process's thread is on ("Default" is the one he sees)."""
    user32, kernel32 = _dll("user32"), _dll("kernel32")
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.c_void_p]
    buf = ctypes.create_unicode_buffer(256)
    handle = user32.GetThreadDesktop(kernel32.GetCurrentThreadId())
    user32.GetUserObjectInformationW(handle, UOI_NAME, buf, ctypes.sizeof(buf), None)
    return buf.value


def split_args(argv: list):
    """(unittest names, overall limit in seconds) from the command line."""
    names, limit, i = [], TIMEOUT_MIN * 60, 0
    while i < len(argv):
        if argv[i] == "--timeout" and i + 1 < len(argv):
            limit = float(argv[i + 1]) * 60
            i += 2
            continue
        names.append(argv[i])
        i += 1
    return names, limit


def follow(exited, log: Path, out, limit_s: float, quiet_s: float = QUIET_S, clock=time.monotonic) -> str:
    """Waits for the child, copying what it adds to log into out. exited(ms) waits up to ms and says whether it ended.
    Returns "done", "quiet" (no new output for quiet_s) or "limit" (limit_s in all)."""
    start = last = clock()
    pos = 0
    while True:
        ended = exited(1000)
        try:
            with open(log, "rb") as f:
                f.seek(pos)
                new = f.read()
        except OSError:
            new = b""
        if new:
            pos += len(new)
            last = clock()
            out.write(new.decode("utf-8", errors="replace"))
            out.flush()
        if ended:
            return "done"
        now = clock()
        if now - last >= quiet_s:
            return "quiet"
        if now - start >= limit_s:
            return "limit"


def run(command: list, log: Path, cwd: Path = HERE, limit_s: float = TIMEOUT_MIN * 60, out=None) -> int:
    """Runs command on the hidden desktop, output into log (and copied to out as it comes). Returns its exit code, or
    TIMED_OUT after killing the command and everything it started."""
    import msvcrt
    user32, kernel32 = _dll("user32"), _dll("kernel32")
    user32.CreateDesktopW.restype = wintypes.HANDLE
    desk = user32.CreateDesktopW(NAME, None, None, 0, GENERIC_ALL, None)
    if not desk:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        with open(log, "wb") as sink, open(os.devnull, "rb") as nothing:   # not "out": that is the caller's text stream
            si, pi = STARTUPINFO(), PROCESS_INFORMATION()
            si.cb = ctypes.sizeof(si)
            si.lpDesktop = "winsta0\\" + NAME
            si.dwFlags = STARTF_USESTDHANDLES
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (nothing, sink)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            si.hStdInput, si.hStdOutput, si.hStdError = handles[0], handles[1], handles[1]
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            if not kernel32.CreateProcessW(None, line, None, None, True, CREATE_NO_WINDOW, None, str(cwd),
                                           ctypes.byref(si), ctypes.byref(pi)):
                raise ctypes.WinError(ctypes.get_last_error())
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            how = follow(lambda ms: kernel32.WaitForSingleObject(pi.hProcess, ms) == 0, log, out or sys.stdout, limit_s)
            if how != "done":
                # Only this run's own tree: the child by its process id and what it started (never by a program name).
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(pi.dwProcessId)], capture_output=True, timeout=60)
                kernel32.WaitForSingleObject(pi.hProcess, 10000)
                print("\nThe desk helper tests were stopped: %s, so the run counts as failed."
                      % ("no new output for %d minutes" % (QUIET_S // 60) if how == "quiet"
                         else "they ran past the %d minute limit" % round(limit_s / 60)))
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(wintypes.HANDLE(pi.hProcess), ctypes.byref(code))
            kernel32.CloseHandle(wintypes.HANDLE(pi.hThread))
            kernel32.CloseHandle(wintypes.HANDLE(pi.hProcess))
        return code.value if how == "done" else TIMED_OUT
    finally:
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop(desk)


if __name__ == "__main__":
    log = Path(tempfile.gettempdir()) / "relay_desk_tests.log"
    names, limit = split_args(sys.argv[1:])
    sys.stdout.reconfigure(errors="replace")
    code = run([sys.executable, "-u", "-m", "unittest", *(names or ["test_deskhelper"])], log, limit_s=limit)
    sys.exit(code)
