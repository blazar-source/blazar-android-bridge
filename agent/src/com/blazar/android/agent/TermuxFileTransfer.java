package com.blazar.android.agent;

import android.content.Context;
import android.util.AtomicFile;
import java.io.*;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.security.MessageDigest;
import java.util.*;
import org.json.*;

/** Persistent, resumable Agent <-> Termux file jobs. Only local RUN_COMMAND and loopback.
 *  No shared storage permission is needed by Termux. Files stay in their own UID.
 */
final class TermuxFileTransfer {
    private static final Object LOCK=new Object();
    private static Job active;
    private static final String SCRIPT=
        "set -eu\n"+
        "umask 077\n"+
        "act=$1; rel=$2; tid=$3; off=$4; total=$5; digest=$6; url=$7; token=$8; replace=$9; executable=${10}\n"+
        "home=$(realpath -e -- \"$HOME\"); original=\"$home/$rel\"; p=$(realpath -m -- \"$original\")\n"+
        "case \"$p\" in \"$home/\"*) ;; *) exit 41;; esac\n"+
        "[ ! -L \"$original\" ] || exit 41\n"+
        "parent=$(dirname -- \"$p\"); part=\"$parent/.blazar-transfer-$tid.part\"\n"+
        "[ ! -L \"$part\" ] || exit 41\n"+
        "meta(){ [ -f \"$1\" ] && [ ! -L \"$1\" ] || exit 42; n=$(stat -c %s -- \"$1\"); h=$(sha256sum < \"$1\"); h=${h%% *}; printf 'META %s %s\\n' \"$n\" \"$h\"; }\n"+
        "verify(){ [ -f \"$1\" ] && [ ! -L \"$1\" ] || exit 42; [ \"$(stat -c %s -- \"$1\")\" = \"$total\" ] || exit 43; h=$(sha256sum < \"$1\"); [ \"${h%% *}\" = \"$digest\" ] || exit 44; }\n"+
        "case \"$act\" in\n"+
        "meta) meta \"$p\";;\n"+
        "published) if [ ! -e \"$part\" ] && [ -f \"$p\" ]; then verify \"$p\"; printf 'PUBLISHED\\n'; else printf 'PENDING\\n'; fi;;\n"+
        "prepare) if [ -e \"$p\" ]; then [ \"$replace\" = 1 ] && [ -f \"$p\" ] || exit 45; fi; mkdir -p -- \"$parent\"; if [ ! -e \"$part\" ]; then (set -C; : > \"$part\"); fi; [ -f \"$part\" ] || exit 42; printf 'OFFSET %s\\n' \"$(stat -c %s -- \"$part\")\";;\n"+
        "get) [ -f \"$part\" ] && [ \"$(stat -c %s -- \"$part\")\" = \"$off\" ] || exit 43; curl --disable --fail --silent --show-error --noproxy '*' --proto '=http' --connect-timeout 5 --speed-limit 1 --speed-time 30 --max-time 900 -H \"Authorization: Bearer $token\" -C \"$off\" -o \"$part\" \"$url\"; sync \"$part\";;\n"+
        "put) [ -f \"$p\" ] && [ \"$(stat -c %s -- \"$p\")\" = \"$total\" ] || exit 43; curl --disable --fail --silent --show-error --noproxy '*' --proto '=http' --connect-timeout 5 --speed-limit 1 --speed-time 30 --max-time 900 -H 'Expect:' -H \"Authorization: Bearer $token\" -C \"$off\" -T \"$p\" \"$url\";;\n"+
        "publish) verify \"$part\"; if [ \"$executable\" = 1 ]; then chmod 700 -- \"$part\"; else chmod 600 -- \"$part\"; fi; sync \"$part\"; if [ \"$replace\" = 1 ]; then [ ! -e \"$p\" ] || [ -f \"$p\" ] || exit 45; mv -T -- \"$part\" \"$p\"; else mv -T -n -- \"$part\" \"$p\"; fi; [ ! -e \"$part\" ] || exit 45; verify \"$p\"; printf 'PUBLISHED\\n';;\n"+
        "*) exit 40;; esac\n";
    private static final long MAX_JSON_INT=9007199254740991L;
    private static final class TransferFailure extends IOException {
        final String code;
        TransferFailure(String code){super(code);this.code=code;}
    }
    private static void validPath(String s,boolean empty){
        if((!empty&&s.isEmpty())||s.length()>512||s.startsWith("/")||s.contains("\\")||s.codePoints().anyMatch(c->c<32||c==127))throw new IllegalArgumentException("Path");
        if(!s.isEmpty())for(String part:s.split("/",-1))if(part.isEmpty()||part.equals(".")||part.equals(".."))throw new IllegalArgumentException("Path");
    }
    private static String termuxRelative(String path){
        for(String prefix:new String[]{"~/","/data/data/com.termux/files/home/","/data/user/0/com.termux/files/home/"})
            if(path.startsWith(prefix)){path=path.substring(prefix.length());break;}
        validPath(path,false);return path;
    }
    private static File directory(Context ctx)throws IOException{
        File d=new File(ctx.getFilesDir(),"termux-transfers");
        if(!d.isDirectory()&&!d.mkdirs())throw new IOException("Transfer storage");
        return d;
    }
    private static AtomicFile recordFile(Context ctx,String id)throws IOException{
        return new AtomicFile(new File(directory(ctx),id+".json"));
    }
    private static JSONObject load(Context ctx,String id)throws Exception{
        AtomicFile f=recordFile(ctx,id);
        try{return new JSONObject(new String(f.readFully(),StandardCharsets.UTF_8));}
        catch(FileNotFoundException e){return null;}
    }
    private static void save(Context ctx,JSONObject r)throws Exception{
        AtomicFile f=recordFile(ctx,r.getString("transfer_id"));
        FileOutputStream out=null;
        try{out=f.startWrite();out.write(r.toString().getBytes(StandardCharsets.UTF_8));f.finishWrite(out);}
        catch(Exception e){if(out!=null)f.failWrite(out);throw e;}
    }
    private static JSONObject snapshot(JSONObject r)throws Exception{
        return new JSONObject().put("transfer_id",r.getString("transfer_id"))
            .put("direction",r.getString("direction")).put("agent_path",r.getString("agent_path"))
            .put("termux_path",r.getString("termux_path")).put("size",r.getLong("size"))
            .put("offset",r.getLong("offset")).put("sha256",r.getString("sha256"))
            .put("state",r.getString("state")).put("error",r.getString("error"))
            .put("executable",r.getBoolean("executable")).put("overwrite",r.getBoolean("overwrite"))
            .put("part_count",r.getJSONArray("agent_parts").length());
    }
    static JSONObject execute(Context context,JSONObject args)throws Exception{
        Context ctx=context.getApplicationContext();
        String id=args.getString("transfer_id"),action=args.getString("action");
        if(!id.matches("[a-f0-9]{32}"))throw new IllegalArgumentException("Transfer ID");
        synchronized(LOCK){
            JSONObject r=load(ctx,id);
            if("start".equals(action)){
                String direction=args.getString("direction"),agent=args.getString("agent_path");
                String termux=termuxRelative(args.getString("termux_path")),expected=args.getString("sha256");
                JSONArray parts=args.getJSONArray("agent_parts");
                if(!direction.equals("to_termux")&&!direction.equals("from_termux"))throw new IllegalArgumentException("Direction");
                if(!expected.isEmpty()&&!expected.matches("[a-f0-9]{64}"))throw new IllegalArgumentException("SHA-256");
                if(parts.length()>256||parts.length()>0&&!direction.equals("to_termux"))throw new IllegalArgumentException("Parts");
                if(parts.length()==0)validPath(agent,false);
                else{
                    if(!agent.isEmpty())throw new IllegalArgumentException("Choose a file or ordered parts");
                    HashSet<String> seen=new HashSet<>();
                    for(int i=0;i<parts.length();i++){String p=parts.getString(i);validPath(p,false);if(!seen.add(p))throw new IllegalArgumentException("Duplicate part");}
                }
                if(direction.equals("from_termux")&&args.getBoolean("executable"))throw new IllegalArgumentException("Executable applies to Termux destination");
                JSONObject n=new JSONObject().put("transfer_id",id).put("direction",direction).put("agent_path",agent)
                    .put("termux_path",termux).put("expected_sha256",expected).put("agent_parts",parts)
                    .put("executable",args.getBoolean("executable")).put("overwrite",args.getBoolean("overwrite"))
                    .put("size",-1).put("offset",0).put("sha256","").put("state","paused").put("error","")
                    .put("publishing",false);
                if(r!=null){
                    for(String key:new String[]{"direction","agent_path","termux_path","expected_sha256","agent_parts","executable","overwrite"})
                        if(!r.get(key).toString().equals(n.get(key).toString()))throw new IllegalArgumentException("Transfer ID conflict");
                    return current(ctx,id,r);
                }
                if(active!=null)return new JSONObject().put("error","busy");
                requireTermux(ctx);save(ctx,n);return launch(ctx,n);
            }
            if(r==null)throw new IllegalArgumentException("Unknown transfer");
            if("status".equals(action))return current(ctx,id,r);
            if("pause".equals(action)){
                if(active!=null&&active.id.equals(id))active.pause();
                return current(ctx,id,r);
            }
            if("resume".equals(action)){
                if("completed".equals(r.getString("state")))return snapshot(r);
                if(active!=null)return active.id.equals(id)?active.status():new JSONObject().put("error","busy");
                requireTermux(ctx);return launch(ctx,r);
            }
            throw new IllegalArgumentException("Action");
        }
    }
    private static void requireTermux(Context c){
        if(!TermuxBridge.installed(c))throw new IllegalStateException("Termux unavailable");
        if(!TermuxBridge.permitted(c))throw new SecurityException("Termux permission");
    }
    private static JSONObject launch(Context ctx,JSONObject r)throws Exception{
        r.put("state","running").put("error","");
        save(ctx,r);Job j=new Job(ctx,r);active=j;
        j.thread.start();return j.status();
    }
    private static JSONObject current(Context ctx,String id,JSONObject r)throws Exception{
        if(active!=null&&active.id.equals(id))return active.status();
        if("running".equals(r.getString("state"))){
            r.put("state","paused").put("error","interrupted");save(ctx,r);
        }
        return snapshot(r);
    }
    static void pauseAll(){synchronized(LOCK){if(active!=null)active.pause();}}
    private static final class Job implements Runnable {
        final Context ctx;final JSONObject r;final String id,rel;final boolean toTermux,overwrite,executable;
        final Thread thread;
        volatile long offset;
        volatile boolean paused;
        volatile LocalFileExchange exchange;
        Job(Context ctx,JSONObject r)throws Exception{
            this.ctx=ctx;this.r=r;id=r.getString("transfer_id");rel=r.getString("termux_path");
            toTermux=r.getString("direction").equals("to_termux");
            overwrite=r.getBoolean("overwrite");executable=r.getBoolean("executable");offset=r.getLong("offset");
            thread=new Thread(this,"blazar-termux-file");thread.setDaemon(true);
        }
        synchronized JSONObject status()throws Exception{
            JSONObject copy=snapshot(r);copy.put("offset",offset);
            if(paused&&"running".equals(copy.getString("state")))copy.put("state","pausing");
            return copy;
        }
        void pause(){paused=true;thread.interrupt();LocalFileExchange x=exchange;if(x!=null)x.close();}
        void check()throws InterruptedIOException{
            if(paused||Thread.currentThread().isInterrupted()||!AgentService.controlEnabled)throw new InterruptedIOException("Paused");
        }
        synchronized void persist()throws Exception{r.put("offset",offset);save(ctx,r);}
        synchronized void meta(long size,String hash)throws Exception{
            if(size<0||size>MAX_JSON_INT||!hash.matches("[a-f0-9]{64}"))throw new TransferFailure("invalid_source");
            String expected=r.getString("expected_sha256"),previous=r.getString("sha256");
            if(!expected.isEmpty()&&!expected.equals(hash)||!previous.isEmpty()&&(!previous.equals(hash)||r.getLong("size")!=size))throw new TransferFailure("source_checksum_mismatch");
            r.put("size",size).put("sha256",hash);persist();
        }
        synchronized void publishing()throws Exception{r.put("publishing",true);persist();}
        String call(String action,long off,long total,String hash,String url,String token)throws Exception{
            check();
            JSONArray a=new JSONArray();
            for(String s:new String[]{"sh","-c",SCRIPT,"blazar-transfer",action,rel,id,Long.toString(off),Long.toString(total),hash,url,token,overwrite?"1":"0",executable?"1":"0"})a.put(s);
            JSONObject result=TermuxBridge.executeTransfer(ctx,new JSONObject().put("argv",a).put("cwd","~").put("timeout_seconds",960));
            check();
            if(result.optBoolean("internal_error")||result.optBoolean("truncated"))throw new TransferFailure("termux_command_unconfirmed");
            int code=result.optInt("exit_code",-1);
            if(code!=0)throw new TransferFailure(code==41?"termux_path_invalid":code==42?"termux_file_missing":code==43?"offset_or_size_mismatch":code==44?"checksum_mismatch":code==45?"destination_exists":"termux_exit_"+code);
            return result.getString("stdout").trim();
        }
        String hash(File f)throws Exception{
            if(!f.isFile()||Files.isSymbolicLink(f.toPath()))throw new TransferFailure("agent_file_invalid");
            MessageDigest d=MessageDigest.getInstance("SHA-256");
            try(InputStream in=new FileInputStream(f)){
                byte[] b=new byte[128*1024];int n;
                while((n=in.read(b))!=-1){check();d.update(b,0,n);}
            }
            StringBuilder s=new StringBuilder();for(byte b:d.digest())s.append(String.format(Locale.ROOT,"%02x",b&255));return s.toString();
        }
        void verify(File f,long size,String digest)throws Exception{
            if(f.length()!=size||!hash(f).equals(digest))throw new TransferFailure("checksum_mismatch");
        }
        File source(WorkspaceFiles ws)throws Exception{
            JSONArray parts=r.getJSONArray("agent_parts");
            if(parts.length()==0)return ws.local(r.getString("agent_path"));
            File d=directory(ctx),src=new File(d,id+".source"),temp=new File(d,id+".source.tmp");
            if(src.isFile())return src;
            if(temp.exists()&&!temp.delete())throw new IOException("Source staging");
            try(FileOutputStream out=new FileOutputStream(temp)){
                byte[] b=new byte[128*1024];
                for(int i=0;i<parts.length();i++){
                    File p=ws.local(parts.getString(i));
                    if(!p.isFile())throw new TransferFailure("agent_part_missing");
                    try(InputStream in=new FileInputStream(p)){
                        int n;while((n=in.read(b))!=-1){check();out.write(b,0,n);}
                    }
                }
                out.getFD().sync();
            }
            Files.move(temp.toPath(),src.toPath(),StandardCopyOption.ATOMIC_MOVE);return src;
        }
        void copy(File f,boolean down,long size,String sha)throws Exception{
            if(offset<0||offset>size)throw new TransferFailure("offset_or_size_mismatch");
            if(offset==size)return;
            check();
            try(LocalFileExchange x=new LocalFileExchange(f,down,offset,size,n->offset=n)){
                exchange=x;check();
                call(down?"get":"put",offset,size,sha,x.url(),x.token());
                x.await();
            }finally{exchange=null;}
            check();
        }
        void importFile(WorkspaceFiles ws)throws Exception{
            File src=source(ws);
            long size=src.length();String sha=hash(src);
            meta(size,sha);
            if(r.getBoolean("publishing")){
                if("PUBLISHED".equals(call("published",0,size,sha,"",""))){offset=size;return;}
            }
            String o=call("prepare",0,size,sha,"","");
            if(!o.matches("OFFSET [0-9]+"))throw new TransferFailure("termux_receipt_invalid");
            offset=Long.parseLong(o.substring(7));persist();
            copy(src,true,size,sha);publishing();
            if(!"PUBLISHED".equals(call("publish",size,size,sha,"","")))throw new TransferFailure("publication_unconfirmed");
            offset=size;
        }
        void exportFile(WorkspaceFiles ws)throws Exception{
            String m=call("meta",0,0,"","","");
            if(!m.matches("META [0-9]+ [a-f0-9]{64}"))throw new TransferFailure("termux_receipt_invalid");
            String[] bits=m.split(" ");long size=Long.parseLong(bits[1]);String sha=bits[2];meta(size,sha);
            File dst=ws.local(r.getString("agent_path")),parent=dst.getParentFile();
            if(parent==null||(!parent.isDirectory()&&!parent.mkdirs()))throw new TransferFailure("agent_parent_invalid");
            File part=new File(parent,".blazar-transfer-"+id+".part");
            if(Files.isSymbolicLink(part.toPath()))throw new TransferFailure("agent_path_invalid");
            if(r.getBoolean("publishing")&&!part.exists()&&dst.isFile()){verify(dst,size,sha);offset=size;return;}
            if(dst.exists()&&(!overwrite||!dst.isFile()))throw new TransferFailure("destination_exists");
            if(!part.exists()&&!part.createNewFile())throw new IOException("Partial");
            if(!part.isFile())throw new TransferFailure("agent_path_invalid");
            offset=part.length();persist();
            if(size-offset>parent.getUsableSpace())throw new TransferFailure("insufficient_storage");
            copy(part,false,size,sha);
            verify(part,size,sha);check();publishing();
            if(overwrite)Files.move(part.toPath(),dst.toPath(),StandardCopyOption.ATOMIC_MOVE,StandardCopyOption.REPLACE_EXISTING);
            else Files.move(part.toPath(),dst.toPath());
            verify(dst,size,sha);offset=size;
        }
        @Override public void run(){
            String state="paused",error="interrupted";
            try{
                check();WorkspaceFiles ws=new WorkspaceFiles(ctx);
                if(toTermux)importFile(ws);else exportFile(ws);
                state="completed";error="";
            }catch(TransferFailure e){state="failed";error=e.code;}
            catch(Exception e){state="paused";error=paused||Thread.currentThread().isInterrupted()?"paused":"transfer_interrupted";}
            finally{
                synchronized(LOCK){
                    try{
                        synchronized(this){r.put("state",state).put("error",error);persist();}
                        if(state.equals("completed")){
                            new File(directory(ctx),id+".source").delete();
                            new File(directory(ctx),id+".source.tmp").delete();
                        }
                    }catch(Exception ignored){}
                    if(active==this)active=null;
                }
            }
        }
    }
}
