"""Runs the desk helper tests on a separate Windows desktop that is never shown, so no test window can take his
keyboard focus or receive his typing (28 Nov 2026: an unseen test window received two of his keypresses, although it
was built not to take focus). A program started here, and everything it starts, lives on that desktop.

Usage, from this folder:  python run_hidden.py [--timeout MIN] [unittest names]   (no names: all of test_deskhelper and test_stophatch_split)

The tests' output is copied here as it arrives (3 Dec 2026: the whole run printed nothing for 14 minutes and was taken for
a hang; a full run takes 20 minutes or more). The run is stopped, with its own child processes only, after QUIET_S with no
new output or after the overall limit (default TIMEOUT_MIN), and then exits with code 3.

4 Dec 2026: the tests' processes are put in a Windows job object as they start. However the run ends (done, stopped,
an error, Ctrl+C), a finally block lists the processes of this run that are still alive, ends them by process id, and
closes the job, which ends anything left in it. Nothing outside this run is touched.
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

NAME = os.environ.setdefault("RELAY_TEST_DESKTOP", f"RelayDeskTests-{os.getpid()}")   # a desktop per run, so groups can run side by side
HERE = Path(__file__).resolve().parent
GENERIC_ALL = 0x10000000
CREATE_NO_WINDOW = 0x08000000
STARTF_USESTDHANDLES = 0x100
CREATE_SUSPENDED = 0x4
JOB_KILL_ON_CLOSE = 0x2000          # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
JOB_EXTENDED_LIMITS = 9             # JobObjectExtendedLimitInformation
JOB_PID_LIST = 3                    # JobObjectBasicProcessIdList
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


def end_tree(pid, alive_pids, kill_pid, close_job, out) -> list:
    """The finally step of a run: the processes of this run still alive (the job's list, the child itself first) are
    named and ended by their process id, then the job is closed (which ends anything still in it). Returns the ids it
    found. alive_pids() -> [pid]; kill_pid(pid, tree); close_job(). Each step goes on if another fails."""
    left = []
    try:
        left = [p for p in alive_pids() if p]
    except Exception as exc:                                    # the list is only for the report
        out.write("\nCould not list the test processes: %s\n" % exc)
    if left:
        out.write("\nTest processes still running after the run: %s. Ending them now.\n" % ", ".join(str(p) for p in left))
    else:
        out.write("\nNo test processes left after the run.\n")
    if pid:
        try:
            kill_pid(pid, True)                 # the child and what it started
        except Exception:
            pass
    for p in left:
        if p != pid:
            try:
                kill_pid(p, False)              # one by one: a process whose parent is gone is no longer in a tree
            except Exception:
                pass
    try:
        close_job()
    except Exception as exc:
        out.write("\nCould not close the test job: %s\n" % exc)
    out.flush()
    return left


class _Job:
    """A Windows job object that ends every process in it when it is closed (the run's own processes only)."""

    def __init__(self, kernel32):
        self.k = kernel32
        self.k.CreateJobObjectW.restype = wintypes.HANDLE
        self.h = self.k.CreateJobObjectW(None, None)
        if not self.h:
            raise ctypes.WinError(ctypes.get_last_error())
        info = (ctypes.c_byte * 144)()        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (64-bit): LimitFlags at offset 16
        ctypes.c_uint32.from_buffer(info, 16).value = JOB_KILL_ON_CLOSE
        self.k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        if not self.k.SetInformationJobObject(self.h, JOB_EXTENDED_LIMITS, info, ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())

    def add(self, process_handle) -> bool:
        self.k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        return bool(self.k.AssignProcessToJobObject(self.h, process_handle))

    def pids(self) -> list:
        n = 1024
        buf = (ctypes.c_size_t * (1 + n))()   # JOBOBJECT_BASIC_PROCESS_ID_LIST: two DWORD counts, then ULONG_PTR ids
        self.k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                     ctypes.c_void_p]
        if not self.k.QueryInformationJobObject(self.h, JOB_PID_LIST, buf, ctypes.sizeof(buf), None):
            raise ctypes.WinError(ctypes.get_last_error())
        listed = ctypes.c_uint32.from_buffer(buf, 4).value
        return [int(buf[1 + i]) for i in range(min(listed, n))]

    def close(self):
        if self.h:
            self.k.CloseHandle.argtypes = [wintypes.HANDLE]
            self.k.CloseHandle(self.h)
            self.h = None


def _taskkill(pid, tree):
    subprocess.run(["taskkill", "/F"] + (["/T"] if tree else []) + ["/PID", str(pid)], capture_output=True, timeout=60)


def run(command: list, log: Path, cwd: Path = HERE, limit_s: float = TIMEOUT_MIN * 60, out=None) -> int:
    """Runs command on the hidden desktop, output into log (and copied to out as it comes). Returns its exit code, or
    TIMED_OUT after killing the command and everything it started. Whatever happens, the run's own processes that are
    still alive are listed and ended at the end (end_tree)."""
    import msvcrt
    out = out or sys.stdout
    user32, kernel32 = _dll("user32"), _dll("kernel32")
    user32.CreateDesktopW.restype = wintypes.HANDLE
    desk = user32.CreateDesktopW(NAME, None, None, 0, GENERIC_ALL, None)
    if not desk:
        raise ctypes.WinError(ctypes.get_last_error())
    job = None
    pi = PROCESS_INFORMATION()
    how = "error"
    try:
        job = _Job(kernel32)
        with open(log, "wb") as sink, open(os.devnull, "rb") as nothing:   # not "out": that is the caller's text stream
            si = STARTUPINFO()
            si.cb = ctypes.sizeof(si)
            si.lpDesktop = "winsta0\\" + NAME
            si.dwFlags = STARTF_USESTDHANDLES
            handles = [msvcrt.get_osfhandle(f.fileno()) for f in (nothing, sink)]
            for h in handles:
                os.set_handle_inheritable(h, True)
            si.hStdInput, si.hStdOutput, si.hStdError = handles[0], handles[1], handles[1]
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            # Suspended until it is in the job, so nothing it starts can escape the job.
            if not kernel32.CreateProcessW(None, line, None, None, True, CREATE_NO_WINDOW | CREATE_SUSPENDED, None,
                                           str(cwd), ctypes.byref(si), ctypes.byref(pi)):
                raise ctypes.WinError(ctypes.get_last_error())
            if not job.add(pi.hProcess):
                out.write("\nCould not put the tests in a job: only their process tree is ended at the end.\n")
            kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
            kernel32.ResumeThread(pi.hThread)
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            how = follow(lambda ms: kernel32.WaitForSingleObject(pi.hProcess, ms) == 0, log, out, limit_s)
            if how != "done":
                # Only this run's own tree: the child by its process id and what it started (never by a program name).
                _taskkill(pi.dwProcessId, True)
                kernel32.WaitForSingleObject(pi.hProcess, 10000)
                print("\nThe desk helper tests were stopped: %s, so the run counts as failed."
                      % ("no new output for %d minutes" % (QUIET_S // 60) if how == "quiet"
                         else "they ran past the %d minute limit" % round(limit_s / 60)))
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess(wintypes.HANDLE(pi.hProcess), ctypes.byref(code))
        return code.value if how == "done" else TIMED_OUT
    finally:
        child = pi.dwProcessId if how != "done" else 0
        end_tree(child, (job.pids if job else (lambda: [])), _taskkill, (job.close if job else (lambda: None)), out)
        for h in (pi.hThread, pi.hProcess):
            if h:
                kernel32.CloseHandle(wintypes.HANDLE(h))
        user32.CloseDesktop.argtypes = [wintypes.HANDLE]
        user32.CloseDesktop(desk)


if __name__ == "__main__":
    log = Path(tempfile.gettempdir()) / f"relay_desk_tests_{os.getpid()}.log"      # its own file: runs side by side wrote over each other (25 Dec 2026)
    names, limit = split_args(sys.argv[1:])
    sys.stdout.reconfigure(errors="replace")
    code = run([sys.executable, "-u", "-m", "unittest", *(names or ["test_deskhelper", "test_stophatch_split"])], log, limit_s=limit)
    log.unlink(missing_ok=True)
    sys.exit(code)
