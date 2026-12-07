package com.blazar.android.agent;

import android.content.Context;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import org.json.JSONObject;

/** Local-only bounded journal for existing short Termux commands.
 * Never stores argv, never dispatches, never resumes an uncertain command.
 * Namespace is bound to the current enrollment identity.
 */
final class LocalTermuxReceipts {
    private static final long RETENTION_MS=7L*24*60*60*1000;
    private static final int CAP=128, MAX_BYTES=410000;
    private static boolean valid(String id){return id!=null&&id.matches("[A-Za-z0-9_-]{43}");}
    private static File dir(Context c,String device)throws IOException{
        if(!valid(device))throw new IOException("Enrollment identity unavailable");
        File d=new File(c.getNoBackupFilesDir(),"termux-receipts/"+device);
        if(!d.isDirectory()&&!d.mkdirs())throw new IOException("Receipt directory unavailable");
        return d;
    }
    private static File file(File d,String receipt)throws IOException{
        if(!valid(receipt))throw new IOException("Invalid receipt");
        return new File(d,receipt+".json");
    }
    private static JSONObject value(String id,String state,JSONObject result)throws Exception{
        return new JSONObject().put("receipt",id).put("state",state).put("result",result==null?JSONObject.NULL:result);
    }
    private static JSONObject load(File f,String id)throws Exception{
        if(!f.isFile())return value(id,"not_found",null);
        long size=f.length();
        if(size<1||size>MAX_BYTES)throw new IOException("Receipt size");
        JSONObject o=new JSONObject(new String(Files.readAllBytes(f.toPath()),StandardCharsets.UTF_8));
        if(!id.equals(o.getString("receipt")))throw new IOException("Receipt mismatch");
        return o;
    }
    private static void write(File f,JSONObject value)throws Exception{
        byte[] raw=value.toString().getBytes(StandardCharsets.UTF_8);
        if(raw.length>MAX_BYTES)throw new IOException("Receipt size");
        File tmp=new File(f.getParentFile(),f.getName()+".tmp");
        try{
            try(FileOutputStream out=new FileOutputStream(tmp)){
                out.write(raw);out.getFD().sync();
            }
            Files.move(tmp.toPath(),f.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
        }finally{if(tmp.exists())Files.deleteIfExists(tmp.toPath());}
    }
    private static void prune(File d)throws IOException{
        File[] entries=d.listFiles((parent,name)->name.matches("[A-Za-z0-9_-]{43}\\.json"));
        if(entries==null)throw new IOException("Receipt directory unavailable");
        long cutoff=System.currentTimeMillis()-RETENTION_MS;
        File[] abandoned=d.listFiles((parent,name)->name.matches("[A-Za-z0-9_-]{43}\\.json\\.tmp"));
        if(abandoned==null)throw new IOException("Receipt directory unavailable");
        for(File f:abandoned)if(f.lastModified()<cutoff)Files.deleteIfExists(f.toPath());
        for(File f:entries)if(f.lastModified()<cutoff)Files.deleteIfExists(f.toPath());
        entries=d.listFiles((parent,name)->name.matches("[A-Za-z0-9_-]{43}\\.json"));
        if(entries==null)throw new IOException("Receipt directory unavailable");
        // Preserve the most recent receipts and never evict a fresh marker.
        // If capacity is exhausted, fail closed before dispatch.
        if(entries.length>=CAP)throw new IOException("Local Termux receipt capacity");
    }
    static synchronized JSONObject begin(Context c,String device,String id)throws Exception{
        File d=dir(c,device),f=file(d,id);
        if(f.exists())return load(f,id);
        prune(d);
        write(f,value(id,"uncertain",null));
        return null;
    }
    static synchronized void finish(Context c,String device,String id,JSONObject result)throws Exception{
        File f=file(dir(c,device),id);
        JSONObject prior=load(f,id);
        if(!"uncertain".equals(prior.getString("state"))||!prior.isNull("result"))throw new IOException("Receipt is not pending");
        boolean returned=!result.has("error")&&!result.optBoolean("internal_error",true)&&result.optInt("exit_code",-1)>=0;
        write(f,value(id,returned?"returned":"uncertain",result));
    }
    static synchronized JSONObject read(Context c,String device,String id)throws Exception{
        File f=file(dir(c,device),id);
        if(f.exists()&&f.lastModified()<System.currentTimeMillis()-RETENTION_MS)Files.deleteIfExists(f.toPath());
        return load(f,id);
    }
}
