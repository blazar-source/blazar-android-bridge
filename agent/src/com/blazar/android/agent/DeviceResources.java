package com.blazar.android.agent;

import android.app.ActivityManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.SystemClock;
import org.json.JSONObject;

/** Standard Android APIs only; no Shizuku or new permission. Null means unavailable. */
final class DeviceResources {
    private static Object bounded(long v,long lo,long hi){
        return v>=lo&&v<=hi?v:JSONObject.NULL;
    }
    static JSONObject collect(Context ctx)throws Exception{
        ActivityManager.MemoryInfo m=new ActivityManager.MemoryInfo();
        ctx.getSystemService(ActivityManager.class).getMemoryInfo(m);
        if(m.totalMem<=0||m.availMem<0||m.availMem>m.totalMem)
            throw new IllegalStateException("Memory unavailable");
        BatteryManager bm=ctx.getSystemService(BatteryManager.class);
        Intent b=ctx.registerReceiver(null,new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        JSONObject d=new JSONObject().put("memory_total_bytes",m.totalMem)
            .put("memory_available_bytes",m.availMem)
            .put("memory_low_threshold_bytes",m.threshold)
            .put("low_memory",m.lowMemory)
            .put("logical_processors_available",Runtime.getRuntime().availableProcessors())
            .put("uptime_seconds",SystemClock.elapsedRealtime()/1000L)
            .put("battery_percent",bounded(bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY),0,100))
            .put("battery_temperature_deci_c",bounded(b==null?Integer.MIN_VALUE:b.getIntExtra(BatteryManager.EXTRA_TEMPERATURE,Integer.MIN_VALUE),-1000,2000))
            .put("battery_voltage_mv",bounded(b==null?Integer.MIN_VALUE:b.getIntExtra(BatteryManager.EXTRA_VOLTAGE,Integer.MIN_VALUE),1,30000))
            .put("battery_current_now_ua",bounded(bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CURRENT_NOW),-20000000,20000000))
            .put("charging",bm.isCharging());
        return new JSONObject().put("action","device_resources").put("package","").put("backend","native").put("details",d);
    }
}
