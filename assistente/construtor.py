# -*- coding: utf-8 -*-
"""
Construtor de Addon do Timóteo (modo Alto).

Como funciona, em passos pequenos (cada passo cabe no limite do modelo):
  1. PLANO      - o modelo desenha o addon inteiro: lista de arquivos, ids, texturas e textos.
  2. ARQUIVOS   - o modelo escreve um arquivo por vez; cada JSON é conferido e, se estiver
                  quebrado, volta para o modelo corrigir (até 2 vezes).
  3. REVISÃO    - o servidor procura ids que não existem e pede conserto só dos arquivos com problema.
  4. PACOTE     - manifest.json (UUIDs certos), texturas, ícone, idiomas e o .mcaddon são feitos
                  por código, sem depender do modelo (é onde a maioria dos addons quebra).
"""
import io
import json
import os
import random
import re
import struct
import threading
import time
import unicodedata
import uuid
import zipfile
import zlib

MAX_ARQUIVOS = 18

# ---------------------------------------------------------------------------
# Conhecimento fixo de Bedrock (vai junto do pedido de cada arquivo)
# ---------------------------------------------------------------------------
SISTEMA = (
    "Você é um engenheiro sênior de addons de Minecraft Bedrock Edition (behavior packs e resource packs). "
    "Você escreve JSON e JavaScript que o jogo realmente carrega, sem inventar componentes que não existem. "
    "Regras de ouro: (1) JSON puro, sem comentários, sem vírgula sobrando; (2) todo identificador próprio usa o "
    "namespace do projeto (ex.: ns:nome) e só minúsculas e _ ; (3) nunca referencie um id que não esteja no plano; "
    "(4) prefira componentes e formatos estáveis e conhecidos; na dúvida, faça o mais simples que funciona; "
    "(5) entregue o arquivo COMPLETO, nunca com '...' ou 'resto igual'. Pense com cuidado e confira o resultado antes de responder."
)

