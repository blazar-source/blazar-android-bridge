"""Actual Java trace model: phase evidence, bounded privacy, retention."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parent
src=root/"src/com/blazar/android/agent/DeliveryTrace.java"
fixture=r"""
package com.blazar.android.agent;
public final class DeliveryTraceFixture {
    static final String A="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    static void check(boolean b,String label){if(!b)throw new AssertionError(label);}
    public static void main(String[] args)throws Exception{
        DeliveryTrace t=new DeliveryTrace();
        t.record(A,"received",0,0,100);
        t.record(A,"processing",0,0,101);
        t.record(A,"result_ready",0,0,102);
        t.record(A,"staged",0,0,103);
        t.record(A,"sending",1,0,104);
        t.record(A,"transport_error",1,503,105);
        DeliveryTrace.Entry e=t.snapshot(106).get(0);
        check(e.seen==31&&e.phase.equals("transport_error")&&e.http==503,"fault phase");
        t.record(A,"sending",2,0,107);
        t.record(A,"acknowledged",2,200,108);
        String raw=t.encode(109);
        check(!raw.contains(A)&&raw.contains(DeliveryTrace.fingerprint(A)),"hash only");
        DeliveryTrace restored=DeliveryTrace.decode(raw,109);
        e=restored.snapshot(109).get(0);
        check(e.seen==63&&e.attempts==2&&e.http==200&&e.phase.equals("acknowledged"),"roundtrip");
        check(restored.snapshot(108+DeliveryTrace.RETENTION_MS).isEmpty(),"retention");
        check(DeliveryTrace.decode(raw+"invalid",109).snapshot(109).isEmpty(),"corruption");
        check(DeliveryTrace.decode(raw,99).snapshot(99).isEmpty(),"clock regression");
        t=new DeliveryTrace();
        for(int i=0;i<40;i++)t.record(String.format(java.util.Locale.ROOT,"%043d",i),"received",0,0,100+i);
        check(t.snapshot(140).size()==32&&t.encode(140).length()<DeliveryTrace.MAX_ENCODED,"capacity");
        try{t.record(A,"arbitrary text",0,0,141);throw new AssertionError("phase");}
        catch(IllegalArgumentException expected){}
        System.out.println("DELIVERY_TRACE_8_CASES_PASS");
    }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    path=Path(tmp)/"DeliveryTraceFixture.java"
    path.write_text(fixture,encoding="utf-8")
    subprocess.run(["javac","--release","8","-d",tmp,str(src),str(path)],check=True)
    subprocess.run(["java","-cp",tmp,"com.blazar.android.agent.DeliveryTraceFixture"],check=True)
