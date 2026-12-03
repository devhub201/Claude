package fun.legacycloud.claude;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.os.Environment;
import android.text.InputType;
import android.view.ViewGroup;
import android.webkit.CookieManager;
import android.webkit.DownloadListener;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.Toast;

/**
 * Thin shell around the web app: it opens your own server inside a WebView.
 * The server address is asked once on first launch and can be changed when the page cannot be reached.
 * Chats, the API key and the password all stay on the server; this app stores only the address.
 */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 7;
    private static final int BG = Color.parseColor("#0D0A10");

    private WebView web;
    private ValueCallback<Uri[]> chooser;
    private SharedPreferences prefs;
    private AlertDialog open;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        prefs = getSharedPreferences("app", MODE_PRIVATE);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);

        web = new WebView(this);
        web.setBackgroundColor(BG);
        web.setLayoutParams(new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setMediaPlaybackRequiresUserGesture(true);
        CookieManager cm = CookieManager.getInstance();
        cm.setAcceptCookie(true);
        cm.setAcceptThirdPartyCookies(web, false);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri u = request.getUrl();
                Uri base = Uri.parse(serverUrl());
                if (u.getHost() != null && u.getHost().equalsIgnoreCase(base.getHost())) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "No app can open this link.", Toast.LENGTH_SHORT).show();
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) showUnreachable(String.valueOf(error.getDescription()));
            }
        });

        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
                if (chooser != null) chooser.onReceiveValue(null);
                chooser = callback;
                Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
                pick.addCategory(Intent.CATEGORY_OPENABLE);
                pick.setType("*/*");
                pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try {
                    startActivityForResult(Intent.createChooser(pick, "Choose files"), REQ_FILE);
                } catch (Exception e) {
                    chooser = null;
                    callback.onReceiveValue(null);
                    return false;
                }
                return true;
            }
        });

        web.setDownloadListener(new DownloadListener() {
            @Override
            public void onDownloadStart(String url, String ua, String disposition, String mime, long length) {
                try {
                    DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
                    String cookie = CookieManager.getInstance().getCookie(url);
                    if (cookie != null) r.addRequestHeader("Cookie", cookie);
                    r.setMimeType(mime);
                    r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                    r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, URLUtil.guessFileName(url, disposition, mime));
                    ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(r);
                    Toast.makeText(MainActivity.this, "Downloading to your Downloads folder.", Toast.LENGTH_SHORT).show();
                } catch (Exception e) {
                    Toast.makeText(MainActivity.this, "Download failed: " + e.getMessage(), Toast.LENGTH_LONG).show();
                }
            }
        });

        if (serverUrl().isEmpty()) askAddress(false); else web.loadUrl(serverUrl());
    }

    private String serverUrl() {
        String saved = prefs.getString("url", "");
        if (!saved.isEmpty()) return saved;
        return getString(R.string.default_url).trim();
    }

    private void askAddress(boolean cancelable) {
        if (open != null && open.isShowing()) open.dismiss();
        final EditText box = new EditText(this);
        box.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        box.setHint("https://chat.example.com");
        box.setText(serverUrl());
        box.setSingleLine(true);
        AlertDialog.Builder b = new AlertDialog.Builder(this)
                .setTitle("Server address")
                .setMessage("Where does your Claude server run? Use the https address from your tunnel, or http://IP:8090 on your own network.")
                .setView(box)
                .setCancelable(cancelable)
                .setPositiveButton("Open", (d, w) -> {
                    String v = box.getText().toString().trim();
                    if (!v.matches("(?i)^https?://.+")) v = "https://" + v;
                    while (v.endsWith("/")) v = v.substring(0, v.length() - 1);
                    if (v.length() < 10) {
                        Toast.makeText(this, "That address does not look right.", Toast.LENGTH_SHORT).show();
                        askAddress(cancelable);
                        return;
                    }
                    prefs.edit().putString("url", v).apply();
                    web.loadUrl(v);
                });
        if (cancelable) b.setNegativeButton("Cancel", null);
        open = b.show();
    }

    private void showUnreachable(String why) {
        if (isFinishing() || (open != null && open.isShowing())) return;
        open = new AlertDialog.Builder(this)
                .setTitle("Cannot reach the server")
                .setMessage(why + "\n\n" + serverUrl())
                .setCancelable(false)
                .setPositiveButton("Retry", (d, w) -> web.loadUrl(serverUrl()))
                .setNegativeButton("Change address", (d, w) -> askAddress(true))
                .show();
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        if (req != REQ_FILE || chooser == null) {
            super.onActivityResult(req, res, data);
            return;
        }
        Uri[] out = null;
        if (res == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                int n = data.getClipData().getItemCount();
                out = new Uri[n];
                for (int i = 0; i < n; i++) out[i] = data.getClipData().getItemAt(i).getUri();
            } else if (data.getData() != null) {
                out = new Uri[]{data.getData()};
            }
        }
        chooser.onReceiveValue(out);
        chooser = null;
    }

    @Override
    public void onBackPressed() {
        if (web != null && web.canGoBack()) web.goBack(); else super.onBackPressed();
    }

    @Override
    protected void onPause() {
        CookieManager.getInstance().flush();
        super.onPause();
    }
}
