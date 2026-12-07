package com.blazar.android.agent;

import android.app.*;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.net.*;
import android.os.IBinder;
import java.util.concurrent.*;
import java.util.concurrent.atomic.AtomicBoolean;

/** Owner-started visible foreground connection and authenticated command channel. */
public final class AgentService extends Service {
    private static final String CHANNEL="blazar-agent-link";
    private static final int ID=401;
    public static final int HEARTBEAT_SECONDS=1800;
    private ScheduledExecutorService worker;
    private ScheduledFuture<?> next;
    private ConnectivityManager connectivity;
    private boolean callbackRegistered;
    private final AtomicBoolean stopped=new AtomicBoolean(false);
    private int failures;
    private volatile AgentCommandLink commands;
    private ExecutorService commandWorker;
    private volatile ScheduledExecutorService supervisorWorker;
    public static volatile String supervisorStatus="Disabled";
    private final RetryWake retryWake=new RetryWake();
    public static volatile String commandStatus="Disabled";
    public static volatile boolean running=false;
    public static volatile boolean controlEnabled=false;
    public static volatile String status="Stopped";
    private final ConnectivityManager.NetworkCallback callback=new ConnectivityManager.NetworkCallback(){
        @Override public void onAvailable(Network network){retryWake.signal();wake();}
        @Override public void onLost(Network network){wake();}
    };
    private Notification notification(String text){
        PendingIntent content=PendingIntent.getActivity(this,0,new Intent(this,MainActivity.class),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        PendingIntent action=PendingIntent.getService(this,1,new Intent(this,AgentService.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        String screen=new AgentRunSettings(this).snapshots()?" | On-demand screenshots allowed":"";
        return new Notification.Builder(this,CHANNEL).setSmallIcon(android.R.drawable.ic_menu_info_details)
            .setContentTitle("BLAZAR Android Agent").setContentText(text+" | Control: "+commandStatus+" | Services: "+supervisorStatus+screen).setContentIntent(content)
            .setOngoing(true).setOnlyAlertOnce(true).addAction(new Notification.Action.Builder(null,"Stop agent",action).build()).build();
    }
    @Override public void onCreate(){
        super.onCreate();
        getSystemService(NotificationManager.class).createNotificationChannel(new NotificationChannel(CHANNEL,"BLAZAR device connection",NotificationManager.IMPORTANCE_LOW));
        worker=Executors.newSingleThreadScheduledExecutor();
        connectivity=getSystemService(ConnectivityManager.class);
    }
    private int restartMode(AgentRunSettings settings){return settings.mayResume()?START_STICKY:START_NOT_STICKY;}
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        AgentRunSettings settings=new AgentRunSettings(this);
        String action=intent==null?"resume":intent.getAction();
        if("stop".equals(action)){
            LifecycleDiagnostics.event(this,"owner_stop");
            settings.stop();
            stopService(new Intent(this,ScreenCaptureService.class));
            stopSelf();return START_NOT_STICKY;
        }
        if("commands-stop".equals(action)){
            settings.setControl(false);stopCommands();
            if(!running){stopSelf();return START_NOT_STICKY;}
            return restartMode(settings);
        }
        if(!settings.allowed()||("resume".equals(action)&&!settings.mayResume())){
            LifecycleDiagnostics.event(this,"start_refused "+settings.resumeReason());
            stopSelf();return START_NOT_STICKY;
        }
        if(running){
            if("settings-changed".equals(action))publish();
            if("commands-start".equals(action)){
                settings.setControl(true);startCommands();
            }else if("resume".equals(action)&&ResumePolicy.resumeControl(settings.mayResume(),settings.wantedControl())){
                startCommands();
            }
            return restartMode(settings);
        }
        if(!"start".equals(action)&&!"resume".equals(action)&&!"commands-start".equals(action)){
            stopSelf();return START_NOT_STICKY;
        }
        if("start".equals(action)||"commands-start".equals(action))settings.start();
        if("commands-start".equals(action))settings.setControl(true);
        status="Connecting";
        if(android.os.Build.VERSION.SDK_INT>=34)startForeground(ID,notification(status),ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(ID,notification(status));
        running=true;
        LifecycleDiagnostics.event(this,"foreground_started");
        connectivity.registerDefaultNetworkCallback(callback);
        callbackRegistered=true;
        wake();
        if("commands-start".equals(action)||ResumePolicy.resumeControl("resume".equals(action)&&settings.mayResume(),settings.wantedControl()))startCommands();
        return restartMode(settings);
    }
    static int retrySeconds(int failures){
        if(failures<=0)return HEARTBEAT_SECONDS;
        return Math.min(300,5*(1<<Math.min(failures-1,6)));
    }
    private void wake(){
        if(stopped.get()||!running)return;
        try{worker.execute(()->schedule(1));}catch(RejectedExecutionException ignored){}
    }
    private void schedule(int seconds){
        if(stopped.get())return;
        if(next!=null)next.cancel(false);
        try{next=worker.schedule(this::tick,seconds,TimeUnit.SECONDS);}
        catch(RejectedExecutionException ignored){}
    }
    private void tick(){
        if(stopped.get())return;
        if(connectivity.getActiveNetwork()==null){
            status="Offline - waiting for network";
            publish();schedule(60);return;
        }
        try{
            boolean recovering=failures>0||!"Online - signed heartbeat OK".equals(status);
            new AgentLink(this).heartbeat();
            failures=0;status="Online - signed heartbeat OK";
            if(recovering)retryWake.signal();
        }catch(Exception e){
            failures=Math.min(failures+1,7);
            status="Retry in "+retrySeconds(failures)+" s";
            LifecycleDiagnostics.transportError("heartbeat",e,retrySeconds(failures));
        }
        if(stopped.get())return;
        publish();schedule(retrySeconds(failures));
    }
    private void startCommands(){
        if(commands!=null||stopped.get())return;
        final AgentCommandLink link=new AgentCommandLink(this);
        commands=link;controlEnabled=true;commandStatus="Connecting";
        LifecycleDiagnostics.event(this,"control_started");publish();
        startSupervisor();
        commandWorker=Executors.newSingleThreadExecutor();
        commandWorker.execute(()->{
            int errors=0;
            while(commands==link&&!Thread.currentThread().isInterrupted()&&!stopped.get()){
                long observed=retryWake.snapshot();
                try{
                    if(!"Listening / connecting".equals(commandStatus)){commandStatus="Listening / connecting";publish();}
                    link.receiveOnce();errors=0;
                }catch(Exception e){
                    if(commands!=link||Thread.currentThread().isInterrupted()||stopped.get())break;
                    if(!"Reconnecting".equals(commandStatus)){commandStatus="Reconnecting";publish();}
                    errors=Math.min(errors+1,7);
                    int delay=retrySeconds(errors);
                    LifecycleDiagnostics.transportError("commands",e,delay);
                    try{
                        if(retryWake.awaitChange(observed,delay*1000L))
                            android.util.Log.i("BlazarNetwork","command retry woken by network recovery");
                    }catch(InterruptedException interrupted){Thread.currentThread().interrupt();break;}
                }
            }
        });
    }
    private void startSupervisor(){
        if(supervisorWorker!=null||stopped.get())return;
        ScheduledExecutorService w=Executors.newSingleThreadScheduledExecutor();
        supervisorWorker=w;
        scheduleSupervisor(w,2);
    }
    private void scheduleSupervisor(ScheduledExecutorService w,int seconds){
        if(supervisorWorker!=w||!controlEnabled||stopped.get())return;
        try{w.schedule(()->{
            if(supervisorWorker!=w||!controlEnabled||stopped.get())return;
            int next=10;
            String value;
            try{
                if(!TermuxWorkloads.supervisorConfigured(this))value="Not configured";
                else if(!TermuxBridge.permitted(this)){value="Termux permission required";next=60;}
                else{
                    org.json.JSONObject r=TermuxWorkloads.supervisorTick(this);
                    if(!"tick".equals(r.optString("state"))){value="Local check unavailable";next=30;}
                    else{
                        int active=r.getInt("active");
                        value=active>0?"Watching "+active:"Idle";next=active>0?10:60;
                    }
                }
            }catch(Exception e){value="Local check unavailable";next=30;}
            if(supervisorWorker!=w||!controlEnabled||stopped.get())return;
            if(!value.equals(supervisorStatus)){supervisorStatus=value;publish();}
            scheduleSupervisor(w,next);
        },seconds,TimeUnit.SECONDS);}
        catch(RejectedExecutionException ignored){}
    }
    private void stopSupervisor(){
        ScheduledExecutorService w=supervisorWorker;
        supervisorWorker=null;supervisorStatus="Disabled";
        if(w!=null)w.shutdownNow();
    }
    private void stopCommands(){
        controlEnabled=false;stopSupervisor();TermuxFileTransfer.pauseAll();AgentCommandLink previous=commands;commands=null;
        if(commandWorker!=null)commandWorker.shutdownNow();
        if(previous!=null)previous.stop();
        commandWorker=null;commandStatus="Disabled";publish();
    }
    private void publish(){
        if(!stopped.get())getSystemService(NotificationManager.class).notify(ID,notification(status));
    }
    @Override public void onDestroy(){
        stopped.set(true);stopCommands();running=false;status="Stopped";
        LifecycleDiagnostics.event(this,"service_destroyed");
        if(callbackRegistered)connectivity.unregisterNetworkCallback(callback);
        if(worker!=null)worker.shutdownNow();
        stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
    @Override public IBinder onBind(Intent intent){return null;}
}
