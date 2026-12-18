package local.crs.app;

import android.app.AlarmManager;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.os.Build;

import org.json.JSONArray;
import org.json.JSONObject;

import java.util.Collections;

/**
 * 매매 알림: 봇은 4시간봉 마감(KST 1·5·9·13·17·21시) 직후에만 움직이므로,
 * 그때(+2분)마다 깨어나 서버 알림함에서 새 알림을 가져와 폰 알림으로 띄운다.
 * 지문 없이 쓰는 '알림 전용 토큰'으로 알림함만 읽을 수 있다 (계좌·설정·봇 조작은 불가).
 */
public class AlarmReceiver extends BroadcastReceiver {
    static final String ACTION = "local.crs.app.CHECK";
    static final String CH_TRADE = "trade", CH_ERROR = "error";
    private static final long BAR_MS = 4 * 3600 * 1000L;

    @Override
    public void onReceive(Context ctx, Intent intent) {
        if (!ACTION.equals(intent.getAction())) return;
        PendingResult pr = goAsync();
        new Thread(() -> {
            try {
                check(ctx.getApplicationContext());
            } finally {
                pr.finish();
            }
        }).start();
    }

    static long nextBoundary() {
        return (System.currentTimeMillis() / BAR_MS + 1) * BAR_MS + 120_000L;
    }

    static void schedule(Context ctx, long at) {
        AlarmManager am = ctx.getSystemService(AlarmManager.class);
        Intent i = new Intent(ctx, AlarmReceiver.class).setAction(ACTION);
        PendingIntent pi = PendingIntent.getBroadcast(ctx, 1, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        if (Build.VERSION.SDK_INT < 31 || am.canScheduleExactAlarms()) am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        else am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pi);
        Net.prefs(ctx).edit().putLong("next_check", at).apply();
    }

    static void cancel(Context ctx) {
        AlarmManager am = ctx.getSystemService(AlarmManager.class);
        Intent i = new Intent(ctx, AlarmReceiver.class).setAction(ACTION);
        am.cancel(PendingIntent.getBroadcast(ctx, 1, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT));
    }

    /** 알림함 확인 → 새 알림 띄우기 → 다음 확인 예약. 실패하면 10분 뒤 다시 (같은 봉에서 최대 3번) */
    static void check(Context ctx) {
        SharedPreferences p = Net.prefs(ctx);
        String tok = p.getString("notify_token", null);
        if (tok == null) return;
        String since = p.getString("last_seen", "0");
        try {
            JSONObject r = Net.call("GET", "/api/notifications?since=" + since, null, Collections.singletonMap("X-Notify", tok));
            JSONArray items = r.getJSONArray("items");
            double last = Double.parseDouble(since);
            for (int i = items.length() - 1; i >= 0; i--) {   // 오래된 것부터
                JSONObject it = items.getJSONObject(i);
                post(ctx, it);
                last = Math.max(last, it.getDouble("t"));
            }
            p.edit().putString("last_seen", String.valueOf(last)).putInt("fails", 0).apply();
            schedule(ctx, (long) (r.getDouble("next_check") * 1000));
        } catch (Net.ApiError e) {
            if (e.status == 401 || e.status == 403) {   // 토큰 만료·접속 막힘: 다시 로그인해야 알림이 옴
                p.edit().remove("notify_token").apply();
                JSONObject it = new JSONObject();
                try {
                    it.put("t", System.currentTimeMillis() / 1000.0).put("level", "error")
                            .put("title", "알림이 멈췄습니다").put("text", "앱을 열어 지문으로 다시 로그인해 주세요.");
                } catch (Exception ignored) {
                }
                post(ctx, it);
            } else retry(ctx, p);
        } catch (Exception e) {
            retry(ctx, p);
        }
    }

    private static void retry(Context ctx, SharedPreferences p) {
        int f = p.getInt("fails", 0) + 1;
        p.edit().putInt("fails", f).apply();
        schedule(ctx, f <= 3 ? System.currentTimeMillis() + 10 * 60_000L : nextBoundary());
        if (f > 3) p.edit().putInt("fails", 0).apply();
    }

    static void channels(Context ctx) {
        NotificationManager nm = ctx.getSystemService(NotificationManager.class);
        NotificationChannel a = new NotificationChannel(CH_TRADE, "매매 알림", NotificationManager.IMPORTANCE_HIGH);
        a.setDescription("매수·매도·현금화 등 봇의 매매");
        NotificationChannel b = new NotificationChannel(CH_ERROR, "오류·경고", NotificationManager.IMPORTANCE_HIGH);
        b.setDescription("봇 멈춤·연결 실패 등 확인이 필요한 일");
        nm.createNotificationChannel(a);
        nm.createNotificationChannel(b);
    }

    static void post(Context ctx, JSONObject it) {
        channels(ctx);
        boolean err = "error".equals(it.optString("level"));
        Intent open = new Intent(ctx, MainActivity.class).putExtra("open", "alerts")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        PendingIntent pi = PendingIntent.getActivity(ctx, 2, open, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
        String text = it.optString("text");
        Notification n = new Notification.Builder(ctx, err ? CH_ERROR : CH_TRADE)
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle(it.optString("title", "CRS"))
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setWhen((long) (it.optDouble("t", 0) * 1000))
                .setShowWhen(true)
                .setAutoCancel(true)
                .setContentIntent(pi)
                .build();
        int id = (int) ((long) (it.optDouble("t", 0) * 1000) % Integer.MAX_VALUE);
        try {
            ctx.getSystemService(NotificationManager.class).notify(id, n);
        } catch (SecurityException ignored) {   // 알림 권한이 꺼져 있음
        }
    }
}
