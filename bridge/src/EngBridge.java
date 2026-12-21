import java.io.*;
import java.net.*;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.*;
import java.util.concurrent.TimeUnit;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * EngBridge —— 车机侧安装代理。
 *
 * 只做四件事：
 *   ping                     -> pong uid=<uid>
 *   install <apk> [pkg]      -> 以商店身份安装，并尝试登记防火墙白名单
 *   amstart <pkg>/<cls>...   -> 以 uid=1000 身份 am start -n（工程模式页面兜底）
 *   quit                     -> 退出
 *
 * 由工程模式 CMD（uid=1000）启动：
 *   app_process -Djava.class.path=/sdcard/Download/gac_eng/bridge.jar /system/bin EngBridge 18080
 */
public final class EngBridge {

    private static final String INSTALLER = "cn.gaei.appstore";
    private static final String AUTH_LIST = "/data/system/auth_package.list";

    public static void main(String[] args) throws Exception {
        int port = 18080;
        if (args.length > 0) {
            try { port = Integer.parseInt(args[0]); } catch (NumberFormatException ignored) { }
        }
        ServerSocket server = new ServerSocket(port, 8, InetAddress.getByName("127.0.0.1"));
        System.out.println("listening 127.0.0.1:" + port);
        while (true) {
            Socket s = server.accept();
            try {
                handle(s);
            } catch (Throwable t) {
                // 单个连接出错不影响服务
                System.out.println("conn error: " + t);
            } finally {
                try { s.close(); } catch (IOException ignored) { }
            }
        }
    }

    private static void handle(Socket s) throws IOException {
        s.setSoTimeout(30000);   // 防本地进程连上不发数据把单线程 accept 卡死
        BufferedReader in = new BufferedReader(new InputStreamReader(s.getInputStream(), "UTF-8"));
        Writer out = new OutputStreamWriter(s.getOutputStream(), "UTF-8");
        String line;
        while ((line = in.readLine()) != null) {
            String reply = dispatch(line.trim());
            out.write(reply);
            out.write('\n');
            out.flush();
            if (reply.startsWith("bye")) break;
        }
    }

    private static String dispatch(String line) {
        if (line.equals("ping")) return "pong uid=" + uid();
        if (line.equals("quit")) {
            new Thread(new Runnable() {
                public void run() { try { Thread.sleep(200); } catch (InterruptedException ignored) { } System.exit(0); }
            }).start();
            return "bye";
        }
        if (line.startsWith("amstart ")) {
            String[] a = line.substring(8).trim().split("\\s+");
            if (a.length > 8) return "FAIL - 组件过多";
            return amStart(a);
        }
        if (line.startsWith("install ")) {
            String rest = line.substring(8).trim();
            if (rest.isEmpty()) return "FAIL - 参数缺失";
            String path;
            String pkg = null;
            if (rest.startsWith("\"")) {
                // 带引号："<路径>" [包名]
                int q = rest.indexOf('"', 1);
                if (q < 0) return "FAIL - 参数缺失";
                path = rest.substring(1, q);
                String tail = rest.substring(q + 1).trim();
                if (!tail.isEmpty()) pkg = tail.split("\\s+")[0];
            } else {
                // 不带引号：文件名可能含空格，取到第一个以 .apk 结尾的 token 作为路径结尾
                String[] a = rest.split("\\s+");
                int end = -1;
                for (int i = 0; i < a.length; i++) {
                    if (a[i].toLowerCase(Locale.US).endsWith(".apk")) { end = i; break; }
                }
                if (end < 0) {
                    path = a[0];
                    if (a.length > 1) pkg = a[1];
                } else {
                    StringBuilder sb = new StringBuilder();
                    for (int i = 0; i <= end; i++) {
                        if (i > 0) sb.append(' ');
                        sb.append(a[i]);
                    }
                    path = sb.toString();
                    if (end + 1 < a.length) pkg = a[end + 1];
                }
            }
            return install(path, pkg);
        }
        return "FAIL - 未知命令";
    }

