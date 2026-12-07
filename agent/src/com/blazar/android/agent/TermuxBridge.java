package com.blazar.android.agent;

import android.app.PendingIntent;
import android.content.*;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Bundle;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

final class TermuxBridge {
    static final String PERMISSION="com.termux.permission.RUN_COMMAND";
    private static final String BASE="/data/data/com.termux/files/";
    private static final ConcurrentHashMap<String,CompletableFuture<Bundle>> pending=new ConcurrentHashMap<>();
    static boolean installed(Context ctx){
        try{ctx.getPackageManager().getPackageInfo("com.termux",0);return true;}
        catch(PackageManager.NameNotFoundException e){return false;}
    }
    static boolean permitted(Context ctx){return ctx.checkSelfPermission(PERMISSION)==PackageManager.PERMISSION_GRANTED;}
    static void receive(Intent intent){
        Uri uri=intent.getData();
        if(uri==null||!"blazar-termux".equals(uri.getScheme())||!"result".equals(uri.getAuthority()))return;
        CompletableFuture<Bundle> f=pending.get(uri.getLastPathSegment());
        if(f==null)return;
        Bundle b=intent.getBundleExtra("result");
        if(b!=null)f.complete(b);else f.completeExceptionally(new IllegalStateException("Termux result missing"));
    }
    private static String bounded(String s){
        if(s==null)return "";
        if(s.getBytes(StandardCharsets.UTF_8).length<=32768)return s;
        StringBuilder out=new StringBuilder();
        int bytes=0;
        for(int i=0;i<s.length();){
            int cp=s.codePointAt(i);
            String ch=new String(Character.toChars(cp));
            int n=ch.getBytes(StandardCharsets.UTF_8).length;
            if(bytes+n>32768)break;
            out.append(ch);bytes+=n;i+=Character.charCount(cp);
        }
        return out.toString();
    }
    static JSONObject execute(Context ctx,JSONObject args)throws Exception{
        return executeInternal(ctx,args,15);
    }
    // Only the typed internal file exchange uses the extended deadline.
    static JSONObject executeTransfer(Context ctx,JSONObject args)throws Exception{
        return executeInternal(ctx,args,960);
    }
    private static JSONObject executeInternal(Context ctx,JSONObject args,int maxTimeout)throws Exception{
        if(!installed(ctx))return new JSONObject().put("error","unavailable");
        if(!permitted(ctx))throw new SecurityException("Termux permission required");
        JSONArray a=args.getJSONArray("argv");
        if(a.length()<1||a.length()>32)throw new IllegalArgumentException();
        String name=a.getString(0),cwd=args.getString("cwd");
        int timeout=args.getInt("timeout_seconds");
        if(!name.matches("[A-Za-z0-9_+.-]{1,128}")||name.equals(".")||name.equals("..")||timeout<1||timeout>maxTimeout)throw new IllegalArgumentException();
        if(cwd.equals("~"))cwd=BASE+"home";
        else if(cwd.startsWith("~/"))cwd=BASE+"home/"+cwd.substring(2);
        if(!cwd.startsWith("/")||cwd.indexOf(0)>=0||cwd.length()>512)throw new IllegalArgumentException();
        ArrayList<String> argv=new ArrayList<>();
        argv.add("--kill-after=2s");argv.add(timeout+"s");argv.add(BASE+"usr/bin/"+name);
        for(int i=1;i<a.length();i++){
            String s=a.getString(i);
            if(s.indexOf(0)>=0||s.getBytes(StandardCharsets.UTF_8).length>8192)throw new IllegalArgumentException();
            argv.add(s);
        }
        if(pending.size()>=2)throw new IllegalStateException("Termux busy");
        String token=UUID.randomUUID().toString();
        CompletableFuture<Bundle> f=new CompletableFuture<>();
        pending.put(token,f);
        Intent callback=new Intent(ctx,TermuxResultReceiver.class)
            .setData(Uri.parse("blazar-termux://result/"+token));
        PendingIntent pi=PendingIntent.getBroadcast(ctx,0,callback,PendingIntent.FLAG_ONE_SHOT|PendingIntent.FLAG_MUTABLE);
        try{
            Intent run=new Intent("com.termux.RUN_COMMAND")
                .setClassName("com.termux","com.termux.app.RunCommandService")
                .putExtra("com.termux.RUN_COMMAND_PATH",BASE+"usr/bin/timeout")
                .putExtra("com.termux.RUN_COMMAND_ARGUMENTS",argv.toArray(new String[0]))
                .putExtra("com.termux.RUN_COMMAND_WORKDIR",cwd)
                .putExtra("com.termux.RUN_COMMAND_BACKGROUND",true)
                .putExtra("com.termux.RUN_COMMAND_PENDING_INTENT",pi);
            // RunCommandService itself enters foreground mode. Android >= O requires
            // this API for a cold service start from a background caller.
            // Send once; never fall back/replay after a possibly delivered intent.
            if(ctx.startForegroundService(run)==null)throw new IllegalStateException("Termux service not available");
            Bundle b=f.get(timeout+5L,TimeUnit.SECONDS);
            String out=b.getString("stdout",""),err=b.getString("stderr","");
            boolean internal=b.getInt("err",-1)!=-1||!b.containsKey("exitCode");
            if(internal){
                String message=b.getString("errmsg","");
                if(message!=null&&!message.isEmpty())err=err+"\n"+message;
            }
            String bo=bounded(out),be=bounded(err);
            boolean truncated=!bo.equals(out)||!be.equals(err);
            try{
                truncated=truncated||Long.parseLong(b.getString("stdout_original_length","0"))>out.length()
                    ||Long.parseLong(b.getString("stderr_original_length","0"))>err.length();
            }catch(Exception ignored){}
            int exit=internal?-1:b.getInt("exitCode",-1);
            if(exit < -1 || exit > 255){internal=true;exit=-1;}
            return new JSONObject().put("stdout",bo).put("stderr",be).put("exit_code",exit)
                .put("truncated",truncated).put("internal_error",internal);
        }finally{
            pending.remove(token);pi.cancel();
        }
    }
}
