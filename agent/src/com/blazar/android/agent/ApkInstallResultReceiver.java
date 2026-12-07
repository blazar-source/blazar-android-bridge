package com.blazar.android.agent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
public final class ApkInstallResultReceiver extends BroadcastReceiver {
    @Override public void onReceive(Context c,Intent i){ApkInstallBridge.receive(c,i);}
}
