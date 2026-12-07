package com.blazar.android.agent;

import java.io.File;
import java.io.IOException;
import java.nio.file.*;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.*;
import org.json.*;

final class FileManagement {
    private final WorkspaceFiles workspace;
    private static final int MAX_ENTRIES=1000;
    private static final long MAX_COPY_BYTES=64L*1024*1024;
    FileManagement(WorkspaceFiles workspace){this.workspace=workspace;}
    private Path resolve(String path)throws IOException{
        // The existing resolver enforces the workspace or Android-granted primary storage boundary.
        // SAF remains available for the original list/read/write operations.
        return workspace.local(path).toPath();
    }
    private static boolean root(String p){return p.isEmpty()||p.equals("storage")||p.equals("shared");}
    private static void ensureMutable(String p){if(root(p))throw new SecurityException("Storage root");}
    private static void ensureEntry(Path p)throws IOException{
        if(Files.isSymbolicLink(p))throw new IOException("Symbolic link");
        if(!Files.isRegularFile(p,LinkOption.NOFOLLOW_LINKS)&&!Files.isDirectory(p,LinkOption.NOFOLLOW_LINKS))
            throw new IOException("Unsupported file type");
    }
    private static List<Path> entries(Path p,boolean recursive,boolean copy)throws IOException{
        ensureEntry(p);
        if(!Files.isDirectory(p,LinkOption.NOFOLLOW_LINKS))return Collections.singletonList(p);
        ArrayList<Path> out=new ArrayList<>();final long[] bytes={0};
        Files.walkFileTree(p,new SimpleFileVisitor<Path>(){
            private void add(Path x)throws IOException{
                if(out.size()>=MAX_ENTRIES)throw new IOException("Entry limit");
                out.add(x);
            }
            @Override public FileVisitResult preVisitDirectory(Path x,BasicFileAttributes a)throws IOException{
                if(!x.equals(p)&&!recursive)throw new IOException("Recursive permission required");
                add(x);return FileVisitResult.CONTINUE;
            }
            @Override public FileVisitResult visitFile(Path x,BasicFileAttributes a)throws IOException{
                if(!recursive)throw new IOException("Recursive permission required");
                ensureEntry(x);add(x);
                if(copy){bytes[0]+=a.size();if(bytes[0]>MAX_COPY_BYTES)throw new IOException("Copy size limit");}
                return FileVisitResult.CONTINUE;
            }
        });
        return out;
    }
    private static void cleanup(Path p){
        try{
            if(!Files.exists(p,LinkOption.NOFOLLOW_LINKS))return;
            Files.walkFileTree(p,new SimpleFileVisitor<Path>(){
                @Override public FileVisitResult visitFile(Path f,BasicFileAttributes a)throws IOException{Files.deleteIfExists(f);return FileVisitResult.CONTINUE;}
                @Override public FileVisitResult postVisitDirectory(Path d,IOException e)throws IOException{Files.deleteIfExists(d);return FileVisitResult.CONTINUE;}
            });
        }catch(IOException ignored){}
    }
    private static void publish(Path stage,Path target,boolean overwrite)throws IOException{
        if(Files.exists(target,LinkOption.NOFOLLOW_LINKS)){
            if(!overwrite||!Files.isRegularFile(target,LinkOption.NOFOLLOW_LINKS))throw new FileAlreadyExistsException(target.toString());
            Files.move(stage,target,StandardCopyOption.REPLACE_EXISTING);
        }else Files.move(stage,target);
    }
    JSONObject execute(JSONObject args)throws Exception{
        String action=args.getString("action"),path=args.getString("path"),dest=args.getString("destination");
        boolean recursive=args.getBoolean("recursive"),overwrite=args.getBoolean("overwrite");
        Path p=resolve(path);
        if(action.equals("stat")){
            ensureEntry(p);BasicFileAttributes a=Files.readAttributes(p,BasicFileAttributes.class,LinkOption.NOFOLLOW_LINKS);
            return new JSONObject().put("path",path).put("directory",a.isDirectory())
                .put("size",a.isDirectory()?0L:a.size()).put("modified_ms",Math.max(0,a.lastModifiedTime().toMillis()));
        }
        ensureMutable(path);
        int affected=1;
        switch(action){
            case "mkdir":
                Files.createDirectories(p);break;
            case "delete":{
                List<Path> list=entries(p,recursive,false);affected=list.size();
                for(int i=list.size()-1;i>=0;i--)Files.delete(list.get(i));
                break;
            }
            case "copy":
            case "move":{
                ensureMutable(dest);Path target=resolve(dest);
                if(p.equals(target)||target.startsWith(p)||p.startsWith(target))throw new IOException("Overlapping paths");
                if(Files.exists(target,LinkOption.NOFOLLOW_LINKS)&&(!overwrite||!Files.isRegularFile(target,LinkOption.NOFOLLOW_LINKS)||Files.isDirectory(p)))
                    throw new FileAlreadyExistsException(target.toString());
                if(!Files.isDirectory(target.getParent()))throw new IOException("Destination parent missing");
                ensureEntry(p);
                if(action.equals("move")){
                    // A single filesystem rename avoids a partly deleted source on failure.
                    if(android.system.Os.stat(p.toString()).st_dev!=android.system.Os.stat(target.getParent().toString()).st_dev)throw new IOException("Cross-volume move: copy then delete");
                    if(Files.isDirectory(p)&&!recursive)throw new IOException("Recursive permission required");
                    if(overwrite)Files.move(p,target,StandardCopyOption.REPLACE_EXISTING);
                    else Files.move(p,target);
                    break;
                }
                List<Path> list=entries(p,recursive,true);affected=list.size();
                if(Files.isRegularFile(p)&&Files.size(p)>MAX_COPY_BYTES)throw new IOException("Copy size limit");
                Path stage=Files.createTempDirectory(target.getParent(),".blazar-copy-");
                Path content=stage.resolve("content");
                try{
                    for(Path x:list){
                        Path y=content.resolve(p.relativize(x));
                        if(Files.isDirectory(x,LinkOption.NOFOLLOW_LINKS))Files.createDirectory(y);
                        else Files.copy(x,y);
                    }
                    publish(content,target,overwrite);
                }finally{cleanup(stage);}
                break;
            }
            default:throw new IllegalArgumentException("Unknown action");
        }
        return new JSONObject().put("ok",true).put("affected",affected);
    }
}
