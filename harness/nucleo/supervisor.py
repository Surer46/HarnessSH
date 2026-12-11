r"""Supervisor: el código coordina, el modelo no. Reparte tareas de la cola (SQLite) entre los ejecutores, cada uno en
su git worktree; lanza cada turno con ejecutor.py, lo vigila (tiempo máximo, parada limpia), corre la verificación del
proyecto en el worktree, reintenta con un traspaso breve y, si no queda trabajo, se detiene.

Lo usa la interfaz (app.py) dentro de su proceso; también corre sin interfaz:
  flujo.cmd correr --sin-interfaz        imprime los eventos y termina cuando la cola queda vacía

Escribir la tarea es asignarla: el orquestador deja un Markdown en <datos>/entrada/ (mismo formato que los prompts
archivados) y el supervisor lo toma, lo encola para ese ejecutor y lo lanza cuando esté libre. Un solo paso:

  # Redondeo del total
  - Ejecutor: Gemini            (nombre o CLI de un ejecutor; sin esta línea, el primero libre)
  - Modelo: gemini-4-neon-high  (opcional; si no, el del ejecutor)
  - Esfuerzo: high              (opcional)
  - Archivos: src/caja.py, src/ticket/   (lo que toca; sin esta línea la tarea corre sola)
  - Prioridad: 1                (opcional)
  ```text
  <el prompt para el ejecutor>
  ```

Emergencia por cuota: si un ejecutor se queda sin cuota a mitad de una tarea, su avance se guarda en la rama de la
tarea (commit provisional), el ejecutor queda fuera «espera_cuota_min» y la tarea pasa a otro ejecutor («respaldo» de
config.json, o cualquier otro), sin contar como intento fallido. Es la única reasignación que hace el harness solo.

Emergencia a mano (mismo mecanismo, el ejecutor anterior sigue disponible):
  flujo.cmd asignar T003 Claude ["motivo"]    el orquestador: un comando, una línea de respuesta
  tecla e en la interfaz                      el usuario: sobre la pestaña del ejecutor o la tarea en Cola
Si la tarea corre, se detiene limpio, su avance va a un commit provisional y la sigue el otro ejecutor; si no corre,
solo cambia de ejecutor. Desde la línea de comandos queda como pedido en la base y el supervisor lo atiende en segundos.

config.json -> "supervisor" (todo opcional):
  "ejecutores": [{"nombre": "Gemini", "cli": "gemini", "modelo": "...", "esfuerzo": "..."}, ...]
                (por omisión, uno por cada CLI de "ejecutores")
  "max_intentos": 3          1 intento + 2 reintentos
  "max_min_tarea": 60        tiempo máximo de un intento; al vencer, se detiene limpio
  "rama_base": "main"        de dónde sale la rama de cada tarea (tarea/<id>)
  "worktrees": "<carpeta>"   dónde van los worktrees (por omisión, <repo>-wt junto al repo)
  "detener_si_vacio": true   sin tareas pendientes ni en curso, el supervisor termina
  "espera_cuota_min": 60     cuánto queda fuera un ejecutor sin cuota (flujo.cmd reactivar <ejecutor> lo adelanta)
  "respaldo": {"Gemini": ["Claude"], ...}   a quién pasa la tarea en una emergencia (por omisión, a cualquier otro)

config.json -> "limites" (topes en código; los agentes no los pueden cambiar: config.json está fuera de sus worktrees):
  "tokens_por_tarea": 500000      suma de todos los intentos de una tarea. Antes de lanzar: si ya llegó, la tarea pasa
                                  a «Para ti». Durante el turno: con las CLIs que informan consumo por partes (Claude,
                                  OpenCode) se corta al llegar; con las que solo lo informan al final (Gemini/agy) el
                                  corte es al terminar el turno.
  "tokens_por_dia": null          tope del día para todos los ejecutores juntos: al llegar no se lanza nada nuevo hasta
                                  mañana (lo que corre termina). null = sin tope.
  "tokens_por_dia_ejecutor": {"Gemini": 1500000}   al llegar, ese ejecutor queda fuera hasta mañana y sus tareas pasan
                                  a otro (como sin cuota).
  "intentos_sin_avance": 4        tantos intentos seguidos sin avance verificado (fallan, no cambian nada o no pasan las
                                  pruebas) pausan el harness y lo pasan a «Para ti». Las emergencias no cuentan.
  "imagenes_por_turno": 5         muestra máxima de imágenes por turno (ejecutor.py corta el turno al pasarla; en Claude
                                  un hook la niega antes). 0 = sin límite.
Un intento sin consumo informado cuenta como 0 para los topes: el harness lo marca «no reportado» y no lo inventa.
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

from harness.comun import rutas, ui
from harness.nucleo import auditoria, publicar
from harness.nucleo import db as dbmod
from harness.nucleo import satelites as sat

PREFIJOS = {"gemini": "gemini", "claude": "claude", "opencode": "opencode", "falso": "falso"}
INSTRUCCION_ENTREGA = ("Al terminar, escribe al final de tu respuesta exactamente tres renglones, uno cada uno:\n"
                       "DECISIÓN: <la decisión principal que tomaste>\nDUDA: <lo que no pudiste resolver, o «ninguna»>\n"
                       "PENDIENTE: <lo que queda por hacer, o «nada»>\n"
                       "No hagas commit ni cambies de rama: el harness integra y verifica.\n"
                       "Si hay muchas imágenes o archivos parecidos: cuéntalos, revisa una muestra de 5 como máximo y "
                       "amplía solo si lo justificas en DUDA.")
RE_ENTREGA = re.compile(r"^\s*(DECISI[OÓ]N|DUDA|PENDIENTE|LECCI[OÓ]N)\s*:\s*(.+)$", re.M | re.I)
NADA = {"ninguna", "ninguno", "nada", "-", "—", "no", "n/a"}
MAX_TRASPASO = 700  # caracteres del resumen de un fallo que pasan al siguiente intento
# Señales de falta de cuota en el estado o la respuesta de una CLI (Gemini/agy, Claude Code, OpenCode...).
RE_CUOTA = re.compile(r"quota|cuota|rate.?limit|\b429\b|usage limit|resource.?exhausted|credit balance|"
                      r"limit reached|límite de uso", re.I)


def es_sin_cuota(status, texto=""):
    status = (status or "").upper()
    if status == "SUCCESS":
        return False
    return status in ("CUOTA", "QUOTA", "RATE_LIMIT") or bool(RE_CUOTA.search(texto or ""))


CLAVES_MD = {"ejecutor": "ejecutor", "modelo": "modelo", "esfuerzo": "esfuerzo", "archivos": "archivos",
             "prioridad": "prioridad", "intentos": "max_intentos", "titulo": "titulo", "título": "titulo",
             "tipo": "tipo", "depende de": "depende", "depende": "depende", "contexto": "contexto",
             "receta": "receta", "verificar": "verificar"}
BLOQUE_COMANDOS = r"```(?:bash|sh|shell|powershell|ps1|cmd|bat)\s*\n(.*?)\n```"


def leer_tarea_md(texto):
    """Tarea escrita por el orquestador: título (# ...), datos (- Clave: valor) y el prompt en un bloque ```text.
    Una tarea de «- Tipo: comando» la corre el mecánico (sin IA): sus pasos van en un bloque ```bash (uno por
    renglón) o salen de una «- Receta:» de config.json."""
    m = re.search(r"```text\s*\n(.*?)\n```", texto, re.S)
    c = re.search(BLOQUE_COMANDOS, texto, re.S)
    marca = min((x.start() for x in (m, c) if x), default=len(texto))
    cab = texto[:marca]
    t = {"descripcion": m.group(1).strip() if m else "", "archivos": [], "prioridad": 0, "tipo": "ia"}
    if c:
        t["pasos"] = [x.strip() for x in c.group(1).splitlines() if x.strip() and not x.strip().startswith("#")]
    tit = re.search(r"^#\s+(.+)$", cab, re.M)
    if tit:
        t["titulo"] = tit.group(1).strip()
    for k, v in re.findall(r"^\s*[-*]\s*([^:\n]+?)\s*:\s*(.*)$", cab, re.M):
        clave = CLAVES_MD.get(k.strip().lower())
        if not clave or not v.strip():
            continue
        if clave in ("archivos", "depende"):
            t[clave] = [x.strip() for x in re.split(r"[,\s]+", v) if x.strip()]
        elif clave in ("prioridad", "max_intentos"):
            t[clave] = int(v.strip())
        elif clave == "contexto":
            t[clave] = [x.strip() for x in v.split(";") if x.strip()]
        elif clave == "verificar":
            t[clave] = v.strip().lower() not in ("no", "false", "0")
        elif clave == "tipo":
            t[clave] = "comando" if v.strip().lower() in ("comando", "mecanico", "mecánico") else "ia"
        else:
            t[clave] = v.strip()
    if not t.get("titulo"):
        raise ValueError("falta el título (# ...)")
    if t["tipo"] == "comando":
        if not t.get("pasos") and not t.get("receta"):
            raise ValueError("una tarea de comando necesita un bloque ```bash con los pasos o una «- Receta:»")
    elif not t["descripcion"]:
        raise ValueError("falta el bloque ```text con el prompt")
    return t


# ----------------------------------------------------------------------------------------------- mecánico
PROHIBIDOS_MECANICO = ("*git push*", "*rm -rf /*", "*pip install*", "*npm install*", "*curl *", "*wget *",
                       "*invoke-webrequest*", "*shutdown*", "*format c:*", "*del /s*c:\\*")


def receta(cfg, nombre):
    """(pasos, cache, verificar) de una receta de config.json. Acepta la forma corta: una lista de pasos."""
    r = (cfg.get("recetas") or {}).get(nombre)
    if r is None:
        raise ValueError(f"no hay una receta «{nombre}» (hay: {', '.join(cfg.get('recetas') or {}) or 'ninguna'})")
    if isinstance(r, list):
        return list(r), None, False
    return list(r.get("pasos") or []), r.get("cache"), bool(r.get("verificar", False))


def revisar_pasos(cfg, pasos):
    """Los comandos del mecánico solo salen del orquestador o de config.json, nunca de un ejecutor de IA; aun así,
    se revisan contra «mecanico.prohibidos» (y «mecanico.permitidos», si la hay). Devuelve el primer paso no permitido."""
    import fnmatch
    mec = cfg.get("mecanico") or {}
    prohibidos = [x.lower() for x in (mec.get("prohibidos") or PROHIBIDOS_MECANICO)]
    permitidos = [x.lower() for x in (mec.get("permitidos") or [])]
    for paso in pasos:
        p = paso.lower()
        if any(fnmatch.fnmatch(p, x) for x in prohibidos):
            return paso
        if permitidos and not any(fnmatch.fnmatch(p, x) for x in permitidos):
            return paso
    return None


def encolar(base, cfg, t, max_intentos=3, id=None):
    """Encola una tarea leída de entrada/ (o armada por un comando): resuelve recetas, revisa los pasos del mecánico y
    convierte el «Contexto» en una tarea de comando previa de la que depende. Devuelve el id."""
    t = dict(t)
    if t.get("receta"):
        pasos, cache, verificar = receta(cfg, t["receta"])
        t.setdefault("pasos", pasos)
        t.setdefault("cache", cache)
        t.setdefault("verificar", verificar)
    depende = list(t.get("depende") or [])
    for d in depende:
        if not base.tarea(d):
            raise ValueError(f"depende de {d}, que no existe")
    if t.get("contexto"):  # comandos (o recetas) que el mecánico corre antes; el resultado llega al prompt
        pasos = []
        for x in t["contexto"]:
            pasos += receta(cfg, x)[0] if x in (cfg.get("recetas") or {}) else [x]
        malo = revisar_pasos(cfg, pasos)
        if malo:
            raise ValueError(f"comando no permitido para el mecánico: «{malo}»")
        ctx = base.agregar(f"Contexto para: {t['titulo']}", "", [f".contexto/{time.time_ns()}"], t.get("prioridad", 0),
                           max_intentos=1, tipo="comando", pasos=pasos, verificar=False)
        depende.append(ctx)
    if t.get("tipo") == "comando":
        malo = revisar_pasos(cfg, t.get("pasos") or [])
        if malo:
            raise ValueError(f"comando no permitido para el mecánico: «{malo}»")
        return base.agregar(t["titulo"], t.get("descripcion", ""), t.get("archivos") or [], t.get("prioridad", 0),
                            max_intentos=1, tipo="comando", depende=depende, pasos=t["pasos"], cache=t.get("cache"),
                            verificar=t.get("verificar", True))
    return base.agregar(t["titulo"], t["descripcion"], t.get("archivos") or [], t.get("prioridad", 0),
                        t.get("ejecutor"), t.get("max_intentos", max_intentos), id=id, modelo=t.get("modelo"),
                        esfuerzo=t.get("esfuerzo"), depende=depende)


def nombres_ejecutores(cfg):
    sup = cfg.get("supervisor") or {}
    confs = sup.get("ejecutores") or [{"nombre": c.get("nombre", k), "cli": k}
                                      for k, c in (cfg.get("ejecutores") or {}).items()]
    return [(c["nombre"], c["cli"]) for c in confs] + [(x["nombre"], "satelite") for x in satelites_de(cfg)]


def satelites_de(cfg):
    """Los satélites registrados en el principal: [{"nombre": "Ana", "alias": [...]}]."""
    if (cfg.get("rol") or "principal") != "principal":
        return []
    return [x for x in (cfg.get("satelites") or []) if x.get("nombre")]


def resolver_ejecutor(cfg, nombre):
    """Nombre del ejecutor tal como está en la configuración (acepta el nombre o la CLI, sin importar mayúsculas)."""
    if not nombre:
        return None
    for n, cli in nombres_ejecutores(cfg):
        if nombre.strip().lower() in (n.lower(), cli.lower()) and cli != "satelite":
            return n
    for x in satelites_de(cfg):  # un satélite por su nombre o cualquiera de sus alias
        if nombre.strip().lower() in [x["nombre"].lower()] + [a.lower() for a in x.get("alias") or []]:
            return x["nombre"]
    raise ValueError(f"no hay un ejecutor «{nombre}» (hay: {', '.join(n for n, _ in nombres_ejecutores(cfg))})")


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def recortar_texto(texto, n=MAX_TRASPASO):
    """Para dárselo a un modelo: el final (donde suelen estar los errores), con aviso de lo omitido."""
    texto = (texto or "").strip()
    if len(texto) <= n:
        return texto
    return f"[… {len(texto) - n} caracteres omitidos]\n" + texto[-n:]


def entrega_del_registro(log, cola=256 * 1024):
    """Respaldo: DECISIÓN/DUDA/PENDIENTE en los textos del final del registro del turno (algunas CLIs los dejan en un
    mensaje anterior y la respuesta final es solo «Listo»)."""
    try:
        with open(log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - cola))
            crudo = f.read().decode("utf-8", "replace")
    except (OSError, TypeError):
        return {}
    textos = []

    def juntar(x):
        if isinstance(x, str):
            if RE_ENTREGA.search(x):
                textos.append(x)
        elif isinstance(x, dict):
            for v in x.values():
                juntar(v)
        elif isinstance(x, list):
            for v in x:
                juntar(v)
    for ln in crudo.splitlines():
        try:
            juntar(json.loads(ln))
        except ValueError:
            continue
    return entrega_de("\n".join(textos))


