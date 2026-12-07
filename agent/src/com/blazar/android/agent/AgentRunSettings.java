package com.blazar.android.agent;

import android.app.NotificationManager;
import android.content.Context;
import android.content.SharedPreferences;

/** Local owner choices only; no remote operation can change these flags. */
final class AgentRunSettings {
    private final Context ctx;
    private final SharedPreferences p;
    AgentRunSettings(Context context){
        ctx=context.getApplicationContext();
        p=ctx.getSharedPreferences("agent_run_settings",Context.MODE_PRIVATE);
    }
    boolean autoResume(){return p.getBoolean("auto_resume",false);}
    void setAutoResume(boolean enabled){p.edit().putBoolean("auto_resume",enabled).commit();}
    boolean snapshots(){return p.getBoolean("snapshots",false);}
    void setSnapshots(boolean enabled){p.edit().putBoolean("snapshots",enabled).commit();}
    boolean wanted(){return p.getBoolean("wanted",false);}
    boolean wantedControl(){return p.getBoolean("wanted_control",false);}
    void start(){p.edit().putBoolean("wanted",true).commit();}
    void setControl(boolean enabled){p.edit().putBoolean("wanted_control",enabled).commit();}
    void stop(){p.edit().putBoolean("wanted",false).putBoolean("wanted_control",false).commit();}
    boolean allowed(){
        return new AgentLink(ctx).paired()&&ctx.getSystemService(NotificationManager.class).areNotificationsEnabled();
    }
    String resumeReason(){
        return ResumePolicy.reason(autoResume(),wanted(),new AgentLink(ctx).paired(),
            ctx.getSystemService(NotificationManager.class).areNotificationsEnabled());
    }
    boolean mayResume(){return "ready".equals(resumeReason());}
}
