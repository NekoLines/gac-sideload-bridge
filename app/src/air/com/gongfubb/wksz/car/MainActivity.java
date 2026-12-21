package air.com.gongfubb.wksz.car;

import android.app.Activity;
import android.content.ComponentName;
import android.content.ContentUris;
import android.content.ContentValues;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.database.Cursor;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.net.InetSocketAddress;
import java.net.Socket;

/**
 * 安装辅助界面：三个动作。
 *   1. 打开 ADB        —— 进入系统自带调试开关页面
 *   2. 释放运行文件    —— 把 bridge.jar / start.sh 写入 下载目录
 *   3. 打开命令页      —— 复制启动命令并进入系统命令页
 */
public class MainActivity extends Activity {

    private static final String DIR = "gac_eng";
    private static final String CMD = "sh /sdcard/Download/" + DIR + "/start.sh";
    private static final String[] FILES = {"bridge.jar", "start.sh"};

    /** 工程模式应用是系统包 com.android.engmode（sharedUserId=android.uid.system），
     *  组件类名沿用 com.desaysv.* 前缀；三个入口 exported=true（APK manifest 实测）。 */
    private static final String ENG_PKG = "com.android.engmode";
    private static final String ADB_CLS = "com.desaysv.engmode.activity.AdbActivity";
    private static final String CMD_CLS = "com.desaysv.engmode.activity.CmdActivity";
    private static final String ENG_HOME_CLS = "com.desaysv.engmode.activity.EngModeMainActivity";
    /** manifest 里带 LAUNCHER 的兜底入口（与 Naraku EngineTargets 一致）。 */
    private static final String ENG_LAUNCHER_CLS = "com.android.engmode.MainActivity";

    /** 与 EngBridge 监听的端口一致。 */
    private static final int BRIDGE_PORT = 18080;

    private TextView status;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(80, 60, 80, 60);
        root.setBackgroundColor(Color.parseColor("#101418"));

        TextView title = new TextView(this);
        title.setText("悟空识字");
        title.setTextColor(Color.WHITE);
        title.setTextSize(46);
        title.setGravity(Gravity.CENTER);
        root.addView(title, lp(-1, -2, 0, 24));

        TextView sub = new TextView(this);
        sub.setText("按顺序完成：释放运行文件 → 打开 ADB → 打开命令页");
        sub.setTextColor(Color.parseColor("#9AA7B4"));
        sub.setTextSize(22);
        sub.setGravity(Gravity.CENTER);
        root.addView(sub, lp(-1, -2, 0, 40));

        root.addView(button("① 释放运行文件", new View.OnClickListener() {
            public void onClick(View v) { release(); }
        }), lp(-1, 120, 0, 20));

        root.addView(button("② 打开 ADB", new View.OnClickListener() {
            public void onClick(View v) { openAdb(); }
        }), lp(-1, 120, 0, 20));

        root.addView(button("③ 打开命令页", new View.OnClickListener() {
            public void onClick(View v) { openCmd(); }
        }), lp(-1, 120, 0, 28));

        status = new TextView(this);
        status.setTextColor(Color.parseColor("#7FD1AE"));
        status.setTextSize(22);
        status.setGravity(Gravity.CENTER);
        status.setText("等待操作");
        root.addView(status, lp(-1, -2, 0, 0));

