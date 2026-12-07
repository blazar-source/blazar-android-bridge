"""Pure Java lifecycle state and package-protection fixtures."""
from pathlib import Path
import tempfile,subprocess
src=Path(__file__).resolve().parent/"src/com/blazar/android/agent"
test=r"""
package com.blazar.android.agent;
public class LifecycleFixture {
 static void check(boolean b,String m){if(!b)throw new AssertionError(m);}
 public static void main(String[] args){
    long t=1000;
    check(AppLifecyclePolicy.removableName("org.example.fixture"),"fixture");
    for(String p:new String[]{"android","com.blazar.android.agent","moe.shizuku.privileged.api","com.termux","com.termux.api","com.topjohnwu.magisk","com.blazar.android.ime","org.example;id"})
      check(!AppLifecyclePolicy.removableName(p),"protected "+p);
    check(AppLifecyclePolicy.canBegin("awaiting_owner",t,t+10,1,1,true),"valid request");
    check(!AppLifecyclePolicy.canBegin("awaiting_owner",t,t+10,1,2,true),"version changed");
    check(!AppLifecyclePolicy.canBegin("awaiting_owner",t,t+10,1,1,false),"control stopped");
    check(!AppLifecyclePolicy.canBegin("submitted",t,t+10,1,1,true),"no replay");
    check(!AppLifecyclePolicy.canBegin("awaiting_owner",t,t-1,1,1,true),"clock reversal");
    check(AppLifecyclePolicy.expire("awaiting_owner",t,t+AppLifecyclePolicy.APPROVAL_MS+1).equals("expired"),"approval expiry");
    check(AppLifecyclePolicy.expire("submitted",t,t+AppLifecyclePolicy.RESULT_MS+1).equals("unknown"),"missing result");
    check(AppLifecyclePolicy.result("submitted",true,false).equals("removed"),"confirmed absent");
    check(AppLifecyclePolicy.result("submitted",true,true).equals("unknown"),"still visible");
    check(AppLifecyclePolicy.result("submitted",false,true).equals("not_removed"),"not removed");
    check(AppLifecyclePolicy.result("submitted",false,false).equals("unknown"),"no false success");
    check(AppLifecyclePolicy.result("awaiting_owner",true,false).equals("awaiting_owner"),"unsolicited result");
    check(AppLifecyclePolicy.result("removed",false,true).equals("removed"),"terminal immutable");
    check(AppLifecyclePolicy.installResult("installed",2L,2L).equals("installed"),"update");
    check(AppLifecyclePolicy.installResult("installed",2L,1L).equals("unknown"),"version mismatch");
    check(AppLifecyclePolicy.installResult("installed",2L,null).equals("installed"),"OS callback authoritative");
    System.out.println("APP_LIFECYCLE_JAVA_PASS");
 }
}
"""
with tempfile.TemporaryDirectory() as td:
 p=Path(td)/"LifecycleFixture.java"
 p.write_text(test,encoding="utf-8")
 subprocess.run(["javac","--release","8","-d",td,str(src/"AdminPolicy.java"),str(src/"AppLifecyclePolicy.java"),str(p)],check=True)
 subprocess.run(["java","-cp",td,"com.blazar.android.agent.LifecycleFixture"],check=True)
