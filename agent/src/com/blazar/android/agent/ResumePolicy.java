package com.blazar.android.agent;

/** Pure lifecycle decision, also exercised by the host-side Java fixture. */
final class ResumePolicy {
    static boolean mayResume(boolean enabled, boolean wanted, boolean paired, boolean notifications){
        return "ready".equals(reason(enabled,wanted,paired,notifications));
    }
    static String reason(boolean enabled,boolean wanted,boolean paired,boolean notifications){
        if(!enabled)return "opt_out";
        if(!wanted)return "owner_stopped";
        if(!paired)return "not_paired";
        if(!notifications)return "notifications_disabled";
        return "ready";
    }
    static boolean resumeControl(boolean mayResume,boolean wantedControl){
        return mayResume && wantedControl;
    }
}
