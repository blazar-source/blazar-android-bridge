"""Exercise actual pure Java resume policy without a device or Android stubs."""
from pathlib import Path
import subprocess,tempfile

root=Path(__file__).resolve().parent
source=root/"src/com/blazar/android/agent/ResumePolicy.java"
test="""
package com.blazar.android.agent;
public class ResumePolicyFixture {
 public static void main(String[] args){
  for(int mask=0;mask<16;mask++){
   boolean a=(mask&1)!=0,w=(mask&2)!=0,p=(mask&4)!=0,n=(mask&8)!=0;
   boolean resume=ResumePolicy.mayResume(a,w,p,n);
   if(resume!=(mask==15))throw new AssertionError("resume mask "+mask);
   String expected=!a?"opt_out":!w?"owner_stopped":!p?"not_paired":!n?"notifications_disabled":"ready";
   if(!expected.equals(ResumePolicy.reason(a,w,p,n)))throw new AssertionError("reason mask "+mask);
   if(ResumePolicy.resumeControl(resume,false))throw new AssertionError("disabled control");
   if(ResumePolicy.resumeControl(resume,true)!=resume)throw new AssertionError("control gate");
  }
  System.out.println("RESUME_POLICY_16_CASES_PASS");
 }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    t=Path(tmp)/"ResumePolicyFixture.java"
    t.write_text(test,encoding="utf-8")
    subprocess.run(["javac","--release","8","-d",tmp,str(source),str(t)],check=True)
    subprocess.run(["java","-cp",tmp,"com.blazar.android.agent.ResumePolicyFixture"],check=True)
