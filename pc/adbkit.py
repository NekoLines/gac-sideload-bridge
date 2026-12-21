"""adb 侧：等设备、推包、通过本机端口把安装指令交给车上的服务。"""
import os
import shutil
import socket
import subprocess
import time


def find_adb(hint=""):
    for c in (hint, os.path.join(os.path.dirname(os.path.abspath(__file__)), "platform-tools", "adb.exe")):
        if c and os.path.exists(c):
            return c
    p = shutil.which("adb")
    return p or "adb"


def _decode(b):
    for enc in ("utf-8", "mbcs", "gbk"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return b.decode("utf-8", "replace")


def run(adb, *args, timeout=60):
    r = subprocess.run([adb] + list(args), capture_output=True, timeout=timeout)
    return _decode(r.stdout or b"") + _decode(r.stderr or b"")


def wait_device(adb, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        out = run(adb, "devices")
        for line in out.splitlines()[1:]:
            if line.strip().endswith("device"):
                return line.split()[0]
        time.sleep(2)
    return None


def forward(adb, local_port, remote_port=18080):
    run(adb, "forward", "--remove", "tcp:%d" % local_port)
    return run(adb, "forward", "tcp:%d" % local_port, "tcp:%d" % remote_port).strip()


def send(port, command, timeout=180):
    """向设备上的服务发一条指令，返回单行响应。"""
    s = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    try:
        s.sendall((command + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            d = s.recv(4096)
            if not d:
                break
            buf += d
        return buf.decode("utf-8", "replace").strip()
    finally:
        s.close()


def ping(port, retries=30):
    for _ in range(retries):
        try:
            if send(port, "ping", timeout=3).startswith("pong"):
                return True
        except OSError:
            pass
        time.sleep(2)
    return False


def push(adb, local, remote):
    return run(adb, "push", local, remote, timeout=300).strip()


def package_info(adb, pkg):
    out = run(adb, "shell", "dumpsys package %s | grep -E 'versionCode|versionName|lastUpdateTime'" % pkg)
    return out.strip()
