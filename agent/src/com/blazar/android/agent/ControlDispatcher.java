package com.blazar.android.agent;

import android.app.KeyguardManager;
import android.content.*;
import android.content.pm.*;
import android.graphics.BitmapFactory;
import android.os.PowerManager;
import android.util.Base64;
import org.json.*;
import java.util.*;
import java.util.concurrent.TimeoutException;

final class ControlDispatcher {
    private final Context ctx;
    ControlDispatcher(Context context){ctx=context.getApplicationContext();}
    private static JSONObject ok()throws Exception{return new JSONObject().put("ok",true);}
    private static JSONObject error(String code)throws Exception{return new JSONObject().put("error",code);}
    private JSONObject controlError(String op,String code,Exception e)throws Exception{
        LifecycleDiagnostics.controlError(op,code,e);return error(code);
    }
    private void unlocked(){
        if(!ctx.getSystemService(PowerManager.class).isInteractive()||ctx.getSystemService(KeyguardManager.class).isKeyguardLocked())
            throw new LifecycleDiagnostics.ScreenLocked();
    }
    private JSONObject apps()throws Exception{
        Intent main=new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
        List<ResolveInfo> list=ctx.getPackageManager().queryIntentActivities(main,PackageManager.ResolveInfoFlags.of(0));
        TreeMap<String,String> unique=new TreeMap<>();
        for(ResolveInfo r:list){
            if(r.activityInfo==null)continue;
            String label=String.valueOf(r.loadLabel(ctx.getPackageManager()));
            unique.put(r.activityInfo.packageName,label.substring(0,Math.min(label.length(),128)));
        }
        JSONArray a=new JSONArray();
        for(Map.Entry<String,String> e:unique.entrySet()){
            if(a.length()>=200)break;
            a.put(new JSONObject().put("package",e.getKey()).put("label",e.getValue()));
        }
        return new JSONObject().put("items",a);
    }
    private JSONObject info()throws Exception{
        android.graphics.Rect bounds=ctx.getSystemService(android.view.WindowManager.class).getMaximumWindowMetrics().getBounds();
        android.os.StatFs storage=new android.os.StatFs(ctx.getFilesDir().getAbsolutePath());
        int battery=ctx.getSystemService(android.os.BatteryManager.class).getIntProperty(android.os.BatteryManager.BATTERY_PROPERTY_CAPACITY);
        if(battery<0||battery>100)battery=-1;
        String version=ctx.getPackageManager().getPackageInfo(ctx.getPackageName(),0).versionName;
        return new JSONObject().put("agent_version",version).put("android_release",android.os.Build.VERSION.RELEASE)
            .put("sdk",android.os.Build.VERSION.SDK_INT).put("model",android.os.Build.MODEL).put("battery_percent",battery)
            .put("storage_total",storage.getTotalBytes()).put("storage_free",storage.getAvailableBytes())
            .put("screen_width",bounds.width()).put("screen_height",bounds.height())
            .put("accessibility",AgentAccessibility.connected()).put("screen_sharing","Sharing enabled".equals(ScreenCaptureService.status))
            .put("all_files",android.os.Environment.isExternalStorageManager())
            .put("termux_installed",TermuxBridge.installed(ctx)).put("termux_permission",TermuxBridge.permitted(ctx))
            .put("apk_install_permission",ApkInstallBridge.permitted(ctx))
            .put("shizuku",ShizukuBridge.info(ctx))
            .put("delivery_trace",NativeDeliveryDiagnostics.snapshot(ctx));
    }
    JSONObject execute(String op,JSONObject args)throws Exception{
        if(!AgentService.controlEnabled)return error("permission_required");
        try{
            switch(op){
                case "screenshot":{
                    unlocked();
                    // Prefer an explicitly started projection; otherwise one owner-enabled snapshot.
                    // Never fall back after a capture was refused.
                    byte[] data="Sharing enabled".equals(ScreenCaptureService.status)
                        ?ScreenCaptureService.captureOnce():AgentAccessibility.require().snapshot();
                    if(data.length>512*1024)throw new IllegalStateException("Size");
                    BitmapFactory.Options opts=new BitmapFactory.Options();opts.inJustDecodeBounds=true;
                    BitmapFactory.decodeByteArray(data,0,data.length,opts);
                    if(opts.outWidth<1||opts.outHeight<1||opts.outWidth>1280||opts.outHeight>1280)throw new IllegalStateException("JPEG");
                    return new JSONObject().put("mime","image/jpeg").put("data",Base64.encodeToString(data,Base64.NO_WRAP))
                        .put("width",opts.outWidth).put("height",opts.outHeight);
                }
                case "ui_tree":return AgentAccessibility.require().tree();
                case "tap":{
                    JSONArray strokes=new JSONArray().put(new JSONArray().put(new JSONArray().put(args.getDouble("x")).put(args.getDouble("y"))));
                    AgentAccessibility.require().gesture(strokes,80);return ok();
                }
                case "swipe":{
                    JSONArray points=new JSONArray().put(new JSONArray().put(args.getDouble("x1")).put(args.getDouble("y1")))
                        .put(new JSONArray().put(args.getDouble("x2")).put(args.getDouble("y2")));
                    AgentAccessibility.require().gesture(new JSONArray().put(points),args.getInt("duration_ms"));return ok();
                }
                case "gesture":AgentAccessibility.require().gesture(args.getJSONArray("strokes"),args.getInt("duration_ms"));return ok();
                case "type":AgentAccessibility.require().text(args.getString("text"));return ok();
                case "key":AgentAccessibility.require().key(args.getString("key"));return ok();
                case "apps":return apps();
                case "launch":{
                    unlocked();
                    String pkg=args.getString("package");
                    if(!pkg.matches("[A-Za-z0-9_]+(\\.[A-Za-z0-9_]+)+")||pkg.length()>200)throw new IllegalArgumentException();
                    Intent launch=ctx.getPackageManager().getLaunchIntentForPackage(pkg);
                    if(launch==null)return error("unavailable");
                    launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                    AgentAccessibility.require().startActivity(launch);
                    return ok();
                }
                case "files_list":return new WorkspaceFiles(ctx).list(args.getString("path"));
                case "file_read":return new WorkspaceFiles(ctx).read(args.getString("path"),args.getLong("offset"),args.getInt("length"));
                case "file_write":return new WorkspaceFiles(ctx).write(args.getString("path"),args.getLong("offset"),args.getString("data"));
                case "device_info":return info();
                case "admin":{
                    if("device_resources".equals(args.getString("action"))){
                        if(!args.getString("package").isEmpty())throw new IllegalArgumentException();
                        return DeviceResources.collect(ctx);
                    }
                    return SystemAdminBridge.execute(ctx,args);
                }
                case "file_manage":return new FileManagement(new WorkspaceFiles(ctx)).execute(args);
                case "termux":return TermuxBridge.execute(ctx,args);
                case "termux_durable":return TermuxBridge.execute(ctx,args);
                case "workload":return TermuxWorkloads.execute(ctx,args);
                case "service":return TermuxWorkloads.executeService(ctx,args);
                case "termux_receipt":{
                    if(!TermuxBridge.permitted(ctx))throw new SecurityException();
                    return LocalTermuxReceipts.read(ctx,new AgentLink(ctx).deviceId(),args.getString("receipt"));
                }
                case "termux_file_transfer":return TermuxFileTransfer.execute(ctx,args);
                case "install_apk":unlocked();return ApkInstallBridge.install(ctx,args);
                case "install_status":return ApkInstallBridge.status(ctx,args.getString("receipt"));
                case "uninstall_app":unlocked();return AppRemovalBridge.request(ctx,args.getString("package"));
                case "uninstall_status":return AppRemovalBridge.status(ctx,args.getString("receipt"));
                case "terminal":return new WorkspaceFiles(ctx).terminal(args.getJSONArray("argv"));
                default:return error("unsupported");
            }
        }catch(LifecycleDiagnostics.ScreenLocked e){return controlError(op,"screen_locked",e);}
        catch(SecurityException e){return controlError(op,"permission_required",e);}
        catch(IllegalArgumentException|JSONException e){return controlError(op,"invalid_argument",e);}
        catch(TimeoutException e){return controlError(op,"timeout",e);}
        catch(IllegalStateException e){return controlError(op,"unavailable",e);}
        catch(Exception e){return controlError(op,"failed",e);}
    }
}
