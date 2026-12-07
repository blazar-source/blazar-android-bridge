package com.blazar.android.agent;

import android.content.Context;
import android.os.Binder;
import android.os.Parcel;
import android.os.RemoteException;
import android.os.Process;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.*;
import org.json.JSONObject;

/** Non-exported Shizuku UserService, loaded by the official SDK in shell identity. */
public final class SystemAdminService extends Binder {
    static final String DESCRIPTOR="com.blazar.android.agent.AdminV1";
    static final int RUN=FIRST_CALL_TRANSACTION;
    private static final int DESTROY=16777115;
    private final int ownerUid;
    private final java.util.concurrent.atomic.AtomicBoolean busy=new java.util.concurrent.atomic.AtomicBoolean();
    public SystemAdminService(Context context){
        if(Process.myUid()!=2000||!"com.blazar.android.agent".equals(context.getPackageName()))
            throw new SecurityException("ADB shell only");
        ownerUid=context.getApplicationInfo().uid;
        if(ownerUid<10000||ownerUid>=100000)throw new SecurityException("Primary user only");
    }
    @Override protected boolean onTransact(int code,Parcel data,Parcel reply,int flags)throws RemoteException{
        if(code==INTERFACE_TRANSACTION){reply.writeString(DESCRIPTOR);return true;}
        int caller=Binder.getCallingUid();
        if(code==DESTROY){
            if(caller!=2000&&caller!=ownerUid)throw new SecurityException("Caller");
            System.exit(0);return true;
        }
        if(code!=RUN)return super.onTransact(code,data,reply,flags);
        if(caller!=ownerUid||Process.myUid()!=2000)throw new SecurityException("Caller");
        data.enforceInterface(DESCRIPTOR);
        String action=data.readString(),pkg=data.readString();
        data.enforceNoDataAvail();
        String result;
        if(!busy.compareAndSet(false,true))result="{\"error\":\"busy\"}";
        else try{result=execute(action,pkg).toString();}
        catch(SecurityException e){result="{\"error\":\"permission_required\"}";}
        catch(IllegalArgumentException e){result="{\"error\":\"invalid_argument\"}";}
        catch(IllegalStateException e){result="{\"error\":\"unavailable\"}";}
        catch(TimeoutException e){result="{\"error\":\"timeout\"}";}
        catch(Exception e){result="{\"error\":\"failed\"}";}
        finally{busy.set(false);}
        reply.writeNoException();reply.writeString(result);return true;
    }
    private static final class Output{
        final String text;final boolean truncated;
        Output(String text,boolean truncated){this.text=text;this.truncated=truncated;}
    }
    private static Output drain(InputStream in,int limit)throws IOException{
        ByteArrayOutputStream out=new ByteArrayOutputStream();byte[] buf=new byte[4096];boolean truncated=false;
        try(InputStream source=in){
            int n;
            while((n=source.read(buf))!=-1){
                int take=Math.min(n,Math.max(0,limit-out.size()));
                if(take>0)out.write(buf,0,take);
                if(take<n)truncated=true;
            }
        }
        return new Output(out.toString("UTF-8"),truncated);
    }
    private static final class CommandResult{
        final Output out,err;final int code;
        CommandResult(Output out,Output err,int code){this.out=out;this.err=err;this.code=code;}
    }
    private static CommandResult run(String[] cmd,int seconds)throws Exception{
        java.lang.Process p=new ProcessBuilder(cmd).start();
        ExecutorService io=Executors.newFixedThreadPool(2);
        try{
            p.getOutputStream().close();
            Future<Output> out=io.submit(()->drain(p.getInputStream(),256*1024));
            Future<Output> err=io.submit(()->drain(p.getErrorStream(),4096));
            if(!p.waitFor(seconds,TimeUnit.SECONDS))throw new TimeoutException("Command");
            return new CommandResult(out.get(2,TimeUnit.SECONDS),err.get(2,TimeUnit.SECONDS),p.exitValue());
        }finally{
            if(p.isAlive())p.destroyForcibly();
            io.shutdownNow();
        }
    }
    private static String bound(String s){
        byte[] bytes=s.getBytes(StandardCharsets.UTF_8);
        if(bytes.length<=32768)return s;
        int n=32768;
        while(n>0&&(bytes[n]&0xc0)==0x80)n--;
        return new String(bytes,0,n,StandardCharsets.UTF_8);
    }
    private JSONObject execute(String a,String p)throws Exception{
        String[] cmd=AdminPolicy.command(a,p);
        if(AdminPolicy.mutation(a)){
            // No system packages, no arbitrary users, no disabling the agent dependencies.
            CommandResult list=run(AdminPolicy.command("user_packages",""),5);
            if(list.code!=0||list.out.truncated||!AdminPolicy.containsPackage(list.out.text,p))
                throw new SecurityException("Only installed third-party packages");
        }
        if("app_profile".equals(a)||"app_resources".equals(a)){
            CommandResult list=run(AdminPolicy.command("packages",""),5);
            if(list.code!=0||list.out.truncated||!AdminPolicy.containsPackage(list.out.text,p))
                throw new IllegalArgumentException("Package unavailable");
            CommandResult data=run(cmd,7);
            if(data.code!=0||data.out.truncated)throw new IllegalStateException("Diagnostic unavailable");
            java.util.Map<String,Object> details;
            if("app_profile".equals(a))details=AdminDetails.profile(p,data.out.text);
            else{
                String cpu=null;
                // CPU window is optional: never imply zero when no sample is available.
                try{
                    CommandResult sample=run(new String[]{"/system/bin/dumpsys","cpuinfo"},4);
                    if(sample.code==0&&!sample.out.truncated)cpu=sample.out.text;
                }catch(TimeoutException|IOException ignored){}
                details=AdminDetails.resources(p,data.out.text,cpu);
            }
            return new JSONObject().put("action",a).put("package",p).put("backend","shizuku_adb")
                .put("details",new JSONObject(details));
        }
        CommandResult r=run(cmd,7);
        String out=AdminPolicy.safeOutput(a,p,r.out.text);
        boolean cut=r.out.truncated||r.err.truncated||out.getBytes(StandardCharsets.UTF_8).length>32768;
        int code=r.code;
        if("app_info".equals(a)&&out.isEmpty()&&code==0)code=1;
        return new JSONObject().put("action",a).put("package",p).put("uid",Process.myUid())
            .put("stdout",bound(out)).put("stderr",bound(r.err.text)).put("exit_code",code)
            .put("truncated",cut);
    }
}
