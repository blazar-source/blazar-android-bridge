package com.blazar.android.agent;

import android.content.Context;
import android.content.pm.PackageManager;
import org.json.JSONObject;
import rikka.shizuku.Shizuku;

/** Optional official SDK. No automatic elevation or Root fallback. */
final class ShizukuBridge {
    static final String PACKAGE="moe.shizuku.privileged.api";
    private static final String[][] PERMISSIONS={
        {"dump","android.permission.DUMP"},
        {"write_secure_settings","android.permission.WRITE_SECURE_SETTINGS"},
        {"install_packages","android.permission.INSTALL_PACKAGES"},
        {"delete_packages","android.permission.DELETE_PACKAGES"},
        {"grant_runtime_permissions","android.permission.GRANT_RUNTIME_PERMISSIONS"},
        {"package_usage_stats","android.permission.PACKAGE_USAGE_STATS"}
    };
    static boolean installed(Context ctx){
        try{ctx.getPackageManager().getPackageInfo(PACKAGE,0);return true;}
        catch(PackageManager.NameNotFoundException e){return false;}
    }
    static boolean connected(){
        try{return Shizuku.pingBinder()&&!Shizuku.isPreV11();}
        catch(RuntimeException e){return false;}
    }
    static boolean granted(){
        try{return connected()&&Shizuku.checkSelfPermission()==PackageManager.PERMISSION_GRANTED;}
        catch(RuntimeException e){return false;}
    }
    static int uid(){
        try{return granted()?Shizuku.getUid():-1;}
        catch(RuntimeException e){return -1;}
    }
    static int version(){
        try{return granted()?Shizuku.getVersion():-1;}
        catch(RuntimeException e){return -1;}
    }
    static String label(Context ctx){
        if(!installed(ctx))return "not installed";
        if(!connected())return "not connected";
        if(!granted())return "owner permission required";
        int u=uid();
        return u==2000?"ADB connected (UID 2000)":u==0?"Root detected; admin disabled in this release":"UID unavailable or unsupported";
    }
    static void request(){
        if(connected()&&!granted())Shizuku.requestPermission(64);
    }
    static JSONObject info(Context ctx)throws Exception{
        boolean present=installed(ctx),connected=present&&connected(),allowed=connected&&granted();
        int u=allowed?uid():-1,api=allowed?version():-1;
        boolean adb=allowed&&u==2000&&api>=11;
        JSONObject checks=new JSONObject();
        for(String[] pair:PERMISSIONS){
            boolean ok=false;
            if(adb)try{ok=Shizuku.checkRemotePermission(pair[1])==PackageManager.PERMISSION_GRANTED;}
            catch(RuntimeException ignored){}
            checks.put(pair[0],ok);
        }
        return new JSONObject().put("installed",present).put("connected",connected)
            .put("permission_granted",allowed).put("uid",u).put("api_version",api)
            .put("adb_ready",adb).put("permissions",checks);
    }
}
