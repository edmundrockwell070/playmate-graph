"""Run Uvicorn until its Windows launcher process exits."""

import ctypes
from ctypes import wintypes
import os
import runpy
import sys
import threading


def watch_launcher(pid):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel.CloseHandle.restype = wintypes.BOOL

    # Keep a handle to the specific process, so PID reuse cannot change the owner.
    launcher = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not launcher:
        raise ctypes.WinError(ctypes.get_last_error())

    def stop_with_launcher():
        result = kernel.WaitForSingleObject(launcher, 0xFFFFFFFF)  # INFINITE
        kernel.CloseHandle(launcher)
        # The console may already be gone. Exit immediately so the port is
        # released even if a request is in flight.
        os._exit(0 if result == 0 else 1)

    threading.Thread(target=stop_with_launcher, daemon=True).start()


if __name__ == "__main__":
    watch_launcher(int(sys.argv[1]))
    sys.argv = ["uvicorn", *sys.argv[2:]]
    runpy.run_module("uvicorn", run_name="__main__")
