package com.blazar.android.agent;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;

/** Only an owner-opened notification can enter this non-exported confirmation flow. */
public final class AppRemovalActivity extends Activity {
    private static final int REQUEST=96;
    private String receipt;
    @Override public void onCreate(Bundle state){
        super.onCreate(state);
        Uri u=getIntent().getData();
        if(u==null||!"blazar-remove".equals(u.getScheme())||!"receipt".equals(u.getAuthority())){finish();return;}
        receipt=u.getLastPathSegment();
        if(receipt==null||!receipt.matches("[0-9a-f]{32}")){finish();return;}
        if(state!=null)return; // A recreated Activity waits for the original result, never replays.
        try{
            Intent i=AppRemovalBridge.begin(this,receipt);
            if(i==null){finish();return;}
            startActivityForResult(i,REQUEST);
        }catch(Exception e){AppRemovalBridge.launchFailed(this,receipt);finish();}
    }
    @Override protected void onActivityResult(int requestCode,int resultCode,Intent data){
        super.onActivityResult(requestCode,resultCode,data);
        if(requestCode==REQUEST){AppRemovalBridge.complete(this,receipt,resultCode==RESULT_OK);finish();}
    }
}
