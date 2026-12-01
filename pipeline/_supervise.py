"""macOS memory cap for intake children: a tiny single-purpose supervisor (standard library only).

macOS refuses every rlimit (RLIMIT_AS, RLIMIT_DATA, RLIMIT_RSS), so pipeline.artwork._run_child runs this module in a
process of its own, and it runs the real child (resvg or MuPDF) as its child:

    python -I -c <bootstrap> <cap_bytes> <poll_s> <libproc_path> <parent_pid> <deadline_s> -- <child argv...>

It reads the file from its stdin, starts the child with stdout and stderr inherited (the reply goes straight to the
parent; this process never writes to stdout), takes the child's first footprint reading, and only then writes the
file to the child's stdin. Then it reads the child's physical footprint (proc_pid_rusage, ri_phys_footprint: memory
the child has touched; dirty shared file mappings are not counted) every poll_s and kills it past the cap.

It runs nothing else, so its poll can't be stalled by work in the studio. Fail closed: if the footprint can't be read
at the first reading, the child is killed before it gets the file; if anything goes wrong later, the studio (parent_pid)
is no longer its parent, or deadline_s passes (its own timeout, for when the studio has died), the child is killed
too. Exit codes: the child's own (128 + signal if a signal ended it), KILLED_FOR_MEMORY, or UNWATCHABLE. A child that
itself exits 97 or 98 would read as one of these; the intake children only exit 0, 1 or 120.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time

KILLED_FOR_MEMORY = 97
UNWATCHABLE = 98


def load(path: str):
    """The C library exporting proc_pid_rusage, or None."""
    try:
        lib = ctypes.CDLL(path)
        lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        lib.proc_pid_rusage.restype = ctypes.c_int
        return lib
    except (OSError, AttributeError):
        return None


def footprint(pid: int, lib) -> int | None:
    """The process's physical footprint in bytes, or None when it can't be read (no library, no such process)."""
    if lib is None:
        return None
    info = (ctypes.c_uint64 * 32)()  # rusage_info_v0 is 96 bytes; 256 leaves room
    if lib.proc_pid_rusage(pid, 0, info) != 0:  # RUSAGE_INFO_V0
        return None
    return int(info[9])  # ri_phys_footprint: after the 16-byte uuid and seven 64-bit counters


def _stop(child: subprocess.Popen) -> None:
    try:
        child.kill()
    finally:
        child.wait()


def _feed(child: subprocess.Popen, data: bytes) -> None:
    try:
        child.stdin.write(data)
        child.stdin.close()
    except OSError:  # the child ended early; its exit code tells the story
        pass


def _say(message: str) -> None:
    try:
        sys.stderr.write(f"memory watch: {message}\n")
        sys.stderr.flush()
    except OSError:
        pass


def main(argv: list[str]) -> int:
    try:
        cap, poll, lib_path, parent, deadline_s = int(argv[0]), float(argv[1]), argv[2], int(argv[3]), float(argv[4])
        if argv[5] != "--" or len(argv) < 7:
            raise ValueError
    except (ValueError, IndexError):
        _say("bad arguments")
        return UNWATCHABLE
    deadline = time.monotonic() + deadline_s
    if os.getppid() != parent:  # the studio is already gone: start nothing
        _say("parent gone before start")
        return UNWATCHABLE
    data = sys.stdin.buffer.read()
    lib = load(lib_path)
    child = subprocess.Popen(argv[6:], stdin=subprocess.PIPE)  # stdout and stderr inherited
    try:
        if os.getppid() != parent:
            raise RuntimeError("parent gone")
        if footprint(child.pid, lib) is None:
            _say("footprint unreadable; the file was not sent")
            _stop(child)
            return UNWATCHABLE
        threading.Thread(target=_feed, args=(child, data), daemon=True).start()
        while child.poll() is None:
            if os.getppid() != parent:
                raise RuntimeError("parent gone")
            if time.monotonic() > deadline:
                raise TimeoutError("deadline")
            used = footprint(child.pid, lib)
            if used is None:
                if child.poll() is not None:
                    break
                raise RuntimeError("footprint unreadable")
            if used > cap:
                _stop(child)
                _say(f"killed at {used // (1024 * 1024)} MB (cap {cap // (1024 * 1024)} MB)")
                return KILLED_FOR_MEMORY
            time.sleep(poll)
    except BaseException as e:  # anything at all: never let the child run on unwatched
        _stop(child)
        _say(f"stopped: {type(e).__name__}")
        return UNWATCHABLE
    code = child.returncode
    return code if code >= 0 else 128 - code
