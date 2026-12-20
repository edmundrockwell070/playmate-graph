package com.playmate.graph.player;

import com.getcapacitor.BridgeActivity;
import android.webkit.WebView;

public class MainActivity extends BridgeActivity {
    @Override
    public void onBackPressed() {
        WebView webView = getBridge() == null ? null : getBridge().getWebView();
        if (webView == null) {
            super.onBackPressed();
            return;
        }
        webView.evaluateJavascript("(window.PMG_HANDLE_BACK && window.PMG_HANDLE_BACK()) ? 'handled' : 'exit'", value -> {
            if (!"\"handled\"".equals(value)) {
                MainActivity.super.onBackPressed();
            }
        });
    }
}
