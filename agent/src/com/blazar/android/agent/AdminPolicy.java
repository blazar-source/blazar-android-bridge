package com.blazar.android.agent;

import java.util.Arrays;

/** Shared fixed-command policy. No caller-provided shell, paths or arbitrary argv. */
final class AdminPolicy {
    static boolean packageName(String p){
        return p!=null&&p.length()<=200&&p.matches("[A-Za-z0-9_]+(?:\\.[A-Za-z0-9_]+)+");
    }
    static boolean mutation(String a){
        return "app_stop".equals(a)||"app_enable".equals(a)||"app_disable".equals(a);
    }
    static boolean protectedPackage(String p){
        return "com.blazar.android.agent".equals(p)||"moe.shizuku.privileged.api".equals(p)
            ||"com.termux".equals(p)||p.startsWith("com.termux.")
            ||"com.topjohnwu.magisk".equals(p);
    }
    static String[] command(String a,String p){
        if(a==null||p==null)throw new IllegalArgumentException("Arguments");
        if(mutation(a)||"app_info".equals(a)||"app_profile".equals(a)||"app_resources".equals(a)){
            if(!packageName(p))throw new IllegalArgumentException("Package");
            if(mutation(a)&&protectedPackage(p))throw new SecurityException("Protected package");
            switch(a){
                case "app_info":
                case "app_profile":return new String[]{"/system/bin/dumpsys","package",p};
                case "app_resources":return new String[]{"/system/bin/dumpsys","meminfo",p};
                case "app_stop":return new String[]{"/system/bin/am","force-stop","--user","0",p};
                case "app_enable":return new String[]{"/system/bin/pm","enable","--user","0",p};
                case "app_disable":return new String[]{"/system/bin/pm","disable-user","--user","0",p};
            }
        }
        if(!p.isEmpty())throw new IllegalArgumentException("Unexpected package");
        switch(a){
            case "identity":return new String[]{"/system/bin/id"};
            case "memory":return new String[]{"/system/bin/cat","/proc/meminfo"};
            case "display":return new String[]{"/system/bin/wm","size"};
            case "density":return new String[]{"/system/bin/wm","density"};
            case "packages":return new String[]{"/system/bin/pm","list","packages","--user","0"};
            case "user_packages":return new String[]{"/system/bin/pm","list","packages","-3","--user","0"};
            default:throw new IllegalArgumentException("Unsupported admin operation");
        }
    }
    static boolean containsPackage(String output,String p){
        for(String line:output.split("\\r?\\n"))if(line.trim().equals("package:"+p))return true;
        return false;
    }
    static String safeOutput(String a,String p,String output){
        StringBuilder out=new StringBuilder();
        boolean inPackage=false, permissions=false,seen=false;
        for(String raw:output.split("\\r?\\n")){
            String line=raw.trim();
            if("memory".equals(a)){
                if(line.matches("(MemTotal|MemAvailable|SwapTotal|SwapFree):\\s+[0-9]+\\s+kB"))out.append(line).append('\n');
            }else if("packages".equals(a)||"user_packages".equals(a)){
                if(line.startsWith("package:")&&packageName(line.substring(8)))out.append(line).append('\n');
            }else if("app_info".equals(a)){
                if(line.startsWith("Package [")){
                    inPackage=line.startsWith("Package ["+p+"]");
                    permissions=false;
                    if(inPackage)seen=true;
                    continue;
                }
                if(!inPackage)continue;
                if(line.startsWith("versionName=")||line.startsWith("versionCode=")){
                    out.append(line,0,Math.min(200,line.length())).append('\n');
                }else if(line.startsWith("User 0:")&&line.contains("installed=")){
                    for(String field:line.split("\\s+")){
                        if(field.matches("(installed|hidden|suspended|stopped|enabled)=(true|false|[0-9]+)"))out.append(field).append('\n');
                    }
                }else if(line.equals("requested permissions:")||line.equals("runtime permissions:")||line.equals("install permissions:")){
                    permissions=true;out.append(line).append('\n');
                }else if(permissions&&line.matches("[A-Za-z0-9_.]{1,200}(: granted=(true|false)(, flags=\\[.*\\])?)?")){
                    // Keep only names and grant status, not app data or arbitrary dump text.
                    int comma=line.indexOf(',');
                    out.append(comma<0?line:line.substring(0,comma)).append('\n');
                }else permissions=false;
            }else{
                out.append(line,0,Math.min(line.length(),1024)).append('\n');
            }
        }
        if("app_info".equals(a)&&!seen)return "";
        return out.toString();
    }
}
