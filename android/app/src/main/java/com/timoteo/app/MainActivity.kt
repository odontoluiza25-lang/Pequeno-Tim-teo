package com.timoteo.app

import android.Manifest
import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.ContentValues
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Environment
import android.provider.MediaStore
import android.util.Base64
import android.webkit.DownloadListener
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

class MainActivity : ComponentActivity() {

    private lateinit var web: WebView
    private lateinit var voz: VozAndroid
    private var aguardandoArquivos: ValueCallback<Array<Uri>>? = null
    private val porta = 47631

    private val escolherArquivos = registerForActivityResult(ActivityResultContracts.GetMultipleContents()) { uris ->
        aguardandoArquivos?.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
        aguardandoArquivos = null
    }
    private val pedirMicrofone = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        web = WebView(this)
        setContentView(web)
        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
            builtInZoomControls = false
            displayZoomControls = false
        }

        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val host = request.url.host ?: ""
                if (host == "127.0.0.1" || host == "localhost") return false
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, request.url))
                } catch (e: ActivityNotFoundException) {
                    // nenhum app abre este endereço: fica onde está
                }
                return true
            }
        }

        web.webChromeClient = object : WebChromeClient() {
            override fun onShowFileChooser(
                webView: WebView?,
                callback: ValueCallback<Array<Uri>>?,
                params: FileChooserParams?
            ): Boolean {
                aguardandoArquivos?.onReceiveValue(null)
                aguardandoArquivos = callback
                escolherArquivos.launch("*/*")
                return true
            }
        }

        web.setDownloadListener(DownloadListener { url, _, disposicao, mime, _ ->
            baixar(url, disposicao, mime)
        })

        voz = VozAndroid(this, web)
        web.addJavascriptInterface(voz, "AndroidVoz")

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (web.canGoBack()) web.goBack() else finish()
            }
        })

        pedirMicrofone.launch(Manifest.permission.RECORD_AUDIO)
        mostrarHtml("Ligando o Timóteo…", "Um instante, por favor.")
        iniciarServidor()
    }

    override fun onPause() {
        web.onPause()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
    }

    private fun iniciarServidor() {
        thread(name = "timoteo-python") {
            try {
                if (!Python.isStarted()) Python.start(AndroidPlatform(this))
                val pasta = File(filesDir, "timoteo").absolutePath
                Python.getInstance().getModule("android_main").callAttr("iniciar", pasta, porta)
            } catch (e: Throwable) {
                runOnUiThread { mostrarHtml("Não consegui ligar o Timóteo", e.message ?: "Erro desconhecido.") }
            }
        }
        thread(name = "timoteo-espera") {
            val fim = System.currentTimeMillis() + 90_000
            while (System.currentTimeMillis() < fim) {
                if (servidorPronto()) {
                    runOnUiThread { web.loadUrl("http://127.0.0.1:$porta/") }
                    return@thread
                }
                Thread.sleep(400)
            }
            runOnUiThread { mostrarHtml("O Timóteo demorou para ligar", "Feche o app e abra de novo.") }
        }
    }

    private fun servidorPronto(): Boolean = try {
        val con = URL("http://127.0.0.1:$porta/saude").openConnection() as HttpURLConnection
        con.connectTimeout = 500
        con.readTimeout = 1000
        con.responseCode == 200
    } catch (e: Exception) {
        false
    }

    private fun mostrarHtml(titulo: String, texto: String) {
        web.loadData(
            "<html><body style='font-family:sans-serif;padding:24px;color:#333;background:#FBFAF5'>" +
                "<h2>$titulo</h2><p>$texto</p></body></html>",
            "text/html",
            "utf-8"
        )
    }

    /** Downloads da página (imagens, arquivos criados): salva na pasta Downloads do celular. */
    private fun baixar(url: String, disposicao: String?, mime: String?) {
        thread {
            try {
                val nome = Regex("filename=\"?([^\";]+)").find(disposicao ?: "")?.groupValues?.get(1)?.trim()
                    ?: url.substringBefore('?').substringAfterLast('/').ifBlank { "arquivo" }
                val bytes = if (url.startsWith("data:")) {
                    Base64.decode(url.substringAfter("base64,"), Base64.DEFAULT)
                } else {
                    val con = URL(url).openConnection() as HttpURLConnection
                    con.connectTimeout = 15000
                    con.readTimeout = 60000
                    con.inputStream.use { it.readBytes() }
                }
                val arquivo = salvarNosDownloads(nome, mime ?: "application/octet-stream", bytes)
                runOnUiThread {
                    Toast.makeText(this@MainActivity, "Salvo em Downloads: $arquivo", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                runOnUiThread {
                    Toast.makeText(this@MainActivity, "Não consegui salvar este arquivo.", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    private fun salvarNosDownloads(nome: String, mime: String, bytes: ByteArray): String {
        val limpo = nome.replace(Regex("[\\\\/:*?\"<>|]"), "_")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val valores = ContentValues().apply {
                put(MediaStore.Downloads.DISPLAY_NAME, limpo)
                put(MediaStore.Downloads.MIME_TYPE, mime)
                put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
            }
            val uri = contentResolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, valores)
                ?: throw IllegalStateException("não deu para criar o arquivo")
            contentResolver.openOutputStream(uri)?.use { it.write(bytes) }
        } else {
            val pasta = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS)
            pasta.mkdirs()
            File(pasta, limpo).writeBytes(bytes)
        }
        return limpo
    }
}
