r"""Interfaz del harness en la terminal (Textual): un solo lugar para arrancar, ver y detener a los ejecutores.

  flujo.cmd                 abre la interfaz y arranca el supervisor (supervisor.py) en este mismo proceso
  flujo.cmd demo            lo mismo con ejecutores falsos y un repo de juguete (no gasta cuota)

La lógica vive en supervisor.py y db.py; aquí solo se muestra y se manda. Cada ejecutor tiene su pestaña, que sigue
en vivo el registro de su turno (logs/*.jsonl) con la misma pantalla de ejecutor.py (estilo.py): acciones en árbol,
diffs, el renglón de estado con brillo y el panel «En segundo plano».

Teclas: 1-9 pestañas · tab/shift+tab siguiente/anterior · a agregar tarea · p pausar/reanudar
        d detener la tarea del ejecutor visible · e reasignar (emergencia: su avance pasa al otro ejecutor)
        s detener todo · r reintentar una tarea bloqueada · q salir
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import threading
import time

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Input, Label, OptionList, Static, TabbedContent, TabPane
from textual.widgets.option_list import Option

import ejecutor
import estilo
import recarga
import ui
from supervisor import Supervisor, resolver_ejecutor

MAX_RENGLONES = 800   # historial por ejecutor
FPS = 30


def ansi(s, ellipsis=True):
    return Text.from_ansi(s, no_wrap=True, overflow="ellipsis" if ellipsis else "crop")


# ----------------------------------------------------------------------------------------------- seguir un turno

class PantallaLista(ejecutor.Screen):
    """La pantalla de ejecutor.py, pero en una lista de renglones en vez de la terminal (sin hilo propio)."""

    def __init__(self):
        super().__init__(animate=False)
        self.renglones = []
        self.version = 0

    def line(self, s=""):
        self.nlines += 1
        self.renglones.append(s)
        if len(self.renglones) > MAX_RENGLONES:
            del self.renglones[: len(self.renglones) - MAX_RENGLONES]
        self.version += 1

    def rewrite_last(self, s):
        if self.renglones:
            self.renglones[-1] = s
        else:
            self.renglones.append(s)
        self.version += 1


class Seguidor:
    """Sigue el registro jsonl de los turnos de un ejecutor y lo pasa por ejecutor.procesar()."""

    def __init__(self, slot):
        self.slot = slot
        self.ad = ejecutor.ADAPTADORES.get(slot.cli)
        self.pant = PantallaLista()
        self.log = ""
        self.f = None
        self.resto = ""
        self.acc = ejecutor.nuevo_acc()
        self.repo = ""
        self.inicio = 0.0

    def leer(self):
        s = self.slot
        if s.log and s.log != self.log and os.path.exists(s.log):
            self._nuevo_turno(s)
        if not self.f:
            return
        datos = self.f.read()
        if not datos:
            return
        datos = self.resto + datos
        lineas = datos.split("\n")
        self.resto = lineas.pop()
        anterior = ejecutor.REPO_PREFIX
        ejecutor.REPO_PREFIX = self.repo
        try:
            for ln in lineas:
                try:
                    ev = json.loads(ln)
                except ValueError:
                    continue
                if ev.get("event") == "ejecutor_inicio":
                    self.repo = ev.get("repo", "")
                    ejecutor.REPO_PREFIX = self.repo
                    continue
                try:
                    ejecutor.procesar(self.ad, ev, self.pant, self.acc)
                except Exception as e:  # un evento raro no tumba la interfaz
                    self.pant.line(estilo.pinta("aviso", f"  ⚠ evento no reconocido ({type(e).__name__})"))
            if self.acc.get("status") not in (None, "SIN_RESULTADO") and not self.acc.get("_cerrado"):
                self.acc["_cerrado"] = True
                self.pant.flush_text()
                self.pant.close_box()
                ok = self.acc["status"] == "SUCCESS"
                u = self.acc.get("usage") or {}
                tokens = f"{u.get('total_tokens', 0):,} tokens".replace(",", " ") if u else "consumo no reportado"
                self.pant.line(f"  {estilo.pinta('ok' if ok else 'error', '✔' if ok else '✖')}   "
                               f"{estilo.pinta('texto', self.acc['status'])}  "
                               f"{estilo.pinta('tenue', tokens + ' · ' + str(self.acc['tools']) + ' acciones')}")
                self.pant.line()
        finally:
            ejecutor.REPO_PREFIX = anterior

    def _nuevo_turno(self, s):
        if self.f:
            self.f.close()
        self.log = s.log
        self.f = open(s.log, encoding="utf-8", errors="replace")
        self.resto = ""
        self.acc = ejecutor.nuevo_acc()
        self.pant.flush_text()
        self.pant.close_box()
        self.pant.set("pensando", "Pensando")
        self.inicio = s.inicio or time.time()
        t = s.tarea or {}
        ancho = max(40, ejecutor.cols() - 6)
        self.pant.line()
        self.pant.line("  " + estilo.separador(f"{t.get('id', '?')} · {t.get('titulo', '')} · intento "
                                               f"{t.get('intentos') or 1}", ancho))
        self.pant.line()

    def fondo_activo(self, t):
        """Trabajos de segundo plano para el panel: los que corren y los que terminaron hace poco."""
        out = []
        for f in self.acc.get("fondo", {}).values():
            if f["fin"] is None or t - f["fin"] < 6:
                out.append(f)
        return out


# ----------------------------------------------------------------------------------------------- widgets

class Flujo(VerticalScroll):
    """Historial de acciones de un ejecutor; se queda abajo salvo que el usuario suba a leer."""

    def compose(self):
        yield Static(id="texto")

    def poner(self, renglones):
        abajo = self.scroll_y >= self.max_scroll_y - 1
        self.query_one("#texto", Static).update(ansi("\n".join(renglones)))
        if abajo:
            self.call_after_refresh(self.scroll_end, animate=False)


class PanelEjecutor(Vertical):
    def __init__(self, seguidor, **kw):
        super().__init__(**kw)
        self.seg = seguidor
        self.version = -1

    def compose(self):
        yield Static(id="banner-ej", classes="banner-ejecutor")
        yield Static(id="cabecera", classes="cabecera")
        yield Flujo(classes="flujo")
        yield Static(id="vivo", classes="vivo")

    def on_resize(self, ev):
        """El banner se arma para el ancho real del panel (grande, chico o una línea) y se rehace al cambiar."""
        ad = self.seg.ad
        palabra = ad.banner if ad else self.seg.slot.cli.upper()
        filas = estilo.banner_adaptativo(palabra, ev.size.width)
        sub = estilo.subtitulo_banner(palabra)
        texto = "\n".join("  " + x for x in filas) + ("\n\n  " + sub if len(filas) > 1 else "\n  " + sub)
        self.query_one("#banner-ej", Static).update(ansi(texto))

    def refrescar(self):
        if self.seg.pant.version != self.version:
            self.version = self.seg.pant.version
            self.query_one(Flujo).poner(self.seg.pant.renglones)

    def animar(self, t):
        s = self.seg.slot
        tarea = s.tarea or {}
        cab = (f"  {estilo.pinta('marca', '▌')} {estilo.pinta('texto', s.nombre)}  "
               f"{estilo.pinta('marca_clara', tarea.get('id', ''))}  "
               f"{estilo.pinta('ia', s.modelo or 'modelo de config.json')}  "
               f"{estilo.pinta('tenue', s.fase + (' · ' + s.detalle if s.detalle else ''))}")
        self.query_one("#cabecera", Static).update(ansi(cab))
        filas = []
        if s.fase == "trabajando" and self.seg.acc.get("status") not in (None, "SIN_RESULTADO"):
            filas.append(f"  {estilo.carga(t)}   {estilo.brillo('Turno terminado · el supervisor revisa el resultado', t)}")
        elif s.fase == "trabajando":
            p = self.seg.pant
            filas.append(estilo.estado(p.text, t, p.since, s.inicio))
        elif s.fase == "verificando":
            filas.append(f"  {estilo.arco(t)}   {estilo.brillo('Verificando con las pruebas del proyecto', t)}"
                         f"{estilo.pinta('tenue', '  ' + estilo.duracion(t - s.inicio))}")
        elif s.fase == "deteniendo":
            filas.append(f"  {estilo.pulso('Deteniendo · ' + s.detalle, t)}")
        elif self.app.sup.db.sin_cuota(s.nombre):
            hasta = time.strftime("%H:%M", time.localtime(self.app.sup.db.sin_cuota(s.nombre)))
            filas.append("  " + estilo.pinta("aviso", f"⊘   sin cuota hasta {hasta} · sus tareas pasan a otro ejecutor"))
        else:
            filas.append("  " + estilo.pinta("tenue", "○   libre · esperando una tarea de la cola"))
        fondo = self.seg.fondo_activo(t) if s.fase in ("trabajando", "deteniendo") else []
        if fondo:
            activos = sum(1 for f in fondo if f["fin"] is None)
            filas += ["", "  " + estilo.separador(f"En segundo plano · {activos} activo{'s' if activos != 1 else ''}",
                                                   max(30, min(72, ejecutor.cols() - 8)))]
            for i, f in enumerate(fondo):
                filas += estilo.trabajo_fondo(f["tipo"], f["nombre"], f["ultimo"], t, f["inicio"], f["fin"],
                                              ultimo=i == len(fondo) - 1)
        self.query_one("#vivo", Static).update(ansi("\n".join(filas)))


class PanelTablero(VerticalScroll):
    def compose(self):
        yield Static(id="banner", classes="banner")
        yield Static(id="ejecutores")
        yield Static(id="resumen")
        yield Static(id="parati")
        yield Static(id="eventos")


class NuevaTarea(ModalScreen):
    BINDINGS = [Binding("escape", "cancelar", "Cancelar")]

    def compose(self):
        with Vertical(id="dialogo"):
            yield Label("Nueva tarea", classes="titulo")
            yield Input(placeholder="Título (obligatorio)", id="titulo")
            yield Input(placeholder="Qué hay que hacer y cómo se comprueba", id="desc")
            yield Input(placeholder="Archivos o carpetas que toca, separados por espacio (vacío: corre sola)",
                        id="archivos")
            yield Input(placeholder="Solo para este ejecutor (nombre o CLI; vacío: cualquiera)", id="ejecutor")
            with Horizontal(classes="botones"):
                yield Button("Agregar", variant="primary", id="ok")
                yield Button("Cancelar", id="no")

    def on_button_pressed(self, ev):
        self._cerrar(ev.button.id == "ok")

    def on_input_submitted(self, ev):
        self._cerrar(True)

    def action_cancelar(self):
        self.dismiss(None)

    def _cerrar(self, ok):
        if not ok:
            self.dismiss(None)
            return
        titulo = self.query_one("#titulo", Input).value.strip()
        if not titulo:
            self.query_one("#titulo", Input).focus()
            return
        self.dismiss({"titulo": titulo, "desc": self.query_one("#desc", Input).value.strip(),
                      "archivos": self.query_one("#archivos", Input).value.split(),
                      "ejecutor": self.query_one("#ejecutor", Input).value.strip() or None})


class Reasignar(ModalScreen):
    """Reasignación de emergencia: a qué ejecutor pasa la tarea (Enter elige) y, si quieres, por qué."""
    BINDINGS = [Binding("escape", "cancelar", "Cancelar")]

    def __init__(self, tarea, actual, ejecutores):
        super().__init__()
        self.tarea, self.actual, self.ejecutores = tarea, actual, ejecutores

    def compose(self):
        with Vertical(id="dialogo"):
            yield Label(f"Reasignar {self.tarea['id']} · {self.tarea['titulo']}", classes="titulo")
            yield Label(f"Ahora: {self.actual or 'sin ejecutor fijo'}. Si está corriendo, se detiene y su avance pasa "
                        "al elegido (no gasta un intento).")
            yield Input(placeholder="Motivo (opcional): va lento, se trabó, mal camino…", id="motivo")
            yield OptionList(*[Option(n, id=n) for n in self.ejecutores if n != self.actual],
                             Option("Cualquiera (el que convenga)", id="*"), id="opciones")

    def on_mount(self):
        self.query_one("#opciones", OptionList).focus()

    def on_option_list_option_selected(self, ev):
        motivo = self.query_one("#motivo", Input).value.strip() or "pedido del usuario"
        self.dismiss({"ejecutor": None if ev.option.id == "*" else ev.option.id, "motivo": motivo})

    def on_input_submitted(self, ev):
        self.query_one("#opciones", OptionList).focus()

    def action_cancelar(self):
        self.dismiss(None)


class Confirmar(ModalScreen):
    BINDINGS = [Binding("escape", "no", "Cancelar")]

    def __init__(self, pregunta, si, no="Cancelar"):
        super().__init__()
        self.pregunta, self.si, self.no = pregunta, si, no

    def compose(self):
        with Vertical(id="dialogo"):
            yield Label(self.pregunta, classes="titulo")
            with Horizontal(classes="botones"):
                yield Button(self.si, variant="error", id="si")
                yield Button(self.no, id="no")

    def on_button_pressed(self, ev):
        self.dismiss(ev.button.id == "si")

    def action_no(self):
        self.dismiss(False)


# ----------------------------------------------------------------------------------------------- aplicación

class FlujoApp(App):
    TITLE = "flujo"
    CSS = """
    Screen { background: #0B1220; }
    TabbedContent { height: 1fr; }
    Tabs { background: #0F1A2E; }
    Tab { color: #64748B; }
    Tab.-active { color: #E2E8F0; text-style: bold; }
    Underline > .underline--bar { color: #3B82F6; background: #1E293B; }
    #barra { height: 1; background: #0F1A2E; padding: 0 1; }
    .banner, .banner-ejecutor { height: auto; padding: 1 0 0 0; }
    .cabecera { height: 1; margin: 1 0 0 0; }
    .flujo { height: 1fr; scrollbar-size-vertical: 1; scrollbar-color: #1E3A8A; }
    .vivo { height: auto; max-height: 14; padding: 1 0 0 0; border-top: hkey #1E293B; }
    #ejecutores, #resumen, #parati, #eventos { height: auto; padding: 1 0 0 0; }
    DataTable { height: 1fr; background: #0B1220; }
    NuevaTarea, Confirmar, Reasignar { align: center middle; }
    #opciones { height: auto; max-height: 12; margin: 1 0 0 0; background: #0B1220; }
    #dialogo { width: 90; height: auto; padding: 1 2; background: #0F1A2E; border: round #3B82F6; }
    #dialogo Input { margin: 1 0 0 0; }
    .titulo { text-style: bold; color: #93C5FD; }
    .botones { height: auto; margin: 1 0 0 0; align-horizontal: right; }
    .botones Button { margin: 0 0 0 2; }
    """
    BINDINGS = [
        Binding("a", "agregar", "Agregar tarea"),
        Binding("p", "pausa", "Pausar/reanudar"),
        Binding("d", "detener", "Detener tarea"),
        Binding("s", "detener_todo", "Detener todo"),
        Binding("e", "reasignar", "Reasignar"),
        Binding("r", "reintentar", "Reintentar"),
        Binding("q", "salir", "Salir"),
        *[Binding(str(i), f"pestana({i})", show=False) for i in range(1, 10)],
        Binding("tab", "siguiente", show=False, priority=True),
        Binding("shift+tab", "anterior", show=False, priority=True),
    ]

    def __init__(self, supervisor=None, salir_al_terminar=False, banner_animado=True, vigilar_codigo=True):
        super().__init__()
        self.sup = supervisor or Supervisor()
        self.vigilar_codigo = vigilar_codigo
        self._revisando = False
        self._actualizacion = None
        if self.sup.db.meta("ui:reinicio") == "1":  # viene de una actualización en caliente: sin animación de entrada
            self.sup.db.poner_meta("ui:reinicio", "0")
            banner_animado = False
            self._pestana_inicial = self.sup.db.meta("ui:pestana")
        else:
            self._pestana_inicial = None
        self.seguidores = [Seguidor(s) for s in self.sup.slots]
        self.salir_al_terminar = salir_al_terminar
        self.t0 = time.time()
        self.banner_hasta = self.t0 + (0.9 if banner_animado else 0)
        self.ultimo_evento = 0
        self.eventos = []
        self._db_cada = 0.0
        self._cache = {}

    # ------------------------------------------------------------------------------------------- armado
    def compose(self) -> ComposeResult:
        yield Static(id="barra")
        with TabbedContent(id="pestanas"):
            with TabPane("1 Tablero", id="p-tablero"):
                yield PanelTablero()
            for i, seg in enumerate(self.seguidores):
                with TabPane(f"{i + 2} {seg.slot.nombre}", id=f"p-ej{i}"):
                    yield PanelEjecutor(seg, id=f"ej{i}")
            with TabPane(f"{len(self.seguidores) + 2} Cola", id="p-cola"):
                yield DataTable(id="cola", cursor_type="row", zebra_stripes=True)
        yield Footer()

    def on_mount(self):
        tabla = self.query_one("#cola", DataTable)
        tabla.add_columns("Tarea", "Estado", "Intentos", "Ejecutor", "Tokens", "Título")
        self.sup.iniciar()
        self.set_interval(0.1, self.refrescar)
        self.set_interval(1 / FPS, self.animar)
        if self._pestana_inicial:
            try:
                self.query_one(TabbedContent).active = self._pestana_inicial
            except Exception:
                pass
        if self.vigilar_codigo:
            self.vig = recarga.Vigilante(self.sup.datos)
            self.set_interval(1.0, self._revisar_codigo)
        self.refrescar()

    # ------------------------------------------------------------------------------------------- actualización en caliente
    def _revisar_codigo(self):
        """Cada segundo, en otro hilo (validar tarda unos segundos): ¿cambió el código del harness o config.json?"""
        if self._actualizacion and not isinstance(self.screen, ModalScreen):
            self._aplicar_codigo(self._actualizacion)
            return
        if self._revisando:
            return
        self._revisando = True

        def trabajo():
            try:
                r = self.vig.revisar()
            finally:
                self._revisando = False
            if r:
                self.call_from_thread(self._aplicar_codigo, r)
        threading.Thread(target=trabajo, daemon=True).start()

    def _aplicar_codigo(self, r):
        if r[0] == "error":
            self.sup.db.evento("error", f"Código nuevo con error; sigo con la versión que corre: {r[1]}")
            self.notify(f"El código nuevo del harness tiene un error; sigo con la versión que corre.\n{r[1][:200]}",
                        severity="error", timeout=12)
            return
        if isinstance(self.screen, ModalScreen):  # no se corta un diálogo abierto: se aplica al cerrarlo
            self._actualizacion = r
            return
        n = len(self.sup.ocupados())
        self.sup.db.evento("actualizacion", f"Harness actualizado ({', '.join(r[1])}): se reinicia en caliente; "
                                            f"{n} ejecutor(es) siguen trabajando")
        self.sup.db.poner_meta("ui:pestana", self.query_one(TabbedContent).active)
        self.sup.db.poner_meta("ui:reinicio", "1")
        self.sup.parar(esperar=True)
        self.exit(return_code=recarga.REINICIAR)

    # ------------------------------------------------------------------------------------------- refresco
    def refrescar(self):
        for seg in self.seguidores:
            seg.leer()
        activo = self.query_one(TabbedContent).active
        for i, seg in enumerate(self.seguidores):
            if activo == f"p-ej{i}":
                self.query_one(f"#ej{i}", PanelEjecutor).refrescar()
        if time.time() - self._db_cada >= 0.5:
            self._db_cada = time.time()
            self._leer_base()
        if self.sup.terminado and self.salir_al_terminar:
            self.exit()

    def _leer_base(self):
        db = self.sup.db
        nuevos = db.eventos(self.ultimo_evento)
        if nuevos:
            self.ultimo_evento = nuevos[-1]["id"]
            self.eventos = (self.eventos + nuevos)[-60:]
        self._cache["tareas"] = db.tareas()
        self._cache["consumo"] = db.consumo()
        tabla = self.query_one("#cola", DataTable)
        intentos = {}
        for it in db.q("SELECT tarea, SUM(total) AS total, COUNT(*) AS n, MAX(ejecutor) AS ejecutor, "
                       "SUM(CASE WHEN total IS NULL AND fin IS NOT NULL THEN 1 ELSE 0 END) AS sin FROM intentos "
                       "GROUP BY tarea"):
            intentos[it["tarea"]] = it
        filas = []
        for t in self._cache["tareas"]:
            it = intentos.get(t["id"]) or {}
            tok = f"{it['total']:,}".replace(",", " ") if it.get("total") else ("no reportado" if it.get("sin") else "—")
            filas.append((t["id"], t["estado"].replace("_", " "), f"{t['intentos']}/{t['max_intentos']}",
                          t.get("asignada") or it.get("ejecutor") or "",
                          tok, t["titulo"]))
        if filas != self._cache.get("filas"):
            self._cache["filas"] = filas
            fila = tabla.cursor_row
            tabla.clear()
            for f in filas:
                tabla.add_row(*f, key=f[0])
            if filas:
                tabla.move_cursor(row=min(fila, len(filas) - 1))
        for i, seg in enumerate(self.seguidores):
            self._etiqueta(i, seg)

    def _etiqueta(self, i, seg):
        s = seg.slot
        marca = {"trabajando": "●", "verificando": "◐", "deteniendo": "◌"}.get(s.fase, "○")
        if not s.ocupado and self.sup.db.sin_cuota(s.nombre):
            marca = "⊘"
        texto = f"{i + 2} {marca} {s.nombre}"
        if self._cache.get(f"tab{i}") != texto:
            self._cache[f"tab{i}"] = texto
            try:
                self.query_one(TabbedContent).get_tab(f"p-ej{i}").label = texto
            except Exception:
                pass

    def animar(self):
        t = time.time()
        self._barra(t)
        activo = self.query_one(TabbedContent).active
        if activo == "p-tablero":
            self._tablero(t)
        for i in range(len(self.seguidores)):
            if activo == f"p-ej{i}":
                self.query_one(f"#ej{i}", PanelEjecutor).animar(t)

    def _barra(self, t):
        sup = self.sup
        if sup.terminado:
            est = estilo.pinta("tenue", "sin trabajo · el supervisor se detuvo (a para agregar)")
        elif sup.pausado:
            est = estilo.pulso("en pausa", t)
        else:
            n = len(sup.ocupados())
            est = estilo.pinta("ok", "en marcha") + estilo.pinta("tenue", f" · {n} trabajando")
        total = sum(c["total"] or 0 for c in self._cache.get("consumo", []))
        sin = sum(c["no_reportados"] or 0 for c in self._cache.get("consumo", []))
        tokens = f"tokens hoy {total:,}".replace(",", " ") + (f" · {sin} sin reportar" if sin else "")
        izq = (f"{estilo.pinta('marca', '▌')} {estilo.pinta('texto', 'FLUJO')} "
               f"{estilo.pinta('tenue', '· ' + self.sup.cfg.get('proyecto', ''))}   {est}")
        der = estilo.pinta("tenue", f"{tokens}   {time.strftime('%H:%M:%S')}")
        ancho = max(20, self.size.width - 2)
        hueco = max(2, ancho - estilo.visible(izq) - estilo.visible(der))
        self.query_one("#barra", Static).update(ansi(izq + " " * hueco + der))

    def _tablero(self, t):
        panel = self.query_one(PanelTablero)
        # Banner con el brillo de entrada (una pasada), después fijo.
        ancho = panel.size.width or self.size.width
        if t < self.banner_hasta or self._cache.get("banner_ancho") != ancho:
            escala = estilo.escala_banner("FLUJO", ancho)
            w = estilo.ancho_banner("FLUJO", escala or 1)
            k = (t - self.t0) / max(0.01, self.banner_hasta - self.t0)
            banda = -8 + (w + 16) * k if t < self.banner_hasta else None
            filas = estilo.banner_adaptativo("FLUJO", ancho, banda, self.sup.cfg)
            sub = estilo.subtitulo_banner("FLUJO", self.sup.cfg)
            panel.query_one("#banner", Static).update(
                ansi("\n".join("  " + x for x in filas) + ("\n\n  " + sub if len(filas) > 1 else "\n  " + sub)))
            self._cache["banner_ancho"] = ancho if t >= self.banner_hasta else None
        filas = ["  " + estilo.pinta("texto", "Ejecutores"), ""]
        for seg in self.seguidores:
            s = seg.slot
            nombre = estilo.pinta("texto", f"{s.nombre:<14}")
            if s.fase == "trabajando":
                accion = seg.pant.text
                nf = len([f for f in seg.acc.get("fondo", {}).values() if f["fin"] is None])
                extra = estilo.pinta("tenue", f"  +{nf} en segundo plano") if nf else ""
                filas.append(f"  {estilo.carga(t)}   {nombre}{estilo.pinta('marca_clara', (s.tarea or {}).get('id', ''))}"
                             f"   {estilo.brillo(accion[:60], t - seg.pant.since)}{extra}"
                             f"{estilo.pinta('tenue', '  ' + estilo.duracion(t - s.inicio))}")
            elif s.fase == "verificando":
                filas.append(f"  {estilo.arco(t)}   {nombre}{estilo.pinta('marca_clara', (s.tarea or {}).get('id', ''))}"
                             f"   {estilo.brillo('verificando', t)}")
            elif s.fase == "deteniendo":
                filas.append(f"  {estilo.pinta('aviso', '◌')}   {nombre}{estilo.pulso('deteniendo', t)}")
            elif self.sup.db.sin_cuota(s.nombre):
                hasta = time.strftime("%H:%M", time.localtime(self.sup.db.sin_cuota(s.nombre)))
                filas.append(f"  {estilo.pinta('aviso', '⊘')}   {nombre}"
                             f"{estilo.pinta('aviso', f'sin cuota hasta {hasta}')}"
                             f"{estilo.pinta('tenue', '  (flujo.cmd reactivar ' + s.nombre + ')')}")
            else:
                filas.append(f"  {estilo.pinta('tenue', '○')}   {nombre}{estilo.pinta('tenue', 'libre')}")
        panel.query_one("#ejecutores", Static).update(ansi("\n".join(filas)))
        # Resumen de la cola y consumo (cambian poco: se arman con lo leído de la base).
        tareas = self._cache.get("tareas", [])
        cuenta = {}
        for x in tareas:
            cuenta[x["estado"]] = cuenta.get(x["estado"], 0) + 1
        orden = ("pendiente", "corriendo", "verificando", "por_revisar", "bloqueada", "fallida", "aceptada")
        partes = [f"{cuenta[e]} {e.replace('_', ' ')}" for e in orden if cuenta.get(e)]
        res = ["  " + estilo.pinta("texto", "Cola") + "   " + estilo.pinta("tenue", " · ".join(partes) or "vacía")]
        cons = self._cache.get("consumo", [])
        if cons:
            res.append("  " + estilo.pinta("texto", "Consumo hoy") + "   " + estilo.pinta("tenue", " · ".join(
                f"{c['ejecutor']} {c['total']:,}".replace(",", " ")
                + (f" ({c['no_reportados']} sin reportar)" if c["no_reportados"] else "") for c in cons)))
        panel.query_one("#resumen", Static).update(ansi("\n".join(res)))
        bloq = [x for x in tareas if x["estado"] == "bloqueada"]
        pt = []
        if bloq:
            pt = ["  " + estilo.pinta("aviso", "Para ti"), ""]
            for x in bloq[:8]:
                nota = (x.get("nota") or "").splitlines()[0] if x.get("nota") else ""
                pt.append(f"  {estilo.pinta('aviso', '◆')}   {estilo.pinta('texto', x['id'] + '  ' + x['titulo'])}")
                if nota:
                    pt.append(f"      {estilo.pinta('tenue', '⎿  ' + nota[:110])}")
        panel.query_one("#parati", Static).update(ansi("\n".join(pt)))
        ev = ["  " + estilo.pinta("texto", "Eventos"), ""]
        for e in self.eventos[-12:]:
            col = {"bloqueo": "aviso", "error": "error", "verificado": "ok", "detenido": "aviso",
                   "limite": "aviso", "emergencia": "aviso"}.get(e["tipo"], "tenue")
            ev.append(f"  {estilo.pinta('tenue', time.strftime('%H:%M:%S', time.localtime(e['ts'])))}   "
                      f"{estilo.pinta(col if col != 'tenue' else 'texto', e['texto'])}")
        panel.query_one("#eventos", Static).update(ansi("\n".join(ev)))

    # ------------------------------------------------------------------------------------------- acciones
    def action_pestana(self, i):
        ids = ["p-tablero"] + [f"p-ej{k}" for k in range(len(self.seguidores))] + ["p-cola"]
        if 1 <= i <= len(ids):
            self.query_one(TabbedContent).active = ids[i - 1]
            self.refrescar()

    def _mover(self, d):
        ids = ["p-tablero"] + [f"p-ej{k}" for k in range(len(self.seguidores))] + ["p-cola"]
        tc = self.query_one(TabbedContent)
        tc.active = ids[(ids.index(tc.active) + d) % len(ids)]
        self.refrescar()

    def action_siguiente(self):
        if isinstance(self.screen, ModalScreen):
            self.screen.focus_next()
        else:
            self._mover(1)

    def action_anterior(self):
        if isinstance(self.screen, ModalScreen):
            self.screen.focus_previous()
        else:
            self._mover(-1)

    def action_agregar(self):
        def listo(r):
            if r:
                try:
                    ejecutor_ = resolver_ejecutor(self.sup.cfg, r["ejecutor"])
                except ValueError as e:
                    self.notify(str(e), severity="error")
                    return
                tid = self.sup.db.agregar(r["titulo"], r["desc"], r["archivos"], ejecutor=ejecutor_)
                self.notify(f"{tid} agregada a la cola")
                if self.sup.terminado:  # el supervisor se había detenido sin trabajo: vuelve a arrancar
                    self.sup.terminado = False
                    self.sup.iniciar()
                self._db_cada = 0
        self.push_screen(NuevaTarea(), listo)

    def action_pausa(self):
        if self.sup.db.meta("pausa") == "1":
            self.sup.reanudar()
            self.notify("Reanudado")
        else:
            self.sup.pausar()
            self.notify("En pausa: lo que corre termina; no se lanza nada nuevo")

    def _slot_visible(self):
        activo = self.query_one(TabbedContent).active
        for i, seg in enumerate(self.seguidores):
            if activo == f"p-ej{i}":
                return seg.slot
        return None

    def action_detener(self):
        s = self._slot_visible()
        if not s or not s.tarea:
            self.notify("Abre la pestaña de un ejecutor que esté trabajando", severity="warning")
            return

        def listo(si):
            if si:
                self.sup.detener(s, "pedido por el usuario desde la interfaz")
        self.push_screen(Confirmar(f"¿Detener {s.tarea['id']} de {s.nombre}? Queda en «Para ti».", "Detener"), listo)

    def action_detener_todo(self):
        def listo(si):
            if si:
                self.sup.detener_todo("pedido por el usuario desde la interfaz")
        self.push_screen(Confirmar("¿Detener todo? Se pausa el harness y se detiene lo que corre.", "Detener todo"),
                         listo)

    def action_reasignar(self):
        """En la pestaña de un ejecutor: su tarea en curso. En Cola: la tarea elegida."""
        s = self._slot_visible()
        tarea = s.tarea if s and s.tarea else None
        if tarea is None and self.query_one(TabbedContent).active == "p-cola":
            tabla = self.query_one("#cola", DataTable)
            if tabla.row_count:
                tarea = self.sup.db.tarea(tabla.get_row_at(tabla.cursor_row)[0])
        if tarea is None:
            self.notify("Abre la pestaña de un ejecutor que trabaja, o elige una tarea en Cola", severity="warning")
            return
        actual = s.nombre if s and s.tarea else (self.sup.db.tarea(tarea["id"]) or {}).get("ejecutor")

        def listo(r):
            if not r:
                return
            try:
                self.notify(self.sup.reasignar(tarea["id"], r["ejecutor"], r["motivo"]))
            except (ValueError, RuntimeError) as e:
                self.notify(str(e), severity="error")
                return
            if self.sup.terminado:
                self.sup.terminado = False
                self.sup.iniciar()
            self._db_cada = 0
        self.push_screen(Reasignar(tarea, actual, [x.nombre for x in self.sup.slots]), listo)

    def action_reintentar(self):
        tabla = self.query_one("#cola", DataTable)
        if self.query_one(TabbedContent).active != "p-cola" or not tabla.row_count:
            self.notify("En la pestaña Cola, elige una tarea bloqueada y pulsa r", severity="warning")
            return
        tid = tabla.get_row_at(tabla.cursor_row)[0]
        t = self.sup.db.tarea(tid)
        if t["estado"] not in ("bloqueada", "fallida"):
            self.notify(f"{tid} no está bloqueada", severity="warning")
            return
        self.sup.db.actualizar(tid, estado="pendiente", max_intentos=(t["intentos"] or 0) + 1)
        self.sup.db.evento("tarea", f"{tid}: el usuario la devuelve a la cola para un intento más", tid)
        if self.sup.terminado:
            self.sup.terminado = False
            self.sup.iniciar()
        self.notify(f"{tid} vuelve a la cola")

    def action_salir(self):
        if not self.sup.ocupados():
            self.sup.parar()
            self.exit()
            return

        def listo(si):
            if si:
                self.sup.detener_todo("cierre de la interfaz", "salida")
                self.notify("Deteniendo a los ejecutores; las tareas vuelven a la cola…")
                self.set_interval(0.3, self._esperar_y_salir)
        n = len(self.sup.ocupados())
        self.push_screen(Confirmar(f"Hay {n} ejecutor(es) trabajando. ¿Detenerlos y salir? Sus tareas vuelven a la cola "
                                   "y se retoman al abrir de nuevo.", "Detener y salir"), listo)

    def _esperar_y_salir(self):
        if not self.sup.ocupados():
            self.sup.db.poner_meta("pausa", "0")
            self.sup.parar()
            self.exit()


def autoprueba():
    """La usa recarga.py antes de aplicar código nuevo: importa todo y monta la interfaz sin pantalla, con una base
    temporal (no toca la cola real ni lanza nada). Código 0 si todo anduvo."""
    import db as dbmod
    cfg = ui.load_config()
    d = tempfile.mkdtemp(prefix="flujo-autoprueba-")
    try:
        sup = Supervisor(datos=d, cfg=cfg, base=dbmod.abrir(d))

        async def correr():
            app = FlujoApp(sup, banner_animado=False, vigilar_codigo=False)
            async with app.run_test(size=(120, 40)) as pilot:
                for tecla in ("2", "1", str(len(sup.slots) + 2)):
                    await pilot.press(tecla)
                    await pilot.pause(0.2)
                sup.parar(esperar=True)
        asyncio.run(correr())
        sup.db.cerrar()
    finally:
        shutil.rmtree(d, ignore_errors=True)
    print("autoprueba ok")
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    ui.load_config()
    if "--autoprueba" in argv:
        sys.exit(autoprueba())
    app = FlujoApp(salir_al_terminar="--salir-al-terminar" in argv)
    app.run()
    sys.exit(app.return_code or 0)


if __name__ == "__main__":
    main()