REGRAS = {
    "bp_entity": (
        'Entidade do behavior pack. Modelo: {"format_version":"1.21.0","minecraft:entity":{"description":{"identifier":"ns:nome",'
        '"is_spawnable":true,"is_summonable":true,"is_experimental":false},"component_groups":{},"components":{'
        '"minecraft:type_family":{"family":["nome"]},"minecraft:health":{"value":20,"max":20},'
        '"minecraft:collision_box":{"width":0.6,"height":1.8},"minecraft:movement":{"value":0.25},'
        '"minecraft:navigation.walk":{"can_path_over_water":true,"avoid_water":false},"minecraft:movement.basic":{},'
        '"minecraft:jump.static":{},"minecraft:physics":{},"minecraft:pushable":{"is_pushable":true,"is_pushable_by_piston":true},'
        '"minecraft:behavior.random_stroll":{"priority":6,"speed_multiplier":1},'
        '"minecraft:behavior.look_at_player":{"priority":7,"look_distance":8},'
        '"minecraft:behavior.random_look_around":{"priority":8}},"events":{}}}. '
        "Para atacar jogadores use minecraft:behavior.nearest_attackable_target + minecraft:behavior.melee_attack + minecraft:attack. "
        "Para drops use minecraft:loot com \"table\":\"loot_tables/entities/nome.json\"."),
    "rp_entity": (
        'Entidade do resource pack (client entity). Modelo: {"format_version":"1.10.0","minecraft:client_entity":{"description":{'
        '"identifier":"ns:nome","materials":{"default":"entity_alphatest"},"textures":{"default":"textures/entity/nome"},'
        '"geometry":{"default":"geometry.nome"},"render_controllers":["controller.render.default"],'
        '"spawn_egg":{"base_color":"#8A5A2B","overlay_color":"#F2D16B"}}}}. '
        "O caminho da textura é sem .png e deve ser igual ao de uma textura do plano; a geometria deve ser a do plano."),
    "rp_geometry": (
        'Modelo 3D (geometry). Modelo: {"format_version":"1.12.0","minecraft:geometry":[{"description":{"identifier":"geometry.nome",'
        '"texture_width":64,"texture_height":64,"visible_bounds_width":3,"visible_bounds_height":3,"visible_bounds_offset":[0,1.5,0]},'
        '"bones":[{"name":"body","pivot":[0,12,0],"cubes":[{"origin":[-4,12,-2],"size":[8,12,4],"uv":[16,16]}]},'
        '{"name":"head","parent":"body","pivot":[0,24,0],"cubes":[{"origin":[-4,24,-4],"size":[8,8,8],"uv":[0,0]}]},'
        '{"name":"leg0","parent":"body","pivot":[-2,12,0],"cubes":[{"origin":[-4,0,-2],"size":[4,12,4],"uv":[0,16]}]},'
        '{"name":"leg1","parent":"body","pivot":[2,12,0],"cubes":[{"origin":[0,0,-2],"size":[4,12,4],"uv":[0,16]}]}]}]}. '
        "Adapte os ossos ao que o addon pede (braços, cauda, asas...), mantendo as cubes dentro do tamanho da textura."),
    "rp_animation": (
        'Animações. Modelo: {"format_version":"1.8.0","animations":{"animation.nome.andar":{"loop":true,"animation_length":1,'
        '"bones":{"leg0":{"rotation":{"0.0":[0,0,0],"0.5":[30,0,0],"1.0":[0,0,0]}}}}}}.'),
    "rp_anim_controller": (
        'Controlador de animação do resource pack: {"format_version":"1.10.0","animation_controllers":{"controller.animation.nome.geral":'
        '{"initial_state":"default","states":{"default":{"animations":["andar"],"transitions":[]}}}}}.'),
    "rp_render_controller": (
        'Render controller: {"format_version":"1.10.0","render_controllers":{"controller.render.nome":{"geometry":"Geometry.default",'
        '"materials":[{"*":"Material.default"}],"textures":["Texture.default"]}}}.'),
    "rp_particle": (
        'Partícula: {"format_version":"1.10.0","particle_effect":{"description":{"identifier":"ns:nome","basic_render_parameters":'
        '{"material":"particles_alpha","texture":"textures/particle/particles"}},"components":{"minecraft:emitter_rate_instant":'
        '{"num_particles":10},"minecraft:emitter_lifetime_once":{"active_time":1},"minecraft:emitter_shape_point":{"direction":[0,1,0]},'
        '"minecraft:particle_lifetime_expression":{"max_lifetime":1},"minecraft:particle_initial_speed":2,'
        '"minecraft:particle_appearance_billboard":{"size":[0.1,0.1],"facing_camera_mode":"rotate_xyz",'
        '"uv":{"texture_width":128,"texture_height":128,"uv":[0,0],"uv_size":[8,8]}}}}}.'),
    "bp_item": (
        'Item do behavior pack. Modelo: {"format_version":"1.21.0","minecraft:item":{"description":{"identifier":"ns:nome",'
        '"menu_category":{"category":"items"}},"components":{"minecraft:icon":{"textures":{"default":"chave_da_textura"}},'
        '"minecraft:max_stack_size":64,"minecraft:display_name":{"value":"item.ns:nome.name"}}}}. '
        'A "chave_da_textura" é a chave de uma textura do tipo item do plano. Para comida: minecraft:food {"nutrition":4,"saturation_modifier":0.6,"can_always_eat":false} + minecraft:use_modifiers {"use_duration":1.6,"movement_modifier":0.6}. '
        'Para arma/ferramenta: minecraft:damage {"value":7}, minecraft:durability {"max_durability":250}, minecraft:hand_equipped true.'),
    "bp_block": (
        'Bloco do behavior pack. Modelo: {"format_version":"1.21.0","minecraft:block":{"description":{"identifier":"ns:nome",'
        '"menu_category":{"category":"construction"}},"components":{"minecraft:material_instances":{"*":{"texture":"chave_da_textura",'
        '"render_method":"opaque"}},"minecraft:destructible_by_mining":{"seconds_to_destroy":3},"minecraft:map_color":"#8A5A2B"}}}. '
        'A "chave_da_textura" é a chave de uma textura do tipo block do plano.'),
    "bp_recipe": (
        'Receita. Com forma: {"format_version":"1.20.10","minecraft:recipe_shaped":{"description":{"identifier":"ns:nome_receita"},'
        '"tags":["crafting_table"],"pattern":["###","# #","###"],"key":{"#":{"item":"ns:item"}},"result":{"item":"ns:resultado","count":1}}}. '
        'Sem forma: "minecraft:recipe_shapeless" com "ingredients":[{"item":"ns:item"}]. Fundição: "minecraft:recipe_furnace" com "input", "output", "tags":["furnace"].'),
    "bp_loot": (
        'Loot table (sem format_version): {"pools":[{"rolls":1,"entries":[{"type":"item","name":"ns:item","weight":1,'
        '"functions":[{"function":"set_count","count":{"min":1,"max":3}}]}]}]}.'),
    "bp_spawn_rules": (
        'Regras de spawn: {"format_version":"1.8.0","minecraft:spawn_rules":{"description":{"identifier":"ns:nome","population_control":"monster"},'
        '"conditions":[{"minecraft:spawns_on_surface":{},"minecraft:brightness_filter":{"min":0,"max":7,"adjust_for_weather":false},'
        '"minecraft:weight":{"default":80},"minecraft:herd":{"min_size":1,"max_size":2},'
        '"minecraft:biome_filter":{"test":"has_biome_tag","operator":"==","value":"overworld"}}]}}.'),
    "bp_animation_controller": (
        'Controlador de animação do behavior pack (comandos/eventos): {"format_version":"1.10.0","animation_controllers":{"controller.animation.nome":'
        '{"initial_state":"default","states":{"default":{"transitions":[]}}}}}.'),
    "bp_function": (
        "Arquivo .mcfunction: um comando por linha, SEM a barra inicial, comentários começam com #. Use só comandos reais do Bedrock."),
    "bp_script": (
        'Script em JavaScript (módulo ES). Comece com: import { world, system } from "@minecraft/server"; '
        "Use só a API ESTÁVEL: system.runInterval, system.runTimeout, system.run, world.afterEvents.*, world.beforeEvents.*, "
        "player.runCommand, dimension.spawnEntity, entity.addEffect, world.getAllPlayers(). Não use APIs beta nem Node.js. "
        "Escreva código limpo, com tratamento de erro (try/catch) onde a entidade pode ter sumido. "
        "Se importar @minecraft/server-ui, use ActionFormData/MessageFormData/ModalFormData."),
    "outro": "Siga o formato oficial do Minecraft Bedrock para esse tipo de arquivo.",
}


