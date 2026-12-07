package com.blazar.android.agent;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/** Bounded diagnostic metadata only. Absence of a record is never proof of non-execution. */
final class DeliveryTrace {
    static final int CAPACITY=32;
    static final long RETENTION_MS=86400000L;
    static final int MAX_ENCODED=8192;
    static final class Entry {
        final String receipt,phase;
        final long updated;
        final int seen,attempts,http;
        Entry(String receipt,String phase,long updated,int seen,int attempts,int http){
            this.receipt=receipt;this.phase=phase;this.updated=updated;
            this.seen=seen;this.attempts=attempts;this.http=http;
        }
    }
    private final Map<String,Entry> rows=new LinkedHashMap<>();
    static String fingerprint(String value)throws Exception{
        if(value==null||!value.matches("[A-Za-z0-9_-]{43}"))throw new IllegalArgumentException("Invalid receipt");
        byte[] raw=MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.US_ASCII));
        StringBuilder out=new StringBuilder(64);
        for(byte b:raw)out.append(String.format(Locale.ROOT,"%02x",b&255));
        return out.toString();
    }
    static int flag(String phase){
        switch(phase){
            case "received":return 1;
            case "processing":return 2;
            case "result_ready":return 4;
            case "staged":return 8;
            case "sending":return 16;
            case "acknowledged":return 32;
            case "expired":case "transport_error":case "refused":case "abandoned":return 0;
            default:throw new IllegalArgumentException("Invalid phase");
        }
    }
    private static boolean valid(Entry e){
        if(!e.receipt.matches("[0-9a-f]{64}")||e.updated<0||e.updated>9007199254740991L
                ||e.seen<0||e.seen>63||e.attempts<0||e.attempts>4
                ||!(e.http==0||(e.http>=100&&e.http<=599)))return false;
        int bit=flag(e.phase);
        return (e.seen&bit)==bit;
    }
    private void prune(long now){
        rows.values().removeIf(e->e.updated>now||now-e.updated>=RETENTION_MS);
        while(rows.size()>CAPACITY)rows.remove(rows.keySet().iterator().next());
    }
    void record(String job,String phase,int attempts,int http,long now)throws Exception{
        prune(now);
        String hash=fingerprint(job);
        Entry old=rows.get(hash);
        int seen=(old==null?0:old.seen)|flag(phase);
        Entry e=new Entry(hash,phase,now,seen,attempts,http);
        if(!valid(e))throw new IllegalArgumentException("Invalid trace entry");
        rows.remove(hash);rows.put(hash,e);prune(now);
    }
    List<Entry> snapshot(long now){prune(now);return new ArrayList<>(rows.values());}
    String encode(long now){
        StringBuilder out=new StringBuilder();
        for(Entry e:snapshot(now))out.append(e.receipt).append('|').append(e.phase).append('|')
            .append(e.updated).append('|').append(e.seen).append('|').append(e.attempts).append('|')
            .append(e.http).append('\n');
        return out.toString();
    }
    static DeliveryTrace decode(String raw,long now){
        DeliveryTrace result=new DeliveryTrace();
        if(raw==null||raw.length()>MAX_ENCODED)return result;
        try{
            for(String line:raw.split("\\n")){
                if(line.isEmpty())continue;
                String[] x=line.split("\\|",-1);
                if(x.length!=6||result.rows.size()>=CAPACITY)throw new IllegalArgumentException("Invalid trace");
                Entry e=new Entry(x[0],x[1],Long.parseLong(x[2]),Integer.parseInt(x[3]),
                    Integer.parseInt(x[4]),Integer.parseInt(x[5]));
                if(!valid(e)||result.rows.containsKey(e.receipt))throw new IllegalArgumentException("Invalid trace");
                result.rows.put(e.receipt,e);
            }
            result.prune(now);
            return result;
        }catch(RuntimeException malformed){return new DeliveryTrace();}
    }
}
