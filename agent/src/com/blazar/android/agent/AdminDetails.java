package com.blazar.android.agent;

import java.util.*;
import java.util.regex.*;

/** Strict selected fields only. No raw dump, PID, path, account data or permission flags. */
final class AdminDetails {
    private static final String PERMISSION="[A-Za-z0-9_][A-Za-z0-9_.]{0,199}";
    private static final long MAX_SAFE=9007199254740991L;
    private static final Pattern GRANT=Pattern.compile("^("+PERMISSION+"): granted=(true|false)(?:,.*)?$");
    private static int indent(String s){int i=0;while(i<s.length()&&Character.isWhitespace(s.charAt(i)))i++;return i;}
    private static Long num(String s){
        try{long n=Long.parseLong(s);return n>=0&&n<=MAX_SAFE?n:null;}catch(NumberFormatException e){return null;}
    }
    private static Long field(String line,String name){
        Matcher m=Pattern.compile("(?:^|\\s)"+name+"=([0-9]+)(?:\\s|$)").matcher(line);
        return m.find()?num(m.group(1)):null;
    }
    private static Boolean flag(String line,String name){
        Matcher m=Pattern.compile("(?:^|\\s)"+name+"=(true|false)(?:\\s|$)").matcher(line);
        return m.find()?Boolean.valueOf(m.group(1)):null;
    }
    private static Map<String,Object> emptyProfile(){
        Map<String,Object> d=new LinkedHashMap<>();
        for(String k:new String[]{"version_name","version_code","min_sdk","target_sdk","installed","hidden","suspended","stopped","enabled_state"})d.put(k,null);
        d.put("requested_permissions",new TreeSet<String>());
        d.put("install_permissions",new TreeMap<String,Boolean>());
        d.put("runtime_permissions",new TreeMap<String,Boolean>());
        return d;
    }
    @SuppressWarnings("unchecked")
    static Map<String,Object> profile(String pkg,String raw){
        Map<String,Object> d=emptyProfile();
        Set<String> requested=(Set<String>)d.get("requested_permissions");
        Map<String,Boolean> installed=(Map<String,Boolean>)d.get("install_permissions"),runtime=(Map<String,Boolean>)d.get("runtime_permissions");
        boolean found=false,userSeen=false,user0=false;
        int packageIndent=-1,sectionIndent=-1;
        String section="";
        for(String line:raw.split("\\r?\\n")){
            String t=line.trim();
            if(t.isEmpty())continue;
            int i=indent(line);
            if(!found){
                if(t.startsWith("Package ["+pkg+"] (")||t.equals("Package ["+pkg+"]:")){found=true;packageIndent=i;}
                continue;
            }
            if(i<=packageIndent||t.startsWith("Package ["))break;
            if(t.matches("User [0-9]+:.*")){
                section="";userSeen=true;user0=t.startsWith("User 0:");
                if(user0&&t.contains("installed=")){
                    for(String k:new String[]{"installed","hidden","suspended","stopped"})d.put(k,flag(t,k));
                    d.put("enabled_state",field(t,"enabled"));
                }
                continue;
            }
            if(!section.isEmpty()&&i<=sectionIndent)section="";
            if(!userSeen&&t.startsWith("versionName=")){
                String v=t.substring(12);
                if(v.length()<=128&&!v.matches(".*[\\p{Cntrl}].*"))d.put("version_name",v);
            }else if(!userSeen&&t.startsWith("versionCode=")){
                d.put("version_code",field(t,"versionCode"));d.put("min_sdk",field(t,"minSdk"));d.put("target_sdk",field(t,"targetSdk"));
            }else if(!userSeen&&t.equals("requested permissions:")){section="requested";sectionIndent=i;}
            else if(!userSeen&&t.equals("install permissions:")){section="install";sectionIndent=i;}
            else if(user0&&t.equals("runtime permissions:")){section="runtime";sectionIndent=i;}
            else if(!section.isEmpty()){
                if(section.equals("requested")&&t.matches(PERMISSION)){
                    requested.add(t);
                    if(requested.size()>256)throw new IllegalStateException("Permission count");
                }else if(!section.equals("requested")){
                    Matcher m=GRANT.matcher(t);
                    if(m.matches()){
                        Map<String,Boolean> dest=section.equals("install")?installed:runtime;
                        dest.put(m.group(1),Boolean.valueOf(m.group(2)));
                        if(dest.size()>256)throw new IllegalStateException("Permission count");
                    }else section="";
                }else section="";
            }
        }
        if(!found||d.get("version_code")==null||!Boolean.TRUE.equals(d.get("installed")))throw new IllegalStateException("Package unavailable");
        for(String key:new String[]{"hidden","suspended","stopped","enabled_state"})
            if(d.get(key)==null)throw new IllegalStateException("Package state unavailable");
        long state=(Long)d.get("enabled_state");
        if(state>4)throw new IllegalStateException("Package state");
        d.put("requested_permissions",new ArrayList<>(requested));
        return d;
    }
    private static boolean target(String pkg,String name){
        return name.equals(pkg)||name.matches(Pattern.quote(pkg)+":[A-Za-z0-9_.-]+");
    }
    static Map<String,Object> resources(String pkg,String memory,String cpu){
        Pattern header=Pattern.compile("^\\*\\* MEMINFO in pid ([0-9]+) \\[([^\\]]+)\\] \\*\\*$");
        Pattern summary=Pattern.compile("^TOTAL PSS:\\s*([0-9]+)\\s+TOTAL RSS:\\s*([0-9]+)\\s+TOTAL SWAP PSS:\\s*([0-9]+)\\s*$");
        Set<String> pids=new HashSet<>();
        long pss=0,rss=0,swap=0;int matched=0,summaries=0;
        boolean selected=false,seenSummary=false,noProcess=false;
        for(String line:memory.split("\\r?\\n")){
            String t=line.trim();
            if(t.equals("No process found for: "+pkg))noProcess=true;
            Matcher h=header.matcher(t);
            if(h.matches()){
                selected=target(pkg,h.group(2));
                seenSummary=false;
                if(selected){if(!pids.add(h.group(1))||++matched>256)throw new IllegalStateException("Process count");}
                continue;
            }
            Matcher s=summary.matcher(t);
            if(selected&&s.matches()){
                if(seenSummary)throw new IllegalStateException("Duplicate summary");
                Long a=num(s.group(1)),b=num(s.group(2)),c=num(s.group(3));
                if(a==null||b==null||c==null)throw new IllegalStateException("Memory value");
                pss=Math.addExact(pss,a);rss=Math.addExact(rss,b);swap=Math.addExact(swap,c);
                if(pss>MAX_SAFE||rss>MAX_SAFE||swap>MAX_SAFE)throw new IllegalStateException("Memory bound");
                seenSummary=true;summaries++;
            }
        }
        if((matched==0&&!noProcess)||matched!=summaries||(noProcess&&matched!=0))
            throw new IllegalStateException("Memory format unavailable");
        Map<String,Object> d=new LinkedHashMap<>();
        d.put("process_count",matched);
        d.put("pss_kib",matched==0?null:pss);
        d.put("rss_kib",matched==0?null:rss);
        d.put("swap_pss_kib",matched==0?null:swap);
        d.put("cpu_percent",null);d.put("cpu_sample_age_ms",null);d.put("cpu_sample_duration_ms",null);
        if(matched==0||cpu==null)return d;
        Pattern window=Pattern.compile("^CPU usage from ([0-9]+)ms to ([0-9]+)ms ago(?:\\s.*)?$");
        Pattern row=Pattern.compile("^\\s*\\+?([0-9]+(?:\\.[0-9]+)?)%\\s+([0-9]+)/("+Pattern.quote(pkg)+"(?::[A-Za-z0-9_.-]+)?):\\s.*$");
        Long age=null,duration=null;double usage=0;Set<String> seen=new HashSet<>();
        for(String line:cpu.split("\\r?\\n")){
            Matcher w=window.matcher(line.trim());
            if(w.matches()){
                Long start=num(w.group(1)),end=num(w.group(2));
                if(start!=null&&end!=null&&start>end&&start-end<=600000){age=end;duration=start-end;}
            }
            Matcher r=row.matcher(line);
            if(r.matches()&&pids.contains(r.group(2))&&seen.add(r.group(2))){
                usage+=Double.parseDouble(r.group(1));
            }
        }
        if(age!=null&&duration!=null){
            d.put("cpu_sample_age_ms",age);d.put("cpu_sample_duration_ms",duration);
            // A missing process row or stale sample is not zero CPU. Sum only matched PIDs.
            if(seen.equals(pids)&&age<=300000&&Double.isFinite(usage)&&usage<=12800)
                d.put("cpu_percent",Math.round(usage*100.0)/100.0);
        }
        return d;
    }
}
