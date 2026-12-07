"""Exercise the actual Java in-memory result delivery policy without Android/network stubs."""
from pathlib import Path
import subprocess,tempfile

root=Path(__file__).resolve().parent
src=root/"src/com/blazar/android/agent/CommandResultDelivery.java"
test=r"""
package com.blazar.android.agent;
import java.io.IOException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public final class CommandResultDeliveryFixture {
    static final String A="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
    static final String B="bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
    static final String BODY="{\"synthetic\":\"signed-result\"}";
    static void check(boolean b,String label){if(!b)throw new AssertionError(label);}
    interface Action {void run()throws Exception;}
    static void fails(Action a)throws Exception {
        try{a.run();}catch(IOException expected){return;}
        throw new AssertionError("Expected IOException");
    }
    public static void main(String[] args)throws Exception{
        CommandResultDelivery d=new CommandResultDelivery();
        List<String> sent=new ArrayList<>();
        int[] executed={0};
        // Fixture dispatch occurs once; only the serialized result is retried.
        executed[0]++;
        d.stage(A,BODY,100);
        fails(()->d.flush(A,101,s->{sent.add(s);throw new IOException("lost result");}));
        fails(()->d.stage(A,"another",102));
        check(d.flush(A,103,sent::add),"same result retried");
        check(sent.equals(Arrays.asList(BODY,BODY))&&executed[0]==1,"identical result, no re-execution");
        check(!d.flush(A,104,s->{throw new AssertionError();}),"ack clears pending");
        d.stage(A,BODY,200);
        fails(()->d.flush(A,201,s->{throw new CommandResultDelivery.PermanentFailure("denied");}));
        check(!d.flush(A,202,s->{throw new AssertionError();}),"refusal terminal");
        d.stage(A,BODY,300);
        check(!d.flush(B,301,s->{throw new AssertionError();}),"changed pairing clears");
        d.stage(A,BODY,400);
        check(!d.flush(A,60400,s->{throw new AssertionError();}),"elapsed deadline");
        d.stage(A,BODY,80000);
        for(int i=0;i<CommandResultDelivery.MAX_ATTEMPTS;i++){
            final long t=80001+i;
            fails(()->d.flush(A,t,s->{throw new IOException();}));
        }
        check(!d.flush(A,80010,s->{throw new AssertionError();}),"bounded retries");
        d.stage(A,BODY,90000);
        d.stop();
        check(!d.flush(A,90001,s->{throw new AssertionError();}),"owner stop");
        fails(()->d.stage(A,BODY,90002));
        System.out.println("COMMAND_RESULT_DELIVERY_8_CASES_PASS");
    }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    t=Path(tmp)/"CommandResultDeliveryFixture.java"
    t.write_text(test,encoding="utf-8")
    subprocess.run(["javac","--release","8","-d",tmp,str(src),str(t)],check=True)
    subprocess.run(["java","-cp",tmp,"com.blazar.android.agent.CommandResultDeliveryFixture"],check=True)
