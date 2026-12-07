package com.blazar.android.agent;

import android.accessibilityservice.AccessibilityService;
import android.accessibilityservice.GestureDescription;
import android.app.KeyguardManager;
import android.content.Context;
import android.graphics.Path;
import android.graphics.Bitmap;
import android.hardware.HardwareBuffer;
import android.accessibilityservice.AccessibilityServiceInfo;
import android.view.Display;
import java.io.ByteArrayOutputStream;
import android.graphics.Rect;
import android.os.Bundle;
import android.os.PowerManager;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import org.json.*;
import java.util.concurrent.*;

public final class AgentAccessibility extends AccessibilityService {
    private static volatile AgentAccessibility current;
    public static boolean connected(){return current!=null;}
    public static AgentAccessibility require(){
        AgentAccessibility s=current;
        if(s==null)throw new SecurityException("Accessibility permission required");
        if(!s.getSystemService(PowerManager.class).isInteractive()||
            s.getSystemService(KeyguardManager.class).isKeyguardLocked())
            throw new LifecycleDiagnostics.ScreenLocked();
        return s;
    }
    @Override protected void onServiceConnected(){current=this;}
    @Override public void onAccessibilityEvent(AccessibilityEvent e){}
    @Override public void onInterrupt(){}
    @Override public void onDestroy(){if(current==this)current=null;super.onDestroy();}
    static boolean snapshotAvailable(Context ctx){
        AgentAccessibility s=current;
        return s!=null&&new AgentRunSettings(ctx).snapshots()
            &&(s.getServiceInfo().getCapabilities()&AccessibilityServiceInfo.CAPABILITY_CAN_TAKE_SCREENSHOT)!=0;
    }
    private void guardSnapshot(){
        if(require()!=this||!AgentService.running||!AgentService.controlEnabled||!snapshotAvailable(this))
            throw new SecurityException("Snapshot not enabled");
        guardWindow();
        AccessibilityNodeInfo root=getRootInActiveWindow();
        if(root==null)throw new SecurityException("No active window");
        AccessibilityNodeInfo focus=null;
        try{
            focus=root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
            if(focus!=null&&focus.isPassword())throw new SecurityException("Password field");
        }finally{if(focus!=null)focus.recycle();root.recycle();}
    }
    byte[] snapshot()throws Exception{
        // Official one-shot Accessibility API; no MediaProjection token reuse.
        guardSnapshot();
        CompletableFuture<byte[]> result=new CompletableFuture<>();
        takeScreenshot(Display.DEFAULT_DISPLAY,getMainExecutor(),new TakeScreenshotCallback(){
            @Override public void onFailure(int error){
                result.completeExceptionally(new SecurityException("Screenshot rejected by Android: "+error));
            }
            @Override public void onSuccess(ScreenshotResult screenshot){
                try(HardwareBuffer buffer=screenshot.getHardwareBuffer()){
                    if(result.isDone())return;
                    guardSnapshot();
                    Bitmap hardware=Bitmap.wrapHardwareBuffer(buffer,screenshot.getColorSpace());
                    if(hardware==null)throw new IllegalStateException("Screenshot unavailable");
                    Bitmap scaled=null,software=null;
                    try{
                        float f=Math.min(1f,1280f/Math.max(hardware.getWidth(),hardware.getHeight()));
                        scaled=Bitmap.createScaledBitmap(hardware,Math.max(1,Math.round(hardware.getWidth()*f)),Math.max(1,Math.round(hardware.getHeight()*f)),true);
                        software=scaled.copy(Bitmap.Config.ARGB_8888,false);
                        if(software==null)throw new IllegalStateException("Bitmap unavailable");
                        for(int q:new int[]{85,70,55,40}){
                            ByteArrayOutputStream out=new ByteArrayOutputStream();
                            if(!software.compress(Bitmap.CompressFormat.JPEG,q,out))throw new IllegalStateException("JPEG");
                            byte[] bytes=out.toByteArray();
                            if(bytes.length<=512*1024){guardSnapshot();result.complete(bytes);return;}
                        }
                        throw new IllegalStateException("Image size");
                    }finally{
                        if(software!=null&&software!=scaled&&software!=hardware)software.recycle();
                        if(scaled!=null&&scaled!=hardware)scaled.recycle();
                        hardware.recycle();
                    }
                }catch(Exception e){result.completeExceptionally(e);}
            }
        });
        try{
            byte[] bytes=result.get(5,TimeUnit.SECONDS);
            guardSnapshot();
            return bytes;
        }catch(ExecutionException e){
            if(e.getCause() instanceof SecurityException)throw (SecurityException)e.getCause();
            throw new IllegalStateException("Screenshot unavailable",e.getCause());
        }finally{result.cancel(false);}
    }
    private static float coordinate(JSONArray a,int i,int limit)throws Exception{
        double x=a.getDouble(i);
        if(!Double.isFinite(x)||x<0||x>1)throw new IllegalArgumentException("Coordinate");
        return (float)(x*Math.max(0,limit-1));
    }
    private void guardWindow(){
        AccessibilityNodeInfo root=getRootInActiveWindow();
        if(root==null)throw new LifecycleDiagnostics.NoActiveWindow();
        try{
            String pkg=String.valueOf(root.getPackageName());
            if(pkg.contains("permissioncontroller")||pkg.equals("com.android.packageinstaller"))
                throw new SecurityException("System consent requires owner");
        }finally{root.recycle();}
    }
    public void gesture(JSONArray strokes,int duration)throws Exception{
        if(strokes.length()<1||strokes.length()>5||duration<50||duration>4000)throw new IllegalArgumentException();
        guardWindow();
        Rect bounds=getSystemService(WindowManager.class).getMaximumWindowMetrics().getBounds();
        GestureDescription.Builder builder=new GestureDescription.Builder();
        for(int i=0;i<strokes.length();i++){
            JSONArray points=strokes.getJSONArray(i);
            if(points.length()<1||points.length()>32)throw new IllegalArgumentException();
            Path p=new Path();
            for(int k=0;k<points.length();k++){
                JSONArray a=points.getJSONArray(k);
                if(a.length()!=2)throw new IllegalArgumentException();
                float x=coordinate(a,0,bounds.width()),y=coordinate(a,1,bounds.height());
                if(k==0)p.moveTo(x,y);else p.lineTo(x,y);
            }
            builder.addStroke(new GestureDescription.StrokeDescription(p,0,duration));
        }
        CountDownLatch latch=new CountDownLatch(1);
        java.util.concurrent.atomic.AtomicBoolean ok=new java.util.concurrent.atomic.AtomicBoolean();
        if(!dispatchGesture(builder.build(),new GestureResultCallback(){
            @Override public void onCompleted(GestureDescription g){ok.set(true);latch.countDown();}
            @Override public void onCancelled(GestureDescription g){latch.countDown();}
        },null))throw new IllegalStateException("Gesture rejected");
        if(!latch.await(duration+2000L,TimeUnit.MILLISECONDS)||!ok.get())throw new IllegalStateException("Gesture incomplete");
    }
    public void text(String text)throws Exception{
        if(text.getBytes(java.nio.charset.StandardCharsets.UTF_8).length>8192)throw new IllegalArgumentException();
        guardWindow();
        AccessibilityNodeInfo root=getRootInActiveWindow();
        if(root==null)throw new LifecycleDiagnostics.NoActiveWindow();
        AccessibilityNodeInfo n=null;
        try{
            n=root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
            if(n==null||!n.isEditable()||n.isPassword())throw new SecurityException("Focused editable non-password field required");
            Bundle b=new Bundle();b.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,text);
            if(!n.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,b))throw new IllegalStateException("Text rejected");
        }finally{if(n!=null)n.recycle();root.recycle();}
    }
    public void key(String key){
        int action;
        switch(key){
            case "back":action=GLOBAL_ACTION_BACK;break;
            case "home":action=GLOBAL_ACTION_HOME;break;
            case "recents":action=GLOBAL_ACTION_RECENTS;break;
            case "notifications":action=GLOBAL_ACTION_NOTIFICATIONS;break;
            default:throw new IllegalArgumentException();
        }
        if(!performGlobalAction(action))throw new IllegalStateException("Action rejected");
    }
    private static String shortText(CharSequence s){return s==null?"":s.toString().substring(0,Math.min(s.length(),160));}
    private void walk(AccessibilityNodeInfo n,JSONArray out,int depth)throws Exception{
        if(n==null||depth>16||out.length()>=160)return;
        if(n.isVisibleToUser()){
            Rect b=new Rect();n.getBoundsInScreen(b);
            JSONObject row=new JSONObject().put("class",shortText(n.getClassName())).put("package",shortText(n.getPackageName()))
                .put("id",shortText(n.getViewIdResourceName())).put("bounds",new JSONArray(new int[]{b.left,b.top,b.right,b.bottom}))
                .put("clickable",n.isClickable()).put("editable",n.isEditable()).put("password",n.isPassword());
            if(!n.isPassword())row.put("text",shortText(n.getText())).put("description",shortText(n.getContentDescription()));
            out.put(row);
        }
        for(int i=0;i<n.getChildCount()&&out.length()<160;i++){
            AccessibilityNodeInfo child=n.getChild(i);
            if(child!=null)try{walk(child,out,depth+1);}finally{child.recycle();}
        }
    }
    public JSONObject tree()throws Exception{
        guardWindow();
        JSONArray items=new JSONArray();
        AccessibilityNodeInfo root=getRootInActiveWindow();
        if(root!=null)try{walk(root,items,0);}finally{root.recycle();}
        return new JSONObject().put("items",items);
    }
}