def _slug(txt, padrao="meu_addon"):
    t = unicodedata.normalize("NFKD", str(txt)).encode("ascii", "ignore").decode("ascii").lower()
    t = re.sub(r"[^a-z0-9]+", "_", t).strip("_")
    return (t or padrao)[:32]


def extrair_json(txt):
    if not txt:
        raise ValueError("resposta vazia")
    t = txt.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", t)
    if m:
        t = m.group(1).strip()
    a, b = t.find("{"), t.rfind("}")
    if a < 0 or b < a:
        raise ValueError("não achei JSON na resposta")
    t = t[a:b + 1]
    try:
        return json.loads(t)
    except ValueError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", t))


def limpar_arquivo(txt):
    t = (txt or "").strip()
    m = re.search(r"```[\w+-]*\n([\s\S]*?)```", t)
    if m:
        t = m.group(1)
    return t.strip("\n") + "\n"


def tirar_comentarios_json(t):
    """Remove // e /* */ fora de strings (o jogo até aceita, mas é mais seguro sem)."""
    out, i, n, dentro, esc = [], 0, len(t), False, False
    while i < n:
        c = t[i]
        if dentro:
            out.append(c)
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                dentro = False
            i += 1
            continue
        if c == '"':
            dentro = True; out.append(c); i += 1
        elif c == "/" and t[i:i + 2] == "//":
            while i < n and t[i] != "\n":
                i += 1
        elif c == "/" and t[i:i + 2] == "/*":
            j = t.find("*/", i + 2); i = n if j < 0 else j + 2
        else:
            out.append(c); i += 1
    return "".join(out)


def carregar_json(t):
    """json.loads tolerante: aceita comentários e vírgula sobrando (o modelo erra isso com frequência)."""
    t = tirar_comentarios_json(t)
    try:
        return json.loads(t)
    except ValueError:
        return json.loads(re.sub(r",(\s*[}\]])", r"\1", t))


def validar_js(t):
    """Conferência simples (o celular não roda o JS): parênteses, chaves e aspas balanceados."""
    pilha, i, n = [], 0, len(t)
    par = {")": "(", "]": "[", "}": "{"}
    while i < n:
        c = t[i]
        if c in "'\"`":
            q = c; i += 1
            while i < n and t[i] != q:
                if t[i] == "\\":
                    i += 1
                elif q != "`" and t[i] == "\n":
                    return "aspas sem fechar"
                i += 1
            if i >= n:
                return "aspas sem fechar"
        elif c == "/" and t[i:i + 2] == "//":
            while i < n and t[i] != "\n":
                i += 1
        elif c == "/" and t[i:i + 2] == "/*":
            j = t.find("*/", i + 2)
            if j < 0:
                return "comentário sem fechar"
            i = j + 1
        elif c in "([{":
            pilha.append(c)
        elif c in ")]}":
            if not pilha or pilha.pop() != par[c]:
                return "parênteses ou chaves desencontrados"
        i += 1
    if pilha:
        return "faltou fechar " + {"(": ")", "[": "]", "{": "}"}[pilha[-1]]
    if "@minecraft/server" not in t:
        return "o script não importa @minecraft/server"
    return None


# ---------------------------------------------------------------------------
# PNG feito só com a biblioteca padrão (texturas provisórias e ícone)
# ---------------------------------------------------------------------------
def _png(w, h, pixels):
    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + bytes(pixels[y * w * 4:(y + 1) * w * 4]) for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def _cor(hexa, padrao=(138, 90, 43)):
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", str(hexa or "").strip())
    if not m:
        return padrao
    v = m.group(1)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _mix(c, k):
    return tuple(max(0, min(255, int(x * k))) for x in c)


