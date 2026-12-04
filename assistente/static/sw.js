const VERSAO = "timoteo-v9";
const BASE = [
  "/",
  "/manifest.webmanifest",
  "/icon-192.png",
  "/icon-512.png",
  "/sprites/padrao/normal.png",
  "/sprites/padrao/falando.png",
  "/sprites/padrao/piscando.png",
  "/sprites/padrao/pensando.png",
  "/sprites/padrao/perna_grande.png",
  "/sprites/padrao/dormindo.png",
  "/sprites/padrao/sorrisinho.png",
  "/sprites/padrao/dancando1.png",
  "/sprites/padrao/dancando2.png",
  "/sprites/padrao/oi1.png",
  "/sprites/padrao/oi2.png",
  "/sprites/padrao/feliz.png",
  "/sprites/padrao/triste.png",
  "/sprites/padrao/surpreso.png",
  "/sprites/padrao/amando.png",
  "/sprites/padrao/comendo1.png",
  "/sprites/padrao/comendo2.png",
  "/sprites/padrao/bocejando.png",
  "/sprites/padrao/olhando_esq.png",
  "/sprites/padrao/olhando_dir.png",
  "/sprites/padrao/piscadinha.png",
  "/sprites/padrao/sonolento.png",
  "/sprites/padrao/envergonhado.png",
  "/sprites/padrao/satisfeito.png",
  "/sprites/padrao/acolhedor.png",
  "/sprites/padrao/chorando.png",
  "/sprites/padrao/curioso.png"
];

self.addEventListener("install", (e) => {
  // addAll falharia se a fonte ainda não existir; por isso a fonte entra só quando chegar
  e.waitUntil(caches.open(VERSAO).then((c) => c.addAll(BASE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== VERSAO).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== location.origin) return;
  if (["/chat", "/saude", "/voz", "/modelos", "/config", "/memoria", "/criados"].includes(url.pathname)) return; // sempre direto no servidor
  if (/^\/(addon|imagem|arquivos|baixar)\//.test(url.pathname)) return;  // andamento, downloads e arquivos criados: sempre direto

  // Página: tenta o servidor primeiro, cai no cache se o Termux estiver desligado.
  if (req.mode === "navigate") {
    e.respondWith(
      fetch(req).then((r) => {
        if (r.ok) { const copia = r.clone(); caches.open(VERSAO).then((c) => c.put("/", copia)); }
        return r;
      }).catch(() => caches.match("/"))
    );
    return;
  }
  // Imagens, fonte e outros arquivos: cache primeiro (só guarda resposta boa, nunca erro 404).
  e.respondWith(caches.match(req).then((r) => r || fetch(req).then((resp) => {
    if (resp.ok) { const copia = resp.clone(); caches.open(VERSAO).then((c) => c.put(req, copia)); }
    return resp;
  })));
});
