package com.blazar.android.agent;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** Resume only after normal boot/unlock or own APK update, if explicitly opted in. */
public final class AgentBootReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context context, Intent intent){
        String action=intent.getAction();
        if(!Intent.ACTION_BOOT_COMPLETED.equals(action)&&!Intent.ACTION_MY_PACKAGE_REPLACED.equals(action))return;
        LifecycleDiagnostics.resume(context,Intent.ACTION_BOOT_COMPLETED.equals(action)?"boot":"package_replaced");
    }
}
