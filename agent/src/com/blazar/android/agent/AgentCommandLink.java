package com.blazar.android.agent;

import android.content.Context;
import android.os.SystemClock;
import android.util.Base64;
import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Explicitly enabled diagnostic command client, separate from periodic heartbeat. */
public final class AgentCommandLink {
    private static final String BASE=PublicOrigin.VALUE+"/agent/v2/";
    private final Context context;
    private volatile boolean stopped;
    private final CommandResultDelivery delivery=new CommandResultDelivery();
    private HttpsURLConnection active;
    // Owned by the existing single command worker, not by the stop thread.
    private String traceDevice,traceJob;
    private int traceAttempts;
    private void mark(String device,String job,String phase,int attempts,int http){
        if(job!=null)NativeDeliveryDiagnostics.record(context,device,job,phase,attempts,http);
    }
    private void clearTrace(){traceDevice=null;traceJob=null;traceAttempts=0;}
    private static final class HttpFailure extends IOException {
        final int status;
        HttpFailure(int status){super("Command transport HTTP "+status);this.status=status;}
    }
    public AgentCommandLink(Context context){this.context=context.getApplicationContext();}
    public synchronized void stop(){stopped=true;delivery.stop();if(active!=null)active.disconnect();}
    private JSONObject post(String action,JSONObject body,int timeout)throws Exception{
        return post(action,body.toString(),timeout);
    }
    private JSONObject post(String action,String body,int timeout)throws Exception{
        if(!action.matches("challenge|wait|result"))throw new IllegalArgumentException();
        HttpsURLConnection c=(HttpsURLConnection)new URL(BASE+action).openConnection();
        synchronized(this){
            if(stopped){c.disconnect();throw new IOException("Stopped");}
            active=c;
        }
        try{
            c.setInstanceFollowRedirects(false);c.setConnectTimeout(8000);c.setReadTimeout(timeout);
            c.setRequestMethod("POST");c.setDoOutput(true);c.setRequestProperty("Content-Type","application/json");
            byte[] bytes=body.getBytes(StandardCharsets.UTF_8);
            if(bytes.length>(action.equals("result")?1048576:8192))throw new IOException("Size");
            c.setFixedLengthStreamingMode(bytes.length);
            try(OutputStream out=c.getOutputStream()){out.write(bytes);}
            int status=c.getResponseCode();
            if(status!=200)throw new HttpFailure(status);
            ByteArrayOutputStream out=new ByteArrayOutputStream();
            try(InputStream in=c.getInputStream()){
                byte[] b=new byte[1024];int n;
                while((n=in.read(b))!=-1){if(out.size()+n>65536)throw new IOException("Size");out.write(b,0,n);}
            }
            return new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8));
        }finally{
            synchronized(this){if(active==c)active=null;}
            c.disconnect();
        }
    }
    private void sendResult(String id,String body)throws Exception{
        AgentLink current=new AgentLink(context);
        if(stopped||!AgentService.controlEnabled||!current.paired()||!id.equals(current.deviceId()))
            throw new CommandResultDelivery.PermanentFailure("Result delivery stopped");
        int attempts=++traceAttempts;
        mark(id,traceJob,"sending",attempts,0);
        try{
            JSONObject result=post("result",body,8000);
            if(!Boolean.TRUE.equals(result.opt("ok")))throw new IOException("Result not confirmed");
            mark(id,traceJob,"acknowledged",attempts,200);
            clearTrace();
        }catch(HttpFailure failure){
            // Auth/validation/redirect failures are terminal, not retry hints.
            if(failure.status<500||failure.status>599){
                mark(id,traceJob,"refused",attempts,failure.status);
                clearTrace();
                throw new CommandResultDelivery.PermanentFailure("Result request refused");
            }
            mark(id,traceJob,"transport_error",attempts,failure.status);
            throw failure;
        }catch(Exception failure){
            mark(id,traceJob,"transport_error",attempts,0);
            throw failure;
        }
    }
    public void receiveOnce()throws Exception{
        AgentLink link=new AgentLink(context);
        if(!link.paired()||stopped||!AgentService.controlEnabled){delivery.discard();throw new IOException("Unavailable");}
        String id=link.deviceId();
        // Drain the single pending signed result before claiming a new command.
        // Existing network backoff/wake drives retries, not command execution.
        if(delivery.flush(id,SystemClock.elapsedRealtime(),body->sendResult(id,body)))return;
        if(traceJob!=null){
            mark(traceDevice,traceJob,"abandoned",traceAttempts,0);
            clearTrace();
        }
        AgentIdentity key=new AgentIdentity();
        String nonce=post("challenge",new JSONObject().put("device_id",id),8000).getString("nonce");
        JSONObject reply=post("wait",new JSONObject().put("device_id",id).put("nonce",nonce)
            .put("sig",key.commandClaimProof(id,nonce)),65000);
        if(reply.isNull("command")||stopped)return;
        JSONObject job=reply.getJSONObject("command");
        String j=job.getString("id");
        if(!j.matches("[A-Za-z0-9_-]{43}"))throw new IOException("Invalid command id");
        mark(id,j,"received",0,0);
        if(stopped)return;
        String op=job.getString("operation");
        long now=System.currentTimeMillis()/1000;
        JSONObject payload;
        if("live_diagnostics".equals(op)){
            mark(id,j,"processing",0,0);
            payload=LiveDiagnostics.collect(context);
        }
        else if(job.getLong("expires")<=now||job.getLong("expires")>now+90){
            mark(id,j,"expired",0,0);
            payload=new JSONObject().put("error","timeout");
        }
        else {
            mark(id,j,"processing",0,0);
            JSONObject args=job.optJSONObject("args")==null?new JSONObject():job.getJSONObject("args");
            if("termux_durable".equals(op)){
                if(!AgentService.controlEnabled||!TermuxBridge.permitted(context))payload=new JSONObject().put("error","permission_required");
                else {
                    // Persist the dispatch marker before execution. A prior marker is
                    // uncertainty, not authorization to run the same command again.
                    JSONObject prior;
                    try{prior=LocalTermuxReceipts.begin(context,id,j);}
                    catch(Exception failure){
                        // No command was dispatched on this path.
                        prior=new JSONObject();
                    }
                    if(prior!=null){
                        JSONObject previous=prior.optJSONObject("result");
                        payload=previous==null?new JSONObject().put("error","unavailable"):previous;
                    }else{
                        payload=new ControlDispatcher(context).execute(op,args);
                        // If writing the result fails, preserve the pre-dispatch marker.
                        // A connected owner can still receive the actual response.
                        try{LocalTermuxReceipts.finish(context,id,j,payload);}
                        catch(Exception failure){
                            LifecycleDiagnostics.controlError(op,"failed",failure);
                        }
                    }
                }
            }else payload=new ControlDispatcher(context).execute(op,args);
        }
        byte[] raw=payload.toString().getBytes(StandardCharsets.UTF_8);
        if(raw.length>750000)raw=new JSONObject().put("error","failed").toString().getBytes(StandardCharsets.UTF_8);
        mark(id,j,"result_ready",0,0);
        if(stopped)return;
        String signed=new JSONObject().put("device_id",id).put("job_id",j)
            .put("payload",Base64.encodeToString(raw,Base64.URL_SAFE|Base64.NO_WRAP|Base64.NO_PADDING))
            .put("sig",key.commandResultProof(id,j,raw)).toString();
        delivery.stage(id,signed,SystemClock.elapsedRealtime());
        traceDevice=id;traceJob=j;traceAttempts=0;
        mark(id,j,"staged",0,0);
        delivery.flush(id,SystemClock.elapsedRealtime(),body->sendResult(id,body));
    }
}
