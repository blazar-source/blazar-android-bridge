package com.blazar.android.agent;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import java.io.IOException;
import java.util.*;
import org.json.*;

/** No privileged delete. One owner-visible notification, then standard Android uninstaller UI. */
final class AppRemovalBridge {
    private static final String PREFS="removal_receipts";
    private static final String CHANNEL="blazar-app-removal";
    private static final int NOTICE=506;
    private static SharedPreferences prefs(Context c){return c.getSharedPreferences(PREFS,Context.MODE_PRIVATE);}
    private static NotificationManager notifications(Context c){return c.getSystemService(NotificationManager.class);}
    private static JSONObject get(Context c,String receipt)throws Exception{
        if(receipt==null||!receipt.matches("[0-9a-f]{32}"))throw new IllegalArgumentException("Receipt");
        String raw=prefs(c).getString(receipt,null);
        if(raw==null)throw new IllegalArgumentException("Unknown receipt");
        return new JSONObject(raw);
    }
    private static void save(Context c,JSONObject r)throws Exception{
        if(!prefs(c).edit().putString(r.getString("receipt"),r.toString()).commit())throw new IOException("Receipt");
    }
    private static JSONObject result(JSONObject r)throws Exception{
        return new JSONObject().put("receipt",r.getString("receipt")).put("package",r.getString("package"))
            .put("status",r.getString("status")).put("version_code",r.getLong("version_code"));
    }
    private static void set(Context c,JSONObject r,String status)throws Exception{
        r.put("status",status).put("updated_ms",System.currentTimeMillis());save(c,r);
        if(AppLifecyclePolicy.terminal(status))notifications(c).cancel(r.getString("receipt"),NOTICE);
    }
    private static JSONObject refresh(Context c,JSONObject r)throws Exception{
        String old=r.getString("status"),state=AppLifecyclePolicy.expire(old,r.getLong("updated_ms"),System.currentTimeMillis());
        if(!old.equals(state))set(c,r,state);
        return r;
    }
    private static PackageInfo target(Context c,String pkg)throws Exception{
        if(!AppLifecyclePolicy.removableName(pkg))throw new SecurityException("Protected package");
        PackageInfo info;
        try{info=c.getPackageManager().getPackageInfo(pkg,0);}
        catch(PackageManager.NameNotFoundException e){throw new IllegalStateException("Package not visible or installed");}
        if(info.applicationInfo==null||(info.applicationInfo.flags&(ApplicationInfo.FLAG_SYSTEM|ApplicationInfo.FLAG_UPDATED_SYSTEM_APP))!=0)
            throw new SecurityException("System package");
        if(info.getLongVersionCode()<0||info.getLongVersionCode()>AppLifecyclePolicy.MAX_VERSION)
            throw new IllegalStateException("Version unavailable");
        return info;
    }
    private static boolean visible(Context c,String pkg){
        try{c.getPackageManager().getPackageInfo(pkg,0);return true;}
        catch(PackageManager.NameNotFoundException e){return false;}
    }
    static synchronized boolean pending(Context c)throws Exception{
        boolean active=false;
        for(Object value:prefs(c).getAll().values())if(value instanceof String){
            JSONObject r=refresh(c,new JSONObject((String)value));
            if(!AppLifecyclePolicy.terminal(r.getString("status")))active=true;
        }
        return active;
    }
    private static void prune(Context c)throws Exception{
        SharedPreferences p=prefs(c);Map<String,?> all=p.getAll();
        if(all.size()<32)return;
        ArrayList<JSONObject> old=new ArrayList<>();
        for(Object value:all.values())if(value instanceof String){
            JSONObject r=refresh(c,new JSONObject((String)value));
            if(AppLifecyclePolicy.terminal(r.getString("status")))old.add(r);
        }
        old.sort(Comparator.comparingLong(r->r.optLong("updated_ms")));
        SharedPreferences.Editor e=p.edit();
        for(int i=0;i<Math.min(all.size()-24,old.size());i++)e.remove(old.get(i).getString("receipt"));
        if(!e.commit()||p.getAll().size()>=32)throw new IOException("Receipt capacity");
    }
    static synchronized JSONObject request(Context c,String pkg)throws Exception{
        if(!AgentService.controlEnabled)throw new SecurityException("Control disabled");
        if(!notifications(c).areNotificationsEnabled())throw new SecurityException("Notifications required");
        PackageInfo info=target(c,pkg);
        if(pending(c))throw new IllegalStateException("Removal already pending");
        if(ApkInstallBridge.pending(c))throw new IllegalStateException("Installation pending");
        prune(c);
        NotificationManager nm=notifications(c);
        nm.createNotificationChannel(new NotificationChannel(CHANNEL,"BLAZAR app removal requests",NotificationManager.IMPORTANCE_HIGH));
        if(nm.getNotificationChannel(CHANNEL).getImportance()==NotificationManager.IMPORTANCE_NONE)
            throw new SecurityException("Removal notifications disabled");
        String receipt=UUID.randomUUID().toString().replace("-","");
        JSONObject r=new JSONObject().put("receipt",receipt).put("package",pkg)
            .put("version_code",info.getLongVersionCode()).put("status","awaiting_owner").put("updated_ms",System.currentTimeMillis());
        save(c,r);
        Intent open=new Intent(c,AppRemovalActivity.class).setData(Uri.parse("blazar-remove://receipt/"+receipt));
        PendingIntent pi=PendingIntent.getActivity(c,0,open,PendingIntent.FLAG_ONE_SHOT|PendingIntent.FLAG_IMMUTABLE);
        Notification notice=new Notification.Builder(c,CHANNEL)
            .setSmallIcon(android.R.drawable.ic_menu_delete)
            .setContentTitle("Review app removal")
            .setContentText(pkg+" (data will be removed)")
            .setContentIntent(pi).setAutoCancel(true).setTimeoutAfter(AppLifecyclePolicy.APPROVAL_MS)
            .build();
        try{nm.notify(receipt,NOTICE,notice);}
        catch(RuntimeException e){set(c,r,"failed");pi.cancel();throw e;}
        return result(r);
    }
    static synchronized JSONObject status(Context c,String receipt)throws Exception{return result(refresh(c,get(c,receipt)));}
    /** Only the non-exported local Activity calls this after its notification is opened. */
    static synchronized Intent begin(Context c,String receipt)throws Exception{
        JSONObject r=refresh(c,get(c,receipt));
        if(!"awaiting_owner".equals(r.getString("status")))return null;
        String pkg=r.getString("package");
        try{
            PackageInfo info=target(c,pkg);
            if(!AppLifecyclePolicy.canBegin(r.getString("status"),r.getLong("updated_ms"),System.currentTimeMillis(),
                r.getLong("version_code"),info.getLongVersionCode(),AgentService.controlEnabled)){
                set(c,r,"failed");return null;
            }
        }catch(SecurityException|IllegalStateException e){set(c,r,"failed");return null;}
        // Standard uninstaller Activity intentionally used for visible third-party apps,
        // including apps not installed by BLAZAR. Android always presents its own UI.
        Intent confirm=new Intent(Intent.ACTION_UNINSTALL_PACKAGE,Uri.parse("package:"+pkg))
            .putExtra(Intent.EXTRA_RETURN_RESULT,true);
        ResolveInfo handler=c.getPackageManager().resolveActivity(confirm,PackageManager.MATCH_DEFAULT_ONLY);
        if(handler==null||handler.activityInfo==null||handler.activityInfo.applicationInfo==null
            ||(handler.activityInfo.applicationInfo.flags&(ApplicationInfo.FLAG_SYSTEM|ApplicationInfo.FLAG_UPDATED_SYSTEM_APP))==0
            ||c.getSystemService(KeyguardManager.class).isKeyguardLocked()){
            set(c,r,"failed");return null;
        }
        confirm.setComponent(new ComponentName(handler.activityInfo.packageName,handler.activityInfo.name));
        set(c,r,"submitted");
        return confirm;
    }
    static synchronized void launchFailed(Context c,String receipt){
        try{JSONObject r=get(c,receipt);if("submitted".equals(r.getString("status")))set(c,r,"failed");}
        catch(Exception ignored){}
    }
    static synchronized void complete(Context c,String receipt,boolean success){
        try{
            JSONObject r=get(c,receipt);
            String old=r.getString("status");
            String state=AppLifecyclePolicy.result(old,success,visible(c,r.getString("package")));
            if(!state.equals(old))set(c,r,state);
        }catch(Exception e){android.util.Log.w("BlazarLifecycle","removal result "+e.getClass().getSimpleName());}
    }
}