def entrega_de(respuesta):
    """DECISIÓN, DUDA y PENDIENTE de la respuesta del ejecutor (una línea cada una)."""
    out = {}
    for m in RE_ENTREGA.finditer(respuesta or ""):
        clave = m.group(1).upper().replace("Ó", "O")
        out[{"DECISION": "decision", "DUDA": "duda", "PENDIENTE": "pendiente",
             "LECCION": "leccion"}[clave]] = m.group(2).strip()[:300]
    return out


class Seguimiento:
    """Un proceso que lanzó otro supervisor (antes de un reinicio en caliente) y que se sigue por sus archivos, sin
    handle: vivo mientras su latido (estado/*.vivo.json, se reescribe cada segundo) esté fresco; terminado cuando
    aparece su resultado (estado/*.json). Responde como subprocess.Popen: poll() y returncode."""
    GRACIA = 15  # segundos para el primer latido o entre latidos

    def __init__(self, vivo, final, inicio, verificacion=False):
        self.vivo, self.final, self.inicio, self.verificacion = vivo, final, inicio, verificacion
        self.returncode = None
        self.visto = time.time()  # último momento con señal de vida (al retomarlo cuenta como una)

    def poll(self):
        if self.returncode is not None:
            return self.returncode
        ahora = time.time()
        if os.path.exists(self.final) and os.path.getmtime(self.final) >= self.inicio - 1 \
                and not os.path.exists(self.vivo):
            if self.verificacion:
                try:
                    with open(self.final, encoding="utf-8") as f:
                        self.returncode = 0 if json.load(f).get("ok") else 1
                except (OSError, ValueError):
                    self.returncode = 1
            else:
                self.returncode = 0
            return self.returncode
        if os.path.exists(self.vivo):
            self.visto = max(self.visto, os.path.getmtime(self.vivo))
        if ahora - self.visto < self.GRACIA:  # desde el último latido visto, no desde que empezó el turno
            return None
        self.returncode = -1  # sin latido ni resultado: el proceso murió
        return self.returncode


class Slot:
    """Un ejecutor del supervisor: su CLI, su worktree y lo que está haciendo."""

    def __init__(self, conf):
        self.nombre = conf["nombre"]
        self.cli = conf["cli"]
        self.modelo = conf.get("modelo", "")
        self.esfuerzo = conf.get("esfuerzo", "")
        self.prefijo = PREFIJOS.get(self.cli, self.cli)
        self.proc = None
        self.tarea = None        # dict de la tarea en curso
        self.intento = None      # id del intento en la base
        self.log = ""            # jsonl del turno (la interfaz lo sigue en vivo)
        self.inicio = 0.0
        self.fase = "libre"      # libre | trabajando | verificando | deteniendo
        self.detalle = ""
        self.worktree = ""
        self.verif = None        # proceso de verificación
        self.verif_nombre = ""
        self.parada = None       # None | ("usuario"|"tiempo"|"salida"|"reasignar", motivo)
        self.reasignar_a = None  # ejecutor que sigue la tarea tras una reasignación de emergencia

    @property
    def ocupado(self):
        return self.fase != "libre"


