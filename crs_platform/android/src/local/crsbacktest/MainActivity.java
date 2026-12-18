package local.crsbacktest;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

/**
 * 앱 안에 넣어 둔 index.html (assets) 을 WebView 로 보여 준다.
 * 페이지는 file:///android_asset/ 에서 열리고, 최신 시세만 거래소에서 https 로 받는다.
 */
public class MainActivity extends Activity {
    private static final String ASSETS = "file:///android_asset/";
    private WebView web;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.page));
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);   // 거래소·화면 선택을 기억 (localStorage)
        s.setSupportZoom(false);        // 확대·축소는 차트가 직접 처리 (핀치)

        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri.toString().startsWith(ASSETS)) return false;
                // 바깥 링크(TradingView 등)는 폰의 브라우저로 연다
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (ActivityNotFoundException e) {
                    // 열 수 있는 앱이 없으면 아무것도 하지 않는다
                }
                return true;
            }
        });
        web.loadUrl(ASSETS + "index.html");
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
        // 앱으로 돌아왔을 때: 그 사이 4시간봉이 새로 마감됐으면 페이지가 스스로 다시 읽는다 (index.html 의 appResume)
        web.evaluateJavascript("window.appResume && window.appResume()", null);
    }

    @Override
    protected void onPause() {
        web.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        web.destroy();
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();
        else super.onBackPressed();
    }
}
