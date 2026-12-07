package com.blazar.android.agent;

import android.content.ComponentName;
import android.content.Context;
import android.content.ServiceConnection;
import android.os.IBinder;
import android.os.Parcel;
import java.util.concurrent.*;
import org.json.JSONObject;
import rikka.shizuku.Shizuku;

/** Bind only while executing one typed request. Never retain a general shell. */
final class SystemAdminBridge {
    static JSONObject execute(Context ctx,JSONObject args)throws Exception{
        if(!AgentService.controlEnabled||!ShizukuBridge.granted()||ShizukuBridge.uid()!=2000||ShizukuBridge.version()<13)
            throw new SecurityException("ADB Shizuku permission required");
        String action=args.getString("action"),pkg=args.getString("package");
        AdminPolicy.command(action,pkg);
        Shizuku.UserServiceArgs options=new Shizuku.UserServiceArgs(new ComponentName(ctx,SystemAdminService.class))
            .daemon(false).debuggable(false).processNameSuffix("admin").version(17);
        CompletableFuture<IBinder> ready=new CompletableFuture<>();
        ServiceConnection connection=new ServiceConnection(){
            public void onServiceConnected(ComponentName name,IBinder binder){ready.complete(binder);}
            public void onServiceDisconnected(ComponentName name){ready.completeExceptionally(new IllegalStateException("Service disconnected"));}
        };
        try{
            Shizuku.bindUserService(options,connection);
            IBinder binder=ready.get(7,TimeUnit.SECONDS);
            if(!binder.pingBinder()||!AgentService.controlEnabled||!ShizukuBridge.granted()||ShizukuBridge.uid()!=2000)
                throw new SecurityException("Admin permission lost");
            Parcel request=Parcel.obtain(),reply=Parcel.obtain();
            try{
                request.writeInterfaceToken(SystemAdminService.DESCRIPTOR);
                request.writeString(action);request.writeString(pkg);
                if(!binder.transact(SystemAdminService.RUN,request,reply,0))
                    throw new IllegalStateException("Admin unavailable");
                reply.readException();
                JSONObject result=new JSONObject(reply.readString());
                if(!AgentService.controlEnabled||!ShizukuBridge.granted()||ShizukuBridge.uid()!=2000)
                    throw new SecurityException("Admin permission lost");
                return result;
            }finally{request.recycle();reply.recycle();}
        }finally{
            ready.cancel(false);
            try{Shizuku.unbindUserService(options,connection,true);}catch(RuntimeException ignored){}
        }
    }
}