class Supervisor:
    def __init__(self, datos=None, cfg=None, base=None):
        self.datos = os.path.abspath(datos or ui.DATOS)
        self.cfg = cfg if cfg is not None else ui.load_config()
        self.db = base or dbmod.abrir(self.datos)
        self.repo = os.path.abspath(self.cfg.get("repo") or ".")
        sup = self.cfg.get("supervisor") or {}
        self.max_intentos = int(sup.get("max_intentos", 3))
        self.max_seg = float(sup.get("max_min_tarea", 60)) * 60
        self.rama_base = sup.get("rama_base") or self.cfg.get("rama_principal") or "main"
        self.wt_dir = os.path.abspath(sup.get("worktrees") or (self.repo.rstrip("\\/") + "-wt"))
        self.detener_si_vacio = sup.get("detener_si_vacio", True)
        self.espera_cuota = float(sup.get("espera_cuota_min", 60)) * 60
        self.respaldo = sup.get("respaldo") or {}
        self.entrada = os.path.join(self.datos, "entrada")
        lim = self.cfg.get("limites") or {}
        self.tope_tarea = lim.get("tokens_por_tarea", 500000) or None
        self.tope_dia = lim.get("tokens_por_dia") or None
        self.tope_dia_ejecutor = lim.get("tokens_por_dia_ejecutor") or {}
        self.racha_max = int(lim.get("intentos_sin_avance", 4) or 0)
        confs = sup.get("ejecutores") or [{"nombre": c.get("nombre", k), "cli": k}
                                          for k, c in (self.cfg.get("ejecutores") or {}).items()]
        if (self.cfg.get("mecanico") or {}).get("activo", True) and not any(c["cli"] == "mecanico" for c in confs):
            confs = list(confs) + [{"nombre": "Mecánico", "cli": "mecanico"}]  # corre comandos sin IA ni tokens
        # Mini harness (docs/PLAN-mini-harness.md): el principal ve a cada satélite como un ejecutor remoto.
        self.rol = (self.cfg.get("rol") or "principal").lower()
        coord = self.cfg.get("coordinacion") or {}
        self.remoto = coord.get("remoto") or "origin"
        self.intervalo = float(coord.get("intervalo_s", 120))
        self.esperar_tareas = bool(coord.get("esperar", self.rol == "satelite"))
        self.mi_nombre = (self.cfg.get("satelite") or {}).get("nombre", "") if self.rol == "satelite" else "principal"
        confs = list(confs) + [{"nombre": x["nombre"], "cli": "satelite"} for x in satelites_de(self.cfg)]
        self._canal_obj, self._ult_sync, self._revisado_en = None, 0.0, -1.0
        self.externos = []            # ranuras temporales: trabajo propio de un satélite que se verifica aquí
        self._archivos_externos = []  # archivos que un satélite anunció que está tocando (no se asignan)
        if self.rol == "satelite":  # sus tareas propias no chocan con los números del principal
            self.db.poner_meta("prefijo_id", f"S-{sat.slug(self.mi_nombre)}-")
        self.slots = [Slot(c) for c in confs]
        self.lock = threading.RLock()
        self.terminado = False
        self.motivo_fin = ""
        self._hilo = None
        self._parar = threading.Event()
        self.estado_dir = os.path.join(self.datos, "estado")
        self.logs_dir = os.path.join(self.datos, "logs")
        os.makedirs(self.estado_dir, exist_ok=True)
        os.makedirs(self.logs_dir, exist_ok=True)
        retomadas = self._retomar()
        n = self.db.recuperar(excepto=retomadas)
        if n:
            self._ev("arranque", f"{n} tarea(s) interrumpida(s) volvieron a la cola")

    # ------------------------------------------------------------------------------------------- reinicio en caliente
    def _guardar_slot(self, s):
        if s in getattr(self, "externos", ()):  # ranura temporal de trabajo externo: no se retoma tras un reinicio
            return
        self._guardar_slot_real(s)

    def _guardar_slot_real(self, s):
        """Lo necesario para que otro supervisor (tras un reinicio en caliente) siga lo que hace este ejecutor."""
        if not s.tarea:
            self.db.borrar_meta(f"slot:{s.nombre}")
            return
        self.db.poner_meta(f"slot:{s.nombre}", json.dumps({
            "tarea": s.tarea["id"], "intento": s.intento, "log": s.log, "inicio": s.inicio, "worktree": s.worktree,
            "fase": s.fase, "detalle": s.detalle, "verif_nombre": s.verif_nombre, "parada": s.parada,
            "reasignar_a": s.reasignar_a}, ensure_ascii=False))

    def _retomar(self):
        """Ejecutores que seguían trabajando cuando el supervisor anterior se reinició: se siguen por sus archivos."""
        retomadas = set()
        for s in self.slots:
            crudo = self.db.meta(f"slot:{s.nombre}")
            if not crudo:
                continue
            try:
                d = json.loads(crudo)
            except ValueError:
                continue
            t = self.db.tarea(d.get("tarea"))
            if not t or t["estado"] not in dbmod.ACTIVOS:
                self.db.borrar_meta(f"slot:{s.nombre}")
                continue
            s.tarea, s.intento, s.log, s.inicio = t, d["intento"], d["log"], d["inicio"]
            s.worktree, s.fase, s.detalle = d["worktree"], d["fase"], d.get("detalle", "")
            s.verif_nombre, s.reasignar_a = d.get("verif_nombre", ""), d.get("reasignar_a")
            s.parada = tuple(d["parada"]) if d.get("parada") else None
            base = os.path.join(self.estado_dir, f"{s.prefijo}-{t['id']}")
            s.proc = None if s.fase == "remoto" else Seguimiento(base + ".vivo.json", base + ".json", s.inicio)
            if s.fase == "verificando":
                v = os.path.join(self.estado_dir, f"verificacion-{s.verif_nombre}")
                s.verif = Seguimiento(v + ".vivo.json", v + ".json", s.inicio, verificacion=True)
            retomadas.add(t["id"])
            self._ev("arranque", f"{s.nombre}: retoma {t['id']} ({s.fase}); el ejecutor siguió trabajando", t["id"],
                     s.nombre)
        return retomadas

    # ------------------------------------------------------------------------------------------- control
    @property
    def pausado(self):
        return self.db.meta("pausa") == "1" or ui.pausado(self.cfg)

    def pausar(self, motivo="pedido por el usuario"):
        self.db.poner_meta("pausa", "1")
        self.db.poner_meta("pausa_motivo", motivo)
        self._ev("pausa", f"En pausa: {motivo}. Lo que está en curso termina; no se lanza nada nuevo.")

    def reanudar(self):
        self.db.poner_meta("pausa", "0")
        self.db.poner_meta("racha_sin_avance", 0)
        self._ev("pausa", "Reanudado")
        if self.terminado:  # se había detenido por la pausa: vuelve a andar
            self.terminado = False
            self.iniciar()

    # ------------------------------------------------------------------------------------------- topes
    def consumo_tarea(self, tid):
        return sum(i["total"] or 0 for i in self.db.intentos(tid))

    def consumo_hoy(self):
        return {c["ejecutor"]: c["total"] or 0 for c in self.db.consumo()}

    def tope_dia_alcanzado(self):
        return bool(self.tope_dia) and sum(self.consumo_hoy().values()) >= self.tope_dia

    def _revisar_topes_del_dia(self):
        hoy = self.consumo_hoy()
        manana = dbmod.inicio_del_dia() + 86400 + 60
        for nombre, tope in self.tope_dia_ejecutor.items():
            if tope and hoy.get(nombre, 0) >= tope and not self.db.sin_cuota(nombre):
                self.db.poner_sin_cuota(nombre, manana)
                self._ev("limite", f"{nombre} llegó a su tope diario ({hoy[nombre]:,} de {tope:,} tokens): queda "
                                   f"fuera hasta mañana y sus tareas pasan a otro".replace(",", " "), ejecutor=nombre)
        if self.tope_dia_alcanzado() and self.db.meta("tope_dia_avisado") != str(int(manana)):
            self.db.poner_meta("tope_dia_avisado", int(manana))
            self._ev("limite", f"Tope diario alcanzado ({sum(hoy.values()):,} de {self.tope_dia:,} tokens): no se lanza "
                               "nada nuevo hasta mañana; lo que corre termina".replace(",", " "))

    # ------------------------------------------------------------------------------------------- mecánico
    def _fin_mecanico(self, s, est, status):
        """El mecánico terminó: su extracto queda como resultado (lo reciben las tareas que dependen de esta). Si
        cambió archivos y la tarea lo pide, se verifica como cualquier otra; si no, queda hecha (o fallida, con el
        error como resultado). No reintenta ni cuenta para la pausa sin avance: correrlo igual daría lo mismo."""
        tid = s.tarea["id"]
        resultado = self._leer(est.get("respuesta")).strip() or f"sin salida ({status})"
        self.db.poner_resultado(s.intento, resultado)
        primera = resultado.splitlines()[0]
        if status == "SUCCESS" and est.get("cambios") and s.tarea.get("verificar", 1):
            self._verificar(s)
            return
        ok = status == "SUCCESS"
        self.db.actualizar(tid, estado="aceptada" if ok else "fallida", asignada=None, nota=primera)
        if getattr(s, "clave_cache", None) and not est.get("cambios"):
            self.db.poner_meta(f"cache:{s.clave_cache}", json.dumps({"ok": ok, "resultado": resultado},
                                                                    ensure_ascii=False))
        self._ev("mecanico", f"{tid}: el mecánico terminó · {primera}", tid, s.nombre)
        self._liberar(s)

    def _clave_cache(self, s, t):
        """Clave de la caché: pasos + árbol de la rama base + lo que la receta declare fuera de git («incluye»:
        carpetas por tamaño y fecha de sus archivos, aunque git las ignore; «env:VAR» por su valor). None si la tarea
        no pidió caché (va desactivada por omisión: un «pasó» falso es peor que correr dos veces)."""
        cache = t.get("cache")
        if not cache:
            return None
        arbol = self._git(self.repo, "rev-parse", f"{self.rama_base}^{{tree}}", check=False).stdout.strip()
        partes = [json.dumps(t["pasos"]), arbol]
        wt = os.path.join(self.wt_dir, slug(s.nombre))
        for x in (cache.get("incluye") if isinstance(cache, dict) else None) or []:
            if x.startswith("env:"):
                partes.append(f"{x}={os.environ.get(x[4:], '')}")
                continue
            for raiz, _, archivos in os.walk(os.path.join(wt, x)):
                for f in sorted(archivos):
                    p = os.path.join(raiz, f)
                    try:
                        st = os.stat(p)
                    except OSError:
                        continue
                    partes.append(f"{os.path.relpath(p, wt)}:{st.st_size}:{st.st_mtime_ns}")
        return hashlib.sha256("\n".join(partes).encode("utf-8")).hexdigest()[:24]

    def _desde_cache(self, s, t):
        clave = self._clave_cache(s, t)
        s.clave_cache = clave
        guardado = self.db.meta(f"cache:{clave}") if clave else None
        if not guardado:
            return False
        d = json.loads(guardado)
        intento = self.db.nuevo_intento(t["id"], s.nombre, "mecanico", "sin IA", "—")
        self.db.cerrar_intento(intento, "CACHE", {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0,
                                                  "cache_read_tokens": 0, "total_tokens": 0}, 0, {})
        self.db.poner_resultado(intento, d["resultado"])
        self.db.actualizar(t["id"], estado="aceptada" if d["ok"] else "fallida", asignada=None,
                           nota="resultado de la caché · " + d["resultado"].splitlines()[0])
        self._ev("mecanico", f"{t['id']}: resultado de la caché (mismo comando sobre el mismo árbol)", t["id"], s.nombre)
        return True

    def _sin_avance(self, ok):
        """Cuenta intentos seguidos sin avance verificado; al llegar al máximo, pausa y pasa a «Para ti»."""
        if ok:
            self.db.poner_meta("racha_sin_avance", 0)
            return
        n = int(self.db.meta("racha_sin_avance") or 0) + 1
        self.db.poner_meta("racha_sin_avance", n)
        if self.racha_max and n >= self.racha_max and self.db.meta("pausa") != "1":
            self.pausar(f"{n} intentos seguidos sin avance verificado")
            self._ev("bloqueo", f"{n} intentos seguidos sin avance verificado: el harness se pausa para que lo "
                                "revises (Para ti). Reanuda con p en la interfaz.")

    def detener(self, slot, motivo="pedido por el usuario", tipo="usuario"):
        """Parada limpia del turno de ese ejecutor (ejecutor.py mata la CLI con sus procesos hijos).
        tipo: «usuario» (la tarea queda bloqueada para que decidas), «tiempo» (cuenta como intento fallido) o
        «salida» (cierre del harness: la tarea vuelve a la cola tal cual)."""
        with self.lock:
            if not slot.tarea:
                return
            slot.parada = (tipo, motivo)
            if slot.proc and slot.proc.poll() is None:
                with open(self._ruta_detener(slot), "w", encoding="utf-8") as f:
                    f.write(motivo)
                slot.fase, slot.detalle = "deteniendo", motivo
            if slot.verif and slot.verif.poll() is None:
                if isinstance(slot.verif, Seguimiento):  # de antes de un reinicio: se le pide por archivo
                    with open(os.path.join(self.estado_dir, f"verificacion-{slot.verif_nombre}.detener"), "w",
                              encoding="utf-8") as f:
                        f.write(motivo)
                else:
                    ui.matar_arbol(slot.verif)
            self._guardar_slot(slot)

    def detener_todo(self, motivo="pedido por el usuario", tipo="usuario"):
        self.pausar(motivo)
        for s in self.slots:
            self.detener(s, motivo, tipo)

    def ocupados(self):
        return [s for s in self.slots + self.externos if s.ocupado]

    # ------------------------------------------------------------------------------------------- bucle
    def iniciar(self, cada=0.3):
        self._hilo = threading.Thread(target=self._bucle, args=(cada,), daemon=True)
        self._hilo.start()
        return self._hilo

    def parar(self, esperar=False):
        """Detiene el bucle del supervisor (no a los ejecutores). Con esperar, hasta que termine su vuelta en curso:
        así un reinicio en caliente no corta un lanzamiento a la mitad."""
        self._parar.set()
        if esperar and self._hilo and self._hilo is not threading.current_thread():
            self._hilo.join(timeout=60)

    def _bucle(self, cada):
        self._ev("supervisor", f"Supervisor en marcha con {len(self.slots)} ejecutor(es): "
                               + ", ".join(f"{s.nombre} ({s.cli})" for s in self.slots))
        while not self._parar.is_set() and not self.terminado:
            try:
                self.paso()
            except Exception as e:  # el supervisor no se cae por un error de una tarea
                self._ev("error", f"Error del supervisor: {type(e).__name__}: {e}")
            self._parar.wait(cada)

    def paso(self):
        """Una vuelta: revisa lo que corre y reparte lo pendiente. Se puede llamar a mano (pruebas)."""
        with self.lock:
            self._importar_entrada()
            self._atender_pedidos()
            self._auditar()
            self._sincronizar()
            revisar_remotos = self._revisado_en != self._ult_sync  # solo tras sincronizar (no en cada vuelta)
            self._revisado_en = self._ult_sync
            for s in self.slots + self.externos:
                if s.fase == "remoto":
                    if revisar_remotos:
                        self._revisar_remoto(s)
                elif s.fase in ("trabajando", "deteniendo"):
                    self._vigilar_turno(s)
                elif s.fase == "verificando":
                    self._vigilar_verificacion(s)
            self._revisar_topes_del_dia()
            self._tareas_de_ejecutores_sin_cuota()
            if not self.pausado and not self.tope_dia_alcanzado():
                for s in self.slots:
                    if not s.ocupado and not self.db.sin_cuota(s.nombre):
                        t = self.db.siguiente(s.nombre, s.cli, self._archivos_externos)
                        if t and self.tope_tarea and self.consumo_tarea(t["id"]) >= self.tope_tarea:
                            gasto = self.consumo_tarea(t["id"])
                            self.db.actualizar(t["id"], estado="bloqueada",
                                               nota=f"tope de tokens por tarea ({gasto:,} de {self.tope_tarea:,})"
                                               .replace(",", " "))
                            self._ev("limite", f"{t['id']}: llegó al tope de tokens por tarea; pasa a «Para ti»",
                                     t["id"])
                        elif t and t["tipo"] == "comando" and self._desde_cache(s, t):
                            pass  # mismo comando sobre el mismo árbol: el resultado guardado basta
                        elif t:
                            self._lanzar(s, t)
            if self.detener_si_vacio and not self.ocupados() and not self.esperar_tareas:
                pendientes = self.db.tareas("pendiente")
                if not pendientes and self.rol == "satelite":
                    self._reportar_satelite()  # lo último que terminó, antes de detenerse
                if not pendientes:
                    self._auditar()  # la última tarea pudo cerrarse en esta misma vuelta
                    self.terminado = True
                    self.motivo_fin = "No queda trabajo: cola vacía y ningún ejecutor ocupado."
                    self._ev("supervisor", self.motivo_fin)
                elif self.pausado or self.tope_dia_alcanzado():
                    # Queda trabajo pero no se puede lanzar: el supervisor se detiene con el motivo (la interfaz lo
                    # muestra y «p» lo reanuda; «correr» termina y avisa).
                    self._auditar()
                    self.terminado = True
                    self.motivo_fin = (f"En pausa ({self.db.meta('pausa_motivo') or 'sin motivo'}): "
                                       f"{len(pendientes)} tarea(s) esperan" if self.pausado else
                                       f"Tope diario alcanzado: {len(pendientes)} tarea(s) esperan a mañana")
                    self._ev("supervisor", self.motivo_fin)

    # ------------------------------------------------------------------------------------------- lanzar
    def _git(self, cwd, *args, check=True):
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
        if check and r.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)}: {(r.stderr or r.stdout).strip()[:300]}")
        return r

    def _preparar_worktree(self, s, tarea, reintento):
        wt = os.path.join(self.wt_dir, slug(s.nombre))
        if not os.path.isdir(os.path.join(wt, ".git")) and not os.path.isfile(os.path.join(wt, ".git")):
            os.makedirs(self.wt_dir, exist_ok=True)
            self._git(self.repo, "worktree", "prune", check=False)
            self._git(self.repo, "worktree", "add", "-f", "--detach", wt, self.rama_base)
        rama = f"tarea/{tarea['id']}"
        actual = self._git(wt, "rev-parse", "--abbrev-ref", "HEAD", check=False).stdout.strip()
        if reintento and actual == rama:
            return wt, rama  # reintento en el mismo worktree: se conserva lo que dejó el intento anterior
        # tarea nueva, o una que llega de otro ejecutor (emergencia): worktree limpio y la rama de la tarea
        self._git(wt, "reset", "-q", "--hard")
        self._git(wt, "clean", "-qfd")
        existe = self._git(wt, "rev-parse", "--verify", "-q", f"refs/heads/{rama}", check=False).returncode == 0
        desde = self.rama_base
        pub = publicar.config_publicar(self.cfg)
        remota = f"{pub['remoto']}/{pub['rama']}"
        if self.rol == "satelite":
            pub, remota = dict(pub, activo=True), f"{self.remoto}/{self.rama_base}"
        if pub["activo"] and self._git(wt, "rev-parse", "--verify", "-q", f"refs/remotes/{remota}",
                                       check=False).returncode == 0:
            desde = remota  # con publicación activa, lo último publicado (el checkout del usuario no se toca)
        ramas_dep = [d["rama"] for d in (self.db.tarea(x) for x in tarea.get("depende") or [])
                     if d and d.get("rama") and d["estado"] in ("por_revisar", "aceptada") and d["tipo"] == "ia"]
        if len(ramas_dep) == 1:  # depende de una tarea de IA: parte de su rama, con sus cambios
            self._soltar_rama(ramas_dep[0], wt)
            desde = ramas_dep[0]
        if reintento and existe:
            self._soltar_rama(rama, wt)
            self._git(wt, "checkout", "-q", rama)
        else:
            self._git(wt, "checkout", "-q", "-B", rama, desde)
        return wt, rama

    def _soltar_rama(self, rama, wt_nuevo):
        """Si la rama de la tarea sigue abierta en otro worktree (la tuvo otro ejecutor), lo que quedó sin guardar va a
        un commit provisional y ese worktree la suelta, para que el nuevo la abra con todo el avance."""
        lista = self._git(self.repo, "worktree", "list", "--porcelain", check=False).stdout
        actual = None
        for linea in lista.splitlines():
            if linea.startswith("worktree "):
                actual = linea[len("worktree "):].strip()
            elif linea.strip() == f"branch refs/heads/{rama}" and actual:
                if os.path.normcase(os.path.abspath(actual)) == os.path.normcase(os.path.abspath(wt_nuevo)):
                    continue
                self._git(actual, "add", "-A", check=False)
                self._git(actual, *self._identidad(actual), "commit", "-q", "-m",
                          f"WIP {rama.split('/')[-1]}: avance que quedó en {os.path.basename(actual)}", check=False)
                self._git(actual, "checkout", "-q", "--detach", check=False)

    def _componer_prompt(self, s, tarea, n):
        if tarea["tipo"] == "comando":  # el mecánico no lee instrucciones: recibe los pasos
            return json.dumps({"tarea": tarea["id"], "pasos": tarea["pasos"], "timeout_s": self.max_seg},
                              ensure_ascii=False)
        partes = [f"TAREA: {tarea['id']}", f"# {tarea['titulo']}"]
        for dep in tarea.get("depende") or []:  # lo que ya corrió el mecánico, resumido: la IA no repite comandos
            d = self.db.tarea(dep) or {"titulo": "?", "estado": "?"}
            r = self.db.resultado(dep)
            partes.append(f"Resultado de {dep} ({d['titulo']}), ya ejecutado por el harness; no lo repitas:\n{r}"
                          if r else f"{dep} ({d['titulo']}) terminó: {d['estado'].replace('_', ' ')}"
                          + (f", rama {d.get('rama')}" if d.get("rama") else ""))
        if tarea.get("descripcion"):
            partes.append(tarea["descripcion"].strip())
        if tarea.get("archivos"):
            partes.append("Archivos de esta tarea (no toques otros): " + ", ".join(tarea["archivos"]))
        if n > 1:
            previos = self.db.intentos(tarea["id"])
            ult = previos[-1] if previos else {}
            traspaso = [f"Traspaso del intento {n - 1} (contexto nuevo; esto es lo único que se conserva):",
                        f"- Resultado: {ult.get('estado', '?')}"]
            if ult.get("verificacion"):
                traspaso.append("- Verificación:\n" + recortar_texto(ult["verificacion"]))
            if tarea.get("nota"):
                traspaso.append("- Nota: " + recortar_texto(tarea["nota"], 300))
            traspaso.append("- Los cambios de los intentos anteriores están en tu worktree (en archivos o en commits "
                            "provisionales de la rama): revísalos antes de seguir.")
            partes.append("\n".join(traspaso))
        texto = "\n\n".join(self._instrucciones() + partes)
        conf = (self.cfg.get("ejecutores") or {}).get(s.cli, {})
        estilo = ui.texto_estilo(self.cfg, conf) if s.cli != "falso" else ""
        return f"{estilo}\n\n{texto}".strip() if estilo else texto

    def _instrucciones(self):
        """Lo que va antes de cada tarea: la base del harness (config/instrucciones/base.md, igual para todos los
        proyectos, con las lecciones que aprobaste) y lo propio del proyecto (<datos>/instrucciones.md, si existe).
        Se leen en cada lanzamiento: un cambio rige desde la próxima tarea."""
        out = []
        for ruta in (rutas.archivo("config", "instrucciones", "base.md"), os.path.join(self.datos, "instrucciones.md")):
            texto = self._leer(ruta).strip()
            if texto.endswith("## Lecciones aprobadas"):  # sin lecciones todavía: el título solo no aporta
                texto = texto[: -len("## Lecciones aprobadas")].strip()
            if texto:
                out.append(texto)
        return out or [INSTRUCCION_ENTREGA]

    def _anotar_leccion(self, s, entrega):
        """La LECCIÓN que propuso el ejecutor va a <datos>/LECCIONES.md; el usuario decide si pasa a la base."""
        texto = (entrega.get("leccion") or "").strip()
        if not texto or texto.lower().strip(" .«»\"") in NADA:
            return
        anotar_leccion(self.datos, texto, s.tarea["id"], s.nombre)
        self._ev("leccion", f"{s.tarea['id']}: {s.nombre} propone una lección (flujo.cmd lecciones)", s.tarea["id"],
                 s.nombre)

    def _archivar_prompt(self, s, tarea, n, texto):
        """Prompts/prompts-<fecha>-<tarea>[-<n>].md en el repo del proyecto: lo que se envió, tal cual."""
        carpeta = os.path.join(self.repo, "Prompts")
        os.makedirs(carpeta, exist_ok=True)
        fecha = datetime.date.today().isoformat()
        ruta = os.path.join(carpeta, f"prompts-{fecha}-{tarea['id']}" + (f"-{n}" if n > 1 else "") + ".md")
        modelo, esfuerzo = tarea.get("modelo") or s.modelo, tarea.get("esfuerzo") or s.esfuerzo
        por = (f"asignada por el orquestador a {tarea['ejecutor']}" if tarea.get("ejecutor") == s.nombre
               else "primer ejecutor libre")
        cab = (f"# Prompt {tarea['id']}" + (f" (intento {n})" if n > 1 else "") + f": {tarea['titulo']}\n\n"
               f"- Ejecutor: {s.nombre} ({s.cli}) · {por}\n- Modelo: {modelo or 'el de config.json'}\n"
               f"- Esfuerzo: {esfuerzo or 'el de config.json'}\n- Enviado por: supervisor del harness\n\n")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(cab + "```text\n" + texto + "\n```\n")
        return ruta, hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]

    def _ruta_detener(self, s):
        return os.path.join(self.estado_dir, f"{s.prefijo}-{s.tarea['id']}.detener")

    # ------------------------------------------------------------------------------------------- satélites
    def _canal(self):
        if self._canal_obj is None:
            self._canal_obj = sat.Canal(self.repo, self.wt_dir, self.mi_nombre, self.remoto,
                                        publicar.identidad(self.repo))
            self._canal_obj.preparar()
            if self.rol == "principal":
                self._canal_obj.escribir("principal.json", {"principal": True, "proyecto": self.cfg.get("proyecto", "")})
            else:
                self._canal_obj.escribir("satelite.json", {"nombre": self.mi_nombre, "clis": [x.cli for x in self.slots],
                                                           "version": ui.VERSION})
            self._canal_obj.subir("coordinación: presentación")
        return self._canal_obj

    def _sincronizar(self, forzar=False):
        """Cada «coordinacion.intervalo_s» (120 por omisión): ¿cambió algo en GitHub? (ls-remote, sin bajar nada).
        Solo si cambió, trae las ramas de coordinación y actúa. Sin satélites ni rol satélite, no hace nada."""
        if self.rol != "satelite" and not satelites_de(self.cfg):
            return
        if not forzar and time.time() - self._ult_sync < self.intervalo:
            return
        self._ult_sync = time.time()
        canal = self._canal()
        if canal.hay_cambios() or forzar:
            canal.traer()
            if self.rol == "satelite":
                self._git(self.repo, "fetch", "-q", self.remoto, self.rama_base, check=False)
                self._tomar_tareas_satelite()
            else:
                self._recibir_externos()
        if self.rol == "satelite":
            self._reportar_satelite()
        if (self.cfg.get("harness") or {}).get("auto", True):
            estado, texto = sat.actualizar_harness(rutas.RAIZ, (self.cfg.get("harness") or {}).get("remoto", "origin"))
            if estado == "actualizado":
                self._ev("actualizacion", f"Código del harness al día con su repositorio ({texto}); se aplica en "
                                          "caliente tras la autoprueba")
            elif estado == "no" and self.db.meta("aviso_harness") != texto:
                self.db.poner_meta("aviso_harness", texto)
                self._ev("bloqueo", f"El harness no se actualizó solo: {texto}")

    def _texto_para_satelite(self, tarea, n):
        """Lo que viaja al satélite: la tarea, los resultados de sus dependencias y el traspaso. Las instrucciones
        base las pone el satélite (las suyas), igual que su modelo."""
        partes = [tarea.get("descripcion") or ""]
        for dep in tarea.get("depende") or []:
            r = self.db.resultado(dep)
            if r:
                partes.append(f"Resultado de {dep}, ya ejecutado por el harness; no lo repitas:\n{r}")
        if n > 1 and tarea.get("nota"):
            partes.append("Traspaso del intento anterior: " + recortar_texto(tarea["nota"], 600))
        return "\n\n".join(x for x in partes if x)

    def _lanzar_remoto(self, s, tarea):
        n = (tarea.get("intentos") or 0) + 1
        texto = self._texto_para_satelite(tarea, n)
        prompt, h = self._archivar_prompt(s, tarea, n, texto)  # la regla de registros vale también aquí
        md = (f"# {tarea['titulo']}\n" + (f"- Archivos: {' '.join(tarea['archivos'])}\n" if tarea.get("archivos") else "")
              + (f"- Modelo: {tarea['modelo']}\n" if tarea.get("modelo") else "") + f"- Intento: {n}\n"
              + f"```text\n{texto}\n```\n")
        canal = self._canal()
        canal.escribir(f"tareas/{sat.slug(s.nombre)}/{tarea['id']}.md", md)
        ok, out = canal.subir(f"{tarea['id']} → {s.nombre} (intento {n})")
        if not ok:
            self._ev("error", f"{tarea['id']}: no se pudo enviar a {s.nombre} ({out[-160:]}); se reintenta", tarea["id"])
            return
        s.intento = self.db.nuevo_intento(tarea["id"], s.nombre, "satelite", tarea.get("modelo") or "", "", "", prompt, h)
        self.db.actualizar(tarea["id"], estado="corriendo", asignada=s.nombre, rama=f"tarea/{tarea['id']}")
        s.tarea, s.inicio, s.log, s.worktree = self.db.tarea(tarea["id"]), time.time(), "", ""
        s.fase, s.detalle, s.parada = "remoto", f"{tarea['id']} · enviada a {s.nombre}", None
        self._guardar_slot(s)
        self._ult_sync = 0  # que la próxima vuelta revise GitHub
        self._ev("lanzado", f"{tarea['id']} enviada a {s.nombre} por GitHub (intento {n}): {tarea['titulo']}",
                 tarea["id"], s.nombre)

    def _revisar_remoto(self, s):
        """¿Llegó el resultado del satélite? (de lo ya traído en la última sincronización)."""
        tid, canal = s.tarea["id"], self._canal()
        est = canal.leer_json(s.nombre, f"estado/{tid}.json") or {}
        if est.get("estado") == "tomada" and "tomada" not in s.detalle:
            s.detalle = f"{tid} · tomada por {s.nombre}"
            self._ev("remoto", f"{tid}: {s.nombre} la tomó", tid, s.nombre)
        res = canal.leer_json(s.nombre, f"resultados/{tid}.json")
        if not res or res.get("intento", 0) < (s.tarea.get("intentos") or 1):
            if time.time() - s.inicio > self.max_seg * 2:  # plazo medido con el reloj del principal
                self.db.cerrar_intento(s.intento, "SIN_RESPUESTA")
                self.db.actualizar(tid, estado="bloqueada", asignada=None,
                                   nota=f"sin respuesta de {s.nombre} en {self.max_seg * 2 / 60:.0f} min")
                self._ev("bloqueo", f"{tid}: {s.nombre} no respondió a tiempo; pasa a «Para ti» (se puede reasignar)",
                         tid, s.nombre)
                self._liberar(s)
            return
        self._recibir_resultado(s, res)

    def _recibir_resultado(self, s, res):
        """El resultado de un satélite (asignado o propio): se registra y, si quedó por revisar, se verifica aquí."""
        tid = s.tarea["id"]
        self.db.cerrar_intento(s.intento, res.get("status") or "SUCCESS", res.get("uso"), res.get("duracion_s"),
                               res.get("cambios"))
        if res.get("entrega"):
            self.db.poner_entrega(s.intento, res["entrega"])
        if res.get("estado") != "por_revisar":
            self.db.actualizar(tid, estado="bloqueada", asignada=None, nota=f"de {s.nombre}: {res.get('nota', '')}"[:300])
            self._ev("bloqueo", f"{tid}: {s.nombre} no pudo terminarla; pasa a «Para ti»", tid, s.nombre)
            self._liberar(s)
            return
        # Verificación cruzada: la rama del satélite se prueba de nuevo aquí antes de quedar por revisar.
        rama_rem, local = res["rama"], f"tarea/{tid}"
        cod = self._git(self.repo, "fetch", "-q", self.remoto, f"+refs/heads/{rama_rem}:refs/remotes/{self.remoto}/{rama_rem}",
                        check=False).returncode
        if cod:
            return  # se reintenta en la próxima sincronización
        wt = os.path.join(self.wt_dir, "verif-" + sat.slug(s.nombre))
        if not os.path.exists(os.path.join(wt, ".git")):
            self._git(self.repo, "worktree", "prune", check=False)
            self._git(self.repo, "worktree", "add", "-f", "--detach", wt, f"{self.remoto}/{rama_rem}")
        self._soltar_rama(local, wt)
        self._git(wt, "reset", "-q", "--hard", check=False)
        self._git(wt, "checkout", "-q", "-B", local, f"{self.remoto}/{rama_rem}")
        self.db.poner_meta(f"remota:{tid}", json.dumps({"satelite": s.nombre, "rama": rama_rem, "worktree": wt}))
        s.worktree = wt
        self._ev("remoto", f"{tid}: llegó el resultado de {s.nombre}; se verifica de nuevo aquí", tid, s.nombre)
        self._verificar(s)

    def _recibir_externos(self):
        """Principal: el trabajo propio de cada satélite (ids S-<nombre>-...) que terminó entra como «por revisar»
        después de verificarlo aquí, igual que una tarea asignada. Y lo que anunciaron que están tocando no se asigna."""
        canal, externos = self._canal(), []
        for x in satelites_de(self.cfg):
            for rel in canal.listar(x["nombre"], "propio/"):
                d = canal.leer_json(x["nombre"], rel) or {}
                if d.get("estado") == "en curso":
                    externos.append(d.get("archivos") or [f".satelite/{x['nombre']}"])  # sin archivos: todo
            for rel in canal.listar(x["nombre"], "resultados/"):
                tid = os.path.basename(rel)[:-5]
                if not tid.startswith("S-") or self.db.tarea(tid) or self.db.meta(f"externo:{tid}"):
                    continue
                res = canal.leer_json(x["nombre"], rel) or {}
                self.db.poner_meta(f"externo:{tid}", "1")
                if res.get("estado") != "por_revisar":
                    continue  # lo que el satélite no terminó es asunto suyo
                self.db.agregar(res.get("titulo") or f"Trabajo de {x['nombre']}", res.get("descripcion", ""),
                                res.get("archivos") or [], ejecutor=x["nombre"], max_intentos=1, id=tid)
                self.db.actualizar(tid, estado="corriendo", asignada=x["nombre"], rama=f"tarea/{tid}")
                s = Slot({"nombre": x["nombre"], "cli": "satelite"})
                s.tarea, s.inicio, s.fase = self.db.tarea(tid), time.time(), "remoto"
                s.intento = self.db.nuevo_intento(tid, x["nombre"], "satelite")
                self.externos.append(s)
                self._ev("remoto", f"{tid}: trabajo propio de {x['nombre']} ({res.get('titulo', '')}); se verifica aquí",
                         tid, x["nombre"])
                self._recibir_resultado(s, res)
            v = (canal.leer_json(x["nombre"], "satelite.json") or {}).get("version", "")
            if v and v.split(".")[0] != ui.VERSION.split(".")[0] and not self.db.meta(f"aviso_version:{x['nombre']}"):
                self.db.poner_meta(f"aviso_version:{x['nombre']}", v)
                self._ev("bloqueo", f"{x['nombre']} usa el harness {v} y este es {ui.VERSION}: conviene igualar versiones")
        self._archivos_externos = externos

    def _anunciar_propio(self, tarea, estado):
        """Satélite: avisa al principal qué archivos toca su trabajo propio, para que no le asigne nada encima."""
        canal = self._canal()
        canal.escribir(f"propio/{tarea['id']}.json", {"estado": estado, "titulo": tarea["titulo"],
                                                      "archivos": tarea.get("archivos") or [], "hora": time.time()})
        canal.subir(f"{tarea['id']}: {estado}")

    def _tomar_tareas_satelite(self):
        """Satélite: las tareas que el principal le asignó (tareas/<yo>/) entran a su cola local con el mismo id. Si el
        principal la reenvía (corrección o reintento), se actualiza y vuelve a la cola."""
        canal, yo = self._canal(), sat.slug(self.mi_nombre)
        if not canal.leer_json("principal", "principal.json"):
            return  # sin principal registrado en el repositorio no se toma nada
        autor = (self.cfg.get("coordinacion") or {}).get("principal_autor")
        if autor:
            real = self._git(self.repo, "log", "-1", "--format=%ae", f"{self.remoto}/{sat.PREFIJO}principal",
                             check=False).stdout.strip()
            if real.lower() != autor.lower():
                if self.db.meta("aviso_autor") != real:
                    self.db.poner_meta("aviso_autor", real)
                    self._ev("bloqueo", f"Las tareas del principal las firmó «{real}», no «{autor}»: no se toman")
                return
        for rel in canal.listar("principal", f"tareas/{yo}/"):
            tid = os.path.basename(rel)[:-3]
            md = canal.leer("principal", rel) or ""
            huella = hashlib.sha256(md.encode("utf-8")).hexdigest()[:16]
            if self.db.meta(f"importada:{tid}") == huella:
                continue
            try:
                t = leer_tarea_md(md)
            except ValueError as e:
                self._ev("error", f"{tid}: tarea del principal ilegible ({e})", tid)
                continue
            t["ejecutor"] = None  # aquí la hace cualquiera de mis ejecutores
            previa = self.db.tarea(tid)
            if previa is None:
                encolar(self.db, self.cfg, t, self.max_intentos, id=tid)
            elif previa["estado"] not in dbmod.ACTIVOS:
                self.db.actualizar(tid, descripcion=t["descripcion"], estado="pendiente",
                                   max_intentos=(previa.get("intentos") or 0) + self.max_intentos)
            self.db.poner_meta(f"importada:{tid}", huella)
            n = re.search(r"^- Intento:\s*(\d+)", md, re.M)
            self.db.poner_meta(f"intento_principal:{tid}", n.group(1) if n else "1")
            self.db.borrar_meta(f"reportada:{tid}")
            canal.escribir(f"estado/{tid}.json", {"estado": "tomada", "hora": time.time()})
            self._ev("remoto", f"{tid}: llegó del principal y entra a la cola", tid)
        # limpieza: lo que el principal ya cerró (su archivo desapareció) se borra de mi rama
        vigentes = {os.path.basename(x)[:-3] for x in canal.listar("principal", f"tareas/{yo}/")}
        for rel in canal.listar(yo, "resultados/") + canal.listar(yo, "estado/"):
            if os.path.basename(rel)[:-5] not in vigentes:
                canal.borrar(rel)
        canal.subir(f"coordinación de {self.mi_nombre}")

    def _reportar_satelite(self):
        """Satélite: lo que terminó (por revisar o bloqueado) sube a GitHub: su rama con los registros y el resultado."""
        canal, cambios = self._canal(), False
        for t in self.db.tareas("por_revisar", "bloqueada", "fallida"):
            propia = t["id"].startswith(self.db.meta("prefijo_id") or "\0")
            if (not self.db.meta(f"importada:{t['id']}") and not propia) \
                    or self.db.meta(f"reportada:{t['id']}") == repr(t["actualizada"]):
                continue
            if propia:
                canal.borrar(f"propio/{t['id']}.json")  # ya no está «en curso»
            its = self.db.intentos(t["id"])
            ult = its[-1] if its else {}
            totales = [i["total"] for i in its if i["total"] is not None]
            uso = {"total_tokens": sum(totales),
                   "input_tokens": sum(i["entrada"] or 0 for i in its), "output_tokens": sum(i["salida"] or 0 for i in its),
                   "thinking_tokens": sum(i["razonamiento"] or 0 for i in its),
                   "cache_read_tokens": sum(i["cache"] or 0 for i in its)} if totales else {}
            res = {"estado": t["estado"] if t["estado"] == "por_revisar" else "bloqueada", "nota": t.get("nota") or "",
                   "intento": int(self.db.meta(f"intento_principal:{t['id']}") or 1), "uso": uso,
                   "duracion_s": sum(i["duracion_s"] or 0 for i in its), "cambios": ult.get("cambios") or {},
                   "entrega": ult.get("entrega") or {}, "verificacion": ult.get("verificacion") or "",
                   "status": ult.get("estado") or "", "hora": time.time(), "titulo": t["titulo"],
                   "descripcion": t.get("descripcion") or "", "archivos": t.get("archivos") or []}
            if t["estado"] == "por_revisar":
                rama_rem = sat.rama_trabajo(t["id"], self.mi_nombre)
                ok, sha = sat.subir_rama_con_registros(self.repo, self.wt_dir, t["rama"], rama_rem, t["id"],
                                                        self.remoto, publicar.identidad(self.repo),
                                                        sufijo=sat.slug(self.mi_nombre))
                if not ok:
                    self._ev("error", f"{t['id']}: no se pudo subir la rama ({sha}); se reintenta", t["id"])
                    continue
                res.update(rama=rama_rem, commit=sha)
            canal.escribir(f"resultados/{t['id']}.json", res)
            canal.escribir(f"estado/{t['id']}.json", {"estado": "terminada", "hora": time.time()})
            self.db.poner_meta(f"reportada:{t['id']}", repr(t["actualizada"]))
            self._ev("remoto", f"{t['id']}: resultado subido para el principal ({res['estado']})", t["id"])
            cambios = True
        if cambios:
            canal.subir(f"resultados de {self.mi_nombre}")

    def _lanzar(self, s, tarea):
        if s.cli == "satelite":
            self._lanzar_remoto(s, tarea)
            return
        if self.rol == "satelite" and tarea["id"].startswith(self.db.meta("prefijo_id") or "\0") \
                and not (tarea.get("intentos") or 0):
            self._anunciar_propio(tarea, "en curso")
        n = (tarea.get("intentos") or 0) + 1
        try:
            wt, rama = self._preparar_worktree(s, tarea, reintento=n > 1)
        except Exception as e:
            self.db.actualizar(tarea["id"], estado="bloqueada", nota=f"No se pudo preparar el worktree: {e}")
            self._ev("bloqueo", f"{tarea['id']}: no se pudo preparar el worktree ({e})", tarea["id"], s.nombre)
            return
        texto = self._componer_prompt(s, tarea, n)
        prompt, h = self._archivar_prompt(s, tarea, n, texto)
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        log = os.path.join(self.logs_dir, f"{s.prefijo}-{tarea['id']}-{n}-{stamp}.jsonl")
        for viejo in (os.path.join(self.estado_dir, f"{s.prefijo}-{tarea['id']}.json"),):
            if os.path.exists(viejo):
                os.remove(viejo)
        cmd = rutas.comando("ejecutor", "--cli", s.cli, "--repo", wt, "--bloque", tarea["id"], "--prompt", prompt,
                            "--log", log, "--sin-estilo")
        modelo, esfuerzo = tarea.get("modelo") or s.modelo, tarea.get("esfuerzo") or s.esfuerzo
        if modelo:
            cmd += ["--model", modelo]
        if esfuerzo:
            cmd += ["--effort", esfuerzo]
        env = rutas.entorno(FLUJO_DATOS=self.datos, PYTHONIOENCODING="utf-8", COLUMNS="120", FLUJO_EJECUTOR=s.nombre)
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        s.intento = self.db.nuevo_intento(tarea["id"], s.nombre, s.cli, modelo, esfuerzo, log, prompt, h)
        self.db.actualizar(tarea["id"], estado="corriendo", asignada=s.nombre, rama=rama)
        s.proc = subprocess.Popen(cmd, cwd=self.datos, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=flags)
        s.tarea, s.log, s.inicio, s.worktree = self.db.tarea(tarea["id"]), log, time.time(), wt
        s.fase, s.detalle, s.parada = "trabajando", f"{tarea['id']} · intento {n}", None
        self._guardar_slot(s)
        self._ev("lanzado", f"{s.nombre} toma {tarea['id']} (intento {n}/{self.max_intentos}): {tarea['titulo']}",
                 tarea["id"], s.nombre)

    # ------------------------------------------------------------------------------------------- vigilar
    def _vigilar_turno(self, s):
        if s.proc.poll() is None:
            if self.tope_tarea and s.fase != "deteniendo":
                vivo = self._json(os.path.join(self.estado_dir, f"{s.prefijo}-{s.tarea['id']}.vivo.json"))
                gasto = self.consumo_tarea(s.tarea["id"]) + (vivo.get("tokens") or 0)
                if vivo.get("tokens") and gasto >= self.tope_tarea:
                    motivo = f"tope de tokens por tarea ({gasto:,} de {self.tope_tarea:,})".replace(",", " ")
                    self.detener(s, motivo, "tope")
                    self._ev("limite", f"{s.nombre}: {s.tarea['id']} llegó al {motivo}; se detiene", s.tarea["id"],
                             s.nombre)
                    return
            if time.time() - s.inicio > self.max_seg and s.fase != "deteniendo":
                self.detener(s, f"tiempo máximo de {self.max_seg / 60:.0f} min", "tiempo")
                self._ev("limite", f"{s.nombre}: {s.tarea['id']} superó el tiempo máximo; se detiene", s.tarea["id"],
                         s.nombre)
            return
        est = self._leer_estado(s)
        status = est.get("status") or f"SALIDA_{s.proc.returncode}"
        self.db.cerrar_intento(s.intento, status, est.get("uso"), est.get("duracion_s"), est.get("cambios"),
                               negados=est.get("negados"))
        tid = s.tarea["id"]
        if s.tarea.get("tipo") == "comando" and not s.parada:
            self._fin_mecanico(s, est, status)
            return
        entrega = entrega_de(self._leer(est.get("respuesta"))) or entrega_del_registro(s.log)
        if entrega:
            self.db.poner_entrega(s.intento, entrega)
            self._anotar_leccion(s, entrega)
        if s.parada:
            tipo, motivo = s.parada
            if tipo == "tiempo":
                self._fallo(s, f"detenido por {motivo}")
                return
            if tipo == "reasignar":
                self._pasar_a(s, s.reasignar_a, motivo)
                return
            if tipo == "tope":
                self.db.actualizar(tid, estado="bloqueada", asignada=None, nota=motivo)
                self._ev("bloqueo", f"{tid}: {motivo}; pasa a «Para ti»", tid, s.nombre)
                self._sin_avance(False)
                self._liberar(s)
                return
            self.db.actualizar(tid, estado="pendiente" if tipo == "salida" else "bloqueada", asignada=None,
                               nota=f"detenido: {motivo}")
            self._ev("detenido", f"{s.nombre}: {tid} detenido ({motivo})"
                     + ("; vuelve a la cola" if tipo == "salida" else "; queda para que decidas"), tid, s.nombre)
            self._liberar(s)
            return
        if es_sin_cuota(status, " ".join(str(x) for x in (est.get("error"), self._leer(est.get("respuesta"))) if x)):
            self._emergencia_cuota(s, status)
            return
        if status != "SUCCESS":
            detalle = (self._leer(est.get("respuesta")).strip().splitlines() or [""])[-1]
            self._fallo(s, f"el ejecutor terminó con {status}"
                        + (f" ({detalle[:160]})" if status == "DETENIDO" and detalle else ""))
            return
        if not est.get("cambios"):
            self._fallo(s, "el ejecutor no cambió ningún archivo")
            return
        self._verificar(s)

    def _verificar(self, s):
        conf = ui.verificacion(self.cfg)
        if not conf.get("pruebas"):
            self.db.poner_verificacion(s.intento, "SIN PRUEBAS: el proyecto no define verificacion.pruebas")
            self.db.actualizar(s.tarea["id"], estado="bloqueada", asignada=None)
            self._ev("bloqueo", f"{s.tarea['id']}: el proyecto no define pruebas; no se acepta sin verificar",
                     s.tarea["id"], s.nombre)
            self._liberar(s)
            return
        nombre = f"{s.tarea['id']}-{s.tarea.get('intentos') or 1}".lower()
        cmd = rutas.comando("verificar", nombre, "--repo", s.worktree)
        env = rutas.entorno(FLUJO_DATOS=self.datos, PYTHONIOENCODING="utf-8")
        s.verif = subprocess.Popen(cmd, cwd=self.datos, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        s.verif_nombre = nombre
        s.fase, s.detalle = "verificando", f"{s.tarea['id']} · pruebas del proyecto"
        self._guardar_slot(s)
        self.db.actualizar(s.tarea["id"], estado="verificando")
        self._ev("verificando", f"{s.tarea['id']}: verificando en el worktree de {s.nombre}", s.tarea["id"], s.nombre)

    def _vigilar_verificacion(self, s):
        if s.verif.poll() is None:
            return
        if s.parada and s.parada[0] == "reasignar":
            self.db.poner_verificacion(s.intento, f"verificación detenida: reasignada ({s.parada[1]})")
            self._pasar_a(s, s.reasignar_a, s.parada[1])
            return
        if s.parada:
            tipo, motivo = s.parada
            self.db.poner_verificacion(s.intento, f"verificación detenida: {motivo}")
            self.db.actualizar(s.tarea["id"], estado="pendiente" if tipo == "salida" else "bloqueada", asignada=None)
            self._ev("detenido", f"{s.tarea['id']}: verificación detenida ({motivo})", s.tarea["id"], s.nombre)
            self._liberar(s)
            return
        est = self._json(os.path.join(self.estado_dir, f"verificacion-{s.verif_nombre}.json"))
        resumen = self._resumen_verificacion(est, s.verif.returncode)
        self.db.poner_verificacion(s.intento, resumen)
        if s.verif.returncode == 0 and est.get("ok", True):
            tid = s.tarea["id"]
            self._git(s.worktree, "add", "-A")
            nada = not self._git(s.worktree, "status", "--porcelain", check=False).stdout.strip()
            r = subprocess.CompletedProcess([], 0, "", "") if nada else self._git(
                s.worktree, *self._identidad(s.worktree), "commit", "-q", "-m",
                          f"{tid}: {s.tarea['titulo']}\n\nHecho por {s.nombre} ({s.cli}) con el harness; "
                          f"verificado: {resumen.splitlines()[0] if resumen else 'ok'}", check=False)
            if r.returncode != 0:
                self._fallo(s, "no se pudo hacer commit en el worktree: " + (r.stderr or r.stdout).strip()[:200])
                return
            self.db.actualizar(tid, estado="por_revisar", asignada=None)
            self._sin_avance(True)
            self._ev("verificado", f"{tid}: pruebas en verde; queda en la rama {s.tarea.get('rama')} para revisión",
                     tid, s.nombre)
            self._liberar(s)
        else:
            self._fallo(s, "las pruebas del proyecto fallaron")

    # ------------------------------------------------------------------------------------------- entrada y cuota
    def _importar_entrada(self):
        """Tareas que escribió el orquestador en entrada/*.md: se encolan ya asignadas y el archivo se archiva."""
        for ruta in sorted(glob.glob(os.path.join(self.entrada, "*.md")), key=os.path.getmtime):
            nombre = os.path.basename(ruta)
            try:
                with open(ruta, encoding="utf-8") as f:
                    t = leer_tarea_md(f.read())
                t["ejecutor"] = resolver_ejecutor(self.cfg, t.get("ejecutor"))
                tid = encolar(self.db, self.cfg, t, self.max_intentos)
                destino = os.path.join(self.entrada, "procesadas", f"{tid}-{nombre}")
            except (OSError, ValueError) as e:
                destino = os.path.join(self.entrada, "rechazadas", nombre)
                os.makedirs(os.path.dirname(destino), exist_ok=True)
                with open(destino + ".error.txt", "w", encoding="utf-8") as f:
                    f.write(str(e) + "\n")
                self._ev("bloqueo", f"entrada/{nombre} rechazada: {e}")
            os.makedirs(os.path.dirname(destino), exist_ok=True)
            try:
                os.replace(ruta, destino)
            except OSError:
                pass  # se está escribiendo todavía: se intenta en la siguiente vuelta

    def _elegir_respaldo(self, s):
        """Otro ejecutor con cuota: primero los de «respaldo» de config.json, después cualquiera (libre primero)."""
        orden = [n for n in self.respaldo.get(s.nombre, []) if n != s.nombre]
        candidatos = [x for x in self.slots if x is not s and not self.db.sin_cuota(x.nombre)
                      and (x.cli == "mecanico") == (s.cli == "mecanico")]  # IA con IA; el mecánico no toma tareas de IA
        por_nombre = {x.nombre: x for x in candidatos}
        for n in orden:
            if n in por_nombre:
                return por_nombre[n]
        candidatos.sort(key=lambda x: x.ocupado)
        return candidatos[0] if candidatos else None

    def _emergencia_cuota(self, s, status):
        t = self.db.tarea(s.tarea["id"])
        hasta = time.time() + self.espera_cuota
        self.db.poner_sin_cuota(s.nombre, hasta)
        self._guardar_avance(s, "antes de quedarse sin cuota")
        nuevo = self._elegir_respaldo(s)
        aviso = (f"{s.nombre} se quedó sin cuota ({status}) a mitad de {t['id']}; queda fuera hasta "
                 f"{time.strftime('%H:%M', time.localtime(hasta))}")
        if nuevo:
            self.db.actualizar(t["id"], estado="pendiente", ejecutor=nuevo.nombre, asignada=None,
                               max_intentos=(t.get("max_intentos") or self.max_intentos) + 1,  # no cuenta como fallo
                               nota=f"{s.nombre} se quedó sin cuota a mitad de la tarea; su avance está en la rama "
                                    f"{t.get('rama')} (commit provisional)")
            self._ev("emergencia", f"{aviso}. La tarea pasa a {nuevo.nombre} con su avance.", t["id"], s.nombre)
        else:
            self.db.actualizar(t["id"], estado="bloqueada", asignada=None,
                               nota="sin cuota en todos los ejecutores; el avance está en la rama de la tarea")
            self._ev("bloqueo", f"{aviso}. No hay otro ejecutor con cuota: pasa a «Para ti».", t["id"], s.nombre)
        self._liberar(s)

    def _guardar_avance(self, s, por):
        """El avance queda en la rama de la tarea (commit provisional) y la rama se suelta de este worktree, para
        que otro ejecutor la tome desde ahí."""
        self._git(s.worktree, "add", "-A", check=False)
        self._git(s.worktree, *self._identidad(s.worktree), "commit", "-q", "-m",
                  f"WIP {s.tarea['id']}: avance de {s.nombre} {por}", check=False)
        self._git(s.worktree, "checkout", "-q", "--detach", check=False)

    def reasignar(self, tid, ejecutor=None, motivo="emergencia"):
        """Reasignación de emergencia (orquestador o usuario). `ejecutor`: nombre o CLI; None = el que convenga.
        Devuelve un texto corto con lo que pasó. Si la tarea corre, se detiene limpio y su avance pasa al otro."""
        with self.lock:
            t = self.db.tarea(tid)
            if not t:
                raise ValueError(f"no existe la tarea {tid}")
            if t["estado"] in ("por_revisar", "aceptada", "cancelada"):
                raise ValueError(f"{tid} ya está {t['estado'].replace('_', ' ')}: no hay nada que reasignar")
            nombre = resolver_ejecutor(self.cfg, ejecutor) if ejecutor else None
            if nombre and t.get("tipo", "ia") == "ia" and any(x.nombre == nombre and x.cli == "mecanico"
                                                               for x in self.slots):
                raise ValueError("el mecánico no hace tareas de IA: elige un ejecutor de IA")
            s = next((x for x in self.slots if x.tarea and x.tarea["id"] == tid), None)
            if s is None:  # no corre: solo cambia de ejecutor
                destino = nombre  # sin nombre: la toma el primer ejecutor libre
                self.db.actualizar(tid, ejecutor=destino,
                                   **({"estado": "pendiente"} if t["estado"] in ("bloqueada", "fallida") else {}))
                self._ev("emergencia", f"{tid} reasignada a {destino or 'cualquier ejecutor'} ({motivo})", tid)
                return f"{tid} → {destino or 'cualquier ejecutor'}"
            if nombre == s.nombre:
                raise ValueError(f"{tid} ya la tiene {s.nombre}")
            destino = next((x for x in self.slots if x.nombre == nombre), None) if nombre else self._elegir_respaldo(s)
            if destino is None:
                raise ValueError("no hay otro ejecutor disponible")
            s.reasignar_a = destino.nombre
            self.detener(s, motivo, "reasignar")
            self._ev("emergencia", f"{tid}: {s.nombre} se detiene para pasarla a {destino.nombre} ({motivo})", tid,
                     s.nombre)
            return f"{tid}: {s.nombre} → {destino.nombre} (se guarda su avance)"

    def _pasar_a(self, s, nombre, motivo):
        """Cierra la reasignación de una tarea que estaba corriendo: guarda el avance y la deja al otro ejecutor."""
        t = self.db.tarea(s.tarea["id"])
        self._guardar_avance(s, f"antes de reasignarla ({motivo})")
        self.db.actualizar(t["id"], estado="pendiente", ejecutor=nombre, asignada=None,
                           max_intentos=(t.get("max_intentos") or self.max_intentos) + 1,  # no cuenta como fallo
                           nota=f"reasignada de {s.nombre} a {nombre} por emergencia ({motivo}); el avance de "
                                f"{s.nombre} está en la rama {t.get('rama')} (commit provisional)")
        self._ev("emergencia", f"{t['id']} pasa a {nombre} con el avance de {s.nombre}", t["id"], s.nombre)
        self._liberar(s)

    def _atender_pedidos(self):
        """Pedidos que dejó «flujo.cmd asignar» mientras la interfaz o «correr» tienen el supervisor."""
        for p in self.db.metas("pedido_reasignar:"):
            self.db.borrar_meta(p["clave"])
            tid = p["clave"].split(":", 1)[1]
            try:
                d = json.loads(p["valor"] or "{}")
                self.reasignar(tid, d.get("ejecutor"), d.get("motivo") or "pedido del orquestador")
            except (ValueError, RuntimeError) as e:
                self._ev("bloqueo", f"{tid}: no se pudo reasignar ({e})", tid)

    def _auditar(self):
        """Auditoría de cada tarea que se cerró (por revisar, bloqueada, aceptada) y cambió desde la última vez."""
        for t in self.db.tareas("por_revisar", "bloqueada", "aceptada", "fallida"):
            marca = repr(t["actualizada"])
            if self.db.meta(f"auditada:{t['id']}") == marca:
                continue
            self.db.poner_meta(f"auditada:{t['id']}", marca)
            try:
                path = auditoria.escribir(self.db, t, self.repo, self.rama_base)
            except Exception as e:  # una auditoría fallida no detiene el trabajo
                self._ev("error", f"{t['id']}: no se pudo escribir la auditoría ({type(e).__name__}: {e})", t["id"])
                continue
            self._ev("auditoria", f"{t['id']}: auditoría en {os.path.relpath(path, self.repo)}", t["id"])
            dup = auditoria.duplicadas(self.repo, t["id"])
            if len(dup) > 1:
                self._ev("bloqueo", f"{t['id']}: hay {len(dup)} auditorías; debe haber una sola (se edita la que creó "
                                    f"el harness): " + ", ".join(os.path.basename(x) for x in dup), t["id"])

    def _tareas_de_ejecutores_sin_cuota(self):
        """Una tarea pendiente asignada a un ejecutor sin cuota no espera: pasa a otro (misma regla de emergencia)."""
        for t in self.db.tareas("pendiente"):
            if not t["ejecutor"] or not self.db.sin_cuota(t["ejecutor"]):
                continue
            dueño = next((x for x in self.slots if x.nombre == t["ejecutor"]), None)
            nuevo = self._elegir_respaldo(dueño) if dueño else None
            if nuevo:
                self.db.actualizar(t["id"], ejecutor=nuevo.nombre)
                self._ev("emergencia", f"{t['id']}: {t['ejecutor']} está sin cuota; la tarea pasa a {nuevo.nombre}",
                         t["id"])

    def _fallo(self, s, motivo):
        t = self.db.tarea(s.tarea["id"])
        self._sin_avance(False)
        if (t.get("intentos") or 0) < (t.get("max_intentos") or self.max_intentos):
            self.db.actualizar(t["id"], estado="pendiente", asignada=None)
            self._ev("reintento", f"{t['id']}: {motivo}; vuelve a la cola para otro intento", t["id"], s.nombre)
        else:
            ult = (self.db.intentos(t["id"]) or [{}])[-1]
            detalle = (ult.get("verificacion") or "").splitlines()
            nota = motivo + (f" · {detalle[1].lstrip('- ')}" if len(detalle) > 1 else "")
            self.db.actualizar(t["id"], estado="bloqueada", asignada=None, nota=nota)
            self._ev("bloqueo", f"{t['id']}: {motivo} y ya no quedan intentos ({t.get('intentos')}); pasa a «Para ti»",
                     t["id"], s.nombre)
        self._liberar(s)

    def _liberar(self, s):
        try:
            os.remove(self._ruta_detener(s))
        except (OSError, TypeError):
            pass
        s.proc = s.verif = None
        s.tarea, s.intento, s.fase, s.detalle, s.parada, s.reasignar_a = None, None, "libre", "", None, None
        if s in self.externos:
            self.externos.remove(s)
            return
        self._guardar_slot(s)

    # ------------------------------------------------------------------------------------------- auxiliares
    def _identidad(self, wt):
        if self._git(wt, "config", "user.email", check=False).stdout.strip():
            return []
        return ["-c", "user.name=flujo", "-c", "user.email=flujo@localhost"]

    def _resumen_verificacion(self, est, codigo):
        if not est:
            return f"verificación sin estado (código {codigo})"
        lineas = [("OK" if est.get("ok") else "FALLÓ") + (f": {est['error']}" if est.get("error") else "")]
        for p in est.get("pasos") or []:
            lineas.append(f"- {p.get('clave', p.get('paso', '?'))}: código {p.get('codigo', '?')} · "
                          f"{p.get('resumen', '')}".rstrip(" ·"))
        return recortar_texto("\n".join(lineas), 1200)

    def _leer_estado(self, s):
        return self._json(os.path.join(self.estado_dir, f"{s.prefijo}-{s.tarea['id']}.json"))

    @staticmethod
    def _json(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _leer(path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except (OSError, TypeError):
            return ""

    def _ev(self, tipo, texto, tarea=None, ejecutor=None):
        self.db.evento(tipo, texto, tarea, ejecutor)


# ----------------------------------------------------------------------------------------------- lecciones
CABECERA_LECCIONES = ("# Lecciones propuestas por los ejecutores\n\n"
                      "Las anota el harness desde la línea LECCIÓN de cada entrega. Tú decides: "
                      "«flujo.cmd leccion-aprobar <n>» la pasa a las instrucciones base (config/instrucciones/base.md) "
                      "y «flujo.cmd leccion-descartar <n>» la descarta.\n\n")
RE_LECCION = re.compile(r"^- \[( |x|-)\] (\S+) · (\S+) · ([^:]+): (.+)$")


def _lecciones(datos):
    path = os.path.join(datos, "LECCIONES.md")
    try:
        with open(path, encoding="utf-8") as f:
            lineas = f.read().splitlines()
    except OSError:
        lineas = []
    return path, lineas


def anotar_leccion(datos, texto, tarea, ejecutor):
    path, lineas = _lecciones(datos)
    if any(texto in x for x in lineas):
        return  # ya está (otro intento la repitió)
    with open(path, "a", encoding="utf-8") as f:
        if not lineas:
            f.write(CABECERA_LECCIONES)
        f.write(f"- [ ] {datetime.date.today().isoformat()} · {tarea} · {ejecutor}: {texto.replace(chr(10), ' ')}\n")


def listar_lecciones(datos, todas=False):
    """[(n, estado, fecha, tarea, ejecutor, texto)]: n es el número para aprobar o descartar."""
    _, lineas = _lecciones(datos)
    out = []
    for linea in lineas:
        m = RE_LECCION.match(linea)
        if m:
            fila = (len(out) + 1, *m.groups())
            out.append(fila)
    return out if todas else [x for x in out if x[1] == " "]


def decidir_leccion(datos, n, aprobar):
    path, lineas = _lecciones(datos)
    todas = listar_lecciones(datos, todas=True)
    if not 1 <= n <= len(todas) or todas[n - 1][1] != " ":
        raise ValueError(f"no hay una lección pendiente con el número {n} (mira «flujo.cmd lecciones»)")
    _, _, fecha, tarea, ejecutor, texto = todas[n - 1]
    vistas = 0
    for i, linea in enumerate(lineas):
        if RE_LECCION.match(linea):
            vistas += 1
            if vistas == n:
                lineas[i] = linea.replace("- [ ]", "- [x]" if aprobar else "- [-]", 1)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    if aprobar:
        base = rutas.archivo("config", "instrucciones", "base.md")
        with open(base, "a", encoding="utf-8") as f:
            f.write(f"- {texto} _(de {tarea}, {fecha})_\n")
        return f"Lección {n} aprobada: va en las instrucciones base desde la próxima tarea"
    return f"Lección {n} descartada"


# ----------------------------------------------------------------------------------------------- pendientes
def pendientes(base, cfg, datos):
    """Lo único que tiene que mirar el orquestador, en pocas líneas: qué revisar, qué está bloqueado y si hay que
    planear. Así no lee el tablero, los registros ni la cola entera."""
    repo = os.path.abspath(cfg.get("repo") or ".")
    rama_base = (cfg.get("supervisor") or {}).get("rama_base") or cfg.get("rama_principal") or "main"
    out = []
    revisar = base.tareas("por_revisar")
    alimentan = {d for x in base.tareas() for d in (x.get("depende") or [])}
    bloqueadas = [t for t in base.tareas("bloqueada", "fallida")
                  if not (t["tipo"] == "comando" and t["id"] in alimentan)]  # su error es el dato de otra tarea
    if revisar:
        out.append(f"POR REVISAR ({len(revisar)}): lee la auditoría y el diff; luego «flujo.cmd veredicto <tarea> "
                   "acepta|corrige|descarta \"motivo\"»")
        for t in revisar:
            aud = os.path.relpath(auditoria.ruta(repo, t["id"]), repo)
            stat = (auditoria._git(repo, "diff", "--shortstat", f"{rama_base}...{t.get('rama') or 'tarea/' + t['id']}")
                    or "sin cambios").strip()
            out.append(f"  {t['id']}  {t['titulo']}  ·  {stat}  ·  {aud}")
    if bloqueadas:
        out.append(f"BLOQUEADAS ({len(bloqueadas)}): decide (corrige, reasigna o descarta)")
        for t in bloqueadas:
            out.append(f"  {t['id']}  {t['titulo']}  ·  {(t.get('nota') or '').splitlines()[0][:120] if t.get('nota') else ''}")
    sin_publicar = base.metas("publicar_pendiente:")
    if sin_publicar:
        out.append(f"SIN PUBLICAR ({len(sin_publicar)}): aceptadas que no subieron; «flujo.cmd publicar <tarea>»")
        for m in sin_publicar:
            out.append(f"  {m['clave'].split(':', 1)[1]}  ·  {m['valor'][:140]}")
    lecciones = listar_lecciones(datos)
    if lecciones:
        out.append(f"LECCIONES PROPUESTAS ({len(lecciones)}): las decide el usuario (flujo.cmd lecciones)")
    activas = base.tareas("pendiente", "corriendo", "verificando")
    if not activas and not revisar and not bloqueadas:
        out.append("COLA VACÍA: planea las siguientes tareas (entrada/*.md)")
    elif not out:
        out.append(f"Nada para ti: {len(activas)} tarea(s) en curso o en cola.")
    return "\n".join(out)


# ----------------------------------------------------------------------------------------------- ejecutores y CLIs
def _leer_config(datos):
    path = os.path.join(datos, "config.json")
    with open(path, encoding="utf-8") as f:
        return path, json.load(f)


def _guardar_config(path, cfg):
    """Se escribe entero y de una vez: la actualización en caliente lo toma (no hay que reiniciar nada)."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def agregar_ejecutor(datos, nombre, cli, modelo="", esfuerzo=""):
    """Suma un ejecutor al proyecto (otra instancia de una CLI conocida). Rige en segundos, sin detener a nadie."""
    from harness.ejecutores import ejecutor
    path, cfg = _leer_config(datos)
    if ejecutor.adaptador(cli, cfg) is None:
        raise ValueError(f"no conozco la CLI «{cli}» (hay: {', '.join(ejecutor.clis_disponibles(cfg))}); "
                         "una nueva se declara con «flujo.cmd cli-agregar»")
    sup = cfg.setdefault("supervisor", {})
    lista = sup.get("ejecutores") or [{"nombre": n, "cli": c} for n, c in nombres_ejecutores(cfg)]
    if any(x["nombre"].lower() == nombre.lower() for x in lista):
        raise ValueError(f"ya hay un ejecutor «{nombre}»")
    nuevo = {"nombre": nombre, "cli": cli}
    if modelo:
        nuevo["modelo"] = modelo
    if esfuerzo:
        nuevo["esfuerzo"] = esfuerzo
    sup["ejecutores"] = lista + [nuevo]
    _guardar_config(path, cfg)
    return f"{nombre} ({cli}) agregado: {len(sup['ejecutores'])} ejecutores"


def quitar_ejecutor(datos, nombre, base=None):
    path, cfg = _leer_config(datos)
    sup = cfg.setdefault("supervisor", {})
    lista = sup.get("ejecutores") or [{"nombre": n, "cli": c} for n, c in nombres_ejecutores(cfg)]
    resto = [x for x in lista if x["nombre"].lower() != nombre.lower()]
    if len(resto) == len(lista):
        raise ValueError(f"no hay un ejecutor «{nombre}»")
    if not resto:
        raise ValueError("no se puede quitar el último ejecutor")
    if base is not None and base.meta(f"slot:{nombre}"):
        raise ValueError(f"{nombre} está trabajando: se quita cuando quede libre")
    sup["ejecutores"] = resto
    _guardar_config(path, cfg)
    return f"{nombre} quitado: quedan {len(resto)} ejecutores"


def agregar_cli(datos, clave, comando, nombre="", modelo="", banner="", exe=""):
    """Declara una CLI nueva con el adaptador genérico (sin escribir Python)."""
    from harness.ejecutores import ejecutor
    path, cfg = _leer_config(datos)
    if clave in ejecutor.ADAPTADORES:
        raise ValueError(f"«{clave}» ya tiene adaptador propio")
    if not comando:
        raise ValueError("falta el comando (con {prompt}, o el prompt va por la entrada estándar)")
    conf = {"nombre": nombre or clave.title(), "exe": exe or comando[0].replace("{exe}", clave), "comando": comando}
    if modelo:
        conf["modelo"] = modelo
    if banner:
        conf["banner"] = banner.upper()
    cfg.setdefault("ejecutores", {})[clave] = conf
    _guardar_config(path, cfg)
    return f"CLI «{clave}» declarada ({conf['nombre']}); súmala con «flujo.cmd ejecutor-agregar <nombre> --cli {clave}»"


def registrar_satelite(datos, nombre, alias=()):
    """Principal: registra un satélite para poder asignarle tareas con «- Ejecutor: <nombre o alias>»."""
    path, cfg = _leer_config(datos)
    lista = [x for x in cfg.get("satelites") or [] if x.get("nombre", "").lower() != nombre.lower()]
    lista.append({"nombre": nombre, "alias": list(alias)})
    cfg["satelites"] = lista
    cfg.setdefault("coordinacion", {"remoto": "origin", "intervalo_s": 120})
    _guardar_config(path, cfg)
    return f"Satélite «{nombre}» registrado ({len(lista)} en total). Asígnale tareas con «- Ejecutor: {nombre}»."


def unirse_como_satelite(datos, url, nombre, carpeta=""):
    """Satélite: clona el proyecto (si hace falta) y deja esta copia del harness con rol satélite."""
    if not nombre:
        raise ValueError("falta --nombre: el nombre con el que te registró el principal")
    path, cfg = _leer_config(datos)
    repo = cfg.get("repo") or ""
    if not repo or not os.path.isdir(os.path.join(repo, ".git")):
        repo = os.path.abspath(carpeta or os.path.join(os.path.dirname(os.path.abspath(datos)),
                                                       re.sub(r"\.git$", "", url.rstrip("/\\").split("/")[-1]) or "proyecto"))
        if not os.path.isdir(os.path.join(repo, ".git")):
            r = subprocess.run(["git", "clone", "-q", url, repo], capture_output=True, text=True, encoding="utf-8",
                               errors="replace")
            if r.returncode:
                raise ValueError(f"no se pudo clonar {url}: {(r.stderr or r.stdout).strip()[-200:]}")
    cfg.update(repo=repo, rol="satelite", satelite={"nombre": nombre})
    cfg["coordinacion"] = dict({"remoto": "origin", "intervalo_s": 120, "esperar": True}, **(cfg.get("coordinacion") or {}))
    cfg.pop("satelites", None)
    _guardar_config(path, cfg)
    return (f"Listo: esta copia del harness es el satélite «{nombre}» del proyecto en {repo}. Abre flujo.cmd: revisa "
            f"GitHub cada {cfg['coordinacion']['intervalo_s']:.0f} s y toma lo que el principal te asigne. Define la "
            "verificación del proyecto en config.json si aún no está.")


def dar_veredicto(base, cfg, tid, decision, motivo, quien="orquestador"):
    """Veredicto sobre una tarea cerrada, escrito en su auditoría existente (nunca en otra). Lo usan
    «flujo.cmd veredicto» (el orquestador) y la tecla v de la interfaz (el usuario). Devuelve una línea."""
    t = base.tarea(tid)
    if not t:
        raise ValueError(f"no existe la tarea {tid}")
    if t["estado"] not in ("por_revisar", "bloqueada", "fallida", "aceptada"):
        raise ValueError(f"{tid} está {t['estado'].replace('_', ' ')}: el veredicto va cuando se cierra")
    if decision == "corrige" and not motivo.strip():
        raise ValueError("una corrección necesita el motivo: es lo que recibe el ejecutor")
    repo = os.path.abspath(cfg.get("repo") or ".")
    sup_cfg = cfg.get("supervisor") or {}
    rama_base = sup_cfg.get("rama_base") or cfg.get("rama_principal") or "main"
    path = auditoria.ruta(repo, tid)
    if not os.path.exists(path):
        path = auditoria.escribir(base, t, repo, rama_base)
    auditoria.poner_veredicto(path, decision, motivo or "sin motivo", quien)
    cambio = {"acepta": {"estado": "aceptada"}, "descarta": {"estado": "cancelada"},
              "corrige": {"estado": "pendiente", "nota": f"corrección pedida por el {quien}: {motivo}",
                          "max_intentos": (t.get("intentos") or 0) + 1}}[decision]
    base.actualizar(tid, **cambio)
    t = base.tarea(tid)  # la auditoría refleja el estado nuevo; la sección del veredicto se conserva
    base.evento("veredicto", f"{tid}: {auditoria.DECISIONES[decision].lower()} ({quien}) · {motivo}", tid)
    extra = ""
    if decision == "acepta":
        extra = " · " + publicar_tarea(base, cfg, tid, auditar=False)
    elif decision == "descarta":
        limpiar_remota(base, cfg, tid)
    path = auditoria.escribir(base, base.tarea(tid), repo, rama_base)
    base.poner_meta(f"auditada:{tid}", repr(base.tarea(tid)["actualizada"]))
    return f"{tid}: {auditoria.DECISIONES[decision].lower()} · {os.path.relpath(path, repo)}{extra}"


def limpiar_remota(base, cfg, tid):
    """Una tarea de satélite ya integrada (o descartada): se borra su rama remota, su rama local y su archivo en la
    rama de coordinación. Solo ramas tarea/ que creó el harness; si algo falla, se avisa y no bloquea."""
    d = base.meta(f"remota:{tid}")
    if not d:
        return
    d = json.loads(d)
    repo = os.path.abspath(cfg.get("repo") or ".")
    remoto = (cfg.get("coordinacion") or {}).get("remoto") or "origin"
    ok, out = sat.borrar_rama_remota(repo, d["rama"], remoto)
    if d.get("worktree") and os.path.exists(d["worktree"]):
        subprocess.run(["git", "-C", d["worktree"], "checkout", "-q", "--detach"], capture_output=True)
    subprocess.run(["git", "-C", repo, "branch", "-D", f"tarea/{tid}"], capture_output=True)
    canal = sat.Canal(repo, publicar.carpeta_worktrees(cfg, repo), "principal", remoto, publicar.identidad(repo))
    canal.preparar()
    canal.borrar(f"tareas/{sat.slug(d['satelite'])}/{tid}.md")
    canal.subir(f"{tid}: cerrada")
    base.borrar_meta(f"remota:{tid}")
    base.evento("remoto", f"{tid}: ramas limpias ({d['rama']})" if ok else f"{tid}: no se pudo borrar {d['rama']}: {out[-120:]}",
                tid)


def publicar_tarea(base, cfg, tid, auditar=True):
    """Sube una tarea aceptada al remoto si el proyecto lo activó (pruebas, auditoría y visto bueno ya pasaron).
    Un fallo no se fuerza: queda «sin publicar» con el motivo (pendientes y Para ti) y se reintenta con
    «flujo.cmd publicar <tarea>». Devuelve una línea."""
    repo = os.path.abspath(cfg.get("repo") or ".")
    t = base.tarea(tid)
    if not t or t["estado"] != "aceptada":
        return f"{tid} no está aceptada: no se publica"
    listo, motivo = publicar.lista_para_publicar(cfg, repo)
    if not listo:
        return f"sin publicar ({motivo})"
    ok, texto = publicar.publicar(cfg, repo, publicar.carpeta_worktrees(cfg, repo), t, publicar.identidad(repo))
    if ok:
        base.poner_meta(f"publicada:{tid}", texto)
        base.borrar_meta(f"publicar_pendiente:{tid}")
        base.evento("publicado", f"{tid}: {texto}", tid)
        limpiar_remota(base, cfg, tid)
    else:
        base.poner_meta(f"publicar_pendiente:{tid}", texto)
        base.evento("bloqueo", f"{tid}: aceptada pero sin publicar ({texto}); «flujo.cmd publicar {tid}» la reintenta",
                    tid)
    if auditar:
        rama_base = (cfg.get("supervisor") or {}).get("rama_base") or cfg.get("rama_principal") or "main"
        auditoria.escribir(base, base.tarea(tid), repo, rama_base)
    return texto if ok else f"sin publicar: {texto}"


# ----------------------------------------------------------------------------------------------- comandos

def correr_sin_interfaz():
    from harness.nucleo import recarga
    base = dbmod.abrir(ui.DATOS)
    ultimo = (base.eventos(0, 1) or [{"id": 0}])[-1]["id"]  # antes de crear el supervisor: se ven sus avisos de arranque
    sup = Supervisor(base=base)
    imprimir = lambda e: print(f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e['texto']}", flush=True)  # noqa: E731
    vig = recarga.Vigilante(sup.datos)
    sup.iniciar()
    ultima_revision = 0.0
    try:
        while not sup.terminado:
            for e in sup.db.eventos(ultimo):
                ultimo = e["id"]
                imprimir(e)
            if time.time() - ultima_revision >= 1:
                ultima_revision = time.time()
                r = vig.revisar()
                if r and r[0] == "error":
                    sup._ev("error", f"Código nuevo con error; sigo con la versión que corre: {r[1]}")
                elif r:
                    sup._ev("actualizacion", f"Harness actualizado ({', '.join(r[1])}): se reinicia en caliente; "
                                             f"{len(sup.ocupados())} ejecutor(es) siguen trabajando")
                    sup.parar(esperar=True)
                    for e in sup.db.eventos(ultimo):
                        imprimir(e)
                    return recarga.REINICIAR
            time.sleep(0.3)
    except KeyboardInterrupt:
        sup.detener_todo("Ctrl+C en la terminal", "salida")
        sup.parar()
        while sup.ocupados():
            sup.paso()
            time.sleep(0.3)
    for e in sup.db.eventos(ultimo):
        imprimir(e)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ui.init_terminal()
    if not argv or argv[0] in ("correr", "--sin-interfaz"):
        return correr_sin_interfaz()
    ap = argparse.ArgumentParser(prog="flujo.cmd", description="Cola de tareas del harness.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tarea", help="agrega una tarea a la cola")
    t.add_argument("titulo")
    t.add_argument("--desc", default="", help="qué hay que hacer y cómo se comprueba")
    t.add_argument("--archivos", nargs="*", default=[], help="archivos o carpetas que toca (sin nada: corre sola)")
    t.add_argument("--ejecutor", default=None, help="a qué ejecutor va (nombre o CLI); sin nada, el primero libre")
    t.add_argument("--modelo", default=None)
    t.add_argument("--esfuerzo", default=None)
    t.add_argument("--prioridad", type=int, default=0)
    e = sub.add_parser("entrada", help="encola una tarea escrita en Markdown (lo mismo que dejarla en entrada/)")
    e.add_argument("archivo")
    g = sub.add_parser("asignar", help="cambia el ejecutor de una tarea; si corre, emergencia: se detiene y su avance "
                                       "pasa al otro")
    g.add_argument("tarea")
    g.add_argument("ejecutor", help="nombre o CLI; «cualquiera» para el que convenga")
    g.add_argument("motivo", nargs="?", default="pedido del orquestador")
    g.add_argument("--ya", action="store_true", help=argparse.SUPPRESS)  # aceptado; ya es el comportamiento
    rc = sub.add_parser("receta", help="encola una receta de config.json para el mecánico (sin IA)")
    rc.add_argument("nombre")
    rc.add_argument("--archivos", nargs="*", default=[])
    rc.add_argument("--depende", nargs="*", default=[])
    st = sub.add_parser("satelite", help="mini harness: registrar un satélite (principal) o unirse como satélite")
    st.add_argument("accion", choices=["registrar", "unirse"])
    st.add_argument("valor", help="registrar: nombre del satélite · unirse: dirección del repositorio")
    st.add_argument("--alias", nargs="*", default=[])
    st.add_argument("--nombre", default="", help="unirse: con qué nombre te registró el principal")
    st.add_argument("--carpeta", default="", help="unirse: dónde clonar el proyecto (por omisión, junto a los datos)")
    pb = sub.add_parser("publicar", help="sube una tarea aceptada al remoto (si la publicación está activa)")
    pb.add_argument("tarea")
    sub.add_parser("pendientes", help="lo que necesita al orquestador: por revisar, bloqueadas, cola vacía")
    sub.add_parser("lecciones", help="las lecciones que propusieron los ejecutores y esperan tu decisión")
    la = sub.add_parser("leccion-aprobar", help="pasa una lección a las instrucciones base")
    la.add_argument("n", type=int)
    ld = sub.add_parser("leccion-descartar", help="descarta una lección propuesta")
    ld.add_argument("n", type=int)
    au = sub.add_parser("auditoria", help="escribe (o reescribe) la auditoría de una tarea y muestra dónde quedó")
    au.add_argument("tarea")
    v = sub.add_parser("veredicto", help="el veredicto del orquestador, escrito en la auditoría que ya existe")
    v.add_argument("tarea")
    v.add_argument("decision", choices=list(auditoria.DECISIONES),
                   help="acepta (queda aceptada) · corrige (vuelve a la cola con el motivo como traspaso) · descarta")
    v.add_argument("motivo")
    ea = sub.add_parser("ejecutor-agregar", help="suma un ejecutor al proyecto (rige en segundos, sin detener a nadie)")
    ea.add_argument("nombre")
    ea.add_argument("--cli", required=True)
    ea.add_argument("--modelo", default="")
    ea.add_argument("--esfuerzo", default="")
    eq = sub.add_parser("ejecutor-quitar", help="quita un ejecutor que esté libre")
    eq.add_argument("nombre")
    ca = sub.add_parser("cli-agregar", help="declara una CLI de IA nueva con el adaptador genérico")
    ca.add_argument("clave")
    ca.add_argument("--comando", required=True,
                    help='la línea de la CLI con {exe} {modelo} {esfuerzo} {prompt}, p. ej. "{exe} exec {prompt}"')
    ca.add_argument("--nombre", default="")
    ca.add_argument("--exe", default="")
    ca.add_argument("--modelo", default="")
    ca.add_argument("--banner", default="")
    c = sub.add_parser("reactivar", help="vuelve a usar un ejecutor que estaba fuera por falta de cuota")
    c.add_argument("ejecutor")
    sub.add_parser("cola", help="lista las tareas")
    r = sub.add_parser("respaldar", help="copia consistente de la base (aunque el harness esté corriendo)")
    r.add_argument("destino")
    a = ap.parse_args(argv)
    cfg = ui.load_config()
    base = dbmod.abrir(ui.DATOS)
    if (cfg.get("rol") or "").lower() == "satelite":  # sus tareas propias no chocan con los números del principal
        base.poner_meta("prefijo_id", f"S-{sat.slug((cfg.get('satelite') or {}).get('nombre', ''))}-")
    try:
        if a.cmd == "tarea":
            print(base.agregar(a.titulo, a.desc, a.archivos, a.prioridad, resolver_ejecutor(cfg, a.ejecutor),
                               int((cfg.get("supervisor") or {}).get("max_intentos", 3)),
                               modelo=a.modelo, esfuerzo=a.esfuerzo))
        elif a.cmd == "entrada":
            with open(a.archivo, encoding="utf-8") as f:
                t = leer_tarea_md(f.read())
            t["ejecutor"] = resolver_ejecutor(cfg, t.get("ejecutor"))
            print(encolar(base, cfg, t, int((cfg.get("supervisor") or {}).get("max_intentos", 3))))
        elif a.cmd == "asignar":
            t = base.tarea(a.tarea)
            if not t:
                raise ValueError(f"no existe la tarea {a.tarea}")
            nuevo = None if a.ejecutor.lower() == "cualquiera" else resolver_ejecutor(cfg, a.ejecutor)
            if t["estado"] in dbmod.ACTIVOS:  # la tiene el supervisor (interfaz o «correr»): se le deja el pedido
                base.poner_meta(f"pedido_reasignar:{a.tarea}", json.dumps({"ejecutor": nuevo, "motivo": a.motivo},
                                                                          ensure_ascii=False))
                print(f"{a.tarea}: emergencia pedida → {nuevo or 'el que convenga'}; se guarda su avance")
            else:
                if t["estado"] in ("por_revisar", "aceptada", "cancelada"):
                    raise ValueError(f"{a.tarea} ya está {t['estado'].replace('_', ' ')}")
                base.actualizar(a.tarea, ejecutor=nuevo,
                                **({"estado": "pendiente"} if t["estado"] in ("bloqueada", "fallida") else {}))
                base.evento("emergencia", f"{a.tarea} reasignada a {nuevo or 'cualquier ejecutor'} ({a.motivo})",
                            a.tarea)
                print(f"{a.tarea} → {nuevo or 'cualquier ejecutor'}")
        elif a.cmd == "auditoria":
            t = base.tarea(a.tarea)
            if not t:
                raise ValueError(f"no existe la tarea {a.tarea}")
            sup_cfg = cfg.get("supervisor") or {}
            print(auditoria.escribir(base, t, os.path.abspath(cfg.get("repo") or "."),
                                     sup_cfg.get("rama_base") or cfg.get("rama_principal") or "main"))
        elif a.cmd == "receta":
            print(encolar(base, cfg, {"titulo": f"Receta {a.nombre}", "tipo": "comando", "receta": a.nombre,
                                      "archivos": a.archivos, "depende": a.depende}))
        elif a.cmd == "satelite":
            print(registrar_satelite(ui.DATOS, a.valor, a.alias) if a.accion == "registrar"
                  else unirse_como_satelite(ui.DATOS, a.valor, a.nombre, a.carpeta))
        elif a.cmd == "publicar":
            print(publicar_tarea(base, cfg, a.tarea))
        elif a.cmd == "pendientes":
            print(pendientes(base, cfg, ui.DATOS))
        elif a.cmd == "lecciones":
            ls = listar_lecciones(ui.DATOS)
            print("\n".join(f"{n}. [{t} · {e}] {x}" for n, _, _, t, e, x in ls) if ls else "No hay lecciones pendientes.")
        elif a.cmd in ("leccion-aprobar", "leccion-descartar"):
            print(decidir_leccion(ui.DATOS, a.n, a.cmd == "leccion-aprobar"))
        elif a.cmd == "veredicto":
            print(dar_veredicto(base, cfg, a.tarea, a.decision, a.motivo))
        elif a.cmd == "ejecutor-agregar":
            print(agregar_ejecutor(ui.DATOS, a.nombre, a.cli, a.modelo, a.esfuerzo))
        elif a.cmd == "ejecutor-quitar":
            print(quitar_ejecutor(ui.DATOS, a.nombre, base))
        elif a.cmd == "cli-agregar":
            import shlex
            print(agregar_cli(ui.DATOS, a.clave, shlex.split(a.comando, posix=os.name != "nt"), a.nombre, a.modelo,
                              a.banner, a.exe))
        elif a.cmd == "reactivar":
            n = resolver_ejecutor(cfg, a.ejecutor)
            base.poner_sin_cuota(n, 0)
            base.evento("cuota", f"{n} reactivado a mano")
            print(f"{n} vuelve a recibir tareas")
    except ValueError as e:
        sys.exit(str(e))
    if a.cmd in ("tarea", "entrada", "asignar", "reactivar", "auditoria", "veredicto", "ejecutor-agregar",
                 "ejecutor-quitar", "cli-agregar", "pendientes", "lecciones", "leccion-aprobar", "leccion-descartar",
                 "receta", "publicar", "satelite"):
        return 0
    elif a.cmd == "cola":
        for x in base.tareas():
            print(f"{x['id']}  {x['estado']:<12} {x['intentos']}/{x['max_intentos']}  {x['titulo']}")
    elif a.cmd == "respaldar":
        print(base.respaldar(a.destino))
    return 0


if __name__ == "__main__":
    sys.exit(main())
