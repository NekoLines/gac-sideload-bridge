"""WinDivert 重定向：把发往商店的 TCP 连接引到本机代理端口，并把回包源地址还原。

要点（WinDivert 2.x）：
  * 车机流量是经热点转发的，抓包用 NETWORK_FORWARD 层（该层不支持 outbound 关键字）；
  * FORWARD 层注入的包不会送到本机协议栈（WinDivert issue #39），所以再开一个
    NETWORK 层句柄，把改写后的包按 inbound 方向注入到本机非回环地址
    （127.0.0.1 不行），本机代理监听 0.0.0.0:<port>；
  * 代理的回包在单网卡时走 NETWORK outbound 层、热点+WLAN 多网卡时走 FORWARD 层，
    两层都挂句柄，把源地址改回商店 IP:443；
  * 热点(NAT) 转发时同一连接在 FORWARD 层出现 NAT 前/后两份；用
    GetExtendedTcpTable 区分：属于本机进程的连接放行（避免代理上游回环），
    NAT 后的那一份（不属于任何本机 socket）直接丢弃，免得发到真商店。

需要 WinDivert.dll、WinDivert64.sys 放在程序目录，并以管理员身份运行。
"""
import ctypes
import os
import socket
import struct
import threading
import time

LAYER_NETWORK = 0
LAYER_NETWORK_FORWARD = 1

_IP_DST = 16
_IP_SRC = 12

# rewrite() 返回值：None=放行, bytes=改写后注入, _DROP=丢弃（不 send）
_DROP = object()

# WINDIVERT_ADDRESS 里 INT64 Timestamp 之后的 UINT32 位域：
# Layer:8 / Event:8 / Sniffed:1 / Outbound:1(bit17) …
# 即位域第 3 个字节的 0x02（结构体偏移 10）。inbound 注入时清掉该位。
_ADDR_OUTBOUND_BYTE = 10
_ADDR_OUTBOUND_MASK = 0x02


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
            self.lib = ctypes.WinDLL("WinDivert.dll", use_last_error=True)
        except OSError as e:
            raise RuntimeError(
                "加载 WinDivert.dll 失败（%s）。请从 https://reqrypt.org/windivert.html "
                "下载 2.2.2，把 WinDivert.dll 与 WinDivert64.sys 放到程序目录，并右键以管理员身份运行。" % e)
        self.lib.WinDivertOpen.restype = ctypes.c_void_p
        self.lib.WinDivertOpen.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int16, ctypes.c_uint64]
        self.lib.WinDivertRecv.restype = ctypes.c_int
        self.lib.WinDivertRecv.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint,
                                           ctypes.POINTER(ctypes.c_uint), ctypes.c_void_p]
        self.lib.WinDivertSend.restype = ctypes.c_int
        self.lib.WinDivertSend.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint,
                                           ctypes.POINTER(ctypes.c_uint), ctypes.c_void_p]
        self.lib.WinDivertHelperCalcChecksums.restype = ctypes.c_int
        self.lib.WinDivertHelperCalcChecksums.argtypes = [ctypes.c_void_p, ctypes.c_uint,
                                                          ctypes.c_void_p, ctypes.c_uint64]
        self.lib.WinDivertClose.argtypes = [ctypes.c_void_p]

    def open(self, flt, layer=LAYER_NETWORK_FORWARD):
        h = self.lib.WinDivertOpen(flt.encode(), layer, 0, 0)
        if not h or h == ctypes.c_void_p(-1).value:
            err = ctypes.get_last_error()
            raise RuntimeError("WinDivertOpen 失败：%s（layer=%d, GetLastError=%d %s）"
                               % (flt, layer, err, ctypes.FormatError(err)))
        return h

    def loop(self, handle, rewrite, stop_event, inject=None, inbound=False):
        """handle 收包；rewrite 返回改好的包则从 inject 句柄注入（inbound=True 清 Outbound 位）。"""
        buf = ctypes.create_string_buffer(65535)
        addr = ctypes.create_string_buffer(128)
        n = ctypes.c_uint(0)
        while not stop_event.is_set():
            if not self.lib.WinDivertRecv(handle, buf, 65535, ctypes.byref(n), addr):
                time.sleep(0.01)
                continue
            data = bytearray(buf.raw[:n.value])
            target = handle
            send_addr = addr
            if len(data) >= 20 and (data[0] >> 4) == 4:
                new = rewrite(data)
                if new is _DROP:
                    continue
                if new is not None:
                    data = new
                    # 原地算校验和：必须改 data 本身，不能传 bytes(data) 的临时副本
                    pb = (ctypes.c_char * len(data)).from_buffer(data)
                    self.lib.WinDivertHelperCalcChecksums(ctypes.cast(pb, ctypes.c_void_p),
                                                          len(data), addr, 0)
                    if inject is not None:
                        target = inject
                        if inbound:
                            raw = bytearray(addr.raw)
                            raw[_ADDR_OUTBOUND_BYTE] &= (~_ADDR_OUTBOUND_MASK) & 0xFF
                            send_addr = (ctypes.c_char * 128).from_buffer(raw)
            out = ctypes.c_uint(0)
            self.lib.WinDivertSend(target, bytes(data), len(data), ctypes.byref(out), send_addr)


