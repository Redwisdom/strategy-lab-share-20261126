package local.crs.app;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** 폰을 다시 켜거나 앱이 업데이트되면 알림 확인 예약을 다시 건다 */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context ctx, Intent intent) {
        String a = intent.getAction();
        if (!Intent.ACTION_BOOT_COMPLETED.equals(a) && !Intent.ACTION_MY_PACKAGE_REPLACED.equals(a)) return;
        if (Net.prefs(ctx).getString("notify_token", null) != null) AlarmReceiver.schedule(ctx, AlarmReceiver.nextBoundary());
    }
}
