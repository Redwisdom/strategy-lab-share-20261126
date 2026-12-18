package local.crs.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlarmManager;
import android.app.AlertDialog;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.content.pm.PackageManager;
import android.hardware.biometrics.BiometricManager;
import android.hardware.biometrics.BiometricPrompt;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.CancellationSignal;
import android.os.PowerManager;
import android.os.SystemClock;
import android.provider.Settings;
import android.security.keystore.KeyPermanentlyInvalidatedException;
import android.util.Base64;
import android.webkit.CookieManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.Signature;
import java.util.Collections;
import java.util.concurrent.Executor;

import javax.net.ssl.HttpsURLConnection;

/**
 * 앱 껍데기.
 *  - 가입·잠금 화면: 앱 안의 assets/index.html (전략·계좌 정보 없음)
 *  - 지문 확인 → 기기 키로 서명 → 서버 로그인 → 서버가 내주는 화면(https://도메인/app/)을 띄움
 *  - 화면(JS)은 window.CRS.call(id, 이름, 인자JSON) 으로 이 클래스에 일을 시키고 window.__crs(id, 결과JSON) 으로 답을 받음
 *  - 5분 넘게 다른 앱에 있다 돌아오면 다시 지문
 */
public class MainActivity extends Activity {
    private static final String LOCAL = "file:///android_asset/index.html";
    private static final String APP = Net.SERVER + "/app/";
    private static final long RELOCK_MS = 5 * 60_000L;
    private static final String ACT_INSTALLED = "local.crs.app.INSTALLED";

