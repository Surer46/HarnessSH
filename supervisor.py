r"""Supervisor: el código coordina, el modelo no. Reparte tareas de la cola (SQLite) entre los ejecutores, cada uno en
su git worktree; lanza cada turno con ejecutor.py, lo vigila (tiempo máximo, parada limpia), corre la verificación del
proyecto en el worktree, reintenta con un traspaso breve y, si no queda trabajo, se detiene.

Lo usa la interfaz (app.py) dentro de su proceso; también corre sin interfaz:
  flujo.cmd correr --sin-interfaz        imprime los eventos y termina cuando la cola queda vacía

config.json -> "supervisor" (todo opcional):
  "ejecutores": [{"nombre": "Gemini", "cli": "gemini", "modelo": "...", "esfuerzo": "..."}, ...]
                (por omisión, uno por cada CLI de "ejecutores")
  "max_intentos": 3          1 intento + 2 reintentos
  "max_min_tarea": 60        tiempo máximo de un intento; al vencer, se detiene limpio
  "rama_base": "main"        de dónde sale la rama de cada tarea (tarea/<id>)
  "worktrees": "<carpeta>"   dónde van los worktrees (por omisión, <repo>-wt junto al repo)
  "detener_si_vacio": true   sin tareas pendientes ni en curso, el supervisor termina
"""
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time

import db as dbmod
import ui

HERE = os.path.dirname(os.path.abspath(__file__))
PREFIJOS = {"gemini": "gemini", "claude": "claude", "opencode": "opencode", "falso": "falso"}
INSTRUCCION_ENTREGA = ("Al terminar, escribe al final de tu respuesta exactamente tres renglones, uno cada uno:\n"
                       "DECISIÓN: <la decisión principal que tomaste>\nDUDA: <lo que no pudiste resolver, o «ninguna»>\n"
                       "PENDIENTE: <lo que queda por hacer, o «nada»>\n"
                       "No hagas commit ni cambies de rama: el harness integra y verifica.")
RE_ENTREGA = re.compile(r"^\s*(DECISI[OÓ]N|DUDA|PENDIENTE)\s*:\s*(.+)$", re.M | re.I)
MAX_TRASPASO = 700  # caracteres del resumen de un fallo que pasan al siguiente intento


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-") or "x"


def recortar_texto(texto, n=MAX_TRASPASO):
    """Para dárselo a un modelo: el final (donde suelen estar los errores), con aviso de lo omitido."""
    texto = (texto or "").strip()
    if len(texto) <= n:
        return texto
    return f"[… {len(texto) - n} caracteres omitidos]\n" + texto[-n:]


