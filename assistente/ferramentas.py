#!/usr/bin/env python3
# Ferramentas do Timóteo (v8): ler arquivos, criar arquivos e criar imagens.
# Só usa a biblioteca padrão do Python (nada extra para instalar).
# Se existir o programa pdftotext (pkg install poppler), ele é usado para ler PDFs com mais qualidade.
import base64
import csv
import html as htmllib
import io
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from xml.etree import ElementTree as ET

# ===========================================================================
# 1) LER ARQUIVOS
# ===========================================================================
EXT_TEXTO = {
    "txt", "md", "markdown", "csv", "tsv", "json", "xml", "yaml", "yml", "toml", "ini", "cfg", "conf", "log", "lang",
    "py", "js", "mjs", "ts", "tsx", "jsx", "java", "kt", "c", "h", "cpp", "hpp", "cs", "go", "rs", "rb", "php", "swift",
    "sh", "bash", "bat", "sql", "html", "htm", "css", "scss", "vue", "svelte", "lua", "r", "dart", "gradle",
    "mcfunction", "mcmeta", "properties", "env", "gitignore", "tex", "srt", "vtt", "rtf",
}
EXT_ZIP = {"zip", "mcaddon", "mcpack", "mcworld", "mctemplate", "apk_nao"}
LIMITE_ENTRADA = 300_000       # bytes lidos de cada arquivo dentro de um zip
LIMITE_ZIP_TOTAL = 900_000


def _decodificar(b):
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return b.decode(enc)
        except (UnicodeDecodeError, UnicodeError):
            continue
    return b.decode("utf-8", "ignore")


def _tira_tags(x):
    x = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", x)
    x = re.sub(r"(?s)<[^>]+>", " ", x)
    return re.sub(r"[ \t\r\f\v]+", " ", htmllib.unescape(x))


def _ns(tag):
    return tag.rsplit("}", 1)[-1]


