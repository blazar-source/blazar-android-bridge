package com.blazar.android.agent;

import android.app.*;
import android.content.*;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.PixelFormat;
import android.hardware.display.DisplayManager;
import android.hardware.display.VirtualDisplay;
import android.media.Image;
import android.media.ImageReader;
import android.media.projection.MediaProjection;
import android.media.projection.MediaProjectionManager;
import android.os.*;
import android.util.DisplayMetrics;
import java.io.ByteArrayOutputStream;
import java.util.concurrent.*;

public final class ScreenCaptureService extends Service {
    public static volatile String status="Disabled";
    private static volatile ScreenCaptureService current;
    private final Handler main=new Handler(Looper.getMainLooper());
    private HandlerThread thread;
    private Handler capture;
    private MediaProjection projection;
    private VirtualDisplay display;
    private ImageReader reader;
    private Image latest; // Owned exclusively by the capture handler.
    private volatile boolean closed;
    private final java.util.concurrent.atomic.AtomicBoolean busy=new java.util.concurrent.atomic.AtomicBoolean();
    private int width,height;
    private static final int MAX_SIDE=1280, MAX_BYTES=512*1024;
    private final MediaProjection.Callback callback=new MediaProjection.Callback(){
        @Override public void onStop(){closed=true;if(current==ScreenCaptureService.this)current=null;stopSelf();}
        @Override public void onCapturedContentResize(int w,int h){
            if(w<=0||h<=0||closed)return;
            capture.post(()->resizeCapture(w,h));
        }
    };
    @Override public void onCreate(){
        super.onCreate();
        thread=new HandlerThread("blazar-capture");thread.start();
        capture=new Handler(thread.getLooper());
        getSystemService(NotificationManager.class).createNotificationChannel(new NotificationChannel("blazar-screen","BLAZAR screen sharing",NotificationManager.IMPORTANCE_LOW));
    }
    private Notification notice(){
        PendingIntent stop=PendingIntent.getService(this,602,new Intent(this,ScreenCaptureService.class).setAction("stop"),PendingIntent.FLAG_IMMUTABLE|PendingIntent.FLAG_UPDATE_CURRENT);
        return new Notification.Builder(this,"blazar-screen").setSmallIcon(android.R.drawable.ic_menu_camera)
            .setContentTitle("BLAZAR screen sharing").setContentText("Screen capture permission active")
            .setOngoing(true).addAction(new Notification.Action.Builder(null,"Stop sharing",stop).build()).build();
    }
    @Override public int onStartCommand(Intent intent,int flags,int startId){
        if(intent==null||"stop".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        if(projection!=null)return START_NOT_STICKY;
        if(!"consent".equals(intent.getAction())){stopSelf();return START_NOT_STICKY;}
        try{
            Intent token=intent.getParcelableExtra("projection_data",Intent.class);
            int result=intent.getIntExtra("projection_result",Activity.RESULT_CANCELED);
            if(result!=Activity.RESULT_OK||token==null){stopSelf();return START_NOT_STICKY;}
            startForeground(602,notice(),ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION);
            projection=getSystemService(MediaProjectionManager.class).getMediaProjection(result,token);
            if(projection==null)throw new IllegalStateException("Consent unavailable");
            projection.registerCallback(callback,main);
            DisplayMetrics m=getResources().getDisplayMetrics();
            android.graphics.Rect bounds=getSystemService(android.view.WindowManager.class).getMaximumWindowMetrics().getBounds();
            float scale=Math.min(1f,MAX_SIDE/(float)Math.max(bounds.width(),bounds.height()));
            width=Math.max(1,Math.round(bounds.width()*scale));height=Math.max(1,Math.round(bounds.height()*scale));
            reader=newReader(width,height);
            display=projection.createVirtualDisplay("BLAZAR owner screen",width,height,m.densityDpi,DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,reader.getSurface(),null,capture);
            if(display==null)throw new IllegalStateException("Display unavailable");
            current=this;status="Sharing enabled";
        }catch(Exception e){status="Capture unavailable";stopSelf();}
        return START_NOT_STICKY;
    }
    private ImageReader newReader(int w,int h){
        ImageReader result=ImageReader.newInstance(w,h,PixelFormat.RGBA_8888,4);
        result.setOnImageAvailableListener(r->{
            try{
                Image frame=r.acquireLatestImage();
                if(frame==null)return;
                if(closed||r!=reader){frame.close();return;}
                if(latest!=null)latest.close();
                latest=frame;
            }catch(IllegalStateException ignored){}
        },capture);
        return result;
    }
    private void resizeCapture(int w,int h){
        if(closed||display==null)return;
        float scale=Math.min(1f,MAX_SIDE/(float)Math.max(w,h));
        int nw=Math.max(1,Math.round(w*scale)),nh=Math.max(1,Math.round(h*scale));
        if(nw==width&&nh==height)return;
        ImageReader replacement=null;
        try{
            replacement=newReader(nw,nh);
            display.setSurface(null);
            display.resize(nw,nh,getResources().getDisplayMetrics().densityDpi);
            ImageReader previous=reader;
            if(latest!=null){latest.close();latest=null;}
            reader=replacement;width=nw;height=nh;
            display.setSurface(reader.getSurface());
            if(previous!=null)previous.close();
        }catch(Exception e){
            if(replacement!=null&&replacement!=reader)replacement.close();
            closed=true;main.post(this::stopSelf);
        }
    }
    public static byte[] captureOnce()throws Exception{
        ScreenCaptureService service=current;
        if(service==null)throw new IllegalStateException("Screen permission not granted");
        if(!service.busy.compareAndSet(false,true))throw new IllegalStateException("Capture busy");
        try{return service.requestFrame();}finally{service.busy.set(false);}
    }
    private boolean canCapture(){
        return !closed&&current==this
            &&getSystemService(PowerManager.class).isInteractive()
            &&!getSystemService(KeyguardManager.class).isKeyguardLocked();
    }
    private byte[] requestFrame()throws Exception{
        CompletableFuture<byte[]> result=new CompletableFuture<>();
        long until=SystemClock.elapsedRealtime()+4000;
        Runnable task=new Runnable(){public void run(){
            if(result.isDone())return;
            if(!canCapture()){result.completeExceptionally(new IllegalStateException("Sharing stopped or screen locked"));return;}
            if(latest==null){
                if(SystemClock.elapsedRealtime()>=until)result.completeExceptionally(new TimeoutException("No frame"));
                else capture.postDelayed(this,100);
                return;
            }
            try{
                Image.Plane p=latest.getPlanes()[0];
                if(p.getPixelStride()!=4)throw new IllegalStateException("Pixel stride");
                java.nio.ByteBuffer src=p.getBuffer().duplicate();
                java.nio.ByteBuffer packed=java.nio.ByteBuffer.allocateDirect(width*height*4);
                byte[] row=new byte[width*4];
                for(int y=0;y<height;y++){
                    src.position(y*p.getRowStride());src.get(row);packed.put(row);
                }
                packed.flip();
                Bitmap bitmap=Bitmap.createBitmap(width,height,Bitmap.Config.ARGB_8888);
                try{
                    bitmap.copyPixelsFromBuffer(packed);
                    byte[] bytes=null;
                    for(int q:new int[]{85,70,55,40}){
                        ByteArrayOutputStream out=new ByteArrayOutputStream();
                        if(!bitmap.compress(Bitmap.CompressFormat.JPEG,q,out))throw new IllegalStateException("Encode");
                        bytes=out.toByteArray();if(bytes.length<=MAX_BYTES)break;
                    }
                    if(bytes==null||bytes.length>MAX_BYTES)throw new IllegalStateException("Image exceeds bound");
                    if(!canCapture())throw new IllegalStateException("Sharing stopped");
                    result.complete(bytes);
                }finally{bitmap.recycle();}
            }catch(Exception e){result.completeExceptionally(e);}
        }};
        if(!capture.post(task))throw new IllegalStateException("Capture stopped");
        try{byte[] data=result.get(5,TimeUnit.SECONDS);if(!canCapture())throw new IllegalStateException("Sharing stopped");return data;}
        finally{result.cancel(false);}
    }
    @Override public void onDestroy(){
        current=null;status="Disabled";closed=true;
        if(projection!=null){projection.unregisterCallback(callback);projection.stop();}
        if(capture!=null)capture.post(()->{
            if(display!=null){display.release();display=null;}
            if(latest!=null){latest.close();latest=null;}
            if(reader!=null){reader.close();reader=null;}
            if(thread!=null)thread.quitSafely();
        });
        stopForeground(STOP_FOREGROUND_REMOVE);super.onDestroy();
    }
    @Override public IBinder onBind(Intent intent){return null;}
}