        setContentView(root);
    }

    private Button button(String text, View.OnClickListener l) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(30);
        b.setOnClickListener(l);
        return b;
    }

    private static LinearLayout.LayoutParams lp(int w, int h, int top, int bottom) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(w, h);
        p.topMargin = top;
        p.bottomMargin = bottom;
        return p;
    }

    /** 把随包文件写入 下载/gac_eng/，无需存储权限。 */
    private void release() {
        try {
            for (String name : FILES) {
                InputStream in = getAssets().open(name);
                try {
                    writeFile(name, in);
                } finally {
                    in.close();
                }
            }
            status.setText("已写入 下载/" + DIR + "/\n" + "bridge.jar、start.sh");
        } catch (Throwable t) {
            status.setText("写入失败：" + t);
        }
    }

    private void writeFile(String name, InputStream in) throws Exception {
        if (Build.VERSION.SDK_INT >= 29) {
            // MediaStore 对同名文件会改名成 "bridge (1).jar" 而不是覆盖，先查旧行并复用
            Uri uri = findDownload(name);
            if (uri == null) {
                ContentValues cv = new ContentValues();
                cv.put(MediaStore.Downloads.DISPLAY_NAME, name);
                cv.put(MediaStore.Downloads.MIME_TYPE, name.endsWith(".jar") ? "application/java-archive" : "text/x-shellscript");
                cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + DIR);
                cv.put(MediaStore.Downloads.IS_PENDING, 1);
                uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
                if (uri == null) throw new IllegalStateException("无法创建 " + name);
            }
            OutputStream out = getContentResolver().openOutputStream(uri, "wt");
            if (out == null) throw new IllegalStateException("无法写入 " + name);
            try {
                copy(in, out);
            } finally {
                out.close();
            }
            ContentValues done = new ContentValues();
            done.put(MediaStore.Downloads.IS_PENDING, 0);
            getContentResolver().update(uri, done, null, null);
        } else {
            File dir = new File(Environment.getExternalStoragePublicDirectory(
                    Environment.DIRECTORY_DOWNLOADS), DIR);
            if (!dir.exists() && !dir.mkdirs()) throw new IllegalStateException("无法创建目录");
            FileOutputStream out = new FileOutputStream(new File(dir, name));
            try {
                copy(in, out);
            } finally {
                out.close();
            }
        }
    }

    /** 查 下载/gac_eng/ 下已存在的同名 Download 条目。 */
    private Uri findDownload(String name) {
        Cursor c = null;
        try {
            String rel = Environment.DIRECTORY_DOWNLOADS + "/" + DIR + "/";
            c = getContentResolver().query(MediaStore.Downloads.EXTERNAL_CONTENT_URI,
                    new String[]{MediaStore.Downloads._ID},
                    MediaStore.Downloads.DISPLAY_NAME + "=? AND " + MediaStore.Downloads.RELATIVE_PATH + "=?",
                    new String[]{name, rel}, null);
            if (c != null && c.moveToFirst()) {
                return ContentUris.withAppendedId(
                        MediaStore.Downloads.EXTERNAL_CONTENT_URI, c.getLong(0));
            }
        } catch (Throwable ignored) {
        } finally {
            if (c != null) try { c.close(); } catch (Throwable ignored) { }
        }
        return null;
    }

    private static void copy(InputStream in, OutputStream out) throws Exception {
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        out.flush();
    }

    /** 打开 ADB 页：直启 AdbActivity；被挡住就交给 uid=1000 服务，最后才退工程模式首页。 */
    private void openAdb() {
        openEntry("ADB 页", new String[]{ADB_CLS}, null);
    }

    /** 复制启动命令并打开命令页。 */
    private void openCmd() {
        openEntry("命令页", new String[]{CMD_CLS}, CMD);
    }

    /**
     * 对齐 Naraku 的顺序：先直启目标 activity；失败时**不**先退到工程模式首页，
     * 而是把 am start 交给 uid=1000 的 EngBridge 代启（工程模式页面属系统 uid，
     * 第三方 app 直启可能被权限挡住，Naraku 实测这条能成）；服务也不可用才退到首页。
     */
    private void openEntry(final String label, final String[] classes, final String copyOnSuccess) {
        StringBuilder why = new StringBuilder();
        for (String cls : classes) {
            String err = start(ENG_PKG, cls);
            if (err == null) {
                // 先写剪贴板再拉起目标页：Android 10+ 后台应用读剪贴板受限，顺序不能反
                if (copyOnSuccess != null) copy(copyOnSuccess);
                status.setText(copyOnSuccess != null
                        ? "已打开" + label + "，命令已复制，粘贴后回车：\n" + copyOnSuccess
                        : "已打开" + label);
                return;
            }
            why.append(cls).append('=').append(err).append(';');
        }
        // 直启失败：复制可粘贴的 am start 命令（Naraku 用单引号包住组件串）
        final StringBuilder cmd = new StringBuilder();
        for (int i = 0; i < classes.length; i++) {
            if (i > 0) cmd.append(" || ");
            cmd.append("am start -n '").append(ENG_PKG).append('/').append(classes[i]).append('\'');
        }
        copy(cmd.toString());
        status.setText("直启失败（" + why + "）\n命令已复制：" + cmd);
        // 服务在线则让它以 uid=1000 身份再试一遍（最多等 600ms，不在主线程做网络）
        StringBuilder bridgeCmd = new StringBuilder("amstart");
        for (String cls : classes) bridgeCmd.append(' ').append(ENG_PKG).append('/').append(cls);
        bridge(bridgeCmd.toString(), "已通过服务打开" + label, label, cmd.toString(),
                "直启失败，命令已复制到剪贴板：\n" + cmd + "\n服务未运行，可到命令页手动粘贴");
    }

    private void copy(String s) {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("cmd", s));
        } catch (Throwable ignored) {
        }
    }

    /** 通过 EngBridge（uid=1000）执行一条命令，结果回写到状态栏；失败则退到工程模式首页。 */
    private void bridge(final String line, final String okText, final String label,
                        final String copiedCmd, final String failText) {
        new Thread(new Runnable() {
            public void run() {
                Socket s = null;
                String res = null;
                try {
                    s = new Socket();
                    s.connect(new InetSocketAddress("127.0.0.1", BRIDGE_PORT), 600);
                    s.setSoTimeout(8000);
                    Writer w = new OutputStreamWriter(s.getOutputStream(), "UTF-8");
                    w.write(line + "\n");
                    w.flush();
                    BufferedReader r = new BufferedReader(
                            new InputStreamReader(s.getInputStream(), "UTF-8"));
                    res = r.readLine();
                } catch (Throwable t) {
                    // 区分连不上 / 权限 / 超时，便于判断是服务没起还是别的问题
                    res = "ERR " + t.getClass().getSimpleName();
                } finally {
                    if (s != null) try { s.close(); } catch (IOException ignored) { }
                }
                final String out = res;
                status.post(new Runnable() {
                    public void run() {
                        if (out != null && out.startsWith("OK")) {
                            status.setText(okText + "（服务返回 " + out + "）");
                            return;
                        }
                        // 服务也不可用：退到工程模式首页，至少让用户能手动点进去
                        String err = start(ENG_PKG, ENG_HOME_CLS);
                        if (err == null) err = start(ENG_PKG, ENG_LAUNCHER_CLS);
                        String reason = out == null ? "" : "\n服务返回：" + out;
                        status.setText(err == null
                                ? "直启失败，已打开工程模式首页（未找到独立" + label + "）\n命令已复制：\n" + copiedCmd + reason
                                : failText + reason);
                    }
                });
            }
        }).start();
    }

    /** 直启目标组件；成功返回 null，失败返回异常类名（便于状态栏定位原因）。 */
    private String start(String pkg, String cls) {
        try {
            Intent i = new Intent();
            i.setComponent(new ComponentName(pkg, cls));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
            return null;
        } catch (Throwable t) {
            return t.getClass().getSimpleName();
        }
    }
}
