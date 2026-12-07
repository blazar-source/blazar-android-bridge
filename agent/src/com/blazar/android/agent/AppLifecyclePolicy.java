package com.blazar.android.agent;

/** Pure lifecycle state policy, shared by local receipt actions and host tests. */
final class AppLifecyclePolicy {
    static final long APPROVAL_MS=5*60*1000L;
    static final long RESULT_MS=15*60*1000L;
    static final long MAX_VERSION=9007199254740991L;
    static boolean removableName(String p){
        return AdminPolicy.packageName(p)&&!AdminPolicy.protectedPackage(p)
            &&!p.equals("com.blazar.android.ime")&&!p.equals("android");
    }
    static boolean terminal(String state){
        return "removed".equals(state)||"not_removed".equals(state)||"failed".equals(state)
            ||"expired".equals(state)||"unknown".equals(state);
    }
    static String expire(String state,long updated,long now){
        if(terminal(state))return state;
        if(now<updated)return "unknown";
        if("awaiting_owner".equals(state)&&now-updated>APPROVAL_MS)return "expired";
        if("submitted".equals(state)&&now-updated>RESULT_MS)return "unknown";
        return state;
    }
    static boolean canBegin(String state,long updated,long now,long expected,long actual,boolean allowed){
        return allowed&&"awaiting_owner".equals(expire(state,updated,now))
            &&expected>=0&&expected<=MAX_VERSION&&expected==actual;
    }
    static String result(String state,boolean success,boolean stillVisible){
        if(!"submitted".equals(state))return state;
        if(success)return stillVisible?"unknown":"removed";
        return stillVisible?"not_removed":"unknown";
    }
    static String installResult(String state,Long expected,Long observed){
        if(!"installed".equals(state)||expected==null||observed==null)return state;
        return expected.equals(observed)?"installed":"unknown";
    }
}
