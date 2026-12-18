package local.crs.app;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Map;

import javax.net.ssl.HttpsURLConnection;

/** 서버 주소·저장값·HTTP 요청 (앱 안에는 서버 주소 말고는 아무 설정도 없음) */
final class Net {
    static final String SERVER = "https://YOUR_DOMAIN.duckdns.org";
    static final String HOST = "YOUR_DOMAIN.duckdns.org";
    static final String SERVER_IP = "YOUR_SERVER_IP";   // 바이낸스 API 키 IP 제한에 넣을 주소 (가입 안내에 보여 줌)

    private Net() {}

    static SharedPreferences prefs(Context c) {
        return c.getSharedPreferences("crs", Context.MODE_PRIVATE);
    }

    static final class ApiError extends Exception {
        final int status;
        final JSONObject body;

        ApiError(int status, JSONObject body) {
            super(body.optString("error", "HTTP " + status));
            this.status = status;
            this.body = body;
        }
    }

    static JSONObject call(String method, String path, JSONObject body, Map<String, String> headers) throws IOException, ApiError {
        HttpsURLConnection c = (HttpsURLConnection) new URL(SERVER + path).openConnection();
        c.setConnectTimeout(10000);
        c.setReadTimeout(30000);
        c.setRequestMethod(method);
        c.setRequestProperty("X-CRS", "1");
        c.setRequestProperty("Accept", "application/json");
        if (headers != null) for (Map.Entry<String, String> e : headers.entrySet()) c.setRequestProperty(e.getKey(), e.getValue());
        if (body != null) {
            byte[] b = body.toString().getBytes(StandardCharsets.UTF_8);
            c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            c.setFixedLengthStreamingMode(b.length);
            try (OutputStream o = c.getOutputStream()) {
                o.write(b);
            }
        }
        int st = c.getResponseCode();
        InputStream in = st >= 400 ? c.getErrorStream() : c.getInputStream();
        String text = in == null ? "" : new String(readAll(in), StandardCharsets.UTF_8);
        c.disconnect();
        JSONObject j;
        try {
            j = text.isEmpty() ? new JSONObject() : new JSONObject(text);
        } catch (Exception e) {
            j = new JSONObject();
        }
        if (st >= 400) throw new ApiError(st, j);
        return j;
    }

    static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[65536];
        int n;
        while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        in.close();
        return out.toByteArray();
    }
}
