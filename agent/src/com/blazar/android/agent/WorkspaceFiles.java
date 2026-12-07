package com.blazar.android.agent;

import android.content.*;
import android.database.Cursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.DocumentsContract;
import android.util.Base64;
import org.json.*;
import java.io.*;
import java.nio.channels.FileChannel;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;

final class WorkspaceFiles {
    private static final int MAX_CHUNK=24576;
    private final Context ctx;
    private final File root;
    WorkspaceFiles(Context c)throws IOException{
        ctx=c;root=new File(c.getFilesDir(),"workspace").getCanonicalFile();
        if(!root.isDirectory()&&!root.mkdirs())throw new IOException("Workspace");
    }
    private static void validate(String path){
        if(path.length()>512||path.startsWith("/")||path.contains("\\")||path.indexOf(0)>=0)throw new IllegalArgumentException();
        if(!path.isEmpty())for(String part:path.split("/",-1))if(part.isEmpty()||part.equals(".")||part.equals(".."))throw new IllegalArgumentException();
    }
    File local(String path)throws IOException{
        validate(path);
        if(path.equals("shared")||path.startsWith("shared/"))throw new IllegalArgumentException("Use file tools for shared folder");
        File base=root;
        String relative=path;
        if(path.equals("storage")||path.startsWith("storage/")){
            if(!android.os.Environment.isExternalStorageManager())throw new SecurityException("All files access required");
            base=android.os.Environment.getExternalStorageDirectory().getCanonicalFile();
            relative=path.equals("storage")?"":path.substring(8);
        }
        File step=base;
        if(!relative.isEmpty())for(String part:relative.split("/")){
            step=new File(step,part);
            if(java.nio.file.Files.isSymbolicLink(step.toPath()))throw new SecurityException("Symbolic link not supported");
        }
        File f=new File(base,relative).getCanonicalFile();
        if(!f.equals(base)&&!f.getPath().startsWith(base.getPath()+File.separator))throw new SecurityException("Outside allowed storage");
        return f;
    }
    private static boolean shared(String p){return p.equals("shared")||p.startsWith("shared/");}
    private Uri tree(){
        String s=ctx.getSharedPreferences("control_settings",Context.MODE_PRIVATE).getString("tree","");
        if(s.isEmpty())throw new SecurityException("Shared folder not granted");
        return Uri.parse(s);
    }
    private Uri find(Uri parent,String name)throws Exception{
        Uri tree=tree();
        String id=DocumentsContract.getDocumentId(parent);
        Uri children=DocumentsContract.buildChildDocumentsUriUsingTree(tree,id);
        try(Cursor cur=ctx.getContentResolver().query(children,new String[]{
            DocumentsContract.Document.COLUMN_DOCUMENT_ID,DocumentsContract.Document.COLUMN_DISPLAY_NAME},null,null,null)){
            if(cur!=null)while(cur.moveToNext())if(name.equals(cur.getString(1)))return DocumentsContract.buildDocumentUriUsingTree(tree,cur.getString(0));
        }
        return null;
    }
    private Uri document(String path,boolean create)throws Exception{
        validate(path);
        Uri tree=tree();
        Uri doc=DocumentsContract.buildDocumentUriUsingTree(tree,DocumentsContract.getTreeDocumentId(tree));
        if(path.equals("shared"))return doc;
        String[] parts=path.substring(7).split("/");
        for(int i=0;i<parts.length;i++){
            Uri next=find(doc,parts[i]);
            if(next==null&&create&&i==parts.length-1)next=DocumentsContract.createDocument(ctx.getContentResolver(),doc,"application/octet-stream",parts[i]);
            if(next==null)throw new FileNotFoundException();
            doc=next;
        }
        return doc;
    }
    JSONObject list(String path)throws Exception{
        validate(path);JSONArray items=new JSONArray();
        if(shared(path)){
            Uri doc=document(path,false);Uri children=DocumentsContract.buildChildDocumentsUriUsingTree(tree(),DocumentsContract.getDocumentId(doc));
            try(Cursor c=ctx.getContentResolver().query(children,new String[]{
                DocumentsContract.Document.COLUMN_DISPLAY_NAME,DocumentsContract.Document.COLUMN_MIME_TYPE,DocumentsContract.Document.COLUMN_SIZE},null,null,null)){
                if(c!=null)while(c.moveToNext()&&items.length()<200){
                    items.put(new JSONObject().put("name",c.getString(0)).put("directory",DocumentsContract.Document.MIME_TYPE_DIR.equals(c.getString(1))).put("size",c.isNull(2)?-1:c.getLong(2)));
                }
            }
        }else{
            File[] files=local(path).listFiles();
            if(files==null)throw new IOException("Directory unavailable");
            Arrays.sort(files,Comparator.comparing(File::getName));
            for(File f:files){if(items.length()>=200)break;
                if(path.isEmpty()&&(f.getName().equals("storage")||f.getName().equals("shared")))continue;
                File safe=local(path.isEmpty()?f.getName():path+"/"+f.getName());
                items.put(new JSONObject().put("name",f.getName()).put("directory",safe.isDirectory()).put("size",safe.isFile()?safe.length():0));
            }
            if(path.isEmpty()&&android.os.Environment.isExternalStorageManager())
                items.put(new JSONObject().put("name","storage").put("directory",true).put("size",0));
            if(path.isEmpty()&&!ctx.getSharedPreferences("control_settings",Context.MODE_PRIVATE).getString("tree","").isEmpty())items.put(new JSONObject().put("name","shared").put("directory",true).put("size",0));
        }
        return new JSONObject().put("items",items);
    }
    private static JSONObject readResult(byte[] buffer,int n,long offset,boolean eof)throws Exception{
        return new JSONObject().put("data",Base64.encodeToString(Arrays.copyOf(buffer,n),Base64.NO_WRAP)).put("offset",offset+n).put("eof",eof);
    }
    JSONObject read(String path,long offset,int length)throws Exception{
        validate(path);if(path.equals("storage")||path.equals("shared"))throw new IllegalArgumentException("File required");if(offset<0||offset>64L*1024*1024||length<1||length>MAX_CHUNK)throw new IllegalArgumentException();
        byte[] buf=new byte[length];
        if(shared(path)){
            try(ParcelFileDescriptor fd=ctx.getContentResolver().openFileDescriptor(document(path,false),"r")){
                if(fd==null)throw new FileNotFoundException();
                try(FileInputStream in=new ParcelFileDescriptor.AutoCloseInputStream(fd)){
                    FileChannel ch=in.getChannel();ch.position(offset);
                    int n=ch.read(ByteBuffer.wrap(buf));if(n<0)n=0;
                    return readResult(buf,n,offset,ch.position()>=ch.size());
                }
            }
        }
        try(RandomAccessFile f=new RandomAccessFile(local(path),"r")){
            if(offset>f.length())throw new IllegalArgumentException("Offset");
            f.seek(offset);int n=f.read(buf);if(n<0)n=0;return readResult(buf,n,offset,f.getFilePointer()>=f.length());
        }
    }
    JSONObject write(String path,long offset,String encoded)throws Exception{
        validate(path);if(path.equals("storage")||path.equals("shared"))throw new IllegalArgumentException("File required");if(offset<0||offset>64L*1024*1024||encoded.length()>32768)throw new IllegalArgumentException();
        byte[] bytes=Base64.decode(encoded,Base64.NO_WRAP);if(bytes.length>MAX_CHUNK||offset+bytes.length>64L*1024*1024)throw new IllegalArgumentException();
        if(shared(path)){
            try(ParcelFileDescriptor fd=ctx.getContentResolver().openFileDescriptor(document(path,offset==0),offset==0?"rwt":"rw")){
                if(fd==null)throw new FileNotFoundException();
                try(FileOutputStream out=new ParcelFileDescriptor.AutoCloseOutputStream(fd)){
                    FileChannel ch=out.getChannel();if(ch.size()!=offset)throw new IllegalArgumentException("Offset mismatch");
                    ch.position(offset);ByteBuffer buffer=ByteBuffer.wrap(bytes);while(buffer.hasRemaining())ch.write(buffer);ch.force(true);
                }
            }
        }else{
            File file=local(path);
            File parent=file.getParentFile();if(parent==null||(!parent.isDirectory()&&!parent.mkdirs()))throw new IOException("Parent");
            try(RandomAccessFile f=new RandomAccessFile(file,"rw")){
                if(offset==0)f.setLength(0);
                if(f.length()!=offset)throw new IllegalArgumentException("Offset mismatch");
                f.seek(offset);f.write(bytes);f.getFD().sync();
            }
        }
        return new JSONObject().put("written",bytes.length).put("offset",offset+bytes.length);
    }
    private static String readBounded(InputStream in)throws IOException{
        ByteArrayOutputStream out=new ByteArrayOutputStream();
        byte[] b=new byte[4096];int n;
        while((n=in.read(b))!=-1){int left=32768-out.size();if(left>0)out.write(b,0,Math.min(left,n));}
        return new String(out.toByteArray(),StandardCharsets.UTF_8);
    }
    JSONObject terminal(JSONArray args)throws Exception{
        if(args.length()<1||args.length()>16)throw new IllegalArgumentException();
        String cmd=args.getString(0);
        if(!Arrays.asList("pwd","ls","cat","echo","date","uname","id","df","wc","sha256sum").contains(cmd))throw new IllegalArgumentException();
        ArrayList<String> argv=new ArrayList<>();argv.add("/system/bin/"+cmd);
        if(Arrays.asList("ls","cat","wc","sha256sum").contains(cmd)){
            if(args.length()>2||(!cmd.equals("ls")&&args.length()!=2))throw new IllegalArgumentException();
            if(args.length()==2)argv.add(local(args.getString(1)).getAbsolutePath());
        }else if(cmd.equals("echo")){
            for(int i=1;i<args.length();i++){String a=args.getString(i);if(a.length()>512||a.indexOf(0)>=0)throw new IllegalArgumentException();argv.add(a);}
        }else if(args.length()!=1)throw new IllegalArgumentException();
        Process p=new ProcessBuilder(argv).directory(root).start();
        ExecutorService pool=Executors.newFixedThreadPool(2);
        try{
            p.getOutputStream().close();
            Future<String> stdout=pool.submit(()->readBounded(p.getInputStream()));
            Future<String> stderr=pool.submit(()->readBounded(p.getErrorStream()));
            if(!p.waitFor(8,TimeUnit.SECONDS)){p.destroyForcibly();throw new TimeoutException();}
            String out=stdout.get(2,TimeUnit.SECONDS),err=stderr.get(2,TimeUnit.SECONDS);
            return new JSONObject().put("stdout",out).put("stderr",err).put("exit_code",p.exitValue());
        }finally{if(p.isAlive())p.destroyForcibly();pool.shutdownNow();}
    }
}