def entrega_de(respuesta):
    """DECISIÓN, DUDA y PENDIENTE de la respuesta del ejecutor (una línea cada una)."""
    out = {}
    for m in RE_ENTREGA.finditer(respuesta or ""):
        clave = m.group(1).upper().replace("Ó", "O")
        out[{"DECISION": "decision", "DUDA": "duda", "PENDIENTE": "pendiente"}[clave]] = m.group(2).strip()[:300]
    return out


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
        self.parada = None       # None | ("usuario"|"tiempo"|"salida", motivo)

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
        confs = sup.get("ejecutores") or [{"nombre": c.get("nombre", k), "cli": k}
                                          for k, c in (self.cfg.get("ejecutores") or {}).items()]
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
        n = self.db.recuperar()
        if n:
            self._ev("arranque", f"{n} tarea(s) interrumpida(s) volvieron a la cola")

    # ------------------------------------------------------------------------------------------- control
    @property
    def pausado(self):
        return self.db.meta("pausa") == "1" or ui.pausado(self.cfg)

    def pausar(self, motivo="pedido por el usuario"):
        self.db.poner_meta("pausa", "1")
        self._ev("pausa", f"En pausa: {motivo}. Lo que está en curso termina; no se lanza nada nuevo.")

    def reanudar(self):
        self.db.poner_meta("pausa", "0")
        self._ev("pausa", "Reanudado")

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
                ui.matar_arbol(slot.verif)

    def detener_todo(self, motivo="pedido por el usuario", tipo="usuario"):
        self.pausar(motivo)
        for s in self.slots:
            self.detener(s, motivo, tipo)

    def ocupados(self):
        return [s for s in self.slots if s.ocupado]

    # ------------------------------------------------------------------------------------------- bucle
    def iniciar(self, cada=0.3):
        self._hilo = threading.Thread(target=self._bucle, args=(cada,), daemon=True)
        self._hilo.start()
        return self._hilo

    def parar(self):
        self._parar.set()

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
            for s in self.slots:
                if s.fase in ("trabajando", "deteniendo"):
                    self._vigilar_turno(s)
                elif s.fase == "verificando":
                    self._vigilar_verificacion(s)
            if not self.pausado:
                for s in self.slots:
                    if not s.ocupado:
                        t = self.db.siguiente(s.nombre, s.cli)
                        if t:
                            self._lanzar(s, t)
            if self.detener_si_vacio and not self.ocupados():
                pendientes = self.db.tareas("pendiente")
                if not pendientes:
                    self.terminado = True
                    self.motivo_fin = "No queda trabajo: cola vacía y ningún ejecutor ocupado."
                    self._ev("supervisor", self.motivo_fin)
                elif self.pausado:
                    pass  # en pausa con trabajo pendiente: espera a que se reanude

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
        if not reintento:  # tarea nueva: worktree limpio, rama nueva desde la base
            self._git(wt, "reset", "-q", "--hard")
            self._git(wt, "clean", "-qfd")
            self._git(wt, "checkout", "-q", "-B", rama, self.rama_base)
        # en un reintento se conserva lo que dejó el intento anterior en la misma rama
        return wt, rama

    def _componer_prompt(self, s, tarea, n):
        partes = [f"TAREA: {tarea['id']}", f"# {tarea['titulo']}"]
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
            traspaso.append("- Los cambios del intento anterior siguen en el worktree: revísalos antes de seguir.")
            partes.append("\n".join(traspaso))
        partes.append(INSTRUCCION_ENTREGA)
        texto = "\n\n".join(partes)
        conf = (self.cfg.get("ejecutores") or {}).get(s.cli, {})
        estilo = ui.texto_estilo(self.cfg, conf) if s.cli != "falso" else ""
        return f"{estilo}\n\n{texto}".strip() if estilo else texto

    def _archivar_prompt(self, s, tarea, n, texto):
        """Prompts/prompts-<fecha>-<tarea>[-<n>].md en el repo del proyecto: lo que se envió, tal cual."""
        carpeta = os.path.join(self.repo, "Prompts")
        os.makedirs(carpeta, exist_ok=True)
        fecha = datetime.date.today().isoformat()
        ruta = os.path.join(carpeta, f"prompts-{fecha}-{tarea['id']}" + (f"-{n}" if n > 1 else "") + ".md")
        cab = (f"# Prompt {tarea['id']}" + (f" (intento {n})" if n > 1 else "") + f": {tarea['titulo']}\n\n"
               f"- Ejecutor: {s.nombre} ({s.cli})\n- Modelo: {s.modelo or 'el de config.json'}\n"
               f"- Esfuerzo: {s.esfuerzo or 'el de config.json'}\n- Enviado por: supervisor del harness\n\n")
        with open(ruta, "w", encoding="utf-8") as f:
            f.write(cab + "```text\n" + texto + "\n```\n")
        return ruta, hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]

    def _ruta_detener(self, s):
        return os.path.join(self.estado_dir, f"{s.prefijo}-{s.tarea['id']}.detener")

    def _lanzar(self, s, tarea):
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
        cmd = [sys.executable, os.path.join(HERE, "ejecutor.py"), "--cli", s.cli, "--repo", wt,
               "--bloque", tarea["id"], "--prompt", prompt, "--log", log, "--sin-estilo"]
        if s.modelo:
            cmd += ["--model", s.modelo]
        if s.esfuerzo:
            cmd += ["--effort", s.esfuerzo]
        env = dict(os.environ, FLUJO_DATOS=self.datos, PYTHONIOENCODING="utf-8", COLUMNS="120")
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        s.intento = self.db.nuevo_intento(tarea["id"], s.nombre, s.cli, s.modelo, s.esfuerzo, log, prompt, h)
        self.db.actualizar(tarea["id"], estado="corriendo", asignada=s.nombre, rama=rama)
        s.proc = subprocess.Popen(cmd, cwd=self.datos, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL, creationflags=flags)
        s.tarea, s.log, s.inicio, s.worktree = self.db.tarea(tarea["id"]), log, time.time(), wt
        s.fase, s.detalle, s.parada = "trabajando", f"{tarea['id']} · intento {n}", None
        self._ev("lanzado", f"{s.nombre} toma {tarea['id']} (intento {n}/{self.max_intentos}): {tarea['titulo']}",
                 tarea["id"], s.nombre)

    # ------------------------------------------------------------------------------------------- vigilar
    def _vigilar_turno(self, s):
        if s.proc.poll() is None:
            if time.time() - s.inicio > self.max_seg and s.fase != "deteniendo":
                self.detener(s, f"tiempo máximo de {self.max_seg / 60:.0f} min", "tiempo")
                self._ev("limite", f"{s.nombre}: {s.tarea['id']} superó el tiempo máximo; se detiene", s.tarea["id"],
                         s.nombre)
            return
        est = self._leer_estado(s)
        status = est.get("status") or f"SALIDA_{s.proc.returncode}"
        self.db.cerrar_intento(s.intento, status, est.get("uso"), est.get("duracion_s"), est.get("cambios"))
        tid = s.tarea["id"]
        entrega = entrega_de(self._leer(est.get("respuesta")))
        if entrega:
            self.db.poner_entrega(s.intento, entrega)
        if s.parada:
            tipo, motivo = s.parada
            if tipo == "tiempo":
                self._fallo(s, f"detenido por {motivo}")
                return
            self.db.actualizar(tid, estado="pendiente" if tipo == "salida" else "bloqueada", asignada=None,
                               nota=f"detenido: {motivo}")
            self._ev("detenido", f"{s.nombre}: {tid} detenido ({motivo})"
                     + ("; vuelve a la cola" if tipo == "salida" else "; queda para que decidas"), tid, s.nombre)
            self._liberar(s)
            return
        if status != "SUCCESS":
            self._fallo(s, f"el ejecutor terminó con {status}")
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
        cmd = [sys.executable, os.path.join(HERE, "verificar.py"), nombre, "--repo", s.worktree]
        env = dict(os.environ, FLUJO_DATOS=self.datos, PYTHONIOENCODING="utf-8")
        s.verif = subprocess.Popen(cmd, cwd=self.datos, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        s.verif_nombre = nombre
        s.fase, s.detalle = "verificando", f"{s.tarea['id']} · pruebas del proyecto"
        self.db.actualizar(s.tarea["id"], estado="verificando")
        self._ev("verificando", f"{s.tarea['id']}: verificando en el worktree de {s.nombre}", s.tarea["id"], s.nombre)

    def _vigilar_verificacion(self, s):
        if s.verif.poll() is None:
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
            r = self._git(s.worktree, *self._identidad(s.worktree), "commit", "-q", "-m",
                          f"{tid}: {s.tarea['titulo']}\n\nHecho por {s.nombre} ({s.cli}) con el harness; "
                          f"verificado: {resumen.splitlines()[0] if resumen else 'ok'}", check=False)
            if r.returncode != 0:
                self._fallo(s, "no se pudo hacer commit en el worktree: " + (r.stderr or r.stdout).strip()[:200])
                return
            self.db.actualizar(tid, estado="por_revisar", asignada=None)
            self._ev("verificado", f"{tid}: pruebas en verde; queda en la rama {s.tarea.get('rama')} para revisión",
                     tid, s.nombre)
            self._liberar(s)
        else:
            self._fallo(s, "las pruebas del proyecto fallaron")

    def _fallo(self, s, motivo):
        t = self.db.tarea(s.tarea["id"])
        if (t.get("intentos") or 0) < min(self.max_intentos, t.get("max_intentos") or self.max_intentos):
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
        s.tarea, s.intento, s.fase, s.detalle, s.parada = None, None, "libre", "", None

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


# ----------------------------------------------------------------------------------------------- comandos

def correr_sin_interfaz():
    sup = Supervisor()
    ultimo = (sup.db.eventos(0, 1) or [{"id": 0}])[-1]["id"]
    imprimir = lambda e: print(f"{time.strftime('%H:%M:%S', time.localtime(e['ts']))}  {e['texto']}", flush=True)  # noqa: E731
    sup.iniciar()
    try:
        while not sup.terminado:
            for e in sup.db.eventos(ultimo):
                ultimo = e["id"]
                imprimir(e)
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
    import argparse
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
    t.add_argument("--ejecutor", default=None, help="solo ese ejecutor (nombre o CLI)")
    t.add_argument("--prioridad", type=int, default=0)
    sub.add_parser("cola", help="lista las tareas")
    r = sub.add_parser("respaldar", help="copia consistente de la base (aunque el harness esté corriendo)")
    r.add_argument("destino")
    a = ap.parse_args(argv)
    base = dbmod.abrir(ui.DATOS)
    if a.cmd == "tarea":
        print(base.agregar(a.titulo, a.desc, a.archivos, a.prioridad, a.ejecutor))
    elif a.cmd == "cola":
        for x in base.tareas():
            print(f"{x['id']}  {x['estado']:<12} {x['intentos']}/{x['max_intentos']}  {x['titulo']}")
    elif a.cmd == "respaldar":
        print(base.respaldar(a.destino))
    return 0


if __name__ == "__main__":
    sys.exit(main())
