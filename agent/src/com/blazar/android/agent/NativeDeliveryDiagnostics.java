package com.blazar.android.agent;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONArray;
import org.json.JSONObject;

/** Private, best-effort journal; no command arguments, response content, tokens or paths. */
final class NativeDeliveryDiagnostics {
    private static SharedPreferences prefs(Context context){
        return context.getSharedPreferences("native_delivery_trace_v1",Context.MODE_PRIVATE);
    }
    private static DeliveryTrace load(SharedPreferences p,String pairing,long now){
        return pairing.equals(p.getString("pairing_hash",""))
            ?DeliveryTrace.decode(p.getString("rows",""),now):new DeliveryTrace();
    }
    static synchronized void record(Context context,String device,String job,String phase,int attempts,int http){
        try{
            if(!device.equals(new AgentLink(context).deviceId()))return;
            String pairing=DeliveryTrace.fingerprint(device);
            long now=System.currentTimeMillis();
            SharedPreferences p=prefs(context);
            DeliveryTrace trace=load(p,pairing,now);
            trace.record(job,phase,attempts,http,now);
            // No synchronous storage or additional network round-trip on the command path.
            p.edit().putString("pairing_hash",pairing).putString("rows",trace.encode(now)).apply();
        }catch(Exception ignored){/* diagnostics must never prevent command handling */}
    }
    static synchronized JSONObject snapshot(Context context)throws Exception{
        JSONArray records=new JSONArray();
        try{
            String pairing=DeliveryTrace.fingerprint(new AgentLink(context).deviceId());
            long now=System.currentTimeMillis();
            SharedPreferences p=prefs(context);
            DeliveryTrace trace=load(p,pairing,now);
            for(DeliveryTrace.Entry e:trace.snapshot(now))
                records.put(new JSONObject().put("receipt_sha256",e.receipt).put("phase",e.phase)
                    .put("updated_ms",e.updated).put("seen",e.seen).put("attempts",e.attempts)
                    .put("http_status",e.http));
            p.edit().putString("pairing_hash",pairing).putString("rows",trace.encode(now)).apply();
        }catch(Exception ignored){records=new JSONArray();}
        return new JSONObject().put("version",1).put("capacity",DeliveryTrace.CAPACITY)
            .put("retention_s",86400).put("records",records);
    }
}
