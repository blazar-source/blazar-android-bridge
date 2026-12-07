package com.blazar.android.agent;
import android.content.Context;
import android.content.SharedPreferences;
import java.io.*;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.net.ssl.HttpsURLConnection;
import org.json.JSONObject;

/** Explicit foreground pairing and heartbeat. No background service yet. */
public final class AgentLink {
    private static final String BASE=PublicOrigin.VALUE;
    private final SharedPreferences state;
    public AgentLink(Context ctx){state=ctx.getSharedPreferences("agent_link",Context.MODE_PRIVATE);}
    public boolean paired(){return state.getString("device_id","").matches("[A-Za-z0-9_-]{43}");}
    String deviceId(){return state.getString("device_id","");}
    public String alias(){return state.getString("alias","");}
    private JSONObject post(String action,JSONObject body)throws Exception{
        if(!action.matches("pair|recover|challenge|heartbeat"))throw new IllegalArgumentException();
        HttpsURLConnection c=(HttpsURLConnection)new URL(BASE+"/agent/v1/"+action).openConnection();
        try{
            c.setInstanceFollowRedirects(false);c.setConnectTimeout(8000);c.setReadTimeout(8000);
            c.setRequestMethod("POST");c.setDoOutput(true);c.setRequestProperty("Content-Type","application/json");
            c.setRequestProperty("Accept","application/json");
            byte[] bytes=body.toString().getBytes(StandardCharsets.UTF_8);
            c.setFixedLengthStreamingMode(bytes.length);
            try(OutputStream o=c.getOutputStream()){o.write(bytes);}
            int status=c.getResponseCode();
            if(status!=200)throw new IOException("HTTP "+status);
            ByteArrayOutputStream out=new ByteArrayOutputStream();
            try(InputStream i=c.getInputStream()){
                byte[] b=new byte[1024];int n;
                while((n=i.read(b))!=-1){if(out.size()+n>4096)throw new IOException("Size");out.write(b,0,n);}
            }
            return new JSONObject(new String(out.toByteArray(),StandardCharsets.UTF_8));
        }finally{c.disconnect();}
    }
    public void pair(String code,boolean recover)throws Exception{
        if(paired())throw new IllegalStateException("Already paired");
        AgentIdentity key=new AgentIdentity();
        JSONObject request=new JSONObject().put("code",code).put("pub",key.publicEncoding())
            .put("sig",recover?key.recoveryProof(code):key.pairingProof(code));
        JSONObject r=post(recover?"recover":"pair",request);
        String id=r.getString("device_id"),alias=r.getString("alias");
        if(!id.matches("[A-Za-z0-9_-]{43}")||!alias.matches("[a-z][a-z0-9-]{0,39}"))throw new IOException("Invalid response");
        if(!state.edit().putString("device_id",id).putString("alias",alias).commit())throw new IOException("Storage");
    }
    private static final Object HEARTBEAT_LOCK=new Object();
    public void heartbeat()throws Exception{
        synchronized(HEARTBEAT_LOCK){sendHeartbeat();}
    }
    private void sendHeartbeat()throws Exception{
        if(!paired())throw new IllegalStateException("Not paired");
        String id=state.getString("device_id","");
        JSONObject r=post("challenge",new JSONObject().put("device_id",id));
        String nonce=r.getString("nonce");
        AgentIdentity k=new AgentIdentity();
        r=post("heartbeat",new JSONObject().put("device_id",id).put("nonce",nonce).put("sig",k.heartbeatProof(id,nonce)));
        if(!r.getBoolean("ok"))throw new IOException("Heartbeat");
    }
}
