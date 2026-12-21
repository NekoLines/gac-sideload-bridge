"""本地 TLS 终结：用 ca/ 里的中间证书为商店域名现签叶子，代理上层 HTTP/1.1。

只改一个接口的响应体，其余原样转发。
"""
import base64
import json
import os
import socket
import ssl
import threading
from datetime import datetime, timedelta

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

import patch as patchmod

HOST = "appstore.gacicv.com"
CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache")
CRLF = b"\r\n"
HEAD_END = CRLF + CRLF


def _load_ca(ca_dir):
    certs, keys = [], []
    for name in os.listdir(ca_dir):
        p = os.path.join(ca_dir, name)
        if not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            data = f.read()
        if b"BEGIN CERTIFICATE" in data:
            try:
                certs.append(x509.load_pem_x509_certificate(data))
                continue
            except ValueError:
                pass
        if b"PRIVATE KEY" in data:
            try:
                keys.append(serialization.load_pem_private_key(data, password=None))
                continue
            except Exception:
                pass
        try:
            certs.append(x509.load_der_x509_certificate(data))
        except Exception:
            pass
    for cert in certs:
        for key in keys:
            try:
                if cert.public_key().public_numbers() == key.public_key().public_numbers():
                    return cert, key
            except Exception:
                continue
    raise RuntimeError("ca/ 里没有找到配对的证书与私钥")


