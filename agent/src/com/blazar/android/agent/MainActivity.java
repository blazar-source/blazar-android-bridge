package com.blazar.android.agent;

import android.app.Activity;
import android.os.Bundle;
import android.os.Build;
import android.os.BatteryManager;
import android.content.Context;
import android.graphics.Color;
import android.graphics.Rect;
import android.view.ViewGroup;
import android.widget.*;
import java.net.URL;
import javax.net.ssl.HttpsURLConnection;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import org.json.JSONObject;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class MainActivity extends Activity {
    private static final String BASE=PublicOrigin.VALUE;
    private TextView network;
    private Button probe;
    private final ExecutorService worker=Executors.newSingleThreadExecutor();
    private boolean closed;
    private final android.os.Handler handler=new android.os.Handler(android.os.Looper.getMainLooper());
    private Runnable refreshService;

    private int dp(int n){return Math.round(n*getResources().getDisplayMetrics().density);}
    private TextView line(String text,int size,int color) {
        TextView v=new TextView(this);
        v.setText(text);v.setTextSize(size);v.setTextColor(color);
        v.setPadding(0,dp(8),0,dp(8));
        return v;
    }
    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        ScrollView scroll=new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout root=new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(24),dp(36),dp(24),dp(24));
        root.setBackgroundColor(Color.rgb(245,247,250));
        scroll.addView(root,new ScrollView.LayoutParams(-1,-1));
        root.addView(line("BLAZAR Android Agent",26,0xff142136));
        String version="unknown";
        try{version=getPackageManager().getPackageInfo(getPackageName(),0).versionName;}
        catch(android.content.pm.PackageManager.NameNotFoundException ignored){}
        root.addView(line(version+" • Android Native",14,0xff475569));
        TextView homeStatus=line("Проверяем состояние…",18,0xff142136);
        TextView homeHint=line("",15,0xff475569);
        TextView homeFeedback=line("",15,0xff475569);
        root.addView(homeStatus);
        root.addView(homeHint);
        Button primary=new Button(this),ownerPage=new Button(this),quickStop=new Button(this),advancedToggle=new Button(this);
        root.addView(primary);
        ownerPage.setText("Устройства и подключение");
        root.addView(ownerPage);
        quickStop.setText("Остановить Agent");
        root.addView(quickStop);
        root.addView(homeFeedback);
        LinearLayout pairBox=new LinearLayout(this);
        pairBox.setOrientation(LinearLayout.VERTICAL);
        root.addView(pairBox);
        advancedToggle.setText("Дополнительные настройки");
        root.addView(advancedToggle);
        LinearLayout col=new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setVisibility(android.view.View.GONE);
        root.addView(col);
        advancedToggle.setOnClickListener(v->{
            boolean open=col.getVisibility()!=android.view.View.VISIBLE;
            col.setVisibility(open?android.view.View.VISIBLE:android.view.View.GONE);
            advancedToggle.setText(open?"Скрыть дополнительные настройки":"Дополнительные настройки");
        });
        Rect bounds=getWindowManager().getCurrentWindowMetrics().getBounds();
        BatteryManager battery=(BatteryManager)getSystemService(Context.BATTERY_SERVICE);
        int level=battery.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY);
        col.addView(line("Устройство: "+Build.MANUFACTURER+" "+Build.MODEL+"\nAndroid: "+Build.VERSION.RELEASE+"\nСборка: "+Build.DISPLAY+"\nОкно: "+bounds.width()+" × "+bounds.height()+"\nЗаряд: "+(level>=0&&level<=100?level+"%":"неизвестно"),17,0xff142136));
        col.addView(line("Связь с BLAZAR",20,0xff142136));
        col.addView(line("Device identity",20,0xff142136));
        TextView identity=line("Key: not tested",16,0xff475569);
        col.addView(identity);
        Button keyButton=new Button(this);
        keyButton.setText("Test device key");
        keyButton.setOnClickListener(v->{
            keyButton.setEnabled(false);
            worker.execute(()->{
                String result;
                try{result=new AgentIdentity().selfTest()?"Android Keystore: PASS":"Android Keystore: FAIL";}
                catch(Exception e){result="Android Keystore: FAIL ("+e.getClass().getSimpleName()+")";}
                final String value=result;
                runOnUiThread(()->{if(!closed){identity.setText(value);keyButton.setEnabled(true);}});
            });
        });
        col.addView(keyButton,new LinearLayout.LayoutParams(-1,-2));
        col.addView(line(BASE,14,0xff475569));
        network=line("Сеть: проверка не запущена",16,0xff475569);
        col.addView(network);
        probe=new Button(this);
        probe.setText("Проверить HTTPS");
        probe.setOnClickListener(v->check());
        col.addView(probe,new LinearLayout.LayoutParams(-1,-2));
        AgentLink link=new AgentLink(this);
        TextView quickStatus=line("Agent status: checking",16,0xff142136);
        TextView lifecycleStatus=line("Lifecycle: checking",14,0xff475569);
        col.addView(quickStatus,2);
        col.addView(lifecycleStatus,3);
        Button powerSettings=new Button(this);
        powerSettings.setText("Background and battery settings");
        col.addView(powerSettings,4);
        powerSettings.setOnClickListener(v->{
            android.content.Intent i=new android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                android.net.Uri.parse("package:"+getPackageName()));
            try{startActivity(i);}
            catch(android.content.ActivityNotFoundException e){startActivity(new android.content.Intent(android.provider.Settings.ACTION_SETTINGS));}
        });
        pairBox.addView(line("Подключение устройства",20,0xff142136));
        TextView pairing=line(link.paired()?"Paired: "+link.alias():"Not paired",16,0xff475569);
        pairBox.addView(pairing);
        EditText codeInput=new EditText(this);
        codeInput.setHint("One-time pairing code");
        codeInput.setInputType(android.text.InputType.TYPE_CLASS_TEXT|android.text.InputType.TYPE_TEXT_VARIATION_PASSWORD);
        codeInput.setSaveEnabled(false);
        codeInput.setImportantForAutofill(android.view.View.IMPORTANT_FOR_AUTOFILL_NO);
        pairBox.addView(codeInput,new LinearLayout.LayoutParams(-1,-2));
        Button pair=new Button(this),recover=new Button(this),heartbeat=new Button(this);
        pair.setText("Pair device");recover.setText("Recover pairing");heartbeat.setText("Send signed heartbeat");
        pairBox.addView(pair,new LinearLayout.LayoutParams(-1,-2));
        pairBox.addView(recover,new LinearLayout.LayoutParams(-1,-2));
        col.addView(heartbeat,new LinearLayout.LayoutParams(-1,-2));
        Runnable update=()->{
            boolean paired=link.paired();pair.setEnabled(!paired);recover.setEnabled(!paired);
            codeInput.setEnabled(!paired);heartbeat.setEnabled(paired);
        };
        update.run();
        android.view.View.OnClickListener pairingClick=v->{
            String code=codeInput.getText().toString().trim();
            if(!code.matches("[A-Za-z0-9_-]{43}")){pairing.setText("Invalid pairing code");return;}
            boolean recovery=v==recover;
            codeInput.setText("");pair.setEnabled(false);recover.setEnabled(false);heartbeat.setEnabled(false);
            pairing.setText("Connecting...");
            worker.execute(()->{
                String result;
                try{link.pair(code,recovery);result="Paired: "+link.alias();}
                catch(Exception e){result="Pairing not confirmed; use Recover pairing with the same code if the response was lost.";}
                final String value=result;
                runOnUiThread(()->{if(!closed){pairing.setText(value);homeFeedback.setText(value);update.run();}});
            });
        };
        pair.setOnClickListener(pairingClick);recover.setOnClickListener(pairingClick);
        heartbeat.setOnClickListener(v->{
            heartbeat.setEnabled(false);pairing.setText("Checking signed heartbeat...");
            worker.execute(()->{
                String result;
                try{link.heartbeat();result="Signed heartbeat: PASS";}
                catch(Exception e){result="Signed heartbeat: FAIL";}
                final String value=result;
                runOnUiThread(()->{if(!closed){pairing.setText(value);homeFeedback.setText(value);update.run();}});
            });
        });

        pairBox.addView(line("Код действует 5 минут. Если ответ потерян, используй Recover pairing с тем же кодом. Не отправляй код в чат. Root не требуется.",14,0xff475569));
        col.addView(line("Background connection",20,0xff142136));
        TextView serviceStatus=line("Service: "+AgentService.status,16,0xff475569);
        col.addView(serviceStatus);
        Button start=new Button(this),stop=new Button(this);
        start.setText("Start agent");stop.setText("Stop agent");
        col.addView(start,new LinearLayout.LayoutParams(-1,-2));
        col.addView(stop,new LinearLayout.LayoutParams(-1,-2));
        col.addView(line("Signed heartbeat every 30 minutes and after network changes.",14,0xff475569));
        start.setOnClickListener(v->{
            if(!link.paired())return;
            if(checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED){
                requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},41);
                serviceStatus.setText("Allow notifications, then tap Start agent again.");
                return;
            }
            if(!getSystemService(android.app.NotificationManager.class).areNotificationsEnabled()){
                serviceStatus.setText("Enable agent notifications in Android settings.");return;
            }
            startForegroundService(new android.content.Intent(this,AgentService.class).setAction("start"));
        });
        AgentRunSettings runSettings=new AgentRunSettings(this);
        CheckBox autoResume=new CheckBox(this);
        autoResume.setText("Возобновлять Agent после перезапуска");
        autoResume.setChecked(runSettings.autoResume());
        root.addView(autoResume,5,new LinearLayout.LayoutParams(-1,-2));
        col.addView(line("Opt-in: resume the previously enabled connection after boot or an app update. Stop agent clears the saved running state. Screen sharing always needs Android consent.",14,0xff475569));
        autoResume.setOnCheckedChangeListener((button,enabled)->{
            runSettings.setAutoResume(enabled);
            if(AgentService.running)startService(new android.content.Intent(this,AgentService.class).setAction("settings-changed"));
        });
        stop.setOnClickListener(v->{
            runSettings.stop();
            stopService(new android.content.Intent(this,ScreenCaptureService.class));
            stopService(new android.content.Intent(this,AgentService.class));
        });
        TextView cmdStatus=line("Control: "+AgentService.commandStatus,16,0xff475569);
        col.addView(cmdStatus);
        Button enableCommands=new Button(this),disableCommands=new Button(this);
        enableCommands.setText("Enable remote control");disableCommands.setText("Disable remote control");
        col.addView(enableCommands,new LinearLayout.LayoutParams(-1,-2));
        col.addView(disableCommands,new LinearLayout.LayoutParams(-1,-2));
        enableCommands.setOnClickListener(v->startService(new android.content.Intent(this,AgentService.class).setAction("commands-start")));
        disableCommands.setOnClickListener(v->startService(new android.content.Intent(this,AgentService.class).setAction("commands-stop")));
        col.addView(line("Screen capture",20,0xff142136));
        CheckBox snapshots=new CheckBox(this);
        snapshots.setText("Allow on-demand screenshots (Accessibility)");
        snapshots.setChecked(runSettings.snapshots());
        col.addView(snapshots,new LinearLayout.LayoutParams(-1,-2));
        TextView snapshotStatus=line("On-demand screenshots: checking",14,0xff475569);
        col.addView(snapshotStatus);
        col.addView(line("Only on an authenticated screenshot request while remote control is enabled and the screen is unlocked. No continuous recording; protected content remains blocked by Android.",14,0xff475569));
        snapshots.setOnCheckedChangeListener((button,enabled)->{
            runSettings.setSnapshots(enabled);
            if(AgentService.running)startService(new android.content.Intent(this,AgentService.class).setAction("settings-changed"));
        });
        TextView screenStatus=line("Screen: "+ScreenCaptureService.status,16,0xff475569);
        col.addView(screenStatus);
        Button share=new Button(this),unshare=new Button(this),testFrame=new Button(this);
        share.setText("Enable screen sharing");unshare.setText("Stop screen sharing");testFrame.setText("Test local screenshot");
        col.addView(share,new LinearLayout.LayoutParams(-1,-2));
        col.addView(unshare,new LinearLayout.LayoutParams(-1,-2));
        col.addView(testFrame,new LinearLayout.LayoutParams(-1,-2));
        TextView frameStatus=line("Local screenshot: not tested",14,0xff475569);
        col.addView(frameStatus);
        share.setOnClickListener(v->{
            if(!link.paired())return;
            if(!getSystemService(android.app.NotificationManager.class).areNotificationsEnabled()){
                frameStatus.setText("Enable notifications first");return;
            }
            android.media.projection.MediaProjectionManager mgr=getSystemService(android.media.projection.MediaProjectionManager.class);
            // The owner still grants the system consent; select the default-display capture flow.
            if(android.os.Build.VERSION.SDK_INT>=34)
                startActivityForResult(mgr.createScreenCaptureIntent(android.media.projection.MediaProjectionConfig.createConfigForDefaultDisplay()),61);
            else startActivityForResult(mgr.createScreenCaptureIntent(),61);
        });
        unshare.setOnClickListener(v->stopService(new android.content.Intent(this,ScreenCaptureService.class)));
        testFrame.setOnClickListener(v->{
            testFrame.setEnabled(false);
            worker.execute(()->{
                String result;
                try{
                    byte[] image=ScreenCaptureService.captureOnce();
                    android.graphics.BitmapFactory.Options opts=new android.graphics.BitmapFactory.Options();
                    opts.inJustDecodeBounds=true;
                    android.graphics.BitmapFactory.decodeByteArray(image,0,image.length,opts);
                    if(opts.outWidth<=0||opts.outHeight<=0)throw new IllegalStateException("Invalid JPEG");
                    result="Local screenshot: PASS ("+opts.outWidth+" x "+opts.outHeight+", "+image.length+" bytes)";
                }catch(Exception e){result="Local screenshot: FAIL ("+e.getClass().getSimpleName()+")";}
                final String value=result;
                runOnUiThread(()->{if(!closed){frameStatus.setText(value);testFrame.setEnabled(true);}});
            });
        });
        col.addView(line("Android permissions",20,0xff142136));
        TextView accessStatus=line("Accessibility: disabled",16,0xff475569);
        TextView folderStatus=line("Shared folder: not selected",14,0xff475569);
        col.addView(accessStatus);
        Button access=new Button(this),folder=new Button(this),forgetFolder=new Button(this);
        access.setText("Accessibility settings");folder.setText("Select shared folder");forgetFolder.setText("Remove shared folder");
        col.addView(access,new LinearLayout.LayoutParams(-1,-2));
        TextView allFilesStatus=line("All files access: disabled",14,0xff475569);
        col.addView(allFilesStatus);
        Button allFiles=new Button(this);
        allFiles.setText("All files access");
        col.addView(allFiles,new LinearLayout.LayoutParams(-1,-2));
        allFiles.setOnClickListener(v->{
            android.content.Intent i=new android.content.Intent(android.provider.Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                android.net.Uri.parse("package:"+getPackageName()));
            try{startActivity(i);}
            catch(android.content.ActivityNotFoundException e){startActivity(new android.content.Intent(android.provider.Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));}
        });
        col.addView(folderStatus);
        col.addView(folder,new LinearLayout.LayoutParams(-1,-2));
        col.addView(forgetFolder,new LinearLayout.LayoutParams(-1,-2));
        access.setOnClickListener(v->startActivity(new android.content.Intent(android.provider.Settings.ACTION_ACCESSIBILITY_SETTINGS)));
        folder.setOnClickListener(v->{
            android.content.Intent i=new android.content.Intent(android.content.Intent.ACTION_OPEN_DOCUMENT_TREE);
            i.addFlags(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION|android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION|android.content.Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
            startActivityForResult(i,62);
        });
        forgetFolder.setOnClickListener(v->{
            android.content.SharedPreferences prefs=getSharedPreferences("control_settings",MODE_PRIVATE);
            String previous=prefs.getString("tree","");
            prefs.edit().remove("tree").apply();
            if(!previous.isEmpty()){
                for(android.content.UriPermission grant:getContentResolver().getPersistedUriPermissions()){
                    if(grant.getUri().toString().equals(previous)){
                        int flags=(grant.isReadPermission()?android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION:0)
                            |(grant.isWritePermission()?android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION:0);
                        try{getContentResolver().releasePersistableUriPermission(grant.getUri(),flags);}catch(Exception ignored){}
                    }
                }
            }
        });
        col.addView(line("Terminal and installation",20,0xff142136));
        TextView termuxStatus=line("Termux: checking",14,0xff475569);
        TextView installStatus=line("Install APK: checking",14,0xff475569);
        col.addView(termuxStatus);
        Button termuxPermission=new Button(this),installPermission=new Button(this);
        termuxPermission.setText("Allow Termux commands");
        installPermission.setText("Allow APK installation");
        col.addView(termuxPermission,new LinearLayout.LayoutParams(-1,-2));
        col.addView(line("In Termux, enable allow-external-apps=true in ~/.termux/termux.properties. Commands run under Termux, not Root.",14,0xff475569));
        col.addView(line("Registered workloads: the paired owner can register digest-pinned Termux applications, start durable jobs and retrieve logs while remote control and Termux permission are enabled. Revoke a profile to prevent future starts; running jobs are stopped separately.",14,0xff475569));
        col.addView(line("Registered services: local Supervisor runs while Agent remote control is enabled, even without network. Service registration/start is explicit. Enable Resume agent after restart and service boot startup to resume after normal boot/unlock. Stop agent pauses monitoring; stop the registered service separately to stop its process.",14,0xff475569));
        col.addView(installStatus);
        col.addView(installPermission,new LinearLayout.LayoutParams(-1,-2));
        termuxPermission.setOnClickListener(v->{
            if(!TermuxBridge.installed(this)){android.widget.Toast.makeText(this,"Install Termux first",android.widget.Toast.LENGTH_SHORT).show();return;}
            if(!TermuxBridge.permitted(this))requestPermissions(new String[]{TermuxBridge.PERMISSION},63);
        });
        installPermission.setOnClickListener(v->{
            android.content.Intent i=new android.content.Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                android.net.Uri.parse("package:"+getPackageName()));
            try{startActivity(i);}catch(android.content.ActivityNotFoundException e){startActivity(new android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,android.net.Uri.parse("package:"+getPackageName())));}
        });
        col.addView(line("Shizuku administration",20,0xff142136));
        TextView shizukuStatus=line("Shizuku: checking",14,0xff475569);
        col.addView(shizukuStatus);
        Button shizukuOpen=new Button(this),shizukuGrant=new Button(this);
        shizukuOpen.setText("Open Shizuku");shizukuGrant.setText("Allow Shizuku administration");
        col.addView(shizukuOpen,new LinearLayout.LayoutParams(-1,-2));
        col.addView(shizukuGrant,new LinearLayout.LayoutParams(-1,-2));
        col.addView(line("Optional official Shizuku SDK. Supports typed system diagnostics and selected third-party app management. Permission can be revoked in Shizuku. No Root fallback.",14,0xff475569));
        shizukuOpen.setOnClickListener(v->{
            android.content.Intent i=getPackageManager().getLaunchIntentForPackage(ShizukuBridge.PACKAGE);
            if(i!=null)startActivity(i);
        });
        shizukuGrant.setOnClickListener(v->{
            try{ShizukuBridge.request();}catch(RuntimeException e){shizukuStatus.setText("Shizuku request unavailable");}
        });
        ownerPage.setOnClickListener(v->openOwnerPage(link.paired()));
        quickStop.setOnClickListener(v->new android.app.AlertDialog.Builder(this)
            .setTitle("Остановить Agent?")
            .setMessage("Удалённые команды и наблюдение за локальными задачами прекратятся. Уже запущенные локальные процессы не обязательно остановятся.")
            .setNegativeButton("Отмена",null).setPositiveButton("Остановить",(dialog,which)->stop.performClick()).show());
        primary.setOnClickListener(v->{
            boolean notifications=checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)==android.content.pm.PackageManager.PERMISSION_GRANTED
                &&getSystemService(android.app.NotificationManager.class).areNotificationsEnabled();
            switch(SetupStatus.next(link.paired(),notifications,AgentService.running,AgentService.controlEnabled)){
                case PAIR:openOwnerPage(false);break;
                case NOTIFICATIONS:
                    if(checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED)
                        requestPermissions(new String[]{android.Manifest.permission.POST_NOTIFICATIONS},41);
                    else openNotificationSettings();
                    break;
                case START:start.performClick();break;
                case CONTROL:enableCommands.performClick();break;
                case CHECK:if(heartbeat.isEnabled()){homeFeedback.setText("Проверяем подписанный heartbeat…");heartbeat.performClick();}break;
            }
        });
        refreshService=new Runnable(){public void run(){
            if(closed)return;
            boolean notifications=checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)==android.content.pm.PackageManager.PERMISSION_GRANTED
                &&getSystemService(android.app.NotificationManager.class).areNotificationsEnabled();
            boolean paired=link.paired();
            SetupStatus.Step step=SetupStatus.next(paired,notifications,AgentService.running,AgentService.controlEnabled);
            primary.setText(SetupStatus.label(step));
            primary.setEnabled(step!=SetupStatus.Step.CHECK||heartbeat.isEnabled());
            homeHint.setText(SetupStatus.description(step));
            pairBox.setVisibility(paired?android.view.View.GONE:android.view.View.VISIBLE);
            quickStop.setEnabled(AgentService.running);
            autoResume.setEnabled(paired);
            homeStatus.setText("Устройство: "+(paired?link.alias():"не привязано")
                +"\nСвязь: "+SetupStatus.connection(paired,AgentService.running,AgentService.status)
                +"\nУдалённые команды: "+(AgentService.controlEnabled?"включены":"выключены")
                +"\nПосле перезапуска: "+(runSettings.autoResume()?"возобновление разрешено":"только вручную")
                +"\nЭкран: "+(AgentAccessibility.connected()?"Accessibility подключён":"нужен доступ")
                +" | Файлы: "+(android.os.Environment.isExternalStorageManager()?"все файлы":"ограниченный доступ")
                +"\nTermux: "+(!TermuxBridge.installed(MainActivity.this)?"не установлен":TermuxBridge.permitted(MainActivity.this)?"разрешён":"нужно разрешение")
                +" | APK: "+(ApkInstallBridge.permitted(MainActivity.this)?"разрешено":"нужно разрешение"));
            serviceStatus.setText("Service: "+AgentService.status);
            boolean exempt=getSystemService(android.os.PowerManager.class).isIgnoringBatteryOptimizations(getPackageName());
            quickStatus.setText("Agent: "+(AgentService.running?"running":"stopped")
                +" | Control: "+(AgentService.controlEnabled?"enabled":"disabled")
                +" | Accessibility: "+(AgentAccessibility.connected()?"ready":"off")
                +" | Shizuku: "+ShizukuBridge.label(MainActivity.this)
                +" | Battery optimization: "+(exempt?"exempt":"standard"));
            lifecycleStatus.setText(LifecycleDiagnostics.summary(MainActivity.this));
            start.setEnabled(link.paired()&&!AgentService.running);
            stop.setEnabled(AgentService.running);
            cmdStatus.setText("Control: "+AgentService.commandStatus);
            enableCommands.setEnabled(AgentService.running&&"Disabled".equals(AgentService.commandStatus));
            disableCommands.setEnabled(AgentService.running&&!"Disabled".equals(AgentService.commandStatus));
            snapshotStatus.setText("On-demand screenshots: "+(!runSettings.snapshots()?"disabled":AgentAccessibility.snapshotAvailable(MainActivity.this)?"ready":"Accessibility permission required"));
            screenStatus.setText("Screen: "+ScreenCaptureService.status);
            boolean sharing="Sharing enabled".equals(ScreenCaptureService.status);
            share.setEnabled(link.paired()&&!sharing);
            unshare.setEnabled(sharing);
            testFrame.setEnabled(sharing);
            accessStatus.setText("Accessibility: "+(AgentAccessibility.connected()?"enabled":"disabled"));
            boolean selected=!getSharedPreferences("control_settings",MODE_PRIVATE).getString("tree","").isEmpty();
            allFilesStatus.setText("All files access: "+(android.os.Environment.isExternalStorageManager()?"enabled":"disabled"));
            folderStatus.setText("Shared folder: "+(selected?"selected":"not selected"));
            forgetFolder.setEnabled(selected);
            boolean termuxPresent=TermuxBridge.installed(MainActivity.this);
            termuxStatus.setText("Termux: "+(!termuxPresent?"not installed":TermuxBridge.permitted(MainActivity.this)?"permission granted":"permission required"));
            termuxPermission.setEnabled(termuxPresent&&!TermuxBridge.permitted(MainActivity.this));
            installStatus.setText("Install APK: "+(ApkInstallBridge.permitted(MainActivity.this)?"enabled":"permission required"));
            shizukuStatus.setText("Shizuku: "+ShizukuBridge.label(MainActivity.this));
            shizukuOpen.setEnabled(ShizukuBridge.installed(MainActivity.this));
            shizukuGrant.setEnabled(ShizukuBridge.connected()&&!ShizukuBridge.granted());
            handler.postDelayed(this,1000);
        }};
        handler.post(refreshService);
        setContentView(scroll);
    }
    @Override protected void onResume(){
        super.onResume();
        AgentRunSettings settings=new AgentRunSettings(this);
        if(!AgentService.running||(settings.wantedControl()&&!AgentService.controlEnabled)){
            // One foreground fallback on opening the app, never after explicit owner stop.
            LifecycleDiagnostics.resume(this,"activity");
        }
    }
    @Override protected void onActivityResult(int request,int result,android.content.Intent data){
        super.onActivityResult(request,result,data);
        if(request==62&&result==RESULT_OK&&data!=null&&data.getData()!=null){
            android.net.Uri uri=data.getData();
            int mode=data.getFlags()&(android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION|android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            try{
                getContentResolver().takePersistableUriPermission(uri,mode);
                android.content.SharedPreferences prefs=getSharedPreferences("control_settings",MODE_PRIVATE);
                String previous=prefs.getString("tree","");
                prefs.edit().putString("tree",uri.toString()).apply();
                if(!previous.isEmpty()&&!previous.equals(uri.toString())){
                    for(android.content.UriPermission grant:getContentResolver().getPersistedUriPermissions()){
                        if(grant.getUri().toString().equals(previous)){
                            int flags=(grant.isReadPermission()?android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION:0)
                                |(grant.isWritePermission()?android.content.Intent.FLAG_GRANT_WRITE_URI_PERMISSION:0);
                            try{getContentResolver().releasePersistableUriPermission(grant.getUri(),flags);}catch(Exception ignored){}
                        }
                    }
                }
                android.widget.Toast.makeText(this,"Shared folder selected",android.widget.Toast.LENGTH_SHORT).show();
            }catch(Exception e){android.widget.Toast.makeText(this,"Folder grant failed",android.widget.Toast.LENGTH_SHORT).show();}
            return;
        }
        if(request==61&&result==RESULT_OK&&data!=null){
            android.content.Intent service=new android.content.Intent(this,ScreenCaptureService.class).setAction("consent");
            service.putExtra("projection_result",result);service.putExtra("projection_data",data);
            startForegroundService(service);
        }
    }
    private void openOwnerPage(boolean paired){
        try{
            startActivity(new android.content.Intent(android.content.Intent.ACTION_VIEW,
                android.net.Uri.parse(BASE+"/owner/devices?action="+(paired?"list":"new"))));
        }catch(android.content.ActivityNotFoundException e){
            android.widget.Toast.makeText(this,"Открой в браузере "+BASE+"/owner/devices",android.widget.Toast.LENGTH_LONG).show();
        }
    }
    private void openNotificationSettings(){
        android.content.Intent i=new android.content.Intent(android.provider.Settings.ACTION_APP_NOTIFICATION_SETTINGS)
            .putExtra(android.provider.Settings.EXTRA_APP_PACKAGE,getPackageName());
        try{startActivity(i);}
        catch(android.content.ActivityNotFoundException e){
            startActivity(new android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                android.net.Uri.parse("package:"+getPackageName())));
        }
    }
    private void check(){
        probe.setEnabled(false);
        network.setText("Сеть: проверяем…");
        worker.execute(()->{
            String result;
            HttpsURLConnection conn=null;
            try {
                conn=(HttpsURLConnection)new URL(BASE+"/.well-known/oauth-protected-resource/mcp").openConnection();
                conn.setInstanceFollowRedirects(false);
                conn.setConnectTimeout(8000);conn.setReadTimeout(8000);
                conn.setRequestMethod("GET");
                conn.setRequestProperty("Accept","application/json");
                if(conn.getResponseCode()!=200) throw new IllegalStateException("HTTP");
                ByteArrayOutputStream bytes=new ByteArrayOutputStream();
                try(InputStream input=conn.getInputStream()){
                    byte[] buffer=new byte[2048];int n;
                    while((n=input.read(buffer))!=-1){
                        if(bytes.size()+n>65536)throw new IllegalStateException("Size");
                        bytes.write(buffer,0,n);
                    }
                }
                JSONObject doc=new JSONObject(new String(bytes.toByteArray(),StandardCharsets.UTF_8));
                if(!(BASE+"/mcp").equals(doc.getString("resource")))throw new IllegalStateException("Resource");
                if(!BASE.equals(doc.getJSONArray("authorization_servers").getString(0).replaceAll("/$","")))throw new IllegalStateException("Issuer");
                result="HTTPS / OAuth: PASS";
            }catch(Exception e){result="HTTPS / OAuth: FAIL ("+e.getClass().getSimpleName()+")";}
            finally{if(conn!=null)conn.disconnect();}
            final String value=result;
            runOnUiThread(()->{if(!closed){network.setText(value);probe.setEnabled(true);}});
        });
    }
    @Override protected void onDestroy(){closed=true;if(refreshService!=null)handler.removeCallbacks(refreshService);worker.shutdownNow();super.onDestroy();}
}