def _ler_docx(b):
    z = zipfile.ZipFile(io.BytesIO(b))
    xml = z.read("word/document.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"</w:tc>", " | ", xml)
    xml = re.sub(r"<w:(tab|br)[^>]*/>", " ", xml)
    texto = htmllib.unescape(re.sub(r"<[^>]+>", "", xml))
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+\n", "\n", texto)).strip()


def _col_num(ref):
    letras = re.match(r"[A-Z]+", ref or "")
    n = 0
    for ch in (letras.group(0) if letras else "A"):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _ler_xlsx(b, max_linhas=400):
    z = zipfile.ZipFile(io.BytesIO(b))
    nomes = z.namelist()
    comp = []
    if "xl/sharedStrings.xml" in nomes:
        raiz = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in raiz:
            comp.append("".join(t.text or "" for t in si.iter() if _ns(t.tag) == "t"))
    abas = []
    try:
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        alvo = {r.get("Id"): r.get("Target") for r in rels}
        for s in wb.iter():
            if _ns(s.tag) == "sheet":
                rid = [v for k, v in s.attrib.items() if k.endswith("}id")]
                t = alvo.get(rid[0]) if rid else None
                if t:
                    t = t.lstrip("/")
                    abas.append((s.get("name"), t if t.startswith("xl/") else "xl/" + t))
    except Exception:
        abas = [(os.path.basename(n), n) for n in sorted(nomes) if re.match(r"xl/worksheets/sheet\d+\.xml$", n)]
    saida = []
    for nome, caminho in abas[:8]:
        try:
            raiz = ET.fromstring(z.read(caminho))
        except Exception:
            continue
        saida.append("## Planilha: %s" % nome)
        linhas = 0
        for row in raiz.iter():
            if _ns(row.tag) != "row":
                continue
            valores = {}
            for c in row:
                if _ns(c.tag) != "c":
                    continue
                tipo, v, val = c.get("t"), None, ""
                for f in c:
                    if _ns(f.tag) == "v":
                        v = f.text or ""
                    elif _ns(f.tag) == "is":
                        val = "".join(t.text or "" for t in f.iter() if _ns(t.tag) == "t")
                if tipo == "s" and v is not None and v.isdigit() and int(v) < len(comp):
                    val = comp[int(v)]
                elif v is not None and not val:
                    val = v
                if val != "":
                    valores[_col_num(c.get("r"))] = val
            if valores:
                m = max(valores) + 1
                saida.append(" | ".join(str(valores.get(i, "")) for i in range(m)))
                linhas += 1
                if linhas >= max_linhas:
                    saida.append("… (mais linhas não mostradas)")
                    break
    return "\n".join(saida).strip()


def _ler_pptx(b):
    z = zipfile.ZipFile(io.BytesIO(b))
    slides = sorted((n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                    key=lambda n: int(re.search(r"(\d+)\.xml", n).group(1)))
    saida = []
    for i, n in enumerate(slides, 1):
        xml = z.read(n).decode("utf-8", "ignore")
        xml = re.sub(r"</a:p>", "\n", xml)
        t = htmllib.unescape(re.sub(r"<[^>]+>", "", xml))
        t = re.sub(r"\n{2,}", "\n", t).strip()
        saida.append("## Slide %d\n%s" % (i, t))
    return "\n\n".join(saida).strip()


def _ler_odf(b):
    z = zipfile.ZipFile(io.BytesIO(b))
    xml = z.read("content.xml").decode("utf-8", "ignore")
    xml = re.sub(r"</text:(p|h)>", "\n", xml)
    xml = re.sub(r"</table:table-cell>", " | ", xml)
    xml = re.sub(r"</table:table-row>", "\n", xml)
    return re.sub(r"\n{3,}", "\n\n", htmllib.unescape(re.sub(r"<[^>]+>", "", xml))).strip()


def _ler_pdf(b):
    aviso = ""
    exe = shutil.which("pdftotext")
    if exe:
        try:
            p = subprocess.run([exe, "-layout", "-enc", "UTF-8", "-", "-"], input=b, capture_output=True, timeout=60)
            t = p.stdout.decode("utf-8", "ignore").strip()
            if len(t) > 20:
                return t, ""
        except Exception:
            pass
    for modulo in ("pypdf", "PyPDF2"):
        try:
            lib = __import__(modulo)
            r = lib.PdfReader(io.BytesIO(b))
            t = "\n\n".join((pg.extract_text() or "") for pg in r.pages).strip()
            if len(t) > 20:
                return t, ""
        except Exception:
            continue
    # último recurso (simples): pega o texto de fluxos comprimidos
    pedacos = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", b, re.S):
        dados = m.group(1)
        try:
            dados = zlib.decompress(dados)
        except Exception:
            continue
        if b"BT" not in dados:
            continue
        for linha in re.findall(rb"\[(.*?)\]\s*TJ|\((.*?)(?<!\\)\)\s*Tj", dados, re.S):
            parte = linha[0] or linha[1]
            txt = b"".join(re.findall(rb"\((.*?)(?<!\\)\)", parte, re.S)) if linha[0] else parte
            pedacos.append(txt.replace(rb"\(", b"(").replace(rb"\)", b")").decode("latin-1", "ignore"))
    t = re.sub(r"\s+", " ", " ".join(pedacos)).strip()
    if len(t) > 40:
        aviso = "Li o PDF de um jeito simples e pode faltar texto."
        return t, aviso
    return "", "Não consegui tirar texto deste PDF (talvez seja escaneado, só com imagens)."


def _ler_zip(b, nome):
    z = zipfile.ZipFile(io.BytesIO(b))
    infos = [i for i in z.infolist() if not i.is_dir()]
    saida = ["Conteúdo do pacote %s (%d arquivos):" % (nome, len(infos))]
    for i in infos[:250]:
        saida.append("- %s (%d bytes)" % (i.filename, i.file_size))
    if len(infos) > 250:
        saida.append("… e mais %d arquivos" % (len(infos) - 250))

    def prioridade(i):
        n = i.filename.lower()
        if n.endswith("manifest.json"):
            return 0
        if n.endswith(("pack_manifest.json",)):
            return 1
        if n.endswith((".js", ".ts", ".py")):
            return 2
        if n.endswith((".json", ".mcfunction", ".lang", ".txt", ".md", ".yml", ".yaml", ".xml", ".html", ".css")):
            return 3
        return 9

    total = 0
    for i in sorted(infos, key=prioridade):
        if prioridade(i) == 9 or total > LIMITE_ZIP_TOTAL:
            continue
        try:
            dados = z.open(i).read(LIMITE_ENTRADA)
        except Exception:
            continue
        if b"\x00" in dados[:2000]:
            continue
        txt = _decodificar(dados).strip()
        if not txt:
            continue
        total += len(txt)
        saida.append("\n===== %s =====\n%s" % (i.filename, txt))
    return "\n".join(saida)


def ler_arquivo(nome, dados):
    """Retorna (texto, aviso, tipo). texto vazio = não deu para ler (aviso explica)."""
    ext = nome.rsplit(".", 1)[-1].lower() if "." in nome else ""
    try:
        if ext in EXT_TEXTO or ext == "":
            t = _decodificar(dados)
            if ext in ("html", "htm"):
                t = re.sub(r"\n\s*\n+", "\n", _tira_tags(t))
            elif ext == "json":
                try:
                    t = json.dumps(json.loads(t), ensure_ascii=False, indent=1)
                except Exception:
                    pass
            elif ext == "rtf":
                t = re.sub(r"\\'[0-9a-f]{2}|\\[a-z]+-?\d* ?|[{}]", " ", t)
            if b"\x00" in dados[:2000] and ext == "":
                return "", "Esse arquivo parece binário (não é texto).", "binário"
            return t.strip(), "", "texto"
        if ext == "docx":
            return _ler_docx(dados), "", "Word"
        if ext == "xlsx":
            return _ler_xlsx(dados), "", "Excel"
        if ext == "pptx":
            return _ler_pptx(dados), "", "PowerPoint"
        if ext in ("odt", "ods", "odp"):
            return _ler_odf(dados), "", "LibreOffice"
        if ext == "pdf":
            t, av = _ler_pdf(dados)
            return t, av, "PDF"
        if ext in EXT_ZIP:
            return _ler_zip(dados, nome), "", "pacote"
        if ext in ("doc", "xls", "ppt"):
            return "", "Esse é o formato antigo do Office (.%s). Salve como .%sx e envie de novo." % (ext, ext), ext
        if ext in ("mp3", "wav", "m4a", "ogg", "mp4", "mkv", "avi", "mov", "webm"):
            return "", "Ainda não consigo ouvir áudio nem assistir vídeo. Se tiver a transcrição em texto, me manda!", ext
        if zipfile.is_zipfile(io.BytesIO(dados)):
            return _ler_zip(dados, nome), "", "pacote"
        t = _decodificar(dados)
        if b"\x00" not in dados[:2000]:
            return t.strip(), "", "texto"
        return "", "Não sei ler esse tipo de arquivo (.%s) ainda." % ext, ext
    except zipfile.BadZipFile:
        return "", "O arquivo está corrompido ou não é do tipo que o nome diz.", ext
    except Exception as e:
        return "", "Tive um problema ao abrir o arquivo (%s)." % type(e).__name__, ext


def recortar(texto, orcamento, pergunta=""):
    """Se o texto for maior que o orçamento, mantém o começo e os trechos mais parecidos com a pergunta."""
    if len(texto) <= orcamento:
        return texto, False
    cabeca = texto[: int(orcamento * 0.28)]
    resto = texto[len(cabeca):]
    blocos = [resto[i:i + 1400] for i in range(0, len(resto), 1400)]
    palavras = {p for p in re.findall(r"[a-zà-ú0-9_]{4,}", pergunta.lower())}

    def nota(i):
        b = blocos[i].lower()
        pts = sum(b.count(p) for p in palavras) * 3
        return pts + (1.5 if i >= len(blocos) - 2 else 0) - i * 0.002

    escolhidos, usado = [], len(cabeca)
    for i in sorted(range(len(blocos)), key=nota, reverse=True):
        if usado + len(blocos[i]) > orcamento:
            continue
        escolhidos.append(i)
        usado += len(blocos[i])
    out, ultimo = [cabeca], -2
    for i in sorted(escolhidos):
        out.append("\n[… trecho pulado …]\n" if i != ultimo + 1 else "")
        out.append(blocos[i])
        ultimo = i
    return "".join(out), True


# ===========================================================================
# 2) CRIAR ARQUIVOS
# ===========================================================================
EXT_CRIAR_TEXTO = {
    "txt", "md", "csv", "tsv", "json", "xml", "yaml", "yml", "toml", "ini", "html", "css", "js", "ts", "py", "java", "kt",
    "c", "cpp", "cs", "go", "rs", "php", "sh", "sql", "lua", "mcfunction", "lang", "properties", "srt", "svg", "log", "bat",
}
EXT_CRIAR = EXT_CRIAR_TEXTO | {"docx", "xlsx", "pdf"}


def nome_seguro(nome, padrao="arquivo"):
    nome = os.path.basename(str(nome or "")).strip()
    base, _, ext = nome.rpartition(".")
    if not base:
        base, ext = nome, ""
    base = re.sub(r"[^A-Za-z0-9_\-]+", "_", re.sub(r"[\u0300-\u036f]", "", __import__("unicodedata").normalize("NFD", base))).strip("_")[:50] or padrao
    ext = re.sub(r"[^a-z0-9]", "", ext.lower())[:10]
    return base, ext


def _bloco_md(texto):
    """Divide Markdown simples em blocos: ('h',nivel,txt) ('p',txt) ('li',txt) ('n',n,txt) ('tabela',[linhas]) ('codigo',txt) ('hr',)"""
    blocos, linhas, i = [], texto.replace("\r\n", "\n").split("\n"), 0
    while i < len(linhas):
        l = linhas[i]
        s = l.strip()
        if s.startswith("```"):
            cod = []
            i += 1
            while i < len(linhas) and not linhas[i].strip().startswith("```"):
                cod.append(linhas[i])
                i += 1
            i += 1
            blocos.append(("codigo", "\n".join(cod)))
            continue
        if not s:
            i += 1
            continue
        m = re.match(r"(#{1,4})\s+(.*)", s)
        if m:
            blocos.append(("h", len(m.group(1)), m.group(2).strip()))
        elif re.fullmatch(r"[-*_]{3,}", s):
            blocos.append(("hr",))
        elif s.startswith("|") and s.count("|") >= 2:
            tab = []
            while i < len(linhas) and linhas[i].strip().startswith("|"):
                cel = [c.strip() for c in linhas[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", c) for c in cel if c):
                    tab.append(cel)
                i += 1
            blocos.append(("tabela", tab))
            continue
        elif re.match(r"[-*•]\s+", s):
            blocos.append(("li", re.sub(r"^[-*•]\s+", "", s)))
        elif re.match(r"\d+[.)]\s+", s):
            mm = re.match(r"(\d+)[.)]\s+(.*)", s)
            blocos.append(("n", mm.group(1), mm.group(2)))
        else:
            blocos.append(("p", s))
        i += 1
    return blocos


def _sem_md(t):
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"\1", t)
    return re.sub(r"`([^`]+)`", r"\1", t)


# ----------------------------- DOCX ----------------------------------------
def _x(t):
    return htmllib.escape(t, quote=False)


def _runs_docx(txt, base=""):
    """**negrito**, *itálico* e `código` viram trechos formatados."""
    partes = re.split(r"(\*\*.+?\*\*|`[^`]+`|(?<!\*)\*(?!\s)[^*]+?(?<!\s)\*(?!\*))", txt)
    out = []
    for p in partes:
        if not p:
            continue
        props = base
        if p.startswith("**") and p.endswith("**") and len(p) > 4:
            p, props = p[2:-2], props + "<w:b/>"
        elif p.startswith("`") and p.endswith("`") and len(p) > 2:
            p, props = p[1:-1], props + '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas"/><w:color w:val="9A3412"/><w:shd w:val="clear" w:color="auto" w:fill="F3F0E6"/>'
        elif p.startswith("*") and p.endswith("*") and len(p) > 2:
            p, props = p[1:-1], props + "<w:i/>"
        out.append('<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>' % ("<w:rPr>%s</w:rPr>" % props if props else "", _x(p)))
    return "".join(out)


def criar_docx(titulo, conteudo):
    corpo = []
    blocos = _bloco_md(conteudo)
    # se o primeiro bloco for um título nível 1, ele vira o título do documento
    if blocos and blocos[0][0] == "h" and blocos[0][1] == 1:
        titulo = blocos[0][2]
        blocos = blocos[1:]
    if titulo:
        corpo.append('<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>%s</w:p>' % _runs_docx(_sem_md(titulo)))
        corpo.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="12" w:space="1" w:color="F2B705"/></w:pBdr><w:spacing w:after="240"/></w:pPr></w:p>')
    for b in blocos:
        k = b[0]
        if k == "h":
            est = "Heading%d" % min(3, max(1, b[1] - 1 if b[1] > 1 else 1))
            corpo.append('<w:p><w:pPr><w:pStyle w:val="%s"/></w:pPr>%s</w:p>' % (est, _runs_docx(_sem_md(b[2]))))
        elif k == "p":
            corpo.append('<w:p><w:pPr><w:pStyle w:val="Normal"/></w:pPr>%s</w:p>' % _runs_docx(b[1]))
        elif k == "li":
            corpo.append('<w:p><w:pPr><w:pStyle w:val="Normal"/><w:spacing w:after="60"/><w:ind w:left="540" w:hanging="270"/></w:pPr>'
                         '<w:r><w:rPr><w:color w:val="F2A100"/><w:b/></w:rPr><w:t xml:space="preserve">•  </w:t></w:r>%s</w:p>' % _runs_docx(b[1]))
        elif k == "n":
            corpo.append('<w:p><w:pPr><w:pStyle w:val="Normal"/><w:spacing w:after="60"/><w:ind w:left="540" w:hanging="360"/></w:pPr>'
                         '<w:r><w:rPr><w:b/><w:color w:val="F2A100"/></w:rPr><w:t xml:space="preserve">%s.  </w:t></w:r>%s</w:p>' % (b[1], _runs_docx(b[2])))
        elif k == "codigo":
            for ln in b[1].split("\n") or [""]:
                corpo.append('<w:p><w:pPr><w:spacing w:after="0" w:line="260" w:lineRule="auto"/><w:shd w:val="clear" w:color="auto" w:fill="F3F0E6"/><w:ind w:left="200" w:right="200"/></w:pPr>'
                             '<w:r><w:rPr><w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/><w:sz w:val="19"/></w:rPr><w:t xml:space="preserve">%s</w:t></w:r></w:p>' % _x(ln))
            corpo.append('<w:p><w:pPr><w:spacing w:after="120"/></w:pPr></w:p>')
        elif k == "hr":
            corpo.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" w:color="D9D3BF"/></w:pBdr></w:pPr></w:p>')
        elif k == "tabela" and b[1]:
            ncol = max(len(r) for r in b[1])
            larg = int(9000 / ncol)
            linhas = []
            for ri, r in enumerate(b[1]):
                celulas = []
                for ci in range(ncol):
                    t = r[ci] if ci < len(r) else ""
                    cab = ri == 0
                    sombra = '<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % ("FFE08A" if cab else ("FBF8EE" if ri % 2 == 0 else "FFFFFF"))
                    celulas.append('<w:tc><w:tcPr><w:tcW w:w="%d" w:type="dxa"/>%s</w:tcPr><w:p><w:pPr><w:spacing w:before="40" w:after="40"/></w:pPr>%s</w:p></w:tc>'
                                   % (larg, sombra, _runs_docx(t, "<w:b/>" if cab else "")))
                linhas.append("<w:tr>%s</w:tr>" % "".join(celulas))
            corpo.append('<w:tbl><w:tblPr><w:tblW w:w="0" w:type="auto"/><w:tblBorders>'
                         + "".join('<w:%s w:val="single" w:sz="4" w:space="0" w:color="CFC8B0"/>' % s for s in ("top", "left", "bottom", "right", "insideH", "insideV"))
                         + '</w:tblBorders><w:tblCellMar><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tblCellMar></w:tblPr>%s</w:tbl>' % "".join(linhas))
            corpo.append('<w:p><w:pPr><w:spacing w:after="120"/></w:pPr></w:p>')
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
    documento = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document %s><w:body>%s'
                 '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1300" w:right="1300" w:bottom="1300" w:left="1300" w:header="708" w:footer="708" w:gutter="0"/></w:sectPr></w:body></w:document>') % (ns, "".join(corpo))

    def estilo(i, nome, tam, cor, antes, depois, negrito=True, extra=""):
        return ('<w:style w:type="paragraph" w:styleId="%s"><w:name w:val="%s"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/>'
                '<w:pPr><w:keepNext/><w:spacing w:before="%d" w:after="%d"/>%s</w:pPr><w:rPr>%s<w:color w:val="%s"/><w:sz w:val="%d"/></w:rPr></w:style>'
                % (i, nome, antes, depois, extra, "<w:b/>" if negrito else "", cor, tam))

    estilos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
               '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/><w:sz w:val="23"/><w:lang w:val="pt-BR"/></w:rPr></w:rPrDefault>'
               '<w:pPrDefault><w:pPr><w:spacing w:after="140" w:line="300" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
               '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/><w:rPr><w:color w:val="26221A"/></w:rPr></w:style>'
               + estilo("Title", "Title", 52, "17140F", 0, 120, True)
               + estilo("Heading1", "heading 1", 34, "17140F", 320, 100)
               + estilo("Heading2", "heading 2", 28, "B45309", 240, 80)
               + estilo("Heading3", "heading 3", 24, "57534E", 200, 60)
               + "</w:styles>")
    tipos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
    docrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
               '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    agora = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            '<dc:title>%s</dc:title><dc:creator>Timóteo</dc:creator><dcterms:created xsi:type="dcterms:W3CDTF">%s</dcterms:created></cp:coreProperties>') % (_x(_sem_md(titulo or "Documento")), agora)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", documento)
        z.writestr("word/styles.xml", estilos)
        z.writestr("word/_rels/document.xml.rels", docrels)
        z.writestr("docProps/core.xml", core)
    return buf.getvalue()


# ----------------------------- XLSX ----------------------------------------
def _tabela_de_texto(conteudo):
    """Aceita CSV (vírgula ou ponto e vírgula) ou tabela Markdown."""
    conteudo = conteudo.strip("\n")
    linhas = [l for l in conteudo.split("\n") if l.strip()]
    if linhas and linhas[0].strip().startswith("|"):
        tab = []
        for l in linhas:
            cel = [c.strip() for c in l.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cel if c):
                continue
            tab.append(cel)
        return tab
    try:
        dialeto = csv.Sniffer().sniff("\n".join(linhas[:10]), delimiters=",;\t|")
    except Exception:
        dialeto = csv.excel
    return [r for r in csv.reader(io.StringIO("\n".join(linhas)), dialeto)]


def _col_letra(n):
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def criar_xlsx(titulo, conteudo):
    linhas = _tabela_de_texto(conteudo)
    if not linhas:
        linhas = [["(vazio)"]]
    ncol = max(len(r) for r in linhas)
    larguras = [8] * ncol
    for r in linhas:
        for i, v in enumerate(r):
            larguras[i] = min(60, max(larguras[i], len(str(v)) + 3))
    xml_linhas = []
    for ri, r in enumerate(linhas):
        cel = []
        for ci in range(ncol):
            v = (r[ci] if ci < len(r) else "").strip()
            ref = "%s%d" % (_col_letra(ci), ri + 1)
            if v == "":
                continue
            estilo = 1 if ri == 0 else (2 if ri % 2 == 0 else 0)
            limpo = v.replace("R$", "").replace(" ", "")
            num = None
            if v.startswith("="):
                cel.append('<c r="%s" s="%d"><f>%s</f></c>' % (ref, estilo, _x(v[1:])))
                continue
            if ri > 0 and re.fullmatch(r"-?\d+([.,]\d+)?%?", limpo) and not re.fullmatch(r"0\d+", limpo):
                try:
                    num = float(limpo.rstrip("%").replace(",", "."))
                    if limpo.endswith("%"):
                        num /= 100
                except ValueError:
                    num = None
            if num is not None:
                cel.append('<c r="%s" s="%d"><v>%s</v></c>' % (ref, estilo, repr(num)))
            else:
                cel.append('<c r="%s" s="%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>' % (ref, estilo, _x(v)))
        altura = ' ht="26" customHeight="1"' if ri == 0 else ""
        xml_linhas.append('<row r="%d"%s>%s</row>' % (ri + 1, altura, "".join(cel)))
    colunas = "".join('<col min="%d" max="%d" width="%d" customWidth="1"/>' % (i + 1, i + 1, w) for i, w in enumerate(larguras))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0" showGridLines="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             '<cols>%s</cols><sheetData>%s</sheetData><autoFilter ref="A1:%s%d"/></worksheet>') % (colunas, "".join(xml_linhas), _col_letra(ncol - 1), len(linhas))
    estilos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
               '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><color rgb="FF17140F"/><name val="Calibri"/></font></fonts>'
               '<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>'
               '<fill><patternFill patternType="solid"><fgColor rgb="FFFFC933"/><bgColor indexed="64"/></patternFill></fill>'
               '<fill><patternFill patternType="solid"><fgColor rgb="FFFBF8EE"/><bgColor indexed="64"/></patternFill></fill></fills>'
               '<borders count="2"><border><left/><right/><top/><bottom/><diagonal/></border>'
               '<border><left style="thin"><color rgb="FFE3DDC8"/></left><right style="thin"><color rgb="FFE3DDC8"/></right><top style="thin"><color rgb="FFE3DDC8"/></top><bottom style="thin"><color rgb="FFE3DDC8"/></bottom><diagonal/></border></borders>'
               '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
               '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1"><alignment vertical="center"/></xf>'
               '<xf numFmtId="0" fontId="1" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1"><alignment vertical="center"/></xf>'
               '<xf numFmtId="0" fontId="0" fillId="3" borderId="1" xfId="0" applyFill="1" applyBorder="1"><alignment vertical="center"/></xf></cellXfs>'
               '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>')
    nome_aba = re.sub(r"[\[\]\\/*?:]", " ", titulo or "Planilha")[:30].strip() or "Planilha"
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="%s" sheetId="1" r:id="rId1"/></sheets></workbook>') % _x(nome_aba)
    wbrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
              '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    tipos = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
             '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
             '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", wb)
        z.writestr("xl/_rels/workbook.xml.rels", wbrels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        z.writestr("xl/styles.xml", estilos)
    return buf.getvalue()


# ------------------------------ PDF ----------------------------------------
_HELV = {" ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389, "+": 584, ",": 278,
         "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015, "[": 278, "\\": 278,
         "]": 278, "^": 469, "_": 556, "`": 333, "{": 334, "|": 260, "}": 334, "~": 584}
for _c in "0123456789":
    _HELV[_c] = 556
for _c, _w in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", [667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611]):
    _HELV[_c] = _w
for _c, _w in zip("abcdefghijklmnopqrstuvwxyz", [556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500]):
    _HELV[_c] = _w


def _larg(t, tam, negrito=False):
    import unicodedata
    total = 0
    for ch in t:
        base = unicodedata.normalize("NFD", ch)[0]
        total += _HELV.get(base, 556)
    return total * tam / 1000.0 * (1.06 if negrito else 1.0)


def _cp1252(t):
    t = t.replace("\u2192", "->").replace("\u2713", "v").replace("\u00a0", " ")
    return t.encode("cp1252", "replace")


def _pdf_str(b):
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _quebrar(texto, tam, largura, negrito=False):
    palavras, linhas, atual = texto.split(), [], ""
    for p in palavras:
        teste = (atual + " " + p).strip()
        if _larg(teste, tam, negrito) <= largura or not atual:
            atual = teste
        else:
            linhas.append(atual)
            atual = p
    if atual:
        linhas.append(atual)
    # palavra gigante (ex.: link): corta
    final = []
    for l in linhas:
        while _larg(l, tam, negrito) > largura and len(l) > 8:
            n = len(l)
            while n > 4 and _larg(l[:n], tam, negrito) > largura:
                n -= 1
            final.append(l[:n])
            l = l[n:]
        final.append(l)
    return final or [""]


def criar_pdf(titulo, conteudo):
    W, H, M = 595.0, 842.0, 56.0
    larg_texto = W - 2 * M
    paginas, ops, y = [], [], H - M

    def nova():
        nonlocal ops, y
        if ops:
            paginas.append(ops)
        ops, y = [], H - M

    def texto(x, yy, t, tam, fonte="F1", cor=(0.09, 0.08, 0.06)):
        ops.append(b"BT /%s %.1f Tf %.3f %.3f %.3f rg %.1f %.1f Td (%s) Tj ET" % (fonte.encode(), tam, cor[0], cor[1], cor[2], x, yy, _pdf_str(_cp1252(t))))

    def retangulo(x, yy, w, h, cor):
        ops.append(b"%.3f %.3f %.3f rg %.1f %.1f %.1f %.1f re f" % (cor[0], cor[1], cor[2], x, yy, w, h))

    def garantir(altura):
        nonlocal y
        if y - altura < M + 14:
            nova()

    blocos = _bloco_md(conteudo)
    if blocos and blocos[0][0] == "h" and blocos[0][1] == 1:
        titulo = blocos[0][2]
        blocos = blocos[1:]
    if titulo:
        retangulo(M, y - 4, 46, 5, (1.0, 0.788, 0.2))
        y -= 34
        for l in _quebrar(_sem_md(titulo), 26, larg_texto, True):
            texto(M, y, l, 26, "F2")
            y -= 31
        y -= 8
    for b in blocos:
        k = b[0]
        if k == "h":
            tam = {1: 19, 2: 16, 3: 13.5, 4: 12}.get(b[1], 12)
            cor = (0.09, 0.08, 0.06) if b[1] <= 2 else (0.35, 0.33, 0.3)
            if b[1] == 2:
                cor = (0.70, 0.33, 0.04)
            linhas = _quebrar(_sem_md(b[2]), tam, larg_texto, True)
            garantir(len(linhas) * (tam + 5) + 22)
            y -= 12
            for l in linhas:
                texto(M, y, l, tam, "F2", cor)
                y -= tam + 5
            y -= 3
        elif k == "p":
            linhas = _quebrar(_sem_md(b[1]), 11, larg_texto)
            for l in linhas:
                garantir(16)
                texto(M, y, l, 11)
                y -= 15.5
            y -= 5
        elif k in ("li", "n"):
            marca = "\u2022" if k == "li" else b[1] + "."
            conteudo_li = _sem_md(b[1] if k == "li" else b[2])
            linhas = _quebrar(conteudo_li, 11, larg_texto - 22)
            for i, l in enumerate(linhas):
                garantir(16)
                if i == 0:
                    texto(M + 6, y, marca, 11, "F2", (0.95, 0.63, 0.0))
                texto(M + 22, y, l, 11)
                y -= 15.5
            y -= 2
        elif k == "codigo":
            for l in b[1].split("\n"):
                for sub in _quebrar(l.replace("\t", "    ") or " ", 9.5, larg_texto - 16) if len(l) > 0 else [" "]:
                    garantir(14)
                    retangulo(M, y - 4, larg_texto, 13.5, (0.953, 0.941, 0.902))
                    texto(M + 8, y, sub, 9.5, "F3")
                    y -= 13.5
            y -= 8
        elif k == "hr":
            garantir(14)
            retangulo(M, y - 4, larg_texto, 0.8, (0.85, 0.83, 0.75))
            y -= 14
        elif k == "tabela" and b[1]:
            ncol = max(len(r) for r in b[1])
            col_w = larg_texto / ncol
            for ri, r in enumerate(b[1]):
                celulas = [_quebrar(_sem_md(r[ci] if ci < len(r) else ""), 10, col_w - 10, ri == 0) for ci in range(ncol)]
                altura = max(len(c) for c in celulas) * 13.5 + 8
                garantir(altura)
                cor = (1.0, 0.878, 0.54) if ri == 0 else ((0.984, 0.973, 0.933) if ri % 2 == 0 else (1, 1, 1))
                retangulo(M, y - altura + 10, larg_texto, altura, cor)
                retangulo(M, y - altura + 10, larg_texto, 0.6, (0.81, 0.78, 0.69))
                for ci, c in enumerate(celulas):
                    for li, l in enumerate(c):
                        texto(M + ci * col_w + 5, y - 1 - li * 13.5, l, 10, "F2" if ri == 0 else "F1")
                y -= altura
            y -= 10
    nova()
    # monta o arquivo
    objs = []

    def add(corpo):
        objs.append(corpo)
        return len(objs)

    cat = add(b"")          # 1 catálogo (preenchido depois)
    pgs = add(b"")          # 2 páginas
    f1 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    f2 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    f3 = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    ids = []
    total = len(paginas)
    for n, p in enumerate(paginas, 1):
        rodape = b"BT /F1 8.5 Tf 0.5 0.5 0.5 rg %.1f 28 Td (%s) Tj ET" % (W / 2 - 14, _pdf_str(_cp1252("%d / %d" % (n, total))))
        fluxo = b"\n".join(p) + b"\n" + rodape
        c = add(b"<< /Length %d >>\nstream\n" % len(fluxo) + fluxo + b"\nendstream")
        pg = add(b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d] /Resources << /Font << /F1 %d 0 R /F2 %d 0 R /F3 %d 0 R >> >> /Contents %d 0 R >>" % (pgs, W, H, f1, f2, f3, c))
        ids.append(pg)
    objs[cat - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pgs
    objs[pgs - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(b"%d 0 R" % i for i in ids), len(ids))
    info = add(b"<< /Title (%s) /Producer (Timoteo) >>" % _pdf_str(_cp1252(_sem_md(titulo or "Documento"))))
    saida = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    pos = []
    for i, o in enumerate(objs, 1):
        pos.append(len(saida))
        saida += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(saida)
    saida += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for p in pos:
        saida += b"%010d 00000 n \n" % p
    saida += b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, cat, info, xref)
    return bytes(saida)


def criar_arquivo(nome, conteudo, pasta):
    """Cria o arquivo na pasta. Retorna dict {n, kb} ou levanta ValueError."""
    base, ext = nome_seguro(nome)
    if ext not in EXT_CRIAR:
        ext = "txt" if not ext else ext
        if ext not in EXT_CRIAR:
            raise ValueError("tipo de arquivo não permitido (.%s)" % ext)
    conteudo = str(conteudo or "").strip("\n")
    if not conteudo.strip():
        raise ValueError("arquivo vazio")
    os.makedirs(pasta, exist_ok=True)
    final = "%s.%s" % (base, ext)
    if os.path.exists(os.path.join(pasta, final)):
        final = "%s_%s.%s" % (base, secrets.token_hex(2), ext)
    caminho = os.path.join(pasta, final)
    if ext == "docx":
        dados = criar_docx("", conteudo)
    elif ext == "xlsx":
        dados = criar_xlsx(base.replace("_", " "), conteudo)
    elif ext == "pdf":
        dados = criar_pdf("", conteudo)
    else:
        dados = conteudo.encode("utf-8")
        if ext in ("csv", "tsv"):
            dados = b"\xef\xbb\xbf" + dados      # o Excel abre acentos certinho
    with open(caminho, "wb") as f:
        f.write(dados)
    return {"n": final, "kb": max(1, round(len(dados) / 1024))}


TAG_ARQUIVO = re.compile(r"\[\[\s*arquivo\s*:\s*([^\]\n]{1,80}?)\s*\]\]\s*\n?(.*?)\[\[\s*/\s*arquivo\s*\]\]", re.I | re.S)
TAG_ARQUIVO_ABERTA = re.compile(r"\[\[\s*arquivo\s*:\s*([^\]\n]{1,80}?)\s*\]\]\s*\n?(.*)$", re.I | re.S)


def extrair_arquivos(texto, pasta):
    """Procura [[arquivo:nome.ext]]...[[/arquivo]] na resposta do modelo, cria os arquivos e devolve (texto_limpo, lista, erros)."""
    criados, erros = [], []

    def troca(m, aberto=False):
        nome, corpo = m.group(1).strip(), m.group(2)
        corpo = re.sub(r"^```[\w+-]*\n|\n?```\s*$", "", corpo.strip("\n"))
        try:
            criados.append(criar_arquivo(nome, corpo, pasta))
        except Exception as e:
            erros.append("%s: %s" % (nome, e))
        return ""

    limpo = TAG_ARQUIVO.sub(troca, texto)
    if TAG_ARQUIVO_ABERTA.search(limpo):          # o modelo esqueceu de fechar (resposta cortada)
        limpo = TAG_ARQUIVO_ABERTA.sub(troca, limpo)
    return re.sub(r"\n{3,}", "\n\n", limpo).strip(), criados, erros


# ===========================================================================
# 3) CRIAR IMAGENS
# ===========================================================================
ESTILOS = {
    "auto": {"nome": "Timóteo escolhe", "dica": "choose the most beautiful fitting art style for the subject",
             "extra": "masterpiece, highly detailed, striking composition, beautiful lighting, rich harmonious colors, sharp focus"},
    "realista": {"nome": "Foto realista", "dica": "ultra photorealistic photograph, natural light, shallow depth of field",
                 "extra": "shot on a full-frame camera 50mm f/1.8, natural skin and material textures, professional photography, 8k, sharp focus"},
    "pixar": {"nome": "3D fofo", "dica": "3D animated movie style, cute stylized characters, soft subsurface lighting",
              "extra": "Pixar-quality 3D render, soft global illumination, vibrant colors, expressive, polished, volumetric light"},
    "anime": {"nome": "Anime", "dica": "high quality anime illustration, cel shading, dynamic composition",
              "extra": "studio-quality anime key visual, detailed background, vibrant colors, clean lineart, cinematic lighting"},
    "aquarela": {"nome": "Aquarela", "dica": "delicate watercolor painting on textured paper, soft washes and ink details",
                 "extra": "watercolor illustration, paper texture, gentle color bleeding, airy, elegant, hand-painted"},
    "pixel": {"nome": "Pixel art", "dica": "16-bit pixel art scene, crisp pixels, limited palette",
              "extra": "pixel art, retro game style, clean dithering, vibrant palette, detailed sprite work"},
    "cinema": {"nome": "Cinema", "dica": "cinematic film still, anamorphic lens, dramatic lighting, color graded",
               "extra": "epic movie still, teal and orange grading, volumetric light, atmospheric haze, ultra detailed, 35mm film grain"},
    "livro": {"nome": "Livro infantil", "dica": "warm children's picture-book illustration, gouache and colored pencil, cozy and friendly",
              "extra": "storybook illustration, soft textures, warm palette, charming characters, whimsical, hand-drawn"},
    "minecraft": {"nome": "Minecraft", "dica": "Minecraft-style blocky voxel diorama, cubes, isometric view, bright shaders",
                  "extra": "voxel art, blocky cubes, Minecraft shaders look, soft shadows, detailed pixel textures, vibrant"},
    "neon": {"nome": "Neon", "dica": "neon synthwave cyberpunk style, glowing lights, wet reflections, night",
             "extra": "neon glow, vaporwave palette of magenta and cyan, high contrast, sleek futuristic, ultra detailed"},
    "oleo": {"nome": "Pintura a óleo", "dica": "classical oil painting, visible brushwork, rich impasto, museum quality",
             "extra": "oil on canvas, masterful brush strokes, dramatic chiaroscuro, rich pigments, fine art"},
    "minimal": {"nome": "Minimalista", "dica": "minimalist flat vector illustration, bold simple shapes, elegant negative space",
                "extra": "clean vector art, harmonious limited palette, modern design, balanced composition, crisp edges"},
}
FORMATOS = {"quadrado": (1024, 1024), "vertical": (768, 1344), "horizontal": (1344, 768)}

SISTEMA_PROMPT_IMG = (
    "You are an expert prompt writer for a state-of-the-art text-to-image model. The user's idea may be in Portuguese. "
    "Write ONE vivid English prompt (50 to 90 words) that makes a stunning, beautiful image: state the main subject with concrete details, "
    "setting and background, composition and camera angle, lighting, color palette, mood and textures. Keep the user's idea faithful and do not add unrelated subjects. "
    "Do not request any text, letters, logos or watermarks inside the image unless the user explicitly asks for specific words. "
    "Follow this style direction: {dica}. "
    "Output ONLY the prompt, with no quotes, no explanations, no markdown. "
    "If the idea is sexual, graphic violent, hateful or otherwise unsuitable for children and teens, output exactly: BLOQUEADO"
)


def montar_prompt_final(descricao_en, estilo):
    est = ESTILOS.get(estilo) or ESTILOS["auto"]
    return "%s, %s" % (descricao_en.strip().rstrip("."), est["extra"])


def _imagem_valida(b):
    if not b or len(b) < 6000:
        return None
    if b[:3] == b"\xff\xd8\xff":
        return "jpg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "webp"
    return None


def _baixar(url, cab, tempo=120, corpo=None):
    req = urllib.request.Request(url, data=corpo, headers=cab)
    try:
        with urllib.request.urlopen(req, timeout=tempo) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            return e.code, e.read()
        except Exception:
            return e.code, b""
    except Exception as e:
        return -1, str(e).encode("utf-8", "ignore")



# ---------------------------------------------------------------------------
# Gemini (pintor principal): usa a sua chave do Google AI Studio
# ---------------------------------------------------------------------------
GEM_BASE = "https://generativelanguage.googleapis.com/v1beta"
# Ordem de tentativa: o mais avançado primeiro. Se a chave não liberar um deles no grátis ("limit: 0"),
# o app pula para o próximo e lembra disso por 1 hora (_SEM_COTA).
GEM_PREFERIDOS = ["gemini-3-pro-image-preview", "gemini-3.1-flash-image-preview", "gemini-2.5-flash-image",
                  "imagen-4.0-generate-001", "imagen-4.0-fast-generate-001"]
_SEM_COTA = {}
_GEM = {"modelos": None, "quando": 0.0}
_TRAVA_POLLI = threading.Lock()   # o Pollinations anônimo só aceita um pedido por vez
RAZAO = {(1024, 1024): "1:1", (768, 1344): "9:16", (1344, 768): "16:9"}


class _Recusado(Exception):
    """O Gemini recusou o pedido por segurança, ou a chave não vale. Não adianta tentar outro pintor."""


def listar_modelos_imagem_gemini(chave):
    """Lista [(nome, tipo)] dos modelos de imagem que a chave enxerga. tipo: 'conteudo' (generateContent) ou 'imagen' (predict)."""
    agora = time.time()
    if _GEM["modelos"] is not None and agora - _GEM["quando"] < 900:
        return _GEM["modelos"]
    cod, dados = _baixar(GEM_BASE + "/models?pageSize=200", {"x-goog-api-key": chave, "User-Agent": "timoteo-app/8.0"}, 20)
    if cod != 200:
        try:
            msg = json.loads(dados.decode("utf-8")).get("error", {}).get("message", "")
        except Exception:
            msg = dados[:120].decode("utf-8", "ignore")
        raise RuntimeError("erro %s %s" % (cod, msg[:160]))
    achados = []
    for m in json.loads(dados.decode("utf-8")).get("models", []):
        nome = (m.get("name") or "").replace("models/", "")
        met = m.get("supportedGenerationMethods") or []
        if not re.search(r"image|imagen", nome) or re.search(r"embed|aqa|tts|audio|live|veo", nome):
            continue
        if "predict" in met and nome.startswith("imagen"):
            achados.append((nome, "imagen"))
        elif "generateContent" in met:
            achados.append((nome, "conteudo"))
    _GEM["modelos"], _GEM["quando"] = achados, agora
    return achados


def _ordem_modelos_gemini(chave, extra=""):
    try:
        achados = dict(listar_modelos_imagem_gemini(chave))
    except RuntimeError as e:
        txt = str(e)
        if re.search(r"erro (400|401|403)", txt) and re.search(r"api key|API_KEY|permission|invalid", txt, re.I):
            raise _Recusado("A chave do Gemini foi recusada (%s). Crie uma nova em aistudio.google.com/apikey." % txt[:120])
        achados = {}   # não deu para listar: tenta os nomes conhecidos mesmo assim
    ordem = []
    for nome in ([x.strip() for x in extra.split(",") if x.strip()] + GEM_PREFERIDOS):
        if (not achados or nome in achados or nome in extra) and nome not in [o[0] for o in ordem]:
            ordem.append((nome, achados.get(nome) or ("imagen" if nome.startswith("imagen") else "conteudo")))
    for nome, tipo in achados.items():
        if nome not in [o[0] for o in ordem] and "preview" not in nome.split("image")[-1][:1]:
            ordem.append((nome, tipo))
    return ordem


def _msg_gemini(dados):
    try:
        j = json.loads(dados.decode("utf-8"))
        if isinstance(j, list) and j:
            j = j[0]
        return str(j.get("error", {}).get("message", ""))[:260]
    except Exception:
        return ""


def _extrair_imagem_gemini(dados):
    """Procura a imagem (base64) na resposta. Retorna bytes ou None; levanta _Recusado se foi bloqueada."""
    try:
        j = json.loads(dados.decode("utf-8"))
    except Exception:
        return None
    if isinstance(j, dict) and (j.get("promptFeedback") or {}).get("blockReason"):
        raise _Recusado("O Gemini não aceitou esse pedido de imagem (segurança). Que tal outra ideia? 😊")
    for p in (j.get("predictions") or []):
        if p.get("bytesBase64Encoded"):
            return base64.b64decode(p["bytesBase64Encoded"])
    for c in (j.get("candidates") or []):
        if str(c.get("finishReason", "")).upper() in ("IMAGE_SAFETY", "SAFETY", "PROHIBITED_CONTENT"):
            raise _Recusado("O Gemini não aceitou esse pedido de imagem (segurança). Que tal outra ideia? 😊")
        for p in ((c.get("content") or {}).get("parts") or []):
            d = p.get("inlineData") or p.get("inline_data")
            if d and d.get("data"):
                return base64.b64decode(d["data"])
    return None


def gerar_imagem_gemini(prompt, largura, altura, chave, extra_modelos="", ao_etapa=None):
    """Tenta os modelos de imagem do Gemini em ordem. Retorna (bytes, ext, nome) ou levanta RuntimeError/_Recusado."""
    razao = RAZAO.get((largura, altura), "1:1")
    cab = {"x-goog-api-key": chave, "Content-Type": "application/json", "User-Agent": "timoteo-app/8.0"}
    erros = []
    for nome, tipo in _ordem_modelos_gemini(chave, extra_modelos):
        if time.time() - _SEM_COTA.get(nome, 0) < 3600:
            continue   # não liberado no grátis (visto há menos de 1 hora)
        url = "%s/models/%s:%s" % (GEM_BASE, nome, "predict" if tipo == "imagen" else "generateContent")
        if tipo == "imagen":
            variantes = [{"instances": [{"prompt": prompt}], "parameters": {"sampleCount": 1, "aspectRatio": razao}}]
        else:
            texto = "Create a beautiful, high quality image (aspect ratio %s). %s" % (razao, prompt)
            base = {"contents": [{"role": "user", "parts": [{"text": texto}]}]}
            variantes = [dict(base, generationConfig={"responseModalities": ["TEXT", "IMAGE"], "imageConfig": {"aspectRatio": razao}}),
                         dict(base, generationConfig={"responseModalities": ["TEXT", "IMAGE"]})]
        feito = False
        for corpo in variantes:
            for tent in range(2):
                cod, dados = _baixar(url, cab, 150, json.dumps(corpo).encode("utf-8"))
                if cod == 200:
                    img = _extrair_imagem_gemini(dados)
                    ext = _imagem_valida(img) if img else None
                    if ext:
                        return img, ext, "Gemini (%s)" % nome
                    erros.append("%s: sem imagem na resposta" % nome)
                    feito = True
                    break
                msg = _msg_gemini(dados)
                if cod in (401, 403) or (cod == 400 and re.search(r"api key|API_KEY", msg, re.I)):
                    raise _Recusado("A chave do Gemini foi recusada (%s). Crie uma nova em aistudio.google.com/apikey." % cod)
                if cod == 429:
                    m = re.search(r"retry in\s+([\d.]+)\s*s", msg, re.I)
                    if m and float(m.group(1)) <= 30 and tent == 0:
                        if ao_etapa:
                            ao_etapa("Esperando o Gemini liberar… (%ds)" % int(float(m.group(1)) + 1))
                        time.sleep(float(m.group(1)) + 1)
                        continue
                    if re.search(r"limit:\s*0\b", msg):
                        _SEM_COTA[nome] = time.time()
                    erros.append("%s: limite grátis (429)" % nome)
                    feito = True
                    break
                if cod == 400 and corpo is not variantes[-1]:
                    break   # esse modelo não aceita imageConfig: tenta a variante simples
                if cod in (500, 502, 503, 504) and tent == 0:
                    time.sleep(4)
                    continue
                erros.append("%s: erro %s %s" % (nome, cod, msg[:90]))
                feito = True
                break
            if feito:
                break
    raise RuntimeError("Gemini: " + ("; ".join(erros)[:260] if erros else "nenhum modelo de imagem disponível para essa chave"))


def gerar_imagem_rede(prompt, largura, altura, seed, chave_pollinations="", token_hf="", ao_etapa=None, chave_gemini="", modelos_gemini=""):
    """Tenta os provedores em ordem. Retorna (bytes, extensao, provedor) ou levanta RuntimeError com o motivo."""
    erros = []
    ua = {"User-Agent": "Mozilla/5.0 (Linux; Android 13) timoteo-app/8.0"}
    # 0) Gemini (principal, quando existe a chave): imagens bem mais bonitas e sem fila de 15 s
    if chave_gemini:
        try:
            return gerar_imagem_gemini(prompt, largura, altura, chave_gemini, modelos_gemini, ao_etapa)
        except _Recusado as e:
            raise RuntimeError(str(e))
        except RuntimeError as e:
            erros.append(str(e))
            if ao_etapa:
                ao_etapa("O Gemini não deu certo, tentando outro pintor…")
    # 1) Pollinations (grátis, sem chave). Anônimo: 1 pedido a cada ~15 s, então espera e tenta de novo.
    pedidos = []
    q = urllib.parse.urlencode({"width": largura, "height": altura, "seed": seed, "model": "flux", "nologo": "true", "enhance": "false",
                                "safe": "true", "private": "true", "referrer": "timoteo-app"})
    if chave_pollinations:
        pedidos.append(("https://gen.pollinations.ai/image/%s?%s" % (urllib.parse.quote(prompt, safe=""), q),
                        dict(ua, Authorization="Bearer " + chave_pollinations), "Pollinations (com chave)"))
    pedidos.append(("https://image.pollinations.ai/prompt/%s?%s" % (urllib.parse.quote(prompt, safe=""), q), ua, "Pollinations"))
    with _TRAVA_POLLI:
        for url, cab, nome in pedidos:
            for tent in range(4):
                cod, dados = _baixar(url, cab)
                ext = _imagem_valida(dados) if cod == 200 else None
                if ext:
                    return dados, ext, nome
                if cod in (429, 502, 503, 504, 500) and tent < 3:
                    if ao_etapa:
                        ao_etapa("Fila cheia, esperando um pouquinho… (%d)" % (tent + 1))
                    time.sleep(16 + tent * 6)
                    continue
                erros.append("%s: %s" % (nome, ("erro %s" % cod) if cod != 200 else "resposta não era uma imagem"))
                break
    # 2) Hugging Face (opcional, precisa de token grátis em hf_token.txt)
    if token_hf:
        if ao_etapa:
            ao_etapa("Tentando outro pintor…")
        corpo = json.dumps({"inputs": prompt, "parameters": {"width": min(largura, 1024), "height": min(altura, 1024), "seed": seed}}).encode()
        for modelo in ("black-forest-labs/FLUX.1-schnell", "stabilityai/stable-diffusion-xl-base-1.0"):
            cod, dados = _baixar("https://router.huggingface.co/hf-inference/models/%s" % modelo,
                                 {"Authorization": "Bearer " + token_hf, "Content-Type": "application/json", "Accept": "image/png", "User-Agent": ua["User-Agent"]}, 120, corpo)
            ext = _imagem_valida(dados) if cod == 200 else None
            if ext:
                return dados, ext, "Hugging Face"
            erros.append("Hugging Face: erro %s" % cod)
    raise RuntimeError("Nenhum pintor respondeu agora (%s). Espere um minutinho e tente de novo." % "; ".join(erros)[:220])


class FabricaImagens:
    """Cria imagens em segundo plano; o app acompanha pelo status."""

    def __init__(self, pasta, escrever_prompt, ler_config, chave_gemini=None):
        self.pasta = pasta
        self.escrever_prompt = escrever_prompt      # função(descricao, dica) -> texto em inglês ou None
        self.ler_config = ler_config                # função(nome) -> texto
        self.chave_gemini = chave_gemini or (lambda: "")
        self.jobs = {}
        self.trava = threading.Lock()
        self.fila = threading.Semaphore(3)          # até 3 imagens ao mesmo tempo (o Pollinations anônimo tem trava própria)
        os.makedirs(pasta, exist_ok=True)

    def iniciar(self, descricao, estilo, formato, seed=None, prompt_pronto=None):
        jid = secrets.token_hex(6)
        estilo = estilo if estilo in ESTILOS else "auto"
        formato = formato if formato in FORMATOS else "quadrado"
        job = {"id": jid, "estado": "fila", "etapa": "Na fila…", "criado": time.time(), "descricao": descricao, "estilo": estilo, "formato": formato,
               "seed": int(seed) if seed is not None else secrets.randbelow(2_000_000_000), "arquivo": None, "erro": None, "prompt": prompt_pronto}
        with self.trava:
            for k in [k for k, v in self.jobs.items() if time.time() - v["criado"] > 3600]:
                self.jobs.pop(k, None)
            self.jobs[jid] = job
        threading.Thread(target=self._rodar, args=(job,), daemon=True).start()
        return jid

    def status(self, jid):
        j = self.jobs.get(jid)
        if not j:
            return None
        return {k: j[k] for k in ("estado", "etapa", "arquivo", "erro", "prompt", "estilo", "formato", "seed", "descricao")}

    def _etapa(self, job, txt):
        job["etapa"] = txt

    def _rodar(self, job):
        with self.fila:
            try:
                job["estado"] = "rodando"
                if not job.get("prompt"):
                    self._etapa(job, "Imaginando a cena…")
                    est = ESTILOS[job["estilo"]]
                    en = self.escrever_prompt(job["descricao"], est["dica"])
                    if en and en.strip().upper().startswith("BLOQUEADO"):
                        job["estado"], job["erro"] = "erro", "Esse pedido não combina com o Timóteo. Que tal outra ideia? 😊"
                        return
                    if not en:
                        en = job["descricao"]
                    job["prompt"] = montar_prompt_final(en, job["estilo"])
                self._etapa(job, "Pintando com carinho… (pode levar até 1 minuto)")
                larg, alt = FORMATOS[job["formato"]]
                dados, ext, prov = gerar_imagem_rede(job["prompt"], larg, alt, job["seed"], self.ler_config("pollinations_key.txt"),
                                                      self.ler_config("hf_token.txt"), lambda t: self._etapa(job, t),
                                                      self.chave_gemini(), self.ler_config("gemini_modelo_imagem.txt"))
                nome = "img_%s_%s.%s" % (time.strftime("%Y%m%d_%H%M%S"), job["id"][:4], ext)
                with open(os.path.join(self.pasta, nome), "wb") as f:
                    f.write(dados)
                job["arquivo"], job["estado"], job["etapa"] = nome, "pronto", "Pronto!"
            except Exception as e:
                job["estado"], job["erro"] = "erro", str(e) or "Algo deu errado ao criar a imagem."
