# Ponte entre o app Android (Chaquopy) e o servidor do Timóteo.
# O app chama iniciar() numa thread de fundo. O servidor escuta só dentro do próprio celular (127.0.0.1).
import os
import threading


def iniciar(pasta_dados, porta=47631):
    os.makedirs(pasta_dados, exist_ok=True)
    os.environ["TIMOTEO_DADOS"] = pasta_dados  # precisa estar definido antes de importar o servidor
    import servidor

    threading.Thread(target=servidor.baixar_fonte, daemon=True).start()
    threading.Thread(target=servidor.garantir_niveis, daemon=True).start()
    servidor.app.run(host="127.0.0.1", port=int(porta), threaded=True, use_reloader=False)