    /** 当前进程 uid，从 /proc/self/status 读取，避免依赖 shell。 */
    private static String uid() {
        BufferedReader r = null;
        try {
            r = new BufferedReader(new FileReader("/proc/self/status"));
            String l;
            while ((l = r.readLine()) != null) {
                if (l.startsWith("Uid:")) {
                    String[] p = l.replace("Uid:", "").trim().split("\\s+");
                    if (p.length > 0) return p[0];
                }
            }
        } catch (IOException ignored) {
        } finally {
            if (r != null) try { r.close(); } catch (IOException ignored) { }
        }
        return "?";
    }

    /**
     * 以当前 uid（工程模式 CMD 的 uid=1000）逐个尝试 am start -n，返回第一个成功者。
     * 注意：am 对「类不存在 / 权限拒绝 / 未解析」也只 return 0（AOSP
     * ActivityManagerShellCommand.runStartActivity），所以必须同时看输出里有没有 Error。
     */
    private static String amStart(String[] components) {
        StringBuilder fail = new StringBuilder();
        for (String c : components) {
            if (c.isEmpty()) continue;
            if (!c.matches("[A-Za-z0-9_.]+/[A-Za-z0-9_.$]+")) { fail.append(c).append("=格式无效 "); continue; }
            String[] res = exec("/system/bin/am", "start", "-n", c);
            String all = res[2];
            boolean ok = "0".equals(res[0]) && !all.contains("timeout")
                    && !all.contains("Error") && !all.contains("Permission Denial");
            if (ok) return "OK 0 " + c;
            fail.append(c).append('=').append(res[0]).append(':').append(res[1]).append(' ');
        }
        return "FAIL " + fail.toString().trim();
    }

    private static String install(String path, String pkg) {
        File f = new File(path);
        if (!f.isAbsolute() || !path.toLowerCase(Locale.US).endsWith(".apk") || !f.isFile()) {
            return "FAIL - 路径无效";
        }
        // 1) 关掉本机加签名校验，使任意 APK 可安装
        exec("/system/bin/setprop", "persist.sys.verify_apk", "0");
        // 2) 以商店身份安装
        String[] res = exec("/system/bin/pm", "install", "-i", INSTALLER, "-r", path);
        String out = res[2];
        // system_server 读不了 /sdcard（fuse）时会报 avc denied：拷到它能读的目录再装
        if (!res[0].equals("0") && (out.contains("avc") || out.contains("denied"))) {
            String staged = stage(f);
            if (staged != null) {
                res = exec("/system/bin/pm", "install", "-i", INSTALLER, "-r", staged);
                out = res[2];
                new File(staged).delete();
            }
        }
        String first = res[1].isEmpty() ? out : res[1];
        if (res[0].equals("0")) {
            String allow = "";
            if (pkg != null && pkg.length() > 0) allow = " allow=" + whitelist(pkg, path);
            return "OK 0 " + first + allow;
        }
        return "FAIL " + res[0] + " " + first;
    }

    /**
     * pm install 给的路径是 system_server 去打开的；SELinux 不许它读 /sdcard(fuse)。
     * 按候选目录顺序把 APK 拷过去（同属 uid=1000 的可读目录），返回可用的绝对路径。
     */
    private static String stage(File src) {
        String[] dirs = {
            "/data/data/com.android.engmode/cache",
            "/data/local/tmp",
        };
        byte[] buf = new byte[8192];
        for (String dir : dirs) {
            File d = new File(dir);
            if (!d.isDirectory()) continue;
            File dst = new File(d, "gz_" + src.getName());
            InputStream in = null;
            OutputStream os = null;
            try {
                in = new FileInputStream(src);
                os = new FileOutputStream(dst);
                int n;
                while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
                os.flush();
                os.close();
                os = null;
                in.close();
                in = null;
                if (dst.length() == src.length()) return dst.getAbsolutePath();
            } catch (IOException ignored) {
            } finally {
                if (os != null) try { os.close(); } catch (IOException ignored) { }
                if (in != null) try { in.close(); } catch (IOException ignored) { }
            }
        }
        return null;
    }

