"""Host fixture for the same Java policy used in the privileged process."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parent
source=root/"src/com/blazar/android/agent/AdminPolicy.java"
test=r"""
package com.blazar.android.agent;
public class AdminFixture {
 public static void main(String[] args){
   if(AdminPolicy.command("identity","").length!=1)throw new AssertionError();
   if(!AdminPolicy.command("app_stop","org.example.fixture")[1].equals("force-stop"))throw new AssertionError();
   String[][] denied={{"exec",""},{"app_stop","org.example;id"},{"app_disable","com.blazar.android.agent"},{"app_stop","com.termux.api"},{"app_enable","moe.shizuku.privileged.api"},{"identity","org.example.fixture"}};
   for(String[] c:denied){
      try{AdminPolicy.command(c[0],c[1]);throw new AssertionError("Accepted invalid input");}
      catch(IllegalArgumentException|SecurityException expected){}
   }
   if(!AdminPolicy.containsPackage("package:org.example.fixture\n","org.example.fixture"))throw new AssertionError();
   if(AdminPolicy.containsPackage("package:org.example.fixture.evil\n","org.example.fixture"))throw new AssertionError();
   String d="Package [org.example.fixture] (123):\n    versionName=1.0\n    User 0: ceDataInode=321 installed=true stopped=false enabled=0\n      runtime permissions:\n        android.permission.CAMERA: granted=false, flags=[ USER_SET ]\n  secret: not exported\n";
   String safe=AdminPolicy.safeOutput("app_info","org.example.fixture",d);
   if(!safe.contains("versionName=1.0")||!safe.contains("installed=true")||!safe.contains("android.permission.CAMERA: granted=false")||safe.contains("ceDataInode")||safe.contains("secret")||safe.contains("USER_SET"))throw new AssertionError(safe);
   System.out.println("ADMIN_JAVA_POLICY_PASS");
 }
}
"""
with tempfile.TemporaryDirectory() as td:
 p=Path(td)/"AdminFixture.java"
 p.write_text(test,encoding="utf8")
 subprocess.run(["javac","--release","8","-d",td,str(source),str(p)],check=True)
 subprocess.run(["java","-cp",td,"com.blazar.android.agent.AdminFixture"],check=True)