    private WebView web;
    private String token;           // 세션 (메모리에만)
    private long stoppedAt;
    private long backAt;   // 로그인 뒤 화면에서 뒤로가기를 처음 누른 때 (두 번 누르면 종료)
    private static final long BACK_EXIT_MS = 2500;
    private boolean openAlerts;
    private Executor main;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        main = getMainExecutor();
        AlarmReceiver.channels(this);
        openAlerts = "alerts".equals(getIntent().getStringExtra("open"));
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.page));
        setContentView(web);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setSupportZoom(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().removeAllCookies(null);
        web.addJavascriptInterface(new Bridge(), "CRS");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                String u = req.getUrl().toString();
                if (u.startsWith(LOCAL) || u.startsWith(APP)) return false;
                try {   // 그 밖의 링크(바이낸스 안내 등)는 폰 브라우저로
                    startActivity(new Intent(Intent.ACTION_VIEW, req.getUrl()));
                } catch (ActivityNotFoundException ignored) {
                }
                return true;
            }
        });
        web.loadUrl(LOCAL);
    }

    // ───────── 잠금 ─────────
    private boolean onServerPage() {
        String u = web.getUrl();
        return u != null && u.startsWith(APP);
    }

    private void lock(String why) {
        token = null;
        CookieManager.getInstance().removeAllCookies(null);
        web.loadUrl(LOCAL + "#" + why);
    }

    @Override
    protected void onStop() {
        stoppedAt = SystemClock.elapsedRealtime();
        super.onStop();
    }

    @Override
    protected void onStart() {
        super.onStart();
        if (stoppedAt > 0 && onServerPage() && SystemClock.elapsedRealtime() - stoppedAt > RELOCK_MS) lock("auto");
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        js("window.appResume && window.appResume()");
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (!onServerPage()) {   // 가입·로그인 화면은 예전처럼
            if (web.canGoBack()) web.goBack();
            else super.onBackPressed();
            return;
        }
        // 로그인 뒤 화면: 로그인 화면으로 돌아가지 않음. 열린 창이 있으면 그 창만 닫고, 아니면 두 번 눌러 종료
        web.evaluateJavascript("window.crsBack ? window.crsBack() : false", v -> {
            if ("true".equals(v)) return;
            long now = SystemClock.elapsedRealtime();
            if (backAt > 0 && now - backAt < BACK_EXIT_MS) {
                finish();
                return;
            }
            backAt = now;
            toast("한 번 더 누르면 앱이 종료됩니다");
        });
    }

    /** 갤럭시 '보안 위험 자동 차단'(Auto Blocker)이 켜져 있으면 앱 밖에서 받은 업데이트 설치가 막힘 */
    private void autoBlockerHelp() {
        new AlertDialog.Builder(this, android.R.style.Theme_DeviceDefault_Dialog_Alert)
                .setTitle("업데이트가 막혔습니다")
                .setMessage("갤럭시의 '보안 위험 자동 차단'이 켜져 있어 업데이트를 설치할 수 없습니다.\n\n"
                        + "설정 → 보안 및 개인정보 보호 → 보안 위험 자동 차단 → 끄기\n\n"
                        + "끈 다음 이 앱으로 돌아와 '지금 업데이트'를 다시 눌러 주세요. "
                        + "업데이트가 끝나면 다시 켜 두셔도 됩니다 (다음 업데이트 때 또 잠시 꺼야 합니다).")
                .setPositiveButton("설정 열기", (d, w) -> {
                    try { startActivity(new Intent(Settings.ACTION_SECURITY_SETTINGS)); }
                    catch (ActivityNotFoundException e) { startActivity(new Intent(Settings.ACTION_SETTINGS)); }
                })
                .setNegativeButton("닫기", null)
                .show();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (ACT_INSTALLED.equals(intent.getAction())) {
            int st = intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
            if (st == PackageInstaller.STATUS_PENDING_USER_ACTION) {
                Intent confirm = Build.VERSION.SDK_INT >= 33 ? intent.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class)
                        : intent.getParcelableExtra(Intent.EXTRA_INTENT);
                if (confirm != null) startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            } else if (st != PackageInstaller.STATUS_SUCCESS) {
                String msg = String.valueOf(intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE));
                if (msg.toLowerCase().contains("blocked")) autoBlockerHelp();
                else toast("업데이트 설치 실패: " + msg);
            }
            return;
        }
        if ("alerts".equals(intent.getStringExtra("open"))) {
            if (onServerPage()) js("window.showTab && window.showTab('alerts')");
            else openAlerts = true;
        }
    }

    @Override
    public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        js("window.appResume && window.appResume()");
    }

    // ───────── JS 연결 ─────────
    private void js(String code) {
        runOnUiThread(() -> web.evaluateJavascript(code, null));
    }

    private void toast(String msg) {
        js("window.crsToast && window.crsToast(" + JSONObject.quote(msg) + ")");
    }

    private void reply(String id, JSONObject r) {
        js("window.__crs && window.__crs(" + JSONObject.quote(id) + "," + r + ")");
    }

    private static JSONObject err(String msg, String code) {
        JSONObject j = new JSONObject();
        try {
            j.put("error", msg);
            if (code != null) j.put("code", code);
        } catch (Exception ignored) {
        }
        return j;
    }

    private static JSONObject ok() {
        JSONObject j = new JSONObject();
        try {
            j.put("ok", true);
        } catch (Exception ignored) {
        }
        return j;
    }

    private void bg(String id, Job job) {
        new Thread(() -> {
            try {
                reply(id, job.run());
            } catch (Net.ApiError e) {
                JSONObject j = err(e.getMessage(), null);
                try {
                    j.put("http", e.status);
                    if (e.body.has("status")) j.put("status", e.body.getString("status"));
                } catch (Exception ignored) {
                }
                reply(id, j);
            } catch (Exception e) {
                reply(id, err("연결 오류: " + e.getMessage(), "network"));
            }
        }).start();
    }

    interface Job {
        JSONObject run() throws Exception;
    }

    final class Bridge {
        @JavascriptInterface
        public void call(String id, String method, String args) {
            JSONObject a;
            try {
                a = args == null || args.isEmpty() ? new JSONObject() : new JSONObject(args);
            } catch (Exception e) {
                a = new JSONObject();
            }
            final JSONObject arg = a;
            switch (method) {
                case "state": bg(id, MainActivity.this::state); break;
                case "signup": bg(id, () -> signup(arg)); break;
                case "precheck": bg(id, () -> Net.call("POST", "/api/signup/precheck", pick(arg, "invite", "login_id", "password"), null)); break;
                case "requestInvite": bg(id, () -> Net.call("POST", "/api/invite/request", pick(arg, "name"), null)); break;
                case "passwordLogin": bg(id, () -> passwordLogin(arg)); break;
                case "login": login(id); break;
                case "reset": bg(id, MainActivity.this::reset); break;
                case "logout": bg(id, MainActivity.this::logout); break;
                case "lock": runOnUiThread(() -> lock("manual")); reply(id, ok()); break;
                case "confirm": runOnUiThread(() -> confirm(id, arg)); break;
                case "checkUpdate": bg(id, MainActivity.this::checkUpdate); break;
                case "installUpdate": bg(id, MainActivity.this::installUpdate); break;
                case "askNotify": runOnUiThread(() -> requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 7)); reply(id, ok()); break;
                case "askBattery": runOnUiThread(MainActivity.this::askBattery); reply(id, ok()); break;
                case "askAlarm": runOnUiThread(() -> startActivity(new Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:" + getPackageName())))); reply(id, ok()); break;
                case "notifySettings": runOnUiThread(() -> startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()))); reply(id, ok()); break;
                case "testNotify": bg(id, MainActivity.this::testNotify); break;
                case "checkNow": bg(id, () -> { AlarmReceiver.check(getApplicationContext()); return ok(); }); break;
                default: reply(id, err("알 수 없는 동작: " + method, null));
            }
        }
    }

    // ───────── 상태·가입 ─────────
    private JSONObject state() throws Exception {
        SharedPreferences p = Net.prefs(this);
        PackageInfo pi = getPackageManager().getPackageInfo(getPackageName(), 0);
        int bio = getSystemService(BiometricManager.class).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG);
        JSONObject j = new JSONObject();
        j.put("registered", DeviceKey.exists() && p.getString("device_id", null) != null);
        j.put("status", p.getString("status", ""));
        j.put("nickname", p.getString("nickname", ""));
        j.put("version", pi.versionName);
        j.put("version_code", pi.getLongVersionCode());
        j.put("biometric", bio == BiometricManager.BIOMETRIC_SUCCESS ? "ok"
                : bio == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED ? "none_enrolled" : "unavailable");
        j.put("notify_perm", getSystemService(NotificationManager.class).areNotificationsEnabled());
        j.put("battery_ok", getSystemService(PowerManager.class).isIgnoringBatteryOptimizations(getPackageName()));
        j.put("exact_alarm", Build.VERSION.SDK_INT < 31 || getSystemService(AlarmManager.class).canScheduleExactAlarms());
        j.put("notify_token", p.getString("notify_token", null) != null);
        j.put("next_check", p.getLong("next_check", 0));
        j.put("server_ip", Net.SERVER_IP);
        j.put("device", Build.MANUFACTURER + " " + Build.MODEL);
        return j;
    }

    private static JSONObject pick(JSONObject a, String... keys) throws Exception {
        JSONObject j = new JSONObject();
        for (String k : keys) j.put(k, k.equals("password") ? a.optString(k) : a.optString(k).trim());
        return j;
    }

    /** 아이디·비밀번호로 이 폰을 등록 (새 폰·지문이 바뀐 폰) → 관리자 승인 뒤 지문 로그인 */
    private JSONObject passwordLogin(JSONObject a) throws Exception {
        int bio = getSystemService(BiometricManager.class).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG);
        if (bio != BiometricManager.BIOMETRIC_SUCCESS)
            return err("폰에 지문을 먼저 등록해 주세요 (설정 → 생체 인식 및 보안 → 지문)", "no_biometric");
        JSONObject body = pick(a, "login_id", "password");
        body.put("device_pubkey", DeviceKey.create());
        body.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
        try {
            JSONObject r = Net.call("POST", "/api/login/password", body, null);
            Net.prefs(this).edit().putString("device_id", r.getString("device_id")).putString("status", "pending")
                    .putString("nickname", r.optString("nickname")).apply();
            return r;
        } catch (Exception e) {
            DeviceKey.delete();
            throw e;
        }
    }

    private JSONObject signup(JSONObject a) throws Exception {
        int bio = getSystemService(BiometricManager.class).canAuthenticate(BiometricManager.Authenticators.BIOMETRIC_STRONG);
        if (bio != BiometricManager.BIOMETRIC_SUCCESS)
            return err("폰에 지문을 먼저 등록해 주세요 (설정 → 생체 인식 및 보안 → 지문)", "no_biometric");
        String pub = DeviceKey.create();
        JSONObject body = new JSONObject();
        for (String k : new String[]{"invite", "login_id", "nickname", "env", "api_key", "api_secret"}) body.put(k, a.optString(k).trim());
        body.put("password", a.optString("password"));
        body.put("device_pubkey", pub);
        body.put("device_name", Build.MANUFACTURER + " " + Build.MODEL);
        try {
            JSONObject r = Net.call("POST", "/api/signup", body, null);
            Net.prefs(this).edit().putString("device_id", r.getString("device_id")).putString("status", "pending")
                    .putString("nickname", body.getString("nickname")).apply();
            return r;
        } catch (Exception e) {
            DeviceKey.delete();   // 가입 실패: 만든 키는 버림
            throw e;
        }
    }

    private JSONObject reset() {
        DeviceKey.delete();
        AlarmReceiver.cancel(this);
        Net.prefs(this).edit().clear().apply();
        token = null;
        CookieManager.getInstance().removeAllCookies(null);
        return ok();
    }

    private JSONObject logout() {
        String t = token;
        if (t != null) {
            try {
                Net.call("POST", "/api/logout", new JSONObject(), Collections.singletonMap("Authorization", "Bearer " + t));
            } catch (Exception ignored) {
            }
        }
        runOnUiThread(() -> lock("manual"));
        return ok();
    }

    // ───────── 지문 로그인 ─────────
    private void login(String id) {
        String dev = Net.prefs(this).getString("device_id", null);
        if (dev == null || !DeviceKey.exists()) {
            reply(id, err("이 폰은 아직 가입하지 않았습니다", "not_registered"));
            return;
        }
        new Thread(() -> {
            JSONObject ch;
            try {
                ch = Net.call("POST", "/api/login/challenge", new JSONObject().put("device_id", dev), null);
            } catch (Exception e) {
                reply(id, err("서버에 연결하지 못했습니다: " + e.getMessage(), "network"));
                return;
            }
            runOnUiThread(() -> prompt(id, dev, ch));
        }).start();
    }

    private void prompt(String id, String dev, JSONObject ch) {
        Signature sig;
        try {
            sig = DeviceKey.signer();
        } catch (KeyPermanentlyInvalidatedException e) {
            reply(id, err("폰의 지문이 바뀌어 이 기기 등록을 쓸 수 없습니다. 등록을 지우고 새 초대 코드로 다시 가입해 주세요.", "key_invalid"));
            return;
        } catch (Exception e) {
            reply(id, err("기기 키 오류: " + e.getMessage(), "key_error"));
            return;
        }
        BiometricPrompt bp = new BiometricPrompt.Builder(this)
                .setTitle("CRS 로그인")
                .setSubtitle("지문으로 본인 확인")
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                .setNegativeButton("취소", main, (d, w) -> reply(id, err("취소했습니다", "cancel")))
                .build();
        bp.authenticate(new BiometricPrompt.CryptoObject(sig), new CancellationSignal(), main, new BiometricPrompt.AuthenticationCallback() {
            @Override
            public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult r) {
                Signature s = r.getCryptoObject().getSignature();
                bg(id, () -> finishLogin(dev, ch, s));
            }

            @Override
            public void onAuthenticationError(int code, CharSequence msg) {
                if (code == BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED || code == BiometricPrompt.BIOMETRIC_ERROR_CANCELED) {
                    reply(id, err("취소했습니다", "cancel"));
                } else {
                    reply(id, err(String.valueOf(msg), "biometric"));
                }
            }
        });
    }

    /** 중요한 동작(일시정지·정리하고 끄기) 전 지문 재확인: 서버가 준 값을 이 기기 키로 서명해 돌려줌.
     *  '비밀번호로'를 누르면 code=use_password → 화면이 비밀번호 칸을 띄움 */
    private void confirm(String id, JSONObject arg) {
        String message = arg.optString("message", "");
        if (message.isEmpty() || !DeviceKey.exists()) {
            reply(id, err("지문을 쓸 수 없습니다", "use_password"));
            return;
        }
        Signature sig;
        try {
            sig = DeviceKey.signer();
        } catch (Exception e) {
            reply(id, err("지문을 쓸 수 없습니다", "use_password"));
            return;
        }
        BiometricPrompt bp = new BiometricPrompt.Builder(this)
                .setTitle(arg.optString("title", "본인 확인"))
                .setSubtitle(arg.optString("subtitle", "지문으로 한 번 더 확인"))
                .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                .setNegativeButton("비밀번호로", main, (d, w) -> reply(id, err("비밀번호로 확인", "use_password")))
                .build();
        bp.authenticate(new BiometricPrompt.CryptoObject(sig), new CancellationSignal(), main, new BiometricPrompt.AuthenticationCallback() {
            @Override
            public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult r) {
                bg(id, () -> {
                    Signature s = r.getCryptoObject().getSignature();
                    s.update(message.getBytes(StandardCharsets.UTF_8));
                    return new JSONObject().put("signature", Base64.encodeToString(s.sign(), Base64.NO_WRAP));
                });
            }

            @Override
            public void onAuthenticationError(int code, CharSequence msg) {
                if (code == BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED || code == BiometricPrompt.BIOMETRIC_ERROR_CANCELED) {
                    reply(id, err("취소했습니다", "cancel"));
                } else {
                    reply(id, err(String.valueOf(msg), "use_password"));
                }
            }
        });
    }

    private JSONObject finishLogin(String dev, JSONObject ch, Signature s) throws Exception {
        s.update(ch.getString("message").getBytes(StandardCharsets.UTF_8));
        String sig = Base64.encodeToString(s.sign(), Base64.NO_WRAP);
        JSONObject body = new JSONObject().put("device_id", dev).put("nonce", ch.getString("nonce")).put("signature", sig);
        SharedPreferences p = Net.prefs(this);
        JSONObject r;
        try {
            r = Net.call("POST", "/api/login", body, null);
        } catch (Net.ApiError e) {
            String st = e.body.optString("status", "");
            if (!st.isEmpty()) p.edit().putString("status", st).apply();
            throw e;
        }
        token = r.getString("token");
        SharedPreferences.Editor ed = p.edit().putString("status", "active").putString("nickname", r.optString("nickname"))
                .putString("notify_token", r.getString("notify_token"));
        if (!p.contains("last_seen")) ed.putString("last_seen", String.valueOf(r.getDouble("server_time")));
        ed.apply();
        String t = token;
        boolean alerts = openAlerts;
        openAlerts = false;
        runOnUiThread(() -> {
            CookieManager cm = CookieManager.getInstance();
            cm.setCookie(Net.SERVER, "crs_s=" + t + "; Path=/; Secure; HttpOnly; SameSite=Strict");
            cm.flush();
            web.loadUrl(APP + (alerts ? "#alerts" : ""));
        });
        AlarmReceiver.check(getApplicationContext());   // 그동안 쌓인 알림 + 다음 확인 예약
        return ok();
    }

    // ───────── 알림·배터리 ─────────
    private void askBattery() {
        try {
            startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName())));
        } catch (ActivityNotFoundException e) {
            startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS));
        }
    }

    private JSONObject testNotify() throws Exception {
        JSONObject it = new JSONObject().put("t", System.currentTimeMillis() / 1000.0).put("level", "info")
                .put("title", "🔔 알림 시험").put("text", "이렇게 매매 알림이 옵니다.");
        AlarmReceiver.post(this, it);
        return ok();
    }

    // ───────── 앱 업데이트 (APK 파일 없이 서버에서 받아 설치) ─────────
    private JSONObject latest() throws Exception {
        if (token == null) throw new Exception("로그인이 필요합니다");
        return Net.call("GET", "/api/app/latest", null, Collections.singletonMap("Authorization", "Bearer " + token));
    }

    private JSONObject checkUpdate() throws Exception {
        JSONObject l = latest();
        long cur = getPackageManager().getPackageInfo(getPackageName(), 0).getLongVersionCode();
        l.put("current_code", cur);
        l.put("available", l.optLong("version_code", 0) > cur);
        return l;
    }

    private JSONObject installUpdate() throws Exception {
        if (!getPackageManager().canRequestPackageInstalls()) {
            runOnUiThread(() -> startActivity(new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + getPackageName()))));
            return err("'이 출처 허용'을 켠 뒤 다시 눌러 주세요", "need_permission");
        }
        JSONObject l = checkUpdate();
        if (!l.optBoolean("available")) return err("이미 최신 버전입니다", "latest");
        File f = new File(getCacheDir(), "update.apk");
        HttpsURLConnection c = (HttpsURLConnection) new URL(Net.SERVER + "/api/app/apk").openConnection();
        c.setRequestProperty("Authorization", "Bearer " + token);
        c.setConnectTimeout(10000);
        c.setReadTimeout(60000);
        if (c.getResponseCode() != 200) throw new Exception("내려받기 실패 (HTTP " + c.getResponseCode() + ")");
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = c.getInputStream(); OutputStream out = new FileOutputStream(f)) {
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) {
                out.write(buf, 0, n);
                md.update(buf, 0, n);
            }
        }
        StringBuilder hex = new StringBuilder();
        for (byte x : md.digest()) hex.append(String.format("%02x", x));
        if (!hex.toString().equals(l.optString("sha256"))) {
            f.delete();
            throw new Exception("내려받은 파일이 손상되었습니다. 다시 시도해 주세요");
        }
        PackageInstaller pi = getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams sp = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        sp.setAppPackageName(getPackageName());
        if (Build.VERSION.SDK_INT >= 31) sp.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        int sid = pi.createSession(sp);
        try (PackageInstaller.Session s = pi.openSession(sid)) {
            try (OutputStream out = s.openWrite("app.apk", 0, f.length()); InputStream in = new java.io.FileInputStream(f)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
                s.fsync(out);
            }
            Intent done = new Intent(this, MainActivity.class).setAction(ACT_INSTALLED);
            PendingIntent cb = PendingIntent.getActivity(this, 3, done, PendingIntent.FLAG_MUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
            s.commit(cb.getIntentSender());
        }
        f.delete();
        return ok();
    }
}
