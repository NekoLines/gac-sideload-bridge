import java.io.*;
import java.net.*;
import java.security.cert.CertificateFactory;
import java.security.cert.X509Certificate;
import java.util.*;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

/**
 * EngBridge —— 车机侧安装代理。
 *
 * 只做三件事：
 *   ping                     -> pong uid=<uid>
 *   install <apk> [pkg]      -> 以商店身份安装，并尝试登记防火墙白名单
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
        if (line.startsWith("install ")) {
            String[] a = line.substring(8).trim().split("\\s+");
            if (a.length < 1) return "FAIL - 参数缺失";
            return install(a[0], a.length > 1 ? a[1] : null);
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

    private static String install(String path, String pkg) {
        File f = new File(path);
        if (!f.isAbsolute() || !path.toLowerCase(Locale.US).endsWith(".apk") || !f.isFile()) {
            return "FAIL - 路径无效";
        }
        // 1) 关掉本机加签名校验，使任意 APK 可安装
        exec("/system/bin/setprop", "persist.sys.verify_apk", "0");
        // 2) 以商店身份安装
        String[] res = exec("/system/bin/pm", "install", "-i", INSTALLER, "-r", path);
        String first = res[1].isEmpty() ? res[2] : res[1];
        if (res[0].equals("0")) {
            String allow = "";
            if (pkg != null && pkg.length() > 0) allow = " allow=" + whitelist(pkg, path);
            return "OK 0 " + first + allow;
        }
        return "FAIL " + res[0] + " " + first;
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

    /** 执行命令，返回 {exitCode, 第一行, 全部输出} */
    private static String[] exec(String... cmd) {
        StringBuilder sb = new StringBuilder();
        String code = "?";
        try {
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.redirectErrorStream(true);
            Process p = pb.start();
            BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream(), "UTF-8"));
            String l;
            while ((l = r.readLine()) != null) {
                sb.append(l).append('\n');
            }
            r.close();
            code = String.valueOf(p.waitFor());
        } catch (Throwable t) {
            sb.append("exec error: ").append(t);
        }
        String all = sb.toString().trim();
        String first = all.contains("\n") ? all.substring(0, all.indexOf('\n')) : all;
        return new String[]{code, first, all};
    }
}
