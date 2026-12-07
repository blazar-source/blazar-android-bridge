package com.blazar.android.agent;

import android.content.Context;
import android.util.Base64;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.util.zip.GZIPOutputStream;
import org.json.*;

/** Typed adapter to the fixed, APK-bundled Termux workload runner. */
final class TermuxWorkloads {
    private static final String BOOTSTRAP =
        "import sys,base64,gzip; n=int(sys.argv[2]); q=base64.b64decode(''.join(sys.argv[3:3+n])).decode('utf-8'); s=gzip.decompress(base64.b64decode(''.join(sys.argv[3+n:]))).decode('utf-8'); sys.argv=[sys.argv[0],sys.argv[1],q]; exec(compile(s,'blazar-workloads','exec'),{'__name__':'__main__','_SOURCE':s})";
    static JSONObject execute(Context ctx,JSONObject args)throws Exception{
        String action=args.getString("action");
        if(!action.matches("register|profile|revoke|list|start|status|result|logs|cancel|acknowledge"))throw new IllegalArgumentException();
        return invoke(ctx,args);
    }
    static boolean supervisorConfigured(Context ctx){
        String identity=new AgentLink(ctx).deviceId();
        return identity.matches("[A-Za-z0-9_-]{43}")&&ctx.getSharedPreferences("registered_services",Context.MODE_PRIVATE).getBoolean(identity,false);
    }
    static JSONObject executeService(Context ctx,JSONObject args)throws Exception{
        String action=args.getString("action");
        if(!action.matches("register|list|status|start|stop|maintenance|resume|restart|revoke"))throw new IllegalArgumentException();
        if(action.equals("register")||action.equals("start")||action.equals("resume")||action.equals("restart")){
            String identity=new AgentLink(ctx).deviceId();
            if(!identity.matches("[A-Za-z0-9_-]{43}")||!TermuxBridge.permitted(ctx))throw new SecurityException("Permission required");
            // Persist the local scheduler hint before dispatch, so a lost response
            // cannot leave an accepted registration without supervision.
            if(!ctx.getSharedPreferences("registered_services",Context.MODE_PRIVATE).edit().putBoolean(identity,true).commit())
                throw new IOException("Supervisor settings unavailable");
        }
        JSONObject typed=new JSONObject(args.toString()).put("action","service_"+action);
        return invoke(ctx,typed);
    }
    static JSONObject supervisorTick(Context ctx)throws Exception{
        if(!AgentService.running||!AgentService.controlEnabled||!supervisorConfigured(ctx))throw new SecurityException("Supervisor not enabled");
        return invoke(ctx,new JSONObject().put("action","_service_tick"));
    }
    private static JSONObject invoke(Context ctx,JSONObject args)throws Exception{
        if(!TermuxBridge.permitted(ctx))throw new SecurityException("Termux permission required");
        // The existing owner-authorized remote control gate applies in ControlDispatcher.
        // New workload registration is an explicit typed owner action, not an argv escape.
        String identity=new AgentLink(ctx).deviceId();
        if(!identity.matches("[A-Za-z0-9_-]{43}"))throw new SecurityException("Enrollment required");
        ByteArrayOutputStream data=new ByteArrayOutputStream();
        try(InputStream in=ctx.getAssets().open("workload_runner.py");GZIPOutputStream out=new GZIPOutputStream(data)){
            byte[] buf=new byte[4096];int n;
            while((n=in.read(buf))!=-1)out.write(buf,0,n);
        }
        String encoded=Base64.encodeToString(data.toByteArray(),Base64.NO_WRAP);
        String request=Base64.encodeToString(args.toString().getBytes(StandardCharsets.UTF_8),Base64.NO_WRAP);
        JSONArray argv=new JSONArray().put("python").put("-c").put(BOOTSTRAP).put(identity).put(Integer.toString((request.length()+3999)/4000));
        for(int i=0;i<request.length();i+=4000)argv.put(request.substring(i,Math.min(i+4000,request.length())));
        for(int i=0;i<encoded.length();i+=4000)argv.put(encoded.substring(i,Math.min(i+4000,encoded.length())));
        JSONObject r=TermuxBridge.execute(ctx,new JSONObject().put("argv",argv).put("cwd","~").put("timeout_seconds",15));
        if(r.optBoolean("internal_error",true)||r.optInt("exit_code",-1)!=0||r.optBoolean("truncated",true))
            return new JSONObject().put("error","unavailable");
        return new JSONObject(r.getString("stdout"));
    }
}
