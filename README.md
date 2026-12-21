# gac-sideload-bridge

把 APK 装进封闭 Android 车机的小工具。

- `app/`　车机侧引导应用（安装后提供三个入口）
- `pc/`　 电脑侧：开热点、让商店出现引导应用、通过调试通道把 APK 推上车

> 本项目在 GitHub 免费提供。如果你为它付过钱，说明你被骗了——我们没有授权任何人收费。

## 准备

- Windows 10 / 11，**管理员权限**，Python 3.9+（`pip install cryptography`）
- USB **A-A 数据线**（必须带数据，纯充电线不可用）
- WinDivert 2.2.2：<https://reqrypt.org/windivert.html>
  解压后把 `WinDivert.dll`、`WinDivert64.sys` 放进 `pc/`
- adb：<https://developer.android.com/tools/releases/platform-tools>
  解压到 `pc/platform-tools/`，或已加入 PATH

热点名与密码在 `pc/config.ini` 里，可自行修改。

## 使用

**1. 电脑开热点并拦截**（管理员命令行）

```
python pc/main.py hijack
```

看到「热点已开启」后，用**车机**连接这个热点。

**2. 车机装引导应用**

打开应用商店，首页第一格是「悟空识字 9.9.9」，点「安装」。

**3. 车机打开调试与命令页**

打开「悟空识字」：

1. 点「① 释放运行文件」
2. 点「② 打开 ADB」，在跳出的页面上打开调试开关
3. 回到应用，点「③ 打开命令页」，长按输入框**粘贴**后**回车**
   出现 `started pid=… port=18080` 即成功

> 若工程模式页面没有直接弹出，应用会把 `am start` 命令复制到剪贴板，并尝试交给已启动的服务以 uid=1000 重试；状态栏会提示结果。

**4. 电脑装包**

插上 A-A 数据线，执行：

```
python pc/main.py install D:\path\to\your.apk
```

出现 `OK 0 Success` 并回读版本号即完成。

## 声明

仅供授权测试使用，请在设备所有者许可下使用，测试完成后 **24 小时内删除**全部相关内容。