def textura_png(w, h, hexa, estilo="ruido", tipo="entity", semente="x"):
    rnd = random.Random(semente)
    base = _cor(hexa)
    px = bytearray(w * h * 4)

    def put(x, y, c, a=255):
        i = (y * w + x) * 4
        px[i:i + 4] = bytes((c[0], c[1], c[2], a))

    if tipo == "item" or estilo in ("gema", "item"):
        cx, cy, r = (w - 1) / 2, (h - 1) / 2, w * 0.38
        for y in range(h):
            for x in range(w):
                d = abs(x - cx) + abs(y - cy)
                if d <= r:
                    put(x, y, _mix(base, 0.55 if d > r - 1.5 else (1.25 if (x < cx and y < cy) else 1.0 + rnd.uniform(-.06, .06))))
        return _png(w, h, px)
    bloco = tipo == "block"
    for y in range(h):
        for x in range(w):
            if estilo == "listras":
                k = 1.0 + (0.18 if (y // max(1, h // 8)) % 2 else -0.1)
            elif estilo == "xadrez":
                k = 1.0 + (0.16 if ((x // max(1, w // 8)) + (y // max(1, h // 8))) % 2 else -0.12)
            elif estilo == "liso":
                k = 1.0
            else:
                k = 1.0 + rnd.uniform(-0.14, 0.14)
            if bloco and (x in (0, w - 1) or y in (0, h - 1)):
                k *= 0.7
            put(x, y, _mix(base, k))
    return _png(w, h, px)


def icone_png(hexa):
    w = h = 128
    base = _cor(hexa)
    px = bytearray(w * h * 4)
    for y in range(h):
        for x in range(w):
            t = (x + y) / (w + h)
            c = _mix(base, 0.6 + 0.6 * t)
            d = abs(x - 63.5) + abs(y - 63.5)
            if d < 38:
                c = (250, 245, 230) if d > 32 else _mix(base, 1.2)
            i = (y * w + x) * 4
            px[i:i + 4] = bytes((c[0], c[1], c[2], 255))
    return _png(w, h, px)


# ---------------------------------------------------------------------------
# O construtor
# ---------------------------------------------------------------------------
class Cancelado(Exception):
    pass


class Construtor:
    def __init__(self, chamar, pasta, config):
        """chamar(mensagens, max_tokens, json_mode) -> (texto, erro). config(nome, padrao) -> texto."""
        self.chamar, self.pasta, self.config = chamar, pasta, config
        self.jobs, self.trava = {}, threading.Lock()
        os.makedirs(pasta, exist_ok=True)

    # ----- API para o servidor -----
    def iniciar(self, pedido, contexto=""):
        jid = uuid.uuid4().hex[:10]
        job = {"id": jid, "estado": "plano", "msg": "Pensando no desenho do addon…", "feitos": 0, "total": 1, "log": [],
               "arquivo": None, "nome": None, "texto": None, "erro": None, "cancelar": False, "t0": time.time()}
        with self.trava:
            self.jobs[jid] = job
            for k in [k for k, v in self.jobs.items() if time.time() - v["t0"] > 6 * 3600]:
                self.jobs.pop(k, None)
        threading.Thread(target=self._rodar, args=(job, pedido, contexto), daemon=True).start()
        return jid

    def status(self, jid):
        j = self.jobs.get(jid)
        if not j:
            return None
        return {k: j[k] for k in ("id", "estado", "msg", "feitos", "total", "arquivo", "nome", "texto", "erro")} | {"log": j["log"][-14:]}

    def cancelar(self, jid):
        j = self.jobs.get(jid)
        if j:
            j["cancelar"] = True
        return bool(j)

    def listar(self):
        out = []
        for f in sorted(os.listdir(self.pasta), key=lambda n: -os.path.getmtime(os.path.join(self.pasta, n))):
            if f.endswith(".mcaddon"):
                out.append({"nome": f, "kb": round(os.path.getsize(os.path.join(self.pasta, f)) / 1024), "quando": int(os.path.getmtime(os.path.join(self.pasta, f)))})
        return out[:30]

    # ----- internos -----
    def _log(self, job, t):
        job["log"].append(t)
        job["msg"] = t
        if job["cancelar"]:
            raise Cancelado()

    def _perguntar(self, job, mensagens, max_tokens, json_mode=False):
        if job["cancelar"]:
            raise Cancelado()
        txt, erro = self.chamar(mensagens, max_tokens, json_mode)
        if erro:
            raise RuntimeError(erro)
        return txt

    def _rodar(self, job, pedido, contexto):
        try:
            self._construir(job, pedido, contexto)
        except Cancelado:
            job["estado"], job["erro"] = "erro", "Cancelado por você."
        except Exception as e:  # noqa
            job["estado"], job["erro"] = "erro", str(e)[:400]

    def _plano(self, job, pedido, contexto):
        esquema = (
            '{"nome":"Nome bonito do addon","slug":"nome_curto","namespace":"3 a 8 letras minúsculas",'
            '"descricao":"uma frase","usa_scripts":false,'
            '"arquivos":[{"caminho":"BP/entities/exemplo.json","tipo":"bp_entity","descricao":"o que o arquivo faz e quais ids define","ids":["ns:exemplo"]}],'
            '"texturas":[{"caminho":"textures/entity/exemplo","tipo":"entity","chave":"exemplo","tamanho":[64,64],"cor":"#8A5A2B","estilo":"ruido"}],'
            '"textos":{"entity.ns:exemplo.name":{"pt":"Exemplo","en":"Example"}}}')
        tipos = ", ".join(k for k in REGRAS if k != "outro") + ", outro"
        pedido_txt = (
            "Pedido do usuário:\n" + pedido.strip() + ("\n\nContexto recente da conversa:\n" + contexto if contexto else "") +
            "\n\nProjete um addon COMPLETO e coerente (behavior pack = BP/ e resource pack = RP/). Responda SOMENTE com um JSON neste formato:\n" + esquema +
            "\n\nRegras do plano:\n"
            "- No máximo %d arquivos de conteúdo. NÃO liste manifest.json, pack_icon.png, arquivos .lang, languages.json, item_texture.json, terrain_texture.json nem imagens: o servidor cria tudo isso.\n"
            "- caminho sempre começa com BP/ ou RP/ e usa as pastas oficiais (BP/entities, BP/items, BP/blocks, BP/recipes, BP/loot_tables, BP/spawn_rules, BP/functions, BP/scripts, "
            "RP/entity, RP/models/entity, RP/animations, RP/animation_controllers, RP/render_controllers, RP/particles).\n"
            "- tipo é um destes: %s.\n"
            "- Todo id próprio usa namespace:nome. Entidade nova precisa de BP/entities + RP/entity + RP/models/entity (geometria) + uma textura tipo entity.\n"
            "- Item novo: BP/items + textura tipo item. Bloco novo: BP/blocks + textura tipo block. A \"chave\" da textura é o nome curto usado nos JSON.\n"
            "- usa_scripts só é true se o pedido realmente precisa de lógica que os componentes não fazem; então inclua BP/scripts/main.js.\n"
            "- textos: chaves de idioma (entity.ns:id.name, item.ns:id.name, tile.ns:id.name) com pt e en.\n"
            "- Faça tudo funcionar de verdade: receitas, loot e spawn quando fizer sentido para o pedido, mas sem encher de arquivos inúteis."
        ) % (MAX_ARQUIVOS, tipos)
        txt = self._perguntar(job, [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido_txt}], 4500, True)
        try:
            plano = extrair_json(txt)
        except ValueError as e:
            txt = self._perguntar(job, [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido_txt},
                                        {"role": "assistant", "content": txt[:3000]},
                                        {"role": "user", "content": "Seu JSON deu erro (%s). Mande o plano de novo, só o JSON, válido." % e}], 4500, True)
            plano = extrair_json(txt)
        return self._normalizar(plano)

    def _normalizar(self, plano):
        nome = str(plano.get("nome") or "Meu Addon").strip()[:48]
        slug = _slug(plano.get("slug") or nome)
        ns = re.sub(r"[^a-z0-9]", "", _slug(plano.get("namespace") or slug).replace("_", ""))[:8] or "tim"
        arqs, vistos = [], set()
        for a in (plano.get("arquivos") or [])[:MAX_ARQUIVOS]:
            c = str(a.get("caminho", "")).replace("\\", "/").lstrip("/")
            if not re.match(r"^(BP|RP)/[\w./-]+$", c) or ".." in c or c in vistos:
                continue
            if c.endswith(("manifest.json", ".lang", "languages.json", "item_texture.json", "terrain_texture.json", ".png")):
                continue
            vistos.add(c)
            tipo = a.get("tipo") if a.get("tipo") in REGRAS else "outro"
            arqs.append({"caminho": c, "tipo": tipo, "descricao": str(a.get("descricao", ""))[:300], "ids": [str(i) for i in (a.get("ids") or [])][:8]})
        if not arqs:
            raise RuntimeError("O plano veio sem arquivos. Tente pedir de novo com mais detalhes.")
        texs = []
        for t in plano.get("texturas") or []:
            c = re.sub(r"\.png$", "", str(t.get("caminho", "")).replace("\\", "/").lstrip("/"))
            if not re.match(r"^textures/[\w./-]+$", c) or ".." in c:
                continue
            tam = t.get("tamanho") or [16, 16]
            try:
                w, h = max(8, min(256, int(tam[0]))), max(8, min(256, int(tam[1])))
            except Exception:
                w = h = 16
            tipo = t.get("tipo") if t.get("tipo") in ("entity", "item", "block") else "entity"
            texs.append({"caminho": c, "tipo": tipo, "chave": _slug(t.get("chave") or os.path.basename(c)), "w": w, "h": h,
                         "cor": t.get("cor") or "#8A5A2B", "estilo": t.get("estilo") or "ruido"})
        textos = {}
        for k, v in (plano.get("textos") or {}).items():
            if isinstance(v, dict):
                textos[str(k)] = {"pt": str(v.get("pt") or v.get("en") or ""), "en": str(v.get("en") or v.get("pt") or "")}
            elif isinstance(v, str):
                textos[str(k)] = {"pt": v, "en": v}
        usa = bool(plano.get("usa_scripts")) or any(a["tipo"] == "bp_script" for a in arqs)
        if usa and not any(a["tipo"] == "bp_script" for a in arqs):
            arqs.append({"caminho": "BP/scripts/main.js", "tipo": "bp_script", "descricao": "lógica principal do addon", "ids": []})
        return {"nome": nome, "slug": slug, "ns": ns, "descricao": str(plano.get("descricao") or nome)[:180],
                "usa_scripts": usa, "arquivos": arqs, "texturas": texs, "textos": textos}

    def _resumo_plano(self, p):
        linhas = ["Projeto: %s (namespace %s:) — %s" % (p["nome"], p["ns"], p["descricao"]), "Arquivos do projeto:"]
        for a in p["arquivos"]:
            linhas.append("- %s [%s] %s %s" % (a["caminho"], a["tipo"], a["descricao"], ("ids: " + ", ".join(a["ids"])) if a["ids"] else ""))
        if p["texturas"]:
            linhas.append("Texturas (o servidor gera os PNG): " + "; ".join("%s (chave %s, %s, %dx%d)" % (t["caminho"], t["chave"], t["tipo"], t["w"], t["h"]) for t in p["texturas"]))
        return "\n".join(linhas)

    def _gerar_arquivo(self, job, p, a, prontos):
        ctx = ""
        usado = 0
        for c, txt in prontos.items():
            if usado > 7000:
                break
            pedaco = txt[:1400]
            usado += len(pedaco)
            ctx += "\n--- %s ---\n%s\n" % (c, pedaco)
        pedido = (self._resumo_plano(p) + "\n\nArquivos já escritos (referência, para manter ids e nomes iguais):" + (ctx or " (nenhum ainda)") +
                  "\n\nAgora escreva o arquivo: " + a["caminho"] + "\nTipo: " + a["tipo"] + "\nO que ele faz: " + a["descricao"] +
                  "\n\nRegras deste tipo: " + REGRAS[a["tipo"]].replace("ns:", p["ns"] + ":") +
                  "\n\nResponda SOMENTE com o conteúdo completo do arquivo, sem explicações e sem cercas de código.")
        txt = limpar_arquivo(self._perguntar(job, [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido}], 6000))
        for tentativa in range(3):
            erro = self._conferir(a, txt)
            if not erro:
                if a["caminho"].endswith(".json"):
                    txt = json.dumps(carregar_json(txt), ensure_ascii=False, indent=2) + "\n"
                return txt
            if tentativa == 2:
                break
            self._log(job, "Consertando %s (%s)" % (os.path.basename(a["caminho"]), erro))
            txt = limpar_arquivo(self._perguntar(job, [
                {"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido},
                {"role": "assistant", "content": txt[:5000]},
                {"role": "user", "content": "Esse arquivo tem um problema: %s. Reescreva o arquivo COMPLETO corrigido, só o conteúdo." % erro}], 6000))
        raise RuntimeError("Não consegui gerar %s sem erros (%s). Tente de novo ou peça algo um pouco menor." % (a["caminho"], erro))

    def _conferir(self, a, txt):
        c = a["caminho"]
        if len(txt.strip()) < 2:
            return "arquivo vazio"
        if c.endswith(".json"):
            try:
                j = carregar_json(txt)
            except ValueError as e:
                return "JSON inválido: %s" % e
            if not isinstance(j, dict):
                return "o JSON precisa ser um objeto"
            chaves = {"bp_entity": "minecraft:entity", "rp_entity": "minecraft:client_entity", "bp_item": "minecraft:item",
                      "bp_block": "minecraft:block", "rp_geometry": "minecraft:geometry", "bp_spawn_rules": "minecraft:spawn_rules"}
            k = chaves.get(a["tipo"])
            if k and k not in j:
                return "faltou a chave principal \"%s\"" % k
            if a["tipo"] == "bp_loot" and "pools" not in j:
                return "faltou \"pools\""
            if a["tipo"] == "bp_recipe" and not any(x.startswith("minecraft:recipe") for x in j):
                return "faltou a chave minecraft:recipe_*"
        elif c.endswith(".js"):
            return validar_js(txt)
        elif c.endswith(".mcfunction"):
            if re.search(r"^\s*/", txt, re.M):
                return "comandos não podem começar com /"
        return None

    def _revisar(self, job, p, arquivos):
        ns = p["ns"]
        definidos = set(i for a in p["arquivos"] for i in a["ids"])
        for c, t in arquivos.items():
            if c.endswith(".json"):
                for m in re.finditer(r'"identifier"\s*:\s*"(%s:[a-z0-9_]+)"' % re.escape(ns), t):
                    definidos.add(m.group(1))
        problemas = {}
        for c, t in arquivos.items():
            if not c.endswith((".json", ".js", ".mcfunction")):
                continue
            ref = set(re.findall(r"\b(%s:[a-z0-9_]+)" % re.escape(ns), t)) - definidos
            ref = {r for r in ref if not r.endswith(("_recipe", ".name")) and not re.search(r'"%s"\s*:\s*\{' % re.escape(r), t)}
            if ref:
                problemas[c] = sorted(ref)
        return definidos, problemas

    def _construir(self, job, pedido, contexto):
        self._log(job, "Desenhando o addon (plano)…")
        p = self._plano(job, pedido, contexto)
        job["total"] = len(p["arquivos"]) + 2
        job["feitos"] = 1
        job["nome"] = p["nome"]
        job["estado"] = "arquivos"
        self._log(job, "Plano pronto: %d arquivos" % len(p["arquivos"]))
        # scripts por último (precisam dos ids), entidades/itens/blocos primeiro
        ordem = sorted(p["arquivos"], key=lambda a: (a["tipo"] == "bp_script", a["tipo"].startswith("rp_"), a["caminho"]))
        arquivos = {}
        for a in ordem:
            self._log(job, "Escrevendo %s" % a["caminho"])
            arquivos[a["caminho"]] = self._gerar_arquivo(job, p, a, arquivos)
            job["feitos"] += 1

        job["estado"] = "revisao"
        self._log(job, "Revisando referências entre os arquivos…")
        definidos, problemas = self._revisar(job, p, arquivos)
        avisos = []
        for c, ref in list(problemas.items())[:3]:
            a = next(x for x in p["arquivos"] if x["caminho"] == c)
            self._log(job, "Ajustando ids em %s" % os.path.basename(c))
            try:
                pedido_fix = (self._resumo_plano(p) + "\n\nIds que EXISTEM: " + ", ".join(sorted(definidos)) +
                              "\n\nO arquivo %s cita ids que não existem: %s.\nConteúdo atual:\n%s\n\nReescreva o arquivo COMPLETO trocando esses ids por ids que existem (ou removendo a referência). Só o conteúdo, sem explicações." % (c, ", ".join(ref), arquivos[c][:6000]))
                novo = limpar_arquivo(self._perguntar(job, [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pedido_fix}], 6000))
                if not self._conferir(a, novo):
                    if c.endswith(".json"):
                        novo = json.dumps(carregar_json(novo), ensure_ascii=False, indent=2) + "\n"
                    arquivos[c] = novo
            except Cancelado:
                raise
            except Exception:
                pass
        _, restantes = self._revisar(job, p, arquivos)
        for c, ref in restantes.items():
            avisos.append("%s cita %s, que não está definido" % (os.path.basename(c), ", ".join(ref)))
        job["feitos"] += 1

        job["estado"] = "empacotando"
        self._log(job, "Montando o pacote .mcaddon…")
        nome_arquivo, texto = self._empacotar(p, arquivos, definidos, avisos)
        job["arquivo"], job["texto"], job["estado"] = nome_arquivo, texto, "pronto"
        job["feitos"] = job["total"]
        self._log(job, "Pronto!")

    # ----- pacote final -----
    def _versao(self, nome, padrao):
        txt = (self.config(nome, "") or "").strip()
        m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", txt)
        return [int(m.group(1)), int(m.group(2)), int(m.group(3))] if m else padrao

    def _empacotar(self, p, arquivos, definidos, avisos):
        slug, ns = p["slug"], p["ns"]
        bp_id, rp_id = str(uuid.uuid4()), str(uuid.uuid4())
        engine = self._versao("mc_engine.txt", [1, 21, 0])
        api = (self.config("mc_script_api.txt", "") or "").strip() or "2.0.0"
        api_ui = (self.config("mc_ui_api.txt", "") or "").strip() or "2.0.0"
        tem_bp = any(c.startswith("BP/") for c in arquivos)
        tem_rp = any(c.startswith("RP/") for c in arquivos) or bool(p["texturas"])
        saida = {}
        # texturas e listas de texturas
        if tem_rp or p["texturas"]:
            tem_rp = True
            itens, blocos = {}, {}
            for t in p["texturas"]:
                saida["RP/%s.png" % t["caminho"]] = textura_png(t["w"], t["h"], t["cor"], t["estilo"], t["tipo"], t["caminho"])
                if t["tipo"] == "item":
                    itens[t["chave"]] = {"textures": t["caminho"]}
                elif t["tipo"] == "block":
                    blocos[t["chave"]] = {"textures": t["caminho"]}
            if itens:
                saida["RP/textures/item_texture.json"] = json.dumps({"resource_pack_name": slug, "texture_name": "atlas.items", "texture_data": itens}, indent=2).encode()
            if blocos:
                saida["RP/textures/terrain_texture.json"] = json.dumps({"resource_pack_name": slug, "texture_name": "atlas.terrain", "padding": 8, "num_mip_levels": 4, "texture_data": blocos}, indent=2).encode()
            # idiomas
            pt = "\n".join("%s=%s" % (k, v["pt"]) for k, v in p["textos"].items()) + "\n"
            en = "\n".join("%s=%s" % (k, v["en"]) for k, v in p["textos"].items()) + "\n"
            if p["textos"]:
                saida["RP/texts/pt_BR.lang"] = pt.encode("utf-8")
                saida["RP/texts/en_US.lang"] = en.encode("utf-8")
                saida["RP/texts/languages.json"] = json.dumps(["en_US", "pt_BR"]).encode()
                if tem_bp:
                    saida["BP/texts/pt_BR.lang"] = pt.encode("utf-8")
                    saida["BP/texts/en_US.lang"] = en.encode("utf-8")
                    saida["BP/texts/languages.json"] = json.dumps(["en_US", "pt_BR"]).encode()
        cor_icone = (p["texturas"][0]["cor"] if p["texturas"] else "#4F7CFF")
        icone = icone_png(cor_icone)
        usa_ui = any("@minecraft/server-ui" in t for t in arquivos.values())
        usa_js = any(c.endswith(".js") for c in arquivos)
        if tem_bp:
            deps = []
            if tem_rp:
                deps.append({"uuid": rp_id, "version": [1, 0, 0]})
            modulos = [{"type": "data", "uuid": str(uuid.uuid4()), "version": [1, 0, 0], "description": "Dados de %s" % p["nome"]}]
            if usa_js:
                modulos.append({"type": "script", "language": "javascript", "uuid": str(uuid.uuid4()), "version": [1, 0, 0], "entry": "scripts/main.js"})
                deps.append({"module_name": "@minecraft/server", "version": api})
                if usa_ui:
                    deps.append({"module_name": "@minecraft/server-ui", "version": api_ui})
            man = {"format_version": 2, "header": {"name": p["nome"] + " BP", "description": p["descricao"], "uuid": bp_id, "version": [1, 0, 0], "min_engine_version": engine},
                   "modules": modulos}
            if deps:
                man["dependencies"] = deps
            saida["BP/manifest.json"] = json.dumps(man, ensure_ascii=False, indent=2).encode("utf-8")
            saida["BP/pack_icon.png"] = icone
        if tem_rp:
            man = {"format_version": 2, "header": {"name": p["nome"] + " RP", "description": p["descricao"], "uuid": rp_id, "version": [1, 0, 0], "min_engine_version": engine},
                   "modules": [{"type": "resources", "uuid": str(uuid.uuid4()), "version": [1, 0, 0], "description": "Recursos de %s" % p["nome"]}]}
            saida["RP/manifest.json"] = json.dumps(man, ensure_ascii=False, indent=2).encode("utf-8")
            saida["RP/pack_icon.png"] = icone
        for c, t in arquivos.items():
            saida[c] = t.encode("utf-8")
        base = _slug(p["nome"] or slug)
        nome_arq = "%s_%s.mcaddon" % (base, time.strftime("%Y%m%d_%H%M%S"))
        caminho = os.path.join(self.pasta, nome_arq)
        with zipfile.ZipFile(caminho, "w", zipfile.ZIP_DEFLATED) as z:
            for c, dados in sorted(saida.items()):
                pasta = "%s_%s/" % (slug, "BP" if c.startswith("BP/") else "RP")
                z.writestr(pasta + c.split("/", 1)[1], dados)
        # texto final
        ents = sorted(i for i in definidos)
        cmds = []
        for a in p["arquivos"]:
            for i in a["ids"]:
                if a["tipo"] == "bp_entity":
                    cmds.append("`/summon %s`" % i)
                elif a["tipo"] in ("bp_item", "bp_block"):
                    cmds.append("`/give @s %s`" % i)
        linhas = ["Pronto! Montei o addon **%s** (%d arquivos de conteúdo + manifests, texturas provisórias e idiomas)." % (p["nome"], len(arquivos)), "",
                  p["descricao"], "", "**Como usar:** toque em baixar, abra o arquivo .mcaddon (o Minecraft importa sozinho), crie um mundo e ative os dois pacotes (BP e RP)."]
        if cmds:
            linhas += ["", "**Para testar:** " + ", ".join(cmds[:8])]
        if usa_js:
            linhas += ["", "Ele usa scripts: o jogo precisa aceitar @minecraft/server %s. Se der erro de versão, ponha a versão certa no arquivo mc_script_api.txt (pasta assistente) e peça de novo." % api]
        if avisos:
            linhas += ["", "⚠️ Atenção: " + "; ".join(avisos[:4]) + "."]
        linhas += ["", "As texturas são provisórias (cores lisas): troque os PNG por arte de verdade quando quiser."]
        return nome_arq, "\n".join(linhas)
