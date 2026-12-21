"""gac-sideload-bridge · PC 端入口

用法：
    python main.py check              检查环境（驱动 / 证书 / 配置 / adb）
    python main.py hijack             开热点并劫持商店（Ctrl+C 结束）
    python main.py install <apk> [包名]  通过车上的服务安装 APK
"""
import configparser
import json
import os
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import adbkit
import hotspot
import patch as patchmod
import tlsproxy

SOURCE = "https://github.com/NekoLines/gac-sideload-bridge"
BANNER = (
    "gac-sideload-bridge\n"
    "本项目在 GitHub 免费提供：%s\n"
    "如果你为它付过钱，说明你被骗了 —— 本项目不收费，也未授权任何人收费。\n" % SOURCE
)


def load_cfg():
    cfg = configparser.ConfigParser()
    cfg.read(os.path.join(HERE, "config.ini"), encoding="utf-8")
    return cfg


def load_manifest(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def resolve(host):
    ips = set()
    for fam, _, _, _, addr in socket.getaddrinfo(host, 443):
        if fam == socket.AF_INET:
            ips.add(addr[0])
    return sorted(ips)


def cmd_check(cfg, entry):
    ok = True
    dll = os.path.join(HERE, "WinDivert.dll")
    print("[%s] WinDivert.dll        %s" % ("OK" if os.path.exists(dll) else "--", dll))
    ok &= os.path.exists(dll)
    ca = os.path.join(os.path.dirname(HERE), "ca")
    has_ca = os.path.isdir(ca) and any(f.lower().endswith((".crt", ".pem")) for f in os.listdir(ca))
    print("[%s] 证书目录              %s" % ("OK" if has_ca else "--", ca))
    ok &= has_ca
    missing = [k for k in ("pkgUrl", "pkgSignature", "signature") if not entry.get(k)]
    print("[%s] manifest 三签/地址    %s" % ("OK" if not missing else "--",
                                          "完整" if not missing else "缺：" + ",".join(missing)))
    ok &= not missing
    if cfg.getboolean("net", "offline", fallback=True):
        od = os.path.join(HERE, "offline")
        has_od = os.path.isdir(od) and all(os.path.exists(os.path.join(od, f))
                                           for f in ("homepage.json", "detail.json", "pubkey.pem"))
        print("[%s] 离线应答资源            %s" % ("OK" if has_od else "--", od))
        ok &= has_od
    else:
        cc = cfg.get("net", "client_cert", fallback="").strip()
        if cc:
            print("[%s] 4430 客户端证书        %s" % ("OK" if os.path.exists(cc) else "--", cc))
            ok &= os.path.exists(cc)
    adb = adbkit.find_adb(cfg.get("adb", "path", fallback=""))
    print("[%s] adb                   %s" % ("OK" if adb else "--", adb))
    try:
        ip = resolve(cfg.get("net", "store_host"))
        print("[OK] 商店解析              %s" % ", ".join(ip))
    except Exception as e:
        print("[--] 商店解析失败          %s" % e)
        ok = False
    print("\n结论：%s" % ("环境就绪" if ok else "还有缺项，按上面标记补齐"))
    return 0 if ok else 1


def cmd_hijack(cfg, entry):
    if not entry.get("pkgUrl") or not entry.get("pkgSignature"):
        print("manifest.json 还没填 pkgUrl / 三签，先补齐再运行。")
        return 2
    host = cfg.get("net", "store_host")
    port = cfg.getint("net", "proxy_port")
    ips = resolve(host)
    print("商店解析：%s" % ", ".join(ips))

    stop = threading.Event()
    ca_dir = os.path.join(os.path.dirname(HERE), "ca")
    api_port = cfg.getint("net", "api_port", fallback=4430)
    if cfg.getboolean("net", "offline", fallback=True):
        odir = os.path.join(HERE, "offline")
        threading.Thread(target=tlsproxy.serve_offline, args=(port, ca_dir, entry, odir, stop), daemon=True).start()
        threading.Thread(target=tlsproxy.serve_offline, args=(port + 1, ca_dir, entry, odir, stop), daemon=True).start()
        print("TLS 终结已起（离线本地应答）：0.0.0.0:%d / %d" % (port, port + 1))
    else:
        client_cert = cfg.get("net", "client_cert", fallback="").strip() or None
        if client_cert and not os.path.exists(client_cert):
            print("警告：client_cert 不存在：%s —— 4430 上游会握手失败（车机商店只走 4430）" % client_cert)
        threading.Thread(target=tlsproxy.serve, args=(port, ca_dir, entry, stop), daemon=True).start()
        threading.Thread(target=tlsproxy.serve, args=(port + 1, ca_dir, entry, stop),
                         kwargs=dict(upstream_port=api_port, client_cert=client_cert), daemon=True).start()
        print("TLS 终结已起：0.0.0.0:%d（443）/ %d（%d）" % (port, port + 1, api_port))

    import redirect
    redirect.start(ips, port, stop)
    print("WinDivert 重定向已起（商店 IP 的 80/443/4430）")

    ssid = cfg.get("net", "ssid")
    pwd = cfg.get("net", "password")
    ok, out = hotspot.start(ssid, pwd)
    print("热点 %s：%s" % (ssid, "已开启" if ok else out))

    print("\n把车机连到该热点，打开应用商店即可看到新应用。Ctrl+C 结束。")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
        hotspot.stop()
        print("\n已停止。")
    return 0


def cmd_install(cfg, apk, pkg):
    adb = adbkit.find_adb(cfg.get("adb", "path", fallback=""))
    port = cfg.getint("adb", "port")
    print("等待设备上线…")
    dev = adbkit.wait_device(adb, timeout=30)
    if not dev:
        print("没有检测到设备，请先插好数据线并确认调试已开启。")
        return 3
    print("设备：%s" % dev)
    remote = "/sdcard/Download/" + os.path.basename(apk)
    out = adbkit.push(adb, apk, remote)
    print(out)
    if "pushed" not in out:
        print("推送失败，车机上下载目录没有这个文件（检查数据线 / 存储空间）。")
        return 3
    print(adbkit.forward(adb, port))
    if not adbkit.ping(port, retries=10):
        print("车上服务还没起来：先在应用里完成“打开 ADB / 打开命令页并执行”。")
        return 4
    r = adbkit.send(port, "install %s %s" % (remote, pkg or ""), timeout=600)
    print("服务返回：%s" % r)
    if not r.startswith("OK"):
        return 5
    if pkg:
        print(adbkit.package_info(adb, pkg))
    return 0


def main():
    print(BANNER)
    cfg = load_cfg()
    mpath = os.path.join(HERE, cfg.get("release", "manifest", fallback="manifest.json"))
    entry = load_manifest(mpath)

    args = sys.argv[1:]
    mode = args[0] if args else "hijack"
    if mode == "check":
        return cmd_check(cfg, entry)
    if mode == "hijack":
        return cmd_hijack(cfg, entry)
    if mode == "install":
        if len(args) < 2:
            print(__doc__)
            return 1
        return cmd_install(cfg, args[1], args[2] if len(args) > 2 else "")
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
