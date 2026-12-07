package com.blazar.android.agent;

import java.io.IOException;

/**
 * One in-memory signed result, never a command or a persistent payload queue.
 * A single command worker owns flush/stage; stop may be called by the service.
 * Retries reuse identical bytes and never claim/execute another command first.
 */
final class CommandResultDelivery {
    static final int MAX_ATTEMPTS=4;
    static final long MAX_AGE_MS=60000L;
    static final class PermanentFailure extends IOException {
        PermanentFailure(String message){super(message);}
    }
    interface Sender { void send(String body)throws Exception; }
    private static final class Pending {
        final String device,body;
        final long ready;
        int attempts;
        Pending(String device,String body,long ready){this.device=device;this.body=body;this.ready=ready;}
    }
    private Pending pending;
    private boolean stopped;
    synchronized void stage(String device,String body,long now)throws IOException{
        if(stopped)throw new IOException("Result delivery stopped");
        if(pending!=null)throw new IOException("Pending result not reconciled");
        if(device==null||!device.matches("[A-Za-z0-9_-]{43}")||body==null||body.isEmpty()
                ||body.length()>1048576||now<0)throw new IOException("Invalid result envelope");
        pending=new Pending(device,body,now);
    }
    synchronized void discard(){pending=null;}
    synchronized void stop(){stopped=true;pending=null;}
    private synchronized void clear(Pending p){if(pending==p)pending=null;}
    boolean flush(String device,long now,Sender sender)throws Exception{
        Pending p;
        synchronized(this){
            p=pending;
            if(stopped||p==null)return false;
            if(!p.device.equals(device)||now<p.ready||now-p.ready>=MAX_AGE_MS||p.attempts>=MAX_ATTEMPTS){
                pending=null;
                return false;
            }
            p.attempts++;
        }
        try{
            sender.send(p.body);
        }catch(PermanentFailure e){
            clear(p);
            throw e;
        }catch(Exception e){
            if(p.attempts>=MAX_ATTEMPTS)clear(p);
            throw e;
        }
        clear(p);
        return true;
    }
}