def _set_ip(pkt: bytearray, off: int, ip: str):
    pkt[off:off + 4] = socket.inet_aton(ip)


def _local_ips():
    """本机所有非回环 IPv4：用来选 inbound 注入的目的地址（不能用 127.0.0.1）。"""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return {ip for ip in ips if not ip.startswith("127.")}


def _pick_local_ip(local_ips):
    # 优先默认路由出口地址（WLAN 网卡，inbound 注入实测可达），其次热点网关，再不行任一非回环本地地址
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    if "192.168.137.1" in local_ips:
        return "192.168.137.1"
    for ip in sorted(local_ips):
        return ip
    return "192.168.137.1"


_TCP_TABLE_OWNER_PID_ALL = 5


class _MIB_TCPROW_OWNER_PID(ctypes.Structure):
    _fields_ = [("dwState", ctypes.c_uint32), ("dwLocalAddr", ctypes.c_uint32),
                ("dwLocalPort", ctypes.c_uint32), ("dwRemoteAddr", ctypes.c_uint32),
                ("dwRemotePort", ctypes.c_uint32), ("dwOwningPid", ctypes.c_uint32)]


def _local_sockets():
    """本机进程拥有的 TCP socket 集合 {(ip, port)}；查询失败返回 None。"""
    try:
        fn = ctypes.WinDLL("iphlpapi.dll").GetExtendedTcpTable
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_int,
                       ctypes.c_int, ctypes.c_uint32, ctypes.c_uint32]
        fn.restype = ctypes.c_uint32
        size = ctypes.c_uint32(0)
        r = fn(None, ctypes.byref(size), 0, socket.AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
        if r == 0:
            return set()
        if r != 122:                      # ERROR_INSUFFICIENT_BUFFER
            return None
        buf = ctypes.create_string_buffer(size.value)
        r = fn(buf, ctypes.byref(size), 0, socket.AF_INET, _TCP_TABLE_OWNER_PID_ALL, 0)
        if r != 0:
            return None
        n = ctypes.c_uint32.from_buffer(buf, 0).value
        base = ctypes.addressof(buf) + 4
        out = set()
        for i in range(n):
            row = _MIB_TCPROW_OWNER_PID.from_address(base + i * ctypes.sizeof(_MIB_TCPROW_OWNER_PID))
            addr = socket.inet_ntoa(struct.pack("<I", row.dwLocalAddr))
            port = ((row.dwLocalPort & 0xFF) << 8) | ((row.dwLocalPort >> 8) & 0xFF)
            out.add((addr, port))
        return out
    except Exception:
        return None


def start(store_ips, local_port, stop_event=None):
    dv = Divert()
    stop_event = stop_event or threading.Event()
    ips = list(store_ips)
    local_ips = _local_ips()
    local_ip = _pick_local_ip(local_ips)

    def to_local(pkt):
        if pkt[9] != 6:            # 只要 TCP
            return None
        dport = struct.unpack("!H", bytes(pkt[22:24]))[0]
        if dport in (80, 443):
            target_port = local_port
        elif dport == 4430:            # 车机商店 API 走 4430（mTLS）
            target_port = local_port + 1
        else:
            return None
        dst = socket.inet_ntoa(bytes(pkt[_IP_DST:_IP_DST + 4]))
        if dst not in ips:
            return None
        src = socket.inet_ntoa(bytes(pkt[_IP_SRC:_IP_SRC + 4]))
        if src in local_ips:
            # 热点(NAT)转发时同一连接在 FORWARD 层出现两份：NAT 前（手机地址）与
            # NAT 后（源地址已是本机 WLAN 地址）。NAT 后那份不属于任何本机进程
            # socket → 丢弃，免得它继续发到真商店；本机进程自己的连接（含 tlsproxy
            # 上游）放行，避免代理回环。
            sport = struct.unpack("!H", bytes(pkt[20:22]))[0]
            owned = _local_sockets()
            if owned is None or (src, sport) in owned:
                return None
            return _DROP
        sport = struct.unpack("!H", bytes(pkt[20:22]))[0]
        if (pkt[33] & 0x02) and not (pkt[33] & 0x10):   # SYN，不打印 ACK 洪水
            try:
                print("[redirect] SYN %s:%d -> %s:%d" % (src, sport, dst, dport), flush=True)
            except Exception:
                pass
        _set_ip(pkt, _IP_DST, local_ip)
        pkt[22:24] = struct.pack("!H", target_port)
        return pkt

    def from_local(pkt):
        if pkt[9] != 6:
            return None
        sport = struct.unpack("!H", bytes(pkt[20:22]))[0]
        if sport == local_port:
            src_port = 443
        elif sport == local_port + 1:
            src_port = 4430
        else:
            return None
        src = socket.inet_ntoa(bytes(pkt[_IP_SRC:_IP_SRC + 4]))
        if src != local_ip:
            return None
        _set_ip(pkt, _IP_SRC, ips[0])
        pkt[20:22] = struct.pack("!H", src_port)
        return pkt

    # 抓包：车机(经热点转发) → 商店 80/443（FORWARD 层不能写 outbound）
    flt_out = "tcp and (tcp.DstPort == 443 or tcp.DstPort == 80 or tcp.DstPort == 4430)"
    # 回程：本机代理端口发出的包。多网卡（热点 + WLAN/VPN）时这类包会出现在
    # FORWARD 层（嗅探实证：10.11.0.132:18443 -> 192.168.137.x 走 FORWARD），
    # 单网卡时在 NETWORK outbound 层，所以两层都挂。
    flt_back_fwd = "tcp and (tcp.SrcPort == %d or tcp.SrcPort == %d)" % (local_port, local_port + 1)
    flt_back_net = "outbound and tcp and (tcp.SrcPort == %d or tcp.SrcPort == %d)" % (local_port, local_port + 1)
    h_fwd = dv.open(flt_out, LAYER_NETWORK_FORWARD)
    h_net = dv.open("false", LAYER_NETWORK)      # 仅用于 inbound 注入，不拦收
    h_back_fwd = dv.open(flt_back_fwd, LAYER_NETWORK_FORWARD)
    h_back_net = dv.open(flt_back_net, LAYER_NETWORK)
    threading.Thread(target=dv.loop, args=(h_fwd, to_local, stop_event),
                     kwargs=dict(inject=h_net, inbound=True), daemon=True).start()
    threading.Thread(target=dv.loop, args=(h_back_fwd, from_local, stop_event), daemon=True).start()
    threading.Thread(target=dv.loop, args=(h_back_net, from_local, stop_event), daemon=True).start()
    return dv, stop_event
