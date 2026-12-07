package com.blazar.android.agent;

import android.content.Context;
import android.os.BatteryManager;
import android.os.Build;
import android.os.SystemClock;
import org.json.JSONObject;

/** P7d typed diagnostic payload; invoked only for explicit live_diagnostics. */
public final class LiveDiagnostics {
    private LiveDiagnostics(){}
    public static JSONObject collect(Context context)throws Exception{
        BatteryManager bm=(BatteryManager)context.getSystemService(Context.BATTERY_SERVICE);
        int battery=bm==null?-1:bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
        if(battery<0||battery>100)battery=-1;
        return new JSONObject().put("battery_percent",battery)
            .put("android_release",Build.VERSION.RELEASE)
            .put("model",Build.MODEL)
            .put("uptime_seconds",SystemClock.elapsedRealtime()/1000L);
    }
}
