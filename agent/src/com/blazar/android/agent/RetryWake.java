package com.blazar.android.agent;

import java.util.concurrent.TimeUnit;

/** Signals only retry waits. Never interrupts or cancels an active command or HTTP request. */
final class RetryWake {
    private long generation;
    synchronized long snapshot(){return generation;}
    synchronized void signal(){generation++;notifyAll();}
    synchronized boolean awaitChange(long observed,long timeoutMillis)throws InterruptedException{
        long duration=TimeUnit.MILLISECONDS.toNanos(timeoutMillis);
        long begin=System.nanoTime();
        while(generation==observed){
            long remaining=duration-(System.nanoTime()-begin);
            if(remaining<=0)return false;
            TimeUnit.NANOSECONDS.timedWait(this,remaining);
        }
        return true;
    }
}
