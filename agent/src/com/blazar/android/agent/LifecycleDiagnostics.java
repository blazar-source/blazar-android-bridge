package com.blazar.android.agent;

import android.content.Context;
import android.content.Intent;
import android.util.Log;

/** Two bounded local lifecycle records; never store user data, URLs, arguments or exception messages. */
final class LifecycleDiagnostics {
    private static final String TAG="BlazarLifecycle";
    private LifecycleDiagnostics(){}
    private static void record(Context ctx,String key,String value){
        Log.i(TAG,key+" "+value);
        ctx.getSharedPreferences("lifecycle_diagnostics",Context.MODE_PRIVATE)
            .edit().putString(key,value).apply();
    }
    static void event(Context ctx,String event){record(ctx,"service",event);}
    static String summary(Context ctx){
        android.content.SharedPreferences prefs=ctx.getSharedPreferences("lifecycle_diagnostics",Context.MODE_PRIVATE);
        return "Resume: "+prefs.getString("resume","not observed")+" | Service: "+prefs.getString("service","not observed");
    }
    static void resume(Context ctx,String source){
        String reason=new AgentRunSettings(ctx).resumeReason();
        if(!"ready".equals(reason)){record(ctx,"resume",source+" "+reason);return;}
        try{
            Intent i=new Intent(ctx,AgentService.class).setAction("resume");
            if(AgentService.running)ctx.startService(i);
            else ctx.startForegroundService(i);
            record(ctx,"resume",source+" requested");
        }catch(RuntimeException e){
            record(ctx,"resume",source+" rejected "+e.getClass().getSimpleName());
        }
    }
    static void controlError(String op,String code,Exception e){
        Log.w("BlazarControl",op+" "+code+" "+e.getClass().getSimpleName());
    }
    static void transportError(String channel,Exception e,int delay){
        Log.w("BlazarNetwork",channel+" "+e.getClass().getSimpleName()+" retry_s="+delay);
    }
    static final class ScreenLocked extends SecurityException {}
    static final class NoActiveWindow extends IllegalStateException {}
}