def _leaf(ca_dir, host):
    os.makedirs(CACHE, exist_ok=True)
    crt_path = os.path.join(CACHE, host + ".crt")
    key_path = os.path.join(CACHE, host + ".key")
    # 每次启动都现签一张叶证书：避免上次崩溃/半写留下的坏文件让 load_cert_chain 报 PEM lib
    ca_cert, ca_key = _load_ca(ca_dir)
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.utcnow()
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    with open(crt_path, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    return crt_path, key_path


def _read_headers(fp):
    raw = b""
    while HEAD_END not in raw:
        chunk = fp.read(1)
        if not chunk:
            return None, b""
        raw += chunk
    head, rest = raw.split(HEAD_END, 1)
    return head, rest


def _content_length(head):
    for line in head.split(CRLF)[1:]:
        k, _, v = line.partition(b":")
        if k.strip().lower() == b"content-length":
            try:
                return int(v.strip())
            except ValueError:
                return 0
    return 0


def _read_chunked(fp):
    body = b""
    while True:
        line = fp.readline()
        if not line:
            break
        try:
            size = int(line.split(b";")[0].strip(), 16)
        except ValueError:
            break
        if size == 0:
            fp.readline()
            break
        body += fp.read(size)
        fp.read(2)
    return body


def _handle(client, entry, upstream_port=443, client_cert=None):
    client.settimeout(30)
    try:
        fp = client.makefile("rb")
        head, rest = _read_headers(fp)
        if head is None:
            return
        lines = [l for l in head.split(CRLF) if not l.lower().startswith(b"accept-encoding")]
        head = CRLF.join(lines)
        path = head.split(CRLF, 1)[0].split(b" ")[1]
        clen_in = _content_length(head)
        body = (rest + fp.read(clen_in)) if clen_in else rest

        up = socket.create_connection((HOST, upstream_port), timeout=15)
        uctx = ssl.create_default_context()
        uctx.check_hostname = False
        uctx.verify_mode = ssl.CERT_NONE
        if client_cert:                # 4430 走 mTLS，需要带上车机客户端证书（PEM 含私钥）
            uctx.load_cert_chain(client_cert)
        up = uctx.wrap_socket(up, server_hostname=HOST)
        up.sendall(head + HEAD_END + body)

        ufp = up.makefile("rb")
        rhead, rrest = _read_headers(ufp)
        if rhead is None:
            return
        chunked = b"chunked" in rhead.lower()
        if chunked:
            rbody = rrest + _read_chunked(ufp)
        else:
            clen = _content_length(rhead)
            rbody = (rrest + ufp.read(clen)) if clen else rrest

        # 上游 chunked 已经被解成整块，回给客户端前必须去掉 Transfer-Encoding 并补
        # Content-Length（否则客户端把 JSON 开头 0x7b 当 chunk 长度，curl 直接报错）
        if chunked:
            hl = [l for l in rhead.split(CRLF)
                  if not l.lower().startswith((b"transfer-encoding", b"content-length"))]
            hl.append(b"Content-Length: " + str(len(rbody)).encode())
            rhead = CRLF.join(hl)

        p = path.decode("latin1")
        if "/appinfo/appinfos/" in p:
            fn = patchmod.patch_detail
        elif "/homepage/info" in p or "/homepage/v2/info/" in p:
            fn = patchmod.patch_body
        else:
            fn = None
        if fn is not None:
            try:
                rbody = fn(rbody, entry)
                hl = [l for l in rhead.split(CRLF)
                      if not l.lower().startswith((b"content-length", b"transfer-encoding", b"content-encoding"))]
                hl.append(b"Content-Length: " + str(len(rbody)).encode())
                rhead = CRLF.join(hl)
            except Exception:
                pass

        client.sendall(rhead + HEAD_END + rbody)
        up.close()
    except Exception:
        pass
    finally:
        try:
            client.close()
        except Exception:
            pass


def _wrap(conn, ctx, entry, upstream_port=443, client_cert=None):
    try:
        tls = ctx.wrap_socket(conn, server_side=True)
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        return
    _handle(tls, entry, upstream_port, client_cert)


def _chain_file(ca_dir, host, crt_path):
    """拼 TLS 证书链：叶证书 + 签发它的中间 CA + ca/ 里的其它证书（根）。"""
    ca_cert, _ = _load_ca(ca_dir)
    parts = [open(crt_path, "rb").read(), ca_cert.public_bytes(serialization.Encoding.PEM)]
    for name in os.listdir(ca_dir):
        p = os.path.join(ca_dir, name)
        if not os.path.isfile(p):
            continue
        data = open(p, "rb").read()
        try:
            c = x509.load_pem_x509_certificate(data)
        except Exception:
            try:
                c = x509.load_der_x509_certificate(data)
            except Exception:
                continue
        if c.subject == ca_cert.subject:
            continue
        parts.append(c.public_bytes(serialization.Encoding.PEM))
    path = os.path.join(CACHE, host + ".chain.crt")
    with open(path, "wb") as f:
        f.write(b"".join(parts))
    return path


_EMPTY_LIST = b'{"code":"0000","msg":null,"data":[],"success":true}'
_QUERYINUSE_TIME = 1763433973000


def _spki_b64(pem_text):
    body = "".join(l.strip() for l in pem_text.splitlines() if not l.startswith("-----"))
    return base64.b64encode(base64.b64decode(body)).decode("ascii")


class _Offline:
    """离线应答：appstore 接口用本地资源回答，不连上游服务器。"""

    def __init__(self, offline_dir, entry):
        home = open(os.path.join(offline_dir, "homepage.json"), "rb").read()
        detail = open(os.path.join(offline_dir, "detail.json"), "rb").read()
        pub = open(os.path.join(offline_dir, "pubkey.pem"), encoding="utf-8").read()
        # 下载源也走本机（照 ESP32 固件）：pkgUrl / logoUrl 指向本机的 wksz_9.9.9.apk/.jpg
        self.apk = open(os.path.join(offline_dir, "wksz.apk"), "rb").read()
        self.icon = open(os.path.join(offline_dir, "wksz_icon.jpg"), "rb").read()
        self.home = patchmod.patch_body(home, entry)
        self.detail = patchmod.patch_detail(detail, entry)
        qi = {"code": "0000", "msg": None, "success": True,
              "data": {"id": 1, "pubKey": _spki_b64(pub), "privateKey": None,
                       "createBy": 0, "createTime": 1607949320000, "updateBy": 0,
                       "updateTime": _QUERYINUSE_TIME, "isDeleted": 0}}
        self.queryinuse = json.dumps(qi, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _handle_offline(client, off):
    client.settimeout(30)
    try:
        fp = client.makefile("rb")
        head, rest = _read_headers(fp)
        if head is None:
            return
        req = head.split(CRLF, 1)[0].split(b" ")
        path = req[1].decode("latin1") if len(req) > 1 else "/"
        clen = _content_length(head)
        if clen:
            fp.read(clen)
        p = path.split("?", 1)[0]
        body = None
        ctype = "application/json; charset=utf-8"
        if "/appinfo/appinfos/lageModel" in p:
            body = _EMPTY_LIST
        elif "/appRsaKey/queryInuse" in p:
            body = off.queryinuse
        elif "/appupdate/availables" in p or "/appmsg/new/app" in p:
            body = _EMPTY_LIST
        elif "/homepage/info" in p or "/homepage/v2/info" in p:
            body = off.home
        elif "/appinfo/appinfos/" in p:
            seg = p.split("/appinfo/appinfos/", 1)[1].split("/")
            if seg and seg[0].isdigit():
                body = off.detail
        elif p.endswith("/cas-appstore/prod/wksz_9.9.9.apk"):
            body = off.apk
            ctype = "application/vnd.android.package-archive"
        elif p.endswith("/cas-appstore/prod/wksz_9.9.9.jpg"):
            body = off.icon
            ctype = "image/jpeg"
        try:
            print("[offline] %d %s" % (200 if body is not None else 404, p), flush=True)
        except Exception:
            pass
        if body is None:
            resp = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
        else:
            resp = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
                    b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
        client.sendall(resp)
    except Exception:
        pass
    finally:
        try:
            client.close()
        except Exception:
            pass


def _wrap_offline(conn, ctx, off):
    peer = "?"
    try:
        peer = "%s:%s" % conn.getpeername()[:2]
        tls = ctx.wrap_socket(conn, server_side=True)
    except Exception as e:
        try:
            print("[tls] %s handshake FAIL: %r" % (peer, e), flush=True)
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
        return
    try:
        print("[tls] %s handshake ok" % peer, flush=True)
    except Exception:
        pass
    _handle_offline(tls, off)


def _server_ctx(ca_dir):
    """建 TLS 上下文并加载证书链；PEM lib 之类错误时删缓存重建再试一次。"""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    crt, key = _leaf(ca_dir, HOST)
    chain = _chain_file(ca_dir, HOST, crt)
    try:
        ctx.load_cert_chain(chain, key)
    except ssl.SSLError as e:
        print("[tls] 加载证书链失败：%s（chain=%d 字节 key=%d 字节），重建缓存重试"
              % (e, os.path.getsize(chain), os.path.getsize(key)), flush=True)
        for p in (crt, key, chain):
            try:
                os.remove(p)
            except OSError:
                pass
        crt, key = _leaf(ca_dir, HOST)
        ctx.load_cert_chain(_chain_file(ca_dir, HOST, crt), key)
    return ctx


def serve_offline(port, ca_dir, entry, offline_dir, stop_event=None):
    ctx = _server_ctx(ca_dir)
    off = _Offline(offline_dir, entry)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(64)
    srv.settimeout(1.0)
    while not (stop_event and stop_event.is_set()):
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=_wrap_offline, args=(conn, ctx, off), daemon=True).start()
    srv.close()


def serve(port, ca_dir, entry, stop_event=None, upstream_port=443, client_cert=None):
    ctx = _server_ctx(ca_dir)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(64)
    srv.settimeout(1.0)
    while not (stop_event and stop_event.is_set()):
        try:
            conn, _ = srv.accept()
        except socket.timeout:
            continue
        except OSError:
            break
        threading.Thread(target=_wrap, args=(conn, ctx, entry, upstream_port, client_cert), daemon=True).start()
    srv.close()
