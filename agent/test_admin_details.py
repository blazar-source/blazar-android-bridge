"""Host fixtures for the actual Java admin parsers."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parent
src=root/"src/com/blazar/android/agent"
test=r"""
package com.blazar.android.agent;
import java.util.*;
public class AdminDetailsFixture {
 static final String P="org.example.fixture";
 static void check(boolean b,String label){if(!b)throw new AssertionError(label);}
 static void unavailable(Runnable r){
    try{r.run();throw new AssertionError("Expected unavailable");}
    catch(IllegalStateException expected){}
 }
 static String head(String pid,String pkg){return "** MEMINFO in pid "+pid+" ["+pkg+"] **\n";}
 static String mem(long p,long r,long s){return " TOTAL PSS: "+p+" TOTAL RSS: "+r+" TOTAL SWAP PSS: "+s+"\n";}
 public static void main(String[] args){
    String dump="Packages:\n  Package ["+P+"] (abc):\n"
      +"    versionName=1.2.3\n    versionCode=42 minSdk=23 targetSdk=36\n"
      +"    requested permissions:\n      android.permission.CAMERA\n      android.permission.INTERNET\n"
      +"    install permissions:\n      android.permission.INTERNET: granted=true, flags=[ USER_SET ]\n"
      +"    User 0: installed=true hidden=false suspended=false stopped=false enabled=0 ceDataInode=123\n"
      +"      runtime permissions:\n        android.permission.CAMERA: granted=false, flags=[ USER_FIXED ]\n"
      +"    User 10: installed=true hidden=false suspended=false stopped=false enabled=1\n"
      +"      runtime permissions:\n        android.permission.CAMERA: granted=true\n        android.permission.READ_CONTACTS: granted=true\n"
      +"  Package ["+P+".other] (bad):\n    versionName=bad\n";
    Map<String,Object> d=AdminDetails.profile(P,dump);
    check(d.get("version_name").equals("1.2.3")&&d.get("version_code").equals(42L),"version");
    check(d.get("target_sdk").equals(36L)&&d.get("enabled_state").equals(0L),"sdk and user0");
    check(d.get("requested_permissions").equals(Arrays.asList("android.permission.CAMERA","android.permission.INTERNET")),"permissions");
    check(d.get("runtime_permissions").equals(Collections.singletonMap("android.permission.CAMERA",false)),"exclude other users");
    check(d.get("install_permissions").equals(Collections.singletonMap("android.permission.INTERNET",true)),"install permissions");
    check(!d.toString().contains("ceDataInode")&&!d.toString().contains("USER_FIXED"),"exclude raw flags");
    unavailable(()->AdminDetails.profile(P+".absent",dump));
    unavailable(()->AdminDetails.profile(P,dump.replace("installed=true hidden=false suspended=false stopped=false enabled=0","installed=false hidden=false suspended=false stopped=false enabled=0")));
    String memory=head("123",P)+mem(10,20,1)+head("124",P+":worker")+mem(40,50,2)+head("777",P+".evil")+mem(999,999,999);
    String cpu="CPU usage from 5500ms to 500ms ago (fixture):\n  10.1% 123/"+P+": 10% user\n  2.4% 124/"+P+":worker: 1% user\n  500% 777/"+P+".evil: 500% user\n";
    d=AdminDetails.resources(P,memory,cpu);
    check(d.get("process_count").equals(2)&&d.get("pss_kib").equals(50L)&&d.get("rss_kib").equals(70L)&&d.get("swap_pss_kib").equals(3L),"exact package memory");
    check(d.get("cpu_percent").equals(12.5)&&d.get("cpu_sample_age_ms").equals(500L)&&d.get("cpu_sample_duration_ms").equals(5000L),"CPU window");
    check(AdminDetails.resources(P,memory,cpu.replace("500ms ago","400000ms ago").replace("5500ms","405000ms")).get("cpu_percent")==null,"stale CPU");
    check(AdminDetails.resources(P,memory,cpu.replace("124/","125/")).get("cpu_percent")==null,"missing PID not zero");
    d=AdminDetails.resources(P,"No process found for: "+P+"\n",cpu);
    check(d.get("process_count").equals(0)&&d.get("pss_kib")==null&&d.get("cpu_percent")==null,"no process");
    unavailable(()->AdminDetails.resources(P,head("123",P),""));
    unavailable(()->AdminDetails.resources(P,head("123",P+".evil")+mem(3,4,0),""));
    unavailable(()->AdminDetails.resources(P,head("123",P)+mem(1,2,0)+mem(3,4,0),""));
    check(AdminPolicy.command("app_profile",P)[1].equals("package"),"profile command");
    check(AdminPolicy.command("app_resources",P)[1].equals("meminfo"),"resource command");
    try{AdminPolicy.command("app_resources",P+";id");throw new AssertionError("Injection");}
    catch(IllegalArgumentException expected){}
    System.out.println("ADMIN_DETAILS_JAVA_PASS");
 }
}
"""
with tempfile.TemporaryDirectory() as td:
 p=Path(td)/"AdminDetailsFixture.java"
 p.write_text(test,encoding="utf8")
 subprocess.run(["javac","--release","8","-d",td,str(src/"AdminDetails.java"),str(src/"AdminPolicy.java"),str(p)],check=True)
 subprocess.run(["java","-cp",td,"com.blazar.android.agent.AdminDetailsFixture"],check=True)