    /**
     * 按原厂格式把包登记进防火墙白名单：/data/system/auth_package.list
     * 行格式：包名:BASE64(签名证书 DER)
     * 写不进去只汇报状态，不视为安装失败。
     */
    private static String whitelist(String pkg, String apkPath) {
        try {
            if (containsPkg(pkg)) return "exists";
            String cert = certBase64(apkPath);
            if (cert == null) return "no-cert";
            FileWriter w = new FileWriter(AUTH_LIST, true);
            try {
                w.write(pkg + ":" + cert + "\n");
            } finally {
                w.close();
            }
            return "written";
        } catch (Throwable t) {
            return "denied";
        }
    }

    private static boolean containsPkg(String pkg) {
        BufferedReader r = null;
        try {
            r = new BufferedReader(new FileReader(AUTH_LIST));
            String l;
            while ((l = r.readLine()) != null) {
                if (l.startsWith(pkg + ":")) return true;
            }
        } catch (IOException ignored) {
        } finally {
            if (r != null) try { r.close(); } catch (IOException ignored) { }
        }
        return false;
    }

    /** 从 APK 的 v1 签名（META-INF/*.RSA|DSA|EC）里取出签名证书。 */
    private static String certBase64(String apkPath) {
        ZipFile zip = null;
        InputStream is = null;
        try {
            zip = new ZipFile(apkPath);
            Enumeration<? extends ZipEntry> en = zip.entries();
            while (en.hasMoreElements()) {
                ZipEntry e = en.nextElement();
                String n = e.getName().toUpperCase(Locale.US);
                if (n.startsWith("META-INF/") && (n.endsWith(".RSA") || n.endsWith(".DSA") || n.endsWith(".EC"))) {
                    is = zip.getInputStream(e);
                    CertificateFactory cf = CertificateFactory.getInstance("X.509");
                    Collection<? extends java.security.cert.Certificate> certs = cf.generateCertificates(is);
                    if (!certs.isEmpty()) {
                        java.security.cert.Certificate c = certs.iterator().next();
                        return Base64.getEncoder().encodeToString(c.getEncoded());
                    }
                }
            }
        } catch (Throwable ignored) {
        } finally {
            if (is != null) try { is.close(); } catch (IOException ignored) { }
            if (zip != null) try { zip.close(); } catch (IOException ignored) { }
        }
        return null;
    }

    /** 执行命令，返回 {exitCode, 第一行, 全部输出}；10s 超时强制杀掉，避免卡死单线程服务。 */
    private static String[] exec(final String... cmd) {
        final StringBuilder sb = new StringBuilder();
        String code = "?";
        Process p = null;
        try {
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            p = pb.start();
            final InputStream is = p.getInputStream();
            Thread drain = new Thread(new Runnable() {
                public void run() {
                    BufferedReader r = null;
                    try {
                        r = new BufferedReader(new InputStreamReader(is, "UTF-8"));
                        String l;
                        while ((l = r.readLine()) != null) sb.append(l).append('\n');
                    } catch (IOException ignored) {
                    } finally {
                        if (r != null) try { r.close(); } catch (IOException ignored) { }
                    }
                }
            });
            drain.setDaemon(true);
            drain.start();
            if (p.waitFor(10, TimeUnit.SECONDS)) {
                code = String.valueOf(p.exitValue());
            } else {
                p.destroyForcibly();
                code = "timeout";
                sb.append("timeout");
            }
            drain.join(1000);
        } catch (Throwable t) {
            sb.append("exec error: ").append(t);
        }
        String all = sb.toString().trim();
        String first = all.contains("\n") ? all.substring(0, all.indexOf('\n')) : all;
        return new String[]{code, first, all};
    }
}
