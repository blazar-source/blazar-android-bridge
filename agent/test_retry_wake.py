"""Exercise the actual Java retry-wake implementation with no Android stubs."""
from pathlib import Path
import subprocess,tempfile
root=Path(__file__).resolve().parent
source=root/"src/com/blazar/android/agent/RetryWake.java"
test="""
package com.blazar.android.agent;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;
public class RetryWakeFixture {
  static void check(boolean b,String label){if(!b)throw new AssertionError(label);}
  public static void main(String[] args)throws Exception{
    RetryWake w=new RetryWake();
    long a=w.snapshot();
    check(!w.awaitChange(a,25),"timeout without signal");
    w.signal();
    check(w.awaitChange(a,1000),"signal before wait");
    long b=w.snapshot();
    CountDownLatch entered=new CountDownLatch(1);
    FutureTask<Boolean> f=new FutureTask<>(()->{entered.countDown();return w.awaitChange(b,30000);});
    Thread t=new Thread(f);t.start();entered.await();w.signal();
    check(f.get(2,TimeUnit.SECONDS),"wake a long wait");
    long c=w.snapshot();
    check(!w.awaitChange(c,25),"signal consumed per attempt");
    AtomicBoolean interrupted=new AtomicBoolean();
    CountDownLatch started=new CountDownLatch(1);
    Thread cancel=new Thread(()->{
      started.countDown();
      try{w.awaitChange(c,30000);}catch(InterruptedException e){interrupted.set(true);}
    });
    cancel.start();started.await();cancel.interrupt();cancel.join(2000);
    check(interrupted.get()&&!cancel.isAlive(),"owner stop interrupts wait");
    AtomicBoolean activeInterrupted=new AtomicBoolean();
    CountDownLatch active=new CountDownLatch(1),complete=new CountDownLatch(1);
    Thread command=new Thread(()->{
      active.countDown();
      try{complete.await();}catch(InterruptedException e){activeInterrupted.set(true);}
    });
    command.start();active.await();w.signal();complete.countDown();command.join(2000);
    check(!activeInterrupted.get()&&!command.isAlive(),"signal does not interrupt active work");
    System.out.println("RETRY_WAKE_6_CASES_PASS");
  }
}
"""
with tempfile.TemporaryDirectory() as tmp:
    t=Path(tmp)/"RetryWakeFixture.java"
    t.write_text(test,encoding="utf-8")
    subprocess.run(["javac","--release","8","-d",tmp,str(source),str(t)],check=True)
    subprocess.run(["java","-cp",tmp,"com.blazar.android.agent.RetryWakeFixture"],check=True)
