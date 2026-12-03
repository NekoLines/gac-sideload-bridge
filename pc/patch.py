"""商店首页响应补丁：把首页第一格替换成待安装的应用。

只处理 JSON 结构，不做任何加解密或校验；字段值全部来自 manifest.json。
"""
import json

TARGET_PATH = "/homepage/info"
LIST_KEY = "appPageList"
LIST_FIELD = "list"

PATCH_FIELDS = [
    ("appName", "appName"),
    ("appPackage", "appPackage"),
    ("appProvider", "appProvider"),
    ("latestVersion", "latestVersion"),
    ("pkgUrl", "pkgUrl"),
    ("pkgSize", "pkgSize"),
    ("pkgHash", "pkgHash"),
    ("pkgSignature", "pkgSignature"),
    ("signature", "signature"),
    ("newVerificationSignature", "newVerificationSignature"),
    ("enableNewSignVerification", "enableNewSignVerification"),
]


def patch_body(body: bytes, entry: dict) -> bytes:
    """把 entry 的字段写进首页列表第一条，返回新的响应体。"""
    data = json.loads(body.decode("utf-8"))
    rows = (((data.get("data") or {}).get(LIST_KEY) or {}).get(LIST_FIELD))
    if not isinstance(rows, list) or not rows:
        raise ValueError("首页列表为空或结构不符")
    row = rows[0]
    for src, dst in PATCH_FIELDS:
        if src in entry and entry[src] is not None:
            row[dst] = entry[src]
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


if __name__ == "__main__":
    # 离线自测：用一条与线上同结构的样例验证字段落位
    sample = {
        "code": "0000",
        "data": {
            "appPageList": {
                "list": [
                    {"appName": "旧应用", "appPackage": "com.old", "pkgUrl": "https://old/x.apk"}
                ]
            }
        },
    }
    entry = {
        "appName": "悟空识字",
        "appPackage": "air.com.gongfubb.wksz.car",
        "latestVersion": "9.9.9",
        "pkgUrl": "https://example/app.apk",
        "pkgSize": 62373,
    }
    out = json.loads(patch_body(json.dumps(sample).encode(), entry))
    row = out["data"]["appPageList"]["list"][0]
    assert row["appName"] == "悟空识字" and row["appPackage"] == "air.com.gongfubb.wksz.car"
    assert row["pkgSize"] == 62373 and row["pkgUrl"] == "https://example/app.apk"
    print("patch self-test OK:", json.dumps(row, ensure_ascii=False))
