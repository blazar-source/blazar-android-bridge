package com.blazar.android.agent;

import android.app.*;
import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import java.io.*;
import java.security.MessageDigest;
import java.util.*;
import org.json.*;

final class ApkInstallBridge {
    private static final String PREFS="install_receipts";
    private static final String CHANNEL="blazar-apk-install";
    private static final long MAX_APK=128L*1024*1024;
    private static SharedPreferences prefs(Context c){return c.getSharedPreferences(PREFS,Context.MODE_PRIVATE);}
    private static boolean terminal(String s){return Arrays.asList("installed","failed","abandoned","unknown").contains(s);}
    static boolean permitted(Context c){return c.getPackageManager().canRequestPackageInstalls();}
    private static JSONObject record(String receipt,String pkg,String status,int session)throws Exception{
        return new JSONObject().put("receipt",receipt).put("package",pkg).put("status",status)
            .put("session",session).put("updated_ms",System.currentTimeMillis());
    }
    private static JSONObject result(JSONObject r)throws JSONException{
        JSONObject out=new JSONObject().put("receipt",r.getString("receipt")).put("package",r.getString("package")).put("status",r.getString("status"));
        if(r.has("expected_version_code")){
            for(String k:new String[]{"expected_version_code","previous_version_code","observed_version_code"})out.put(k,r.get(k));
        }
        return out;
    }
    private static JSONObject get(Context c,String receipt)throws Exception{
        if(receipt==null||!receipt.matches("[0-9a-f]{32}"))throw new IllegalArgumentException();
        String s=prefs(c).getString(receipt,null);
        if(s==null)throw new IllegalArgumentException("Unknown receipt");
        return new JSONObject(s);
    }
    private static void save(Context c,JSONObject r)throws Exception{
        if(!prefs(c).edit().putString(r.getString("receipt"),r.toString()).commit())throw new IOException("Receipt unavailable");
    }
    private static Intent callback(Context c,String receipt){
        return new Intent(c,ApkInstallResultReceiver.class).setData(Uri.parse("blazar-install://receipt/"+receipt));
    }
    private static void prune(Context c)throws Exception{
        SharedPreferences p=prefs(c);Map<String,?> all=p.getAll();
        if(all.size()<32)return;
        ArrayList<JSONObject> old=new ArrayList<>();
        for(Object item:all.values())if(item instanceof String){
            JSONObject r=new JSONObject((String)item);
            if(terminal(r.optString("status")))old.add(r);
        }
        old.sort(Comparator.comparingLong(r->r.optLong("updated_ms")));
        int remove=all.size()-24;
        SharedPreferences.Editor e=p.edit();
        for(int i=0;i<Math.min(remove,old.size());i++)e.remove(old.get(i).getString("receipt"));
        if(!e.commit()||p.getAll().size()>=32)throw new IOException("Receipt capacity");
    }
    private static String hex(byte[] b){
        StringBuilder out=new StringBuilder();
        for(byte x:b)out.append(String.format(Locale.ROOT,"%02x",x&255));
        return out.toString();
    }
    static boolean pending(Context c){
        for(PackageInstaller.SessionInfo s:c.getPackageManager().getPackageInstaller().getMySessions())
            if(s.isActive()||s.isSealed())return true;
        return false;
    }
    private static Long version(Context c,String pkg){
        try{
            long v=c.getPackageManager().getPackageInfo(pkg,0).getLongVersionCode();
            return v>=0&&v<=AppLifecyclePolicy.MAX_VERSION?v:null;
        }catch(PackageManager.NameNotFoundException e){return null;}
    }
    private static JSONObject advance(JSONObject r,String state)throws Exception{
        return r.put("status",state).put("updated_ms",System.currentTimeMillis());
    }
    static JSONObject install(Context c,JSONObject args)throws Exception{
        if(!permitted(c))throw new SecurityException("Install permission required");
        if(!c.getSystemService(NotificationManager.class).areNotificationsEnabled())throw new SecurityException("Notifications required for installation confirmation");
        if(AppRemovalBridge.pending(c))throw new IllegalStateException("Removal pending");
        String path=args.getString("path"),expected=args.getString("sha256");
        if(!path.toLowerCase(Locale.ROOT).endsWith(".apk")||!expected.matches("[0-9a-f]{64}"))throw new IllegalArgumentException();
        PackageInstaller installer=c.getPackageManager().getPackageInstaller();
        synchronized(ApkInstallBridge.class){
            for(PackageInstaller.SessionInfo s:installer.getMySessions())if(s.isActive()||s.isSealed())throw new IllegalStateException("Installation already pending");
            prune(c);
        }
        File source=new WorkspaceFiles(c).local(path);
        if(!source.isFile()||source.length()<=0||source.length()>MAX_APK)throw new IllegalArgumentException("APK size");
        File snapshot=File.createTempFile("install-",".apk",c.getCacheDir());
        int sessionId=-1;String receipt=UUID.randomUUID().toString().replace("-","");boolean submitted=false;
        String pkg="";JSONObject r=null;
        try{
            MessageDigest digest=MessageDigest.getInstance("SHA-256");long size=0;
            try(InputStream in=new FileInputStream(source);OutputStream out=new FileOutputStream(snapshot)){
                byte[] buffer=new byte[65536];int n;
                while((n=in.read(buffer))!=-1){
                    size+=n;if(size>MAX_APK)throw new IOException("APK size");
                    digest.update(buffer,0,n);out.write(buffer,0,n);
                }
            }
            if(!MessageDigest.isEqual(hex(digest.digest()).getBytes(java.nio.charset.StandardCharsets.US_ASCII),expected.getBytes(java.nio.charset.StandardCharsets.US_ASCII)))throw new IllegalArgumentException("APK digest mismatch");
            PackageInfo info=c.getPackageManager().getPackageArchiveInfo(snapshot.getAbsolutePath(),0);
            if(info==null||info.packageName==null)throw new IllegalArgumentException("Invalid APK");
            pkg=info.packageName;
            if(!AdminPolicy.packageName(pkg)||AdminPolicy.protectedPackage(pkg)||"com.blazar.android.ime".equals(pkg))
                throw new SecurityException("Protected package update");
            long expectedVersion=info.getLongVersionCode();
            if(expectedVersion<0||expectedVersion>AppLifecyclePolicy.MAX_VERSION)throw new IllegalArgumentException("APK version");
            Long previousVersion=version(c,pkg);
            if(previousVersion!=null&&expectedVersion<previousVersion)throw new IllegalArgumentException("APK downgrade");
            PackageInstaller.SessionParams params=new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
            params.setAppPackageName(pkg);params.setSize(size);
            params.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_REQUIRED);
            sessionId=installer.createSession(params);
            r=record(receipt,pkg,"submitted",sessionId).put("expected_version_code",expectedVersion)
                .put("previous_version_code",previousVersion==null?JSONObject.NULL:previousVersion)
                .put("observed_version_code",JSONObject.NULL);
            synchronized(ApkInstallBridge.class){save(c,r);}
            try(PackageInstaller.Session session=installer.openSession(sessionId)){
                try(InputStream in=new FileInputStream(snapshot);OutputStream out=session.openWrite("base.apk",0,size)){
                    byte[] b=new byte[65536];int n;while((n=in.read(b))!=-1)out.write(b,0,n);
                    session.fsync(out);
                }
                PendingIntent status=PendingIntent.getBroadcast(c,sessionId,callback(c,receipt),PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_MUTABLE);
                session.commit(status.getIntentSender());
                submitted=true;
            }
            return result(r);
        }finally{
            snapshot.delete();
            if(!submitted&&sessionId>=0){
                try{installer.abandonSession(sessionId);}catch(Exception ignored){}
                try{synchronized(ApkInstallBridge.class){if(r!=null)save(c,advance(r,"failed"));}}catch(Exception ignored){}
            }
        }
    }
    static synchronized JSONObject status(Context c,String receipt)throws Exception{
        JSONObject r=get(c,receipt);
        if(!terminal(r.getString("status"))&&System.currentTimeMillis()-r.getLong("updated_ms")>30000
            &&c.getPackageManager().getPackageInstaller().getSessionInfo(r.getInt("session"))==null){
            advance(r,"unknown");save(c,r);
        }
        return result(r);
    }
    static synchronized void receive(Context c,Intent intent){
        try{
            Uri u=intent.getData();
            if(u==null||!"blazar-install".equals(u.getScheme())||!"receipt".equals(u.getAuthority()))return;
            String receipt=u.getLastPathSegment();
            JSONObject previous=get(c,receipt);
            int session=previous.getInt("session");
            if(intent.getIntExtra(PackageInstaller.EXTRA_SESSION_ID,-1)!=session)return;
            String callbackPackage=intent.getStringExtra(PackageInstaller.EXTRA_PACKAGE_NAME);
            if(callbackPackage!=null&&!callbackPackage.equals(previous.getString("package")))return;
            if(terminal(previous.getString("status"))&&!previous.getString("status").equals("unknown"))return;
            int status=intent.getIntExtra(PackageInstaller.EXTRA_STATUS,PackageInstaller.STATUS_FAILURE);
            NotificationManager nm=c.getSystemService(NotificationManager.class);
            if(status==PackageInstaller.STATUS_PENDING_USER_ACTION){
                Intent confirm=intent.getParcelableExtra(Intent.EXTRA_INTENT,Intent.class);
                if(confirm==null){save(c,advance(previous,"unknown"));return;}
                nm.createNotificationChannel(new NotificationChannel(CHANNEL,"BLAZAR APK installation",NotificationManager.IMPORTANCE_HIGH));
                PendingIntent open=PendingIntent.getActivity(c,session,confirm,PendingIntent.FLAG_UPDATE_CURRENT|PendingIntent.FLAG_IMMUTABLE);
                Notification notice=new Notification.Builder(c,CHANNEL)
                    .setSmallIcon(android.R.drawable.stat_sys_download_done)
                    .setContentTitle("Confirm APK installation")
                    .setContentText(previous.getString("package"))
                    .setContentIntent(open).setAutoCancel(true).build();
                save(c,advance(previous,"awaiting_owner"));
                nm.notify("blazar-install",session,notice);
                return;
            }
            String state=status==PackageInstaller.STATUS_SUCCESS?"installed":status==PackageInstaller.STATUS_FAILURE_ABORTED?"abandoned":"failed";
            if("installed".equals(state)&&previous.has("expected_version_code")){
                Long observed=version(c,previous.getString("package"));
                previous.put("observed_version_code",observed==null?JSONObject.NULL:observed);
                state=AppLifecyclePolicy.installResult(state,previous.getLong("expected_version_code"),observed);
            }
            save(c,advance(previous,state));
            nm.cancel("blazar-install",session);
            PendingIntent p=PendingIntent.getBroadcast(c,session,callback(c,receipt),PendingIntent.FLAG_NO_CREATE|PendingIntent.FLAG_MUTABLE);
            if(p!=null)p.cancel();
        }catch(Exception ignored){}
    }
}
