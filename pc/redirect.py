"""WinDivert 重定向：把发往商店的 TCP 连接引到本机端口，并把回包源地址还原。

需要 WinDivert.dll、WinDivert64.sys 放在程序目录，并以管理员身份运行。
"""
import ctypes
import os
import socket
import struct
import threading
import time

LAYER_NETWORK_FORWARD = 1
WINDIVERT_FLAG_SNIFF = 1

_IP_DST = 16
_IP_SRC = 12


def _dll_dir():
    base = os.path.dirname(os.path.abspath(__file__))
    for p in (base, os.path.dirname(base)):
        if os.path.exists(os.path.join(p, "WinDivert.dll")):
            return p
    return base


class Divert:
    def __init__(self):
        d = _dll_dir()
        try:
            ctypes.WinDLL(os.path.join(d, "WinDivert.dll"))
            self.lib = ctypes.WinDLL("WinDivert.dll")
        except OSError as e:
            raise RuntimeError(
                "加载 WinDivert.dll 失败（%s）。请从 https://reqrypt.org/windivert.html "
                "下载 2.2.2，把 WinDivert.dll 与 WinDivert64.sys 放到程序目录，并右键以管理员身份运行。" % e)
        self.lib.WinDivertOpen.restype = ctypes.c_void_p
        self.lib.WinDivertOpen.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int16, ctypes.c_uint64]
        self.lib.WinDivertRecv.restype = ctypes.c_int
        self.lib.WinDivertRecv.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint,
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        self.lib.WinDivertSend.restype = ctypes.c_int
        self.lib.WinDivertSend.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint,
                                           ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
        self.lib.WinDivertHelperCalcChecksums.restype = ctypes.c_int
        self.lib.WinDivertHelperCalcChecksums.argtypes = [ctypes.c_char_p, ctypes.c_uint,
                                                          ctypes.c_void_p, ctypes.c_uint64]
        self.lib.WinDivertClose.argtypes = [ctypes.c_void_p]

    def open(self, flt):
        h = self.lib.WinDivertOpen(flt.encode(), LAYER_NETWORK_FORWARD, 0, 0)
        if not h or h == ctypes.c_void_p(-1).value:
            raise RuntimeError("WinDivertOpen 失败：%s" % flt)
        return h

    def loop(self, handle, rewrite, stop_event):
        buf = ctypes.create_string_buffer(65535)
        addr = ctypes.create_string_buffer(64)
        n = ctypes.c_uint(0)
        while not stop_event.is_set():
            if not self.lib.WinDivertRecv(handle, buf, 65535, addr, ctypes.byref(n)):
                time.sleep(0.01)
                continue
            data = bytearray(buf.raw[:n.value])
            if len(data) >= 20 and (data[0] >> 4) == 4:
                new = rewrite(data)
                if new is not None:
                    data = new
                    self.lib.WinDivertHelperCalcChecksums(bytes(data), len(data), None, 0)
            out = ctypes.c_uint(0)
            self.lib.WinDivertSend(handle, bytes(data), len(data), addr, ctypes.byref(out))


def _set_ip(pkt: bytearray, off: int, ip: str):
    pkt[off:off + 4] = socket.inet_aton(ip)


def start(store_ips, local_port, stop_event=None):
    dv = Divert()
    stop_event = stop_event or threading.Event()
    ips = list(store_ips)

    def to_local(pkt):
        if pkt[9] != 6:            # 只要 TCP
            return None
        dport = struct.unpack("!H", bytes(pkt[22:24]))[0]
        if dport not in (80, 443):
            return None
        dst = socket.inet_ntoa(bytes(pkt[_IP_DST:_IP_DST + 4]))
        if dst not in ips:
            return None
        _set_ip(pkt, _IP_DST, "127.0.0.1")
        pkt[22:24] = struct.pack("!H", local_port)
        return pkt

    def from_local(pkt):
        if pkt[9] != 6:
            return None
        sport = struct.unpack("!H", bytes(pkt[20:22]))[0]
        if sport != local_port:
            return None
        src = socket.inet_ntoa(bytes(pkt[_IP_SRC:_IP_SRC + 4]))
        if src != "127.0.0.1":
            return None
        _set_ip(pkt, _IP_SRC, ips[0])
        pkt[20:22] = struct.pack("!H", 443)
        return pkt

    flt_out = "outbound and tcp and (tcp.DstPort == 443 or tcp.DstPort == 80)"
    flt_back = "outbound and tcp and tcp.SrcPort == %d" % local_port
    h1 = dv.open(flt_out)
    h2 = dv.open(flt_back)
    threading.Thread(target=dv.loop, args=(h1, to_local, stop_event), daemon=True).start()
    threading.Thread(target=dv.loop, args=(h2, from_local, stop_event), daemon=True).start()
    return dv, stop_event
