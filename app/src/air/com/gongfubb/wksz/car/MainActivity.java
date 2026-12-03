package air.com.gongfubb.wksz.car;

import android.app.Activity;
import android.content.ComponentName;
import android.content.ContentValues;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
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
import android.widget.Toast;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;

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
            ContentValues cv = new ContentValues();
            cv.put(MediaStore.Downloads.DISPLAY_NAME, name);
            cv.put(MediaStore.Downloads.MIME_TYPE, name.endsWith(".jar") ? "application/java-archive" : "text/x-shellscript");
            cv.put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/" + DIR);
            cv.put(MediaStore.Downloads.IS_PENDING, 1);
            Uri uri = getContentResolver().insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv);
            if (uri == null) throw new IllegalStateException("无法创建 " + name);
            OutputStream out = getContentResolver().openOutputStream(uri);
            try {
                copy(in, out);
            } finally {
                out.close();
            }
            cv.clear();
            cv.put(MediaStore.Downloads.IS_PENDING, 0);
            getContentResolver().update(uri, cv, null, null);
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

    private static void copy(InputStream in, OutputStream out) throws Exception {
        byte[] buf = new byte[8192];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        out.flush();
    }

    /** 进入系统自带的 ADB 开关页面。 */
    private void openAdb() {
        if (start("com.desaysv.engmode", "com.desaysv.engmode.activity.AdbActivity")) return;
        if (start("com.android.engmode", "com.android.engmode.activity.CustomAdbActivity")) return;
        if (start("com.android.engmode", "com.android.engmode.MainActivity")) return;
        status.setText("未找到调试页面，请手动进入工程模式");
    }

    /** 复制启动命令并进入系统命令页面。 */
    private void openCmd() {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm != null) cm.setPrimaryClip(ClipData.newPlainText("cmd", CMD));
        if (!start("com.android.engmode", "com.android.engmode.MainActivity")) {
            start("com.android.engmode", "com.android.engmode.ui.AssistantActivity");
        }
        status.setText("命令已复制，粘贴后回车：\n" + CMD);
    }

    private boolean start(String pkg, String cls) {
        try {
            Intent i = new Intent();
            i.setComponent(new ComponentName(pkg, cls));
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(i);
            return true;
        } catch (Throwable t) {
            return false;
        }
    }
}
