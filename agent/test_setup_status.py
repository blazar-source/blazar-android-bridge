"""Exercise the actual Java first-run presentation policy, no device required."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parent
src=root/"src/com/blazar/android/agent/SetupStatus.java"
fixture=r"""
package com.blazar.android.agent;
public final class SetupStatusFixture {
    public static void main(String[] args){
        for(int mask=0;mask<16;mask++){
            boolean p=(mask&1)!=0,n=(mask&2)!=0,r=(mask&4)!=0,c=(mask&8)!=0;
            SetupStatus.Step step=SetupStatus.next(p,n,r,c);
            SetupStatus.Step expected=!p?SetupStatus.Step.PAIR:!n?SetupStatus.Step.NOTIFICATIONS:
                !r?SetupStatus.Step.START:!c?SetupStatus.Step.CONTROL:SetupStatus.Step.CHECK;
            if(step!=expected||SetupStatus.label(step).isEmpty()||SetupStatus.description(step).isEmpty())
                throw new AssertionError("setup mask "+mask);
        }
        String online="Online - signed heartbeat OK";
        if(!SetupStatus.connection(true,true,online).equals("Heartbeat подтверждён"))throw new AssertionError("heartbeat");
        if(!SetupStatus.connection(false,true,online).equals("Не привязано"))throw new AssertionError("unpaired");
        if(!SetupStatus.connection(true,false,online).equals("Agent остановлен"))throw new AssertionError("stopped");
        if(SetupStatus.connection(true,true,"Retry in 5 s").equals(SetupStatus.connection(true,true,online)))
            throw new AssertionError("retry is not connected");
        System.out.println("SETUP_PRESENTATION_20_CASES_PASS");
    }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/"SetupStatusFixture.java"
    path.write_text(fixture,encoding="utf-8")
    subprocess.run(["javac","--release","8","-encoding","UTF-8","-d",tmp,str(src),str(path)],check=True)
    subprocess.run(["java","-cp",tmp,"com.blazar.android.agent.SetupStatusFixture"],check=True)
