package com.blazar.android.agent;

import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.*;
import java.util.concurrent.*;

/** One authenticated, streaming, ephemeral loopback exchange. No listening LAN port. */
final class LocalFileExchange implements Closeable {
    interface Progress { void update(long offset); }
    private final File file;
    private final boolean download;
    private final long offset,total;
    private final Progress progress;
    private final String token;
    private final ServerSocket listener;
    private final FutureTask<Void> task;
    private final Thread worker;
    private volatile Socket connection;
    private volatile boolean closed;
    LocalFileExchange(File file,boolean download,long offset,long total,Progress progress)throws IOException {
        if(offset<0||offset>=total)throw new IllegalArgumentException("Range");
        this.file=file;this.download=download;this.offset=offset;this.total=total;this.progress=progress;
        byte[] secret=new byte[32];new SecureRandom().nextBytes(secret);
        StringBuilder b=new StringBuilder();
        for(byte v:secret)b.append(String.format(Locale.ROOT,"%02x",v&255));
        token=b.toString();
        listener=new ServerSocket();listener.bind(new InetSocketAddress(InetAddress.getByName("127.0.0.1"),0),4);
        listener.setSoTimeout(30000);
        task=new FutureTask<>(()->{serve();return null;});
        worker=new Thread(task,"blazar-file-loopback");worker.setDaemon(true);worker.start();
    }
    String token(){return token;}
    String url(){return "http://127.0.0.1:"+listener.getLocalPort()+"/file";}
    void await()throws Exception{task.get(10,TimeUnit.SECONDS);}
    private static String line(InputStream in,int max)throws IOException{
        ByteArrayOutputStream bytes=new ByteArrayOutputStream();
        int ch;
        while((ch=in.read())!=-1){
            if(ch=='\n'){
                byte[] raw=bytes.toByteArray();
                if(raw.length==0||raw[raw.length-1]!='\r')throw new IOException("HTTP line");
                return new String(raw,0,raw.length-1,StandardCharsets.US_ASCII);
            }
            if(bytes.size()>=max||ch>127||ch==0)throw new IOException("HTTP header size");
            bytes.write(ch);
        }
        throw new EOFException("HTTP header");
    }
    private static void response(OutputStream out,String status,long length,String extra)throws IOException{
        out.write(("HTTP/1.1 "+status+"\r\nConnection: close\r\nCache-Control: no-store\r\nContent-Length: "+length+"\r\n"+extra+"\r\n").getBytes(StandardCharsets.US_ASCII));
        out.flush();
    }
    private boolean authorized(Map<String,String> headers){
        String auth=headers.get("authorization");
        return auth!=null&&MessageDigest.isEqual(auth.getBytes(StandardCharsets.US_ASCII),("Bearer "+token).getBytes(StandardCharsets.US_ASCII));
    }
    private void serve()throws Exception{
        // Refuse accidental/unauthorized local connections; do not expose the file.
        long deadline=System.nanoTime()+TimeUnit.SECONDS.toNanos(30);
        while(!closed&&System.nanoTime()<deadline){
            try(Socket s=listener.accept()){
                connection=s;s.setSoTimeout(30000);
                InputStream in=new BufferedInputStream(s.getInputStream(),128*1024);
                OutputStream out=new BufferedOutputStream(s.getOutputStream(),128*1024);
                String request;Map<String,String> h=new HashMap<>();
                try{
                    s.setSoTimeout(5000);
                    request=line(in,1024);
                    int totalHeaders=request.length();
                    for(;;){
                        String v=line(in,4096);totalHeaders+=v.length()+2;
                        if(totalHeaders>8192)throw new IOException("Headers");
                        if(v.isEmpty())break;
                        int i=v.indexOf(':');
                        if(i<1)throw new IOException("Header");
                        String name=v.substring(0,i).toLowerCase(Locale.ROOT);
                        if(!name.matches("[a-z0-9-]+")||h.put(name,v.substring(i+1).trim())!=null)throw new IOException("Header");
                    }
                    if(!authorized(h)){response(out,"403 Forbidden",0,"");continue;}
                }catch(IOException e){if(closed)throw e;continue;}
                s.setSoTimeout(30000);
                if(h.containsKey("transfer-encoding")||h.containsKey("expect"))throw new IOException("Unexpected framing");
                if(download){
                    if(!request.equals("GET /file HTTP/1.1")&&!request.equals("GET /file HTTP/1.0"))throw new IOException("GET");
                    String range=h.get("range");
                    if(offset==0){if(range!=null&&!range.equals("bytes=0-"))throw new IOException("Range");}
                    else if(!("bytes="+offset+"-").equals(range))throw new IOException("Range");
                    if(h.containsKey("content-length")&&!"0".equals(h.get("content-length")))throw new IOException("GET body");
                    send(out,range!=null);
                }else{
                    if(!request.equals("PUT /file HTTP/1.1")&&!request.equals("PUT /file HTTP/1.0"))throw new IOException("PUT");
                    if(!Long.toString(total-offset).equals(h.get("content-length")))throw new IOException("Length");
                    String range=h.get("content-range");
                    if(offset!=0&&!("bytes "+offset+"-"+(total-1)+"/"+total).equals(range))throw new IOException("Content-Range");
                    if(offset==0&&range!=null&&!("bytes 0-"+(total-1)+"/"+total).equals(range))throw new IOException("Content-Range");
                    receive(in);response(out,"200 OK",0,"");
                }
                return;
            }finally{connection=null;}
        }
        throw new IOException("No authenticated loopback request");
    }
    private void check()throws InterruptedIOException{if(closed||Thread.currentThread().isInterrupted())throw new InterruptedIOException("Paused");}
    private void send(OutputStream out,boolean ranged)throws IOException{
        try(RandomAccessFile src=new RandomAccessFile(file,"r")){
            if(src.length()!=total)throw new IOException("Source size changed");
            src.seek(offset);
            response(out,ranged?"206 Partial Content":"200 OK",total-offset,"Content-Type: application/octet-stream\r\nAccept-Ranges: bytes\r\n"+(ranged?"Content-Range: bytes "+offset+"-"+(total-1)+"/"+total+"\r\n":""));
            byte[] buffer=new byte[128*1024];long pos=offset;
            while(pos<total){
                check();int n=src.read(buffer,0,(int)Math.min(buffer.length,total-pos));
                if(n<0)throw new EOFException("Source shortened");
                out.write(buffer,0,n);pos+=n;progress.update(pos);
            }
            out.flush();
        }
    }
    private void receive(InputStream in)throws IOException{
        try(RandomAccessFile dst=new RandomAccessFile(file,"rw")){
            if(dst.length()!=offset)throw new IOException("Partial offset changed");
            dst.seek(offset);
            byte[] buffer=new byte[128*1024];long pos=offset,lastSync=offset;
            try{
                while(pos<total){
                    check();int n=in.read(buffer,0,(int)Math.min(buffer.length,total-pos));
                    if(n<0)throw new EOFException("Incomplete transfer");
                    dst.write(buffer,0,n);pos+=n;
                    if(pos-lastSync>=8L*1024*1024){dst.getFD().sync();lastSync=pos;}
                    progress.update(pos);
                }
            }finally{dst.getFD().sync();}
        }
    }
    @Override public void close(){
        closed=true;
        try{listener.close();}catch(IOException ignored){}
        Socket s=connection;if(s!=null)try{s.close();}catch(IOException ignored){}
        task.cancel(true);
        try{worker.join(2000);}catch(InterruptedException e){Thread.currentThread().interrupt();}
    }
}
