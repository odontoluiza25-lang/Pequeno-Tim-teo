package com.timoteo.app

import android.content.Intent
import android.os.Bundle
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.webkit.JavascriptInterface
import android.webkit.WebView
import org.json.JSONObject

/** Reconhecimento de voz nativo do Android, chamado pela página (window.AndroidVoz). */
class VozAndroid(private val activity: MainActivity, private val web: WebView) {

    private var reconhecedor: SpeechRecognizer? = null

    @JavascriptInterface
    fun ouvir(idioma: String) {
        activity.runOnUiThread {
            cancelarAgora()
            if (!SpeechRecognizer.isRecognitionAvailable(activity)) {
                enviar("error", "service-not-allowed", false)
                enviar("end", "", false)
                return@runOnUiThread
            }
            val r = SpeechRecognizer.createSpeechRecognizer(activity)
            reconhecedor = r
            r.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) = enviar("start", "", false)
                override fun onBeginningOfSpeech() {}
                override fun onRmsChanged(rmsdB: Float) {}
                override fun onBufferReceived(buffer: ByteArray?) {}
                override fun onEndOfSpeech() {}
                override fun onPartialResults(parcial: Bundle?) {
                    val texto = primeiro(parcial) ?: return
                    enviar("result", texto, false)
                }
                override fun onResults(resultados: Bundle?) {
                    enviar("result", primeiro(resultados) ?: "", true)
                    enviar("end", "", false)
                    soltar()
                }
                override fun onError(error: Int) {
                    enviar("error", motivo(error), false)
                    enviar("end", "", false)
                    soltar()
                }
                override fun onEvent(eventType: Int, params: Bundle?) {}
            })
            r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_LANGUAGE, idioma)
                putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            })
        }
    }

    @JavascriptInterface
    fun parar() {
        activity.runOnUiThread { reconhecedor?.stopListening() }
    }

    @JavascriptInterface
    fun cancelar() {
        activity.runOnUiThread { cancelarAgora() }
    }

    private fun cancelarAgora() {
        reconhecedor?.cancel()
        soltar()
    }

    private fun soltar() {
        activity.runOnUiThread {
            reconhecedor?.destroy()
            reconhecedor = null
        }
    }

    private fun primeiro(b: Bundle?): String? =
        b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)?.firstOrNull()

    private fun motivo(erro: Int): String = when (erro) {
        SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS -> "not-allowed"
        SpeechRecognizer.ERROR_NO_MATCH, SpeechRecognizer.ERROR_SPEECH_TIMEOUT -> "no-speech"
        else -> "erro-$erro"
    }

    private fun enviar(tipo: String, texto: String, final: Boolean) {
        val literal = JSONObject.quote(texto)
        activity.runOnUiThread {
            web.evaluateJavascript("window.__timVoz && window.__timVoz('$tipo', $literal, $final);", null)
        }
    }
}
