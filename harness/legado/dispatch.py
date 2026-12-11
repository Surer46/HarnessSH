"""Tablero en vivo del flujo de trabajo (estilo CLI de IA, en azul).

Lee tasks.js (lo escribe el orquestador), config.json, el progreso en vivo de ejecutor.py (estado/*.vivo.json) y los
CSV de uso (uso-*.csv). No envía nada a ningún agente. Lo único que escribe es la pausa nocturna: a la hora de
cierre de config.json crea estado/PAUSA (salvo tiempo extra), así no hace falta otro vigilante.
Si cambia dispatch.py o ui.py, se reinicia solo con el código nuevo (no hace falta Ctrl+C).

Uso:  python dispatch.py      (tablero; Ctrl+C para salir)

Comandos para el orquestador (escriben tasks.js con la hora del reloj y los eventos en orden):
  python dispatch.py evento "Gemini entregó T23"
  python dispatch.py ronda "Ronda 3: B25 (Claude) + T23 (Gemini)"
  python dispatch.py ejecutor Gemini --fase implementando --bloque T23 --detalle "..." [--evento "..."]
  python dispatch.py para-ti escala-100 --que "..." --por-que "..." --estado pendiente|aviso|hecho
  python dispatch.py pausa ["motivo"] | reanudar | extension | fin-extension
  python dispatch.py esperar estado:gemini-T23 [archivo:<ruta>] [verificacion:b25] [--max-min 120]
        espera hasta que aparezca o se actualice lo indicado (lo primero que ocurra) y resume el resultado
  python dispatch.py fila gemini-T23 [gemini-T23b ...]
        filas de la tabla de la auditoría (ejecutor, modelo, esfuerzo, conversación, tokens, duración) desde el estado
  python dispatch.py detener gemini-T23 ["motivo"]     (o verificacion-<nombre>)
        detiene de forma limpia un turno de ejecutor.py o una batería de verificar.py en curso
  python dispatch.py nuevo-proyecto <carpeta de datos> --nombre "Proyecto X" --repo <carpeta del repo>
        prepara los datos de otro proyecto (config.json, estado/, logs/); el código sigue siendo este
  python dispatch.py revisar
        diagnóstico del harness: configuración, CLI, toolchain, restos de turnos, pausa y tasks.js
  python dispatch.py uso [--dias 7]
        tokens por día, ejecutor y bloque, de los turnos lanzados con ejecutor.py (para medir la cuota)
"""
import argparse
import csv
import datetime
import glob
import json
import os
import shutil
import subprocess
import sys
import time

from harness.comun import rutas, ui

from harness.hooks import sesion

TASKS = os.path.join(ui.DATOS, "tasks.js")
CODIGO = [rutas.archivo("harness", *x) for x in (("legado", "dispatch.py"), ("comun", "ui.py"), ("hooks", "sesion.py"))]
GIT_CADA = 20  # segundos entre lecturas de git para el resumen de la rama de cada sesión
VIVO_VIEJO = 60  # segundos sin actualizarse para dar por muerto un progreso en vivo

# fase -> (indicador, color). Indicador "pensando" = rombo, "comando" = arco, o un símbolo fijo.
FASES = {
    "planeando": ("pensando", "marca_clara"),
    "plan": ("pensando", "marca_clara"),
    "pensando": ("pensando", "marca_clara"),
    "implementando": ("comando", "marca"),
    "trabajando": ("pensando", "marca_clara"),
    "ejecutando": ("comando", "cielo"),
    "verificando": ("comando", "marca"),
    "esperando respuesta": ("◌", "aviso"),
    "esperando entregas": ("○", "tenue"),
    "libre": ("○", "tenue"),
    "entregado": ("●", "ok"),
    "integrado": ("✔", "ok"),
    "bloqueado": ("✖", "error"),
}


VACIO = {"actualizado": "", "ronda": "", "ejecutores": [], "para_ti": [], "eventos": []}


def load():
    """Contenido de tasks.js. Si todavía no existe (proyecto nuevo), un tablero vacío."""
    if not os.path.exists(TASKS):
        return json.loads(json.dumps(VACIO))
    with open(TASKS, encoding="utf-8") as f:
        text = f.read()
    if "{" not in text or "}" not in text:
        raise ValueError("no tiene el objeto «window.FLUJO = { ... }»")
    try:
        return json.loads(text[text.index("{"): text.rindex("}") + 1])
    except ValueError as e:
        raise ValueError(f"JSON inválido ({e})") from None


def leer_vivos():
    """Turnos de ejecutor.py en curso: estado/*.vivo.json actualizados hace menos de VIVO_VIEJO segundos."""
    vivos = []
    for path in glob.glob(os.path.join(ui.DATOS, "estado", "*.vivo.json")):
        try:
            with open(path, encoding="utf-8") as f:
                v = json.load(f)
        except (OSError, ValueError):
            continue
        if time.time() - v.get("actualizado", 0) < VIVO_VIEJO:
            vivos.append(v)
    return vivos


def uso_de_hoy(ahora=None):
    """Por ejecutor: [tokens de hoy, turnos de hoy, tokens de las últimas 5 h], sumando uso-*.csv (turnos de
    ejecutor.py y turnos de sesiones de Claude Code con hooks). Las 5 h son la ventana de cuota de Claude."""
    ahora = ahora or datetime.datetime.now()
    hoy, hace5 = ahora.date().isoformat(), (ahora - datetime.timedelta(hours=5)).isoformat(timespec="seconds")
    res = {}
    for path in sorted(glob.glob(os.path.join(ui.DATOS, "uso-*.csv"))):
        nombre = os.path.basename(path)[4:-4].capitalize()
        try:
            with open(path, encoding="utf-8", newline="") as f:
                for row in csv.DictReader(f):
                    fin, tok = row.get("fin", ""), int(row.get("total_tokens") or 0)
                    if fin.startswith(hoy) or fin >= hace5:
                        tot = res.setdefault(nombre, [0, 0, 0])
                        if fin.startswith(hoy):
                            tot[0] += tok
                            tot[1] += 1
                        if fin >= hace5:
                            tot[2] += tok
        except (OSError, ValueError):
            continue
    return res


def con_vivos(ejecutores, vivos, sesiones=(), gits=None):
    """Mezcla el progreso en vivo con lo que escribió el orquestador.

    - Un turno de ejecutor.py o una batería de verificar.py en curso (vivos) manda en fase y detalle.
    - Una sesión interactiva con hooks (sesiones) manda en la fase si su último evento es más nuevo que el último
      cambio de fase escrito a mano; su acción y el resumen de git de su carpeta van aparte («ahora» y «git»), así no
      se pierde el detalle del orquestador.
    """
    out = [dict(e) for e in ejecutores]

    def fila(nombre, terminal):
        e = next((x for x in out if x.get("nombre", "").lower() == nombre.lower()), None)
        if e is None:
            e = {"nombre": nombre, "terminal": terminal}
            out.append(e)
        return e

    for s in sesiones:
        e = fila(s.get("nombre", ""), "Claude Code (hooks)")
        if s.get("actualizado", 0) >= e.get("cambio", 0) and s.get("fase"):
            e["fase"] = s["fase"]
        dur = ""
        if s.get("inicio") and s.get("fase") in ("trabajando", "ejecutando"):
            seg = int(time.time() - s["inicio"])
            dur = f" · {seg // 60}m {seg % 60:02d}s"
        ctx = f" · contexto {s['contexto'] // 1000} k" if s.get("contexto") else ""
        if s.get("accion"):
            e["ahora"] = s["accion"] + dur + ctx
        if gits and s.get("cwd") in gits and gits[s["cwd"]]:
            e["git"] = gits[s["cwd"]]
    for v in vivos:
        dur = int(time.time() - v.get("inicio", time.time()))
        cambios = f" · +{v.get('añadidas', 0)} -{v.get('quitadas', 0)} en {v.get('archivos', 0)}" if v.get("archivos") else ""
        avance = v.get("resumen") or f"{v.get('acciones', 0)} acciones{cambios}"
        vivo = {"fase": v.get("fase") or ("ejecutando" if v.get("tipo") == "comando" else "trabajando"),
                "detalle": f"{v.get('accion', '')} · {avance} · {dur // 60}m {dur % 60:02d}s",
                "bloque": v.get("bloque", ""), "modelo": v.get("modelo", ""), "esfuerzo": v.get("esfuerzo", "")}
        vivo = {k: x for k, x in vivo.items() if x}  # lo vacío no borra lo que escribió el orquestador
        e = next((x for x in out if x.get("nombre", "").lower() == v.get("nombre", "").lower()), None)
        if e:
            e.update(vivo)
            e.pop("ahora", None)  # el turno en curso ya dice qué hace
        else:
            out.append(dict(vivo, nombre=v.get("nombre", ""), terminal=f"ejecutor.py --cli {v.get('cli', '')}"))
    return out


def gits_de(sesiones, cache, base="main"):
    """Resumen de git de la carpeta de cada sesión, leído como mucho cada GIT_CADA segundos por carpeta."""
    res = {}
    for s in sesiones:
        cwd = s.get("cwd")
        if not cwd:
            continue
        hora, texto = cache.get(cwd, (0, ""))
        if time.time() - hora >= GIT_CADA:
            texto = sesion.resumen_git(cwd, base)
            cache[cwd] = (time.time(), texto)
        res[cwd] = texto
    return res


def render(cfg, data, t, vivos=(), uso=None, sesiones=(), gits=None):
    # Ancho real de la pestaña, con un margen de 3 columnas para que el borde nunca salte de renglón.
    width = max(36, min(shutil.get_terminal_size((100, 40)).columns - 3, 110))
    inner = width - 4
    R, B = ui.RESET, ui.BOLD
    out = []
    rows_total = shutil.get_terminal_size((100, 40)).lines
    top, bottom, w = ui.banner("FLUJO")
    if rows_total >= 32 and width >= w + 4:
        out += ["  " + top, "  " + bottom]

    # Encabezado
    # Todo texto va partido al ancho de la caja: en una pestaña angosta nada debe salirse del borde.
    titulo, subtitulo = f"◆ {cfg['proyecto']}", cfg.get("subtitulo", "")
    if len(titulo) + 2 + len(subtitulo) <= inner:
        head = [f"{B}{ui.c('marca')}{titulo}{R}  {ui.c('tenue')}{subtitulo}{R}"]
    else:
        head = [f"{B}{ui.c('marca')}{ln}{R}" for ln in ui.wrap(titulo, inner)]
        head += [f"{ui.c('tenue')}{ln}{R}" for ln in ui.wrap(subtitulo, inner) if ln]
    if data.get("ronda"):
        head += [f"{ui.c('texto')}{ln}{R}" for ln in ui.wrap(data["ronda"], inner)]
    if uso:
        partes = [f"{n} {v[0]:,} ({v[1]} turno{'s' if v[1] != 1 else ''}; 5 h: {v[2]:,})" for n, v in uso.items()]
        for ln in ui.wrap("Tokens hoy · " + " · ".join(partes), inner):
            head.append(f"{ui.c('ia')}{ln}{R}")
    out += ui.box(head, width, color="marca_oscura")
    if ui.extension_activa() and not os.path.exists(ui.PAUSA):
        corte = (cfg.get("horario") or {}).get("cierre_desde", "nocturno")
        out += ui.box([f"{B}{ui.c('marca_clara')}⏵ Tiempo extra{R}  {ui.c('texto')}el usuario dio más tiempo esta noche{R}",
                       f"{ui.c('tenue')}El corte de las {corte} no aplica hasta que el usuario diga que se finaliza.{R}"], width, color="marca")
    if os.path.exists(ui.PAUSA):
        out += ui.box([f"{B}{ui.c('aviso')}⏸ En pausa{R}  {ui.c('texto')}{ui.motivo_pausa()}{R}",
                       f"{ui.c('tenue')}Nada nuevo arranca. Se reanuda cuando escribas que retomamos.{R}"], width, color="aviso")

    # Para ti
    pend = [x for x in data.get("para_ti", []) if x.get("estado") == "pendiente"]
    lines = []
    for x in data.get("para_ti", []):
        est = x.get("estado", "")
        if est == "hecho":
            continue
        mark, col = ("▶", "aviso") if est == "pendiente" else ("·", "tenue")
        first = True
        for ln in ui.wrap(x.get("que", ""), inner - 4):
            lines.append(f"{ui.c(col)}{mark if first else ' '}{R}  {ui.c('texto') if est == 'pendiente' else ui.c('tenue')}{ln}{R}")
            first = False
        for ln in ui.wrap(x.get("por_que", ""), inner - 4):
            lines.append(f"   {ui.c('tenue')}{ln}{R}")
    if not lines:
        lines = [f"{ui.c('ok')}✔  Nada que hacer por ahora{R}"]
    titulo = f"Para ti · {len(pend)} pendiente{'s' if len(pend) != 1 else ''}" if pend else "Para ti"
    out += ui.box(lines, width, title=titulo, color="aviso" if pend else "borde")

    # Ejecutores
    # Sin columnas fijas: cada dato en su renglón, con separadores, para que en pantalla chica nada se junte.
    lines, sub = [], inner - 4
    for i, e in enumerate(con_vivos(data.get("ejecutores", []), vivos, sesiones, gits)):
        fase = e.get("fase", "")
        sym, col = FASES.get(fase, ("·", "tenue"))
        if sym in ("pensando", "comando"):
            sym = ui.spinner(sym, t)
        if i:
            lines.append("")
        lines.append(f"{ui.c(col)}{sym}{R}  {B}{ui.c('texto')}{e.get('nombre', '')}{R}  {ui.c('tenue')}·{R}  {ui.c(col)}{fase}{R}")
        if e.get("bloque") and e.get("bloque") != "-":
            lines.append(f"    {ui.c('tenue')}Bloque{R} {B}{ui.c('marca_clara')}{e['bloque']}{R}")
        meta = [x for x in (e.get("terminal", ""), e.get("modelo", ""),
                            f"esfuerzo {e['esfuerzo']}" if e.get("esfuerzo") else "") if x]
        for ln in ui.wrap(" · ".join(meta), sub):
            lines.append(f"    {ui.c('ia')}{ln}{R}")
        for ln in ui.wrap(e.get("detalle", ""), sub):
            lines.append(f"    {ui.c('tenue')}{ln}{R}")
        if e.get("ahora"):
            for j, ln in enumerate(ui.wrap(e["ahora"], sub - 2)):
                lines.append(f"    {ui.c(col)}{'›' if j == 0 else ' '}{R} {ui.c('texto')}{ln}{R}")
        for ln in ui.wrap(e.get("git", ""), sub - 2):
            lines.append(f"    {ui.c('tenue')}git {ln}{R}")
    out += ui.box(lines or [f"{ui.c('tenue')}Sin ejecutores todavía · dispatch.py ejecutor <nombre> ...{R}"],
                  width, title="Ejecutores")

    # Eventos: solo los que quepan en lo que queda de pantalla (los más recientes), para no hacer scroll nunca.
    rows = shutil.get_terminal_size((100, 40)).lines
    pie = (f"actualizado {data.get('actualizado', '?')} · {ui.SPIN_PENSANDO[1]} pensando · "
           f"{ui.SPIN_COMANDO[0]} comando · Ctrl+C para salir")
    footer = [f"  {ui.c('tenue')}{ln}{R}" for ln in ui.wrap_por_partes(pie, width - 2)]
    budget = rows - 1 - len(out) - len(footer) - 2  # 1 de margen, el pie, 2 bordes de la caja
    if budget >= 1:
        lines = []
        for ev in reversed(data.get("eventos", [])):
            chunk, first = [], True
            for ln in ui.wrap(ev.get("texto", ""), inner - 8):
                hora = ev.get("hora", "") if first else ""
                chunk.append(f"{ui.c('marca_clara')}{hora:<6}{R}  {ui.c('texto')}{ln}{R}")
                first = False
            if len(lines) + len(chunk) > budget:
                break
            lines = chunk + lines
        out += ui.box(lines or [f"{ui.c('tenue')}Sin eventos{R}"], width, title="Últimos eventos")
    out += footer
    return out[: max(1, rows - 1)]


def draw(lines):
    """Dibuja en la pantalla alterna, desde la esquina, sin pasar del alto: nunca hace scroll."""
    sys.stdout.write("\033[H" + "\n".join(ln + "\033[K" for ln in lines) + "\033[J")
    sys.stdout.flush()


def codigo_cambio(antes):
    ahora = [os.path.getmtime(p) for p in CODIGO if os.path.exists(p)]
    return ahora != antes, ahora


def codigo_valido():
    """True si dispatch.py y ui.py compilan: no se recarga con un archivo a medio guardar o con un error."""
    for p in CODIGO:
        try:
            with open(p, encoding="utf-8") as f:
                compile(f.read(), p, "exec")
        except (OSError, SyntaxError, ValueError):
            return False
    return True


# ----------------------------------------------------------------------------------------------- comandos

ENCABEZADO = ("// Estado del flujo de trabajo. Lo actualiza el orquestador con «python dispatch.py <comando>».\n"
              "// Los eventos van en orden: el más reciente al final.\n")


def reloj():
    return datetime.datetime.now()


def guardar(data):
    """Escribe tasks.js de una vez (archivo temporal y reemplazo), con la hora de actualización del reloj."""
    data["actualizado"] = reloj().strftime("%Y-%m-%d %H:%M")
    tmp = TASKS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(ENCABEZADO + "window.FLUJO = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n")
    ui.reemplazar(tmp, TASKS)


def agregar_evento(data, texto):
    data.setdefault("eventos", []).append({"hora": reloj().strftime("%H:%M"), "texto": texto})
    data["eventos"] = data["eventos"][-60:]  # el tablero solo muestra los últimos; no crece sin fin


def ruta_objetivo(obj):
    tipo, _, valor = obj.partition(":")
    if tipo == "estado":
        return os.path.join(ui.DATOS, "estado", valor + ".json")
    if tipo == "verificacion":
        return os.path.join(ui.DATOS, "estado", f"verificacion-{valor}.json")
    if tipo == "archivo":
        return valor
    sys.exit(f"esperar {obj}: usa estado:, verificacion: o archivo:")


def resumen_resultado(path):
    """Una línea con lo importante de un estado de ejecutor.py o de verificar.py."""
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return ""
    if "pasos" in d:  # verificar.py
        malos = [p["paso"] for p in d["pasos"] if p.get("codigo") != 0]
        return (f"verificación {d.get('nombre')}: {'todo en verde' if d.get('ok') else 'con fallos'} "
                f"({len(d['pasos'])}/{d.get('total')} pasos{'; fallaron: ' + ', '.join(malos) if malos else ''})")
    if "status" in d:  # ejecutor.py
        cambios = d.get("cambios") or {}
        mas = sum(v.get("añadidas", 0) for v in cambios.values())
        menos = sum(v.get("quitadas", 0) for v in cambios.values())
        return (f"{d.get('cli', '')} {d.get('bloque')}: {d.get('status')} (código {d.get('exit_code')}) · "
                f"{(d.get('uso') or {}).get('total_tokens', 0):,} tokens · {d.get('duracion_s')} s · "
                f"+{mas} -{menos} en {len(cambios)} archivos")
    return ""


def esperar(objetivos, max_min):
    """Bloquea hasta que uno de los objetivos aparezca o cambie después de empezar a esperar. Código 0 si llegó,
    2 si se acabó el tiempo. Reemplaza a los bucles «until ...; do sleep» del orquestador."""
    inicio = time.time()
    rutas = {o: ruta_objetivo(o) for o in objetivos}
    previas = {o: (os.path.getmtime(r) if os.path.exists(r) else None) for o, r in rutas.items()}
    while True:
        for o, r in rutas.items():
            if os.path.exists(r) and os.path.getmtime(r) != previas[o]:
                time.sleep(1)  # que termine de escribirse
                print(f"{reloj():%H:%M:%S} llegó {o}")
                res = resumen_resultado(r)
                if res:
                    print(res)
                return 0
        if max_min and time.time() - inicio > max_min * 60:
            print(f"{reloj():%H:%M:%S} sin novedad tras {max_min:g} min: {', '.join(objetivos)}")
            return 2
        time.sleep(5)


def nuevo_proyecto(carpeta, nombre, repo, subtitulo):
    """Crea la carpeta de datos de otro proyecto. Copia de la configuración actual lo que no depende del proyecto
    (ejecutores, horario, paleta) y deja la sección «verificacion» como plantilla marcada para revisar."""
    carpeta, repo = os.path.abspath(carpeta), os.path.abspath(repo)
    if os.path.exists(os.path.join(carpeta, "config.json")):
        print(f"Ya existe {os.path.join(carpeta, 'config.json')}: no se toca.")
        return 1
    if not os.path.isdir(repo):
        print(f"Aviso: el repo {repo} no existe todavía.")
    hay_actual = os.path.exists(os.path.join(ui.DATOS, "config.json"))
    actual = ui.load_config() if hay_actual else {}
    cfg = {"proyecto": nombre, "subtitulo": subtitulo, "repo": repo,
           "cli_por_omision": actual.get("cli_por_omision") or ui.PLANTILLA["cli_por_omision"],
           "ejecutores": actual.get("ejecutores") or ui.PLANTILLA["ejecutores"]}
    # La verificación no se copia: depende del lenguaje y las herramientas de cada proyecto.
    cfg["verificacion"] = dict(ui.PLANTILLA["verificacion"], _nota=ui.NOTA_VERIFICACION)
    cfg["horario"] = actual.get("horario") or ui.PLANTILLA["horario"]
    if actual.get("paleta"):
        cfg["paleta"] = actual["paleta"]
    for sub in ("", "estado", "logs"):
        os.makedirs(os.path.join(carpeta, sub), exist_ok=True)
    with open(os.path.join(carpeta, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    lanzador = ui.escribir_lanzador(carpeta)
    print(f"Datos de «{nombre}» creados en {carpeta}")
    print("Siguientes pasos:")
    print(f"  & '{lanzador}' tablero revisar   # ajustar config.json hasta que diga «Todo listo»")
    print(f"  & '{lanzador}'                   # tablero de ese proyecto")
    print("El lanzador fija FLUJO_DATOS solo para su comando: no afecta a otras pestañas ni a otros proyectos.")
    return 0


def revisar():
    """Diagnóstico rápido. Código 0 si no hay problemas (los avisos no cuentan), 1 si hay alguno."""
    R = ui.RESET
    problemas, avisos = 0, 0

    def linea(nivel, texto):
        nonlocal problemas, avisos
        sym, col = {"ok": ("✔", "ok"), "aviso": ("!", "aviso"), "mal": ("✖", "error")}[nivel]
        problemas += nivel == "mal"
        avisos += nivel == "aviso"
        print(f"  {ui.c(col)}{sym}{R} {texto}")

    print(f"{ui.c('marca')}▌{R} {ui.BOLD}Revisión del harness{R}  {ui.c('tenue')}{reloj():%H:%M}{R}")
    print(f"  {ui.c('tenue')}código {ui.HERE}{R}")
    print(f"  {ui.c('tenue')}datos  {ui.DATOS}{' (FLUJO_DATOS)' if os.environ.get('FLUJO_DATOS') else ''}{R}")
    if not os.path.isdir(ui.DATOS):
        linea("mal", f"la carpeta de datos no existe: {ui.DATOS}")
    cfg_path = os.path.join(ui.DATOS, "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            json.load(f)
        linea("ok", "config.json se lee bien")
    except (OSError, ValueError) as e:
        linea("mal", f"config.json: {e}")
    cfg = ui.load_config()

    repo = cfg.get("repo", "")
    linea("ok" if repo and os.path.isdir(repo) else "mal", f"repo: {repo or '(sin definir)'}")

    import shutil as _sh
    for clave, conf in (cfg.get("ejecutores") or {}).items():
        exe = conf.get("exe", clave)
        ruta = exe if os.path.exists(exe) else _sh.which(exe)
        linea("ok" if ruta else "mal", f"ejecutor {clave}: {exe}{'' if ruta else ' (no se encuentra)'} · modelo {conf.get('modelo', '?')}")
        if clave == "claude" and not conf.get("permitidos"):
            linea("aviso", "ejecutor claude sin «permitidos»: en modo automático se negará todo comando que pida aprobación")
    if cfg.get("cli_por_omision") not in (cfg.get("ejecutores") or {}):
        linea("mal", f"cli_por_omision «{cfg.get('cli_por_omision')}» no está en ejecutores")

    ver = ui.verificacion(cfg)
    if ver.get("_nota"):
        linea("aviso", f"verificacion: {ver['_nota']}")
    if not ver:
        linea("aviso", "sin sección «verificacion»: verificar.py no podrá correr")
    else:
        for d in ver.get("path_extra", []):
            linea("ok" if os.path.isdir(os.path.expandvars(d)) else "mal", f"toolchain: {d}")
        candado = ver.get("candado", "")
        if candado and os.path.exists(candado):
            edad = (time.time() - os.path.getmtime(candado)) / 60
            linea("aviso", f"candado ocupado desde hace {edad:.0f} min: {candado}")
        elif candado:
            linea("ok" if os.path.isdir(os.path.dirname(candado)) else "mal", f"candado libre: {candado}")
        else:
            linea("aviso", "sin candado: las baterías no esperan turno (bien solo si nada más corre pruebas)")
        linea("ok", f"compilar: {' '.join(ver['compilar'])}" if ver.get("compilar")
              else "sin paso de compilación (bien si el lenguaje no lo necesita)")
        if ver.get("pruebas"):
            linea("ok", f"pruebas automáticas: {' '.join(ver['pruebas'])}")
        else:
            linea("mal", "sin pruebas automáticas (verificacion.pruebas): ningún bloque se acepta sin ellas; si el "
                         "proyecto aún no tiene, el primer bloque las crea")
        linea("ok", f"pruebas de interfaz: {' '.join(ver['interfaz'])}" if ver.get("interfaz")
              else "sin pruebas de interfaz (bien si el proyecto no tiene interfaz)")
        for d in ver.get("variantes", []):
            linea("ok" if os.path.isdir(os.path.join(repo, d)) else "aviso", f"variante {d}"
                  + ("" if os.path.isdir(os.path.join(repo, d)) else " (la carpeta no existe todavía)"))

    for s in cfg.get("sesiones", []):
        falta = sesion.problemas_de(s.get("carpeta", ""), s.get("nombre", ""))
        linea("aviso" if falta else "ok", f"sesión {s.get('nombre')}: "
              + ("; ".join(falta) + " · se arregla con «flujo.cmd hook --instalar <nombre> --carpeta <carpeta>»"
                 if falta else f"hooks y compactación en {s.get('carpeta')}"))
    est = os.path.join(ui.DATOS, "estado")
    for path in glob.glob(os.path.join(est, "*.vivo.json")):
        viejo = time.time() - os.path.getmtime(path) > VIVO_VIEJO
        linea("aviso" if viejo else "ok", f"{os.path.basename(path)}: "
              + ("resto de un turno que ya no corre (se puede borrar)" if viejo else "turno en curso"))
    for path in glob.glob(os.path.join(est, "*.detener")) + glob.glob(os.path.join(est, "*.ajustes.json")):
        linea("aviso", f"{os.path.basename(path)}: resto de un turno anterior (se puede borrar)")

    if os.path.exists(ui.PAUSA):
        linea("aviso", f"flujo en pausa: {ui.motivo_pausa()} · se quita con «dispatch.py reanudar»")
    else:
        linea("ok", "sin pausa")
    if ui.extension_activa():
        linea("aviso", "tiempo extra activo (el corte nocturno no aplica) · se quita con «dispatch.py fin-extension»")
    h = cfg.get("horario") or {}
    linea("ok" if h.get("cierre_desde") and h.get("todo_detenido") else "aviso",
          f"horario: nada nuevo desde {h.get('cierre_desde', '?')}, todo detenido a {h.get('todo_detenido', '?')}")

    try:
        data = load()
        linea("ok", f"tasks.js: {len(data.get('ejecutores', []))} ejecutores, "
              f"{sum(1 for x in data.get('para_ti', []) if x.get('estado') == 'pendiente')} pendientes para el usuario, "
              f"actualizado {data.get('actualizado') or '(nunca)'}")
    except (OSError, ValueError) as e:
        linea("mal", f"tasks.js no se puede leer: {e}")

    ok = problemas == 0
    print(f"{ui.c('ok' if ok else 'error')}▌{R} {'Todo listo' if ok else f'{problemas} problema(s)'}"
          f"{f' · {avisos} aviso(s)' if avisos else ''}")
    return 0 if ok else 1


def miles(n):
    """382774 -> «382 774», como en las auditorías."""
    return f"{int(n):,}".replace(",", " ")


def filas_auditoria(turnos):
    """Encabezado y una fila por turno para la tabla de la auditoría, más el detalle de tokens y cambios."""
    cfg = ui.load_config()
    print("| Bloque | Ejecutor | Modelo y esfuerzo | Cómo se lanzó | Tokens (total · caché) | Duración |")
    print("|---|---|---|---|---|---|")
    notas = []
    for turno in turnos:
        path = os.path.join(ui.DATOS, "estado", turno + ".json")
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            if not fila_desde_csv(turno, cfg, notas):
                print(f"| {turno} | (sin estado/{turno}.json ni filas en uso-*.csv) | | | | |")
            continue
        cli = d.get("cli") or turno.split("-", 1)[0]
        nombre = (cfg.get("ejecutores", {}).get(cli, {}) or {}).get("nombre", cli.capitalize())
        conv, tipo, script = d.get("conversation_id", ""), "conversación", "flujo/neon.py"  # logs anteriores al 2026-12-01
        try:  # la primera línea del log dice si el turno continuó una conversación (logs desde el 2026-12-01)
            with open(d.get("log", ""), encoding="utf-8") as f:
                inicio = json.loads(f.readline())
            if inicio.get("event") == "ejecutor_inicio":
                tipo = "misma conversación" if inicio.get("conv") else "conversación nueva"
                script = f"flujo/ejecutor.py --cli {cli}"
        except (OSError, ValueError):
            pass
        como = f"`{script}`, {tipo} `{conv[:8]}`"
        uso = d.get("uso") or {}
        seg = int(round(d.get("duracion_s") or 0))
        print(f"| {d.get('bloque')} | {nombre} | `{d.get('modelo')}` ({d.get('esfuerzo')}) | {como} | "
              f"{miles(uso.get('total_tokens', 0))} · {miles(uso.get('cache_read_tokens', 0))} | {seg // 60} min {seg % 60} s |")
        cambios = d.get("cambios") or {}
        extra = (f"- **{d.get('bloque')}:** entrada {miles(uso.get('input_tokens', 0))}, salida "
                 f"{miles(uso.get('output_tokens', 0))}, razonamiento {miles(uso.get('thinking_tokens', 0))}; "
                 f"estado `{d.get('status')}`, código {d.get('exit_code')}")
        if cambios:
            extra += (f"; +{sum(v.get('añadidas', 0) for v in cambios.values())} "
                      f"-{sum(v.get('quitadas', 0) for v in cambios.values())} líneas en {len(cambios)} "
                      f"archivo{'s' if len(cambios) != 1 else ''}")
        if d.get("negados"):
            extra += f"; {len(d['negados'])} acciones negadas por permisos"
        notas.append(extra + ".")
    if notas:
        print()
        print("\n".join(notas))


def fila_desde_csv(turno, cfg, notas):
    """Fila de la auditoría para un bloque de una sesión interactiva (sin estado/<turno>.json): suma sus turnos de
    uso-<prefijo>.csv. «claude-B25» suma las filas de uso-claude.csv con bloque B25."""
    prefijo, _, bloque = turno.partition("-")
    path = os.path.join(ui.DATOS, f"uso-{prefijo}.csv")
    try:
        with open(path, encoding="utf-8", newline="") as f:
            rows = [r for r in csv.DictReader(f) if r.get("bloque") == bloque]
    except OSError:
        return False
    if not rows:
        return False
    nombre = (cfg.get("ejecutores", {}).get(prefijo, {}) or {}).get("nombre", prefijo.capitalize())
    suma = lambda k: sum(int(float(r.get(k) or 0)) for r in rows)
    seg = sum(float(r.get("duracion_s") or 0) for r in rows)
    convs = sorted({r.get("conversation_id", "")[:8] for r in rows if r.get("conversation_id")})
    modelos = " / ".join(dict.fromkeys(f"`{r.get('modelo')}` ({r.get('esfuerzo') or '?'})" for r in rows))
    print(f"| {bloque} | {nombre} | {modelos} | sesión interactiva, {len(rows)} turno{'s' if len(rows) != 1 else ''}, "
          f"conversación {', '.join(f'`{c}`' for c in convs)} | {miles(suma('total_tokens'))} · "
          f"{miles(suma('cache_read_tokens'))} | {int(seg) // 60} min {int(seg) % 60} s |")
    notas.append(f"- **{bloque}:** entrada {miles(suma('input_tokens'))}, salida {miles(suma('output_tokens'))}, "
                 f"razonamiento {miles(suma('thinking_tokens'))}; tiempo sumado de los turnos (sin las esperas).")
    return True


def reporte_uso(dias):
    """Tokens por día y ejecutor, con el detalle por bloque, de los últimos `dias` días (uso-*.csv)."""
    desde = (datetime.date.today() - datetime.timedelta(days=dias - 1)).isoformat()
    filas = []
    for path in sorted(glob.glob(os.path.join(ui.DATOS, "uso-*.csv"))):
        cli = os.path.basename(path)[4:-4].capitalize()
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                if row.get("fin", "")[:10] >= desde:
                    filas.append((row["fin"][:10], cli, row))
    if not filas:
        print(f"Sin turnos registrados en los últimos {dias} días.")
        return
    R = ui.RESET
    total = 0
    for dia in sorted({x[0] for x in filas}):
        print(f"{ui.c('marca_clara')}{dia}{R}")
        for cli in sorted({x[1] for x in filas if x[0] == dia}):
            rows = [r for d, c, r in filas if d == dia and c == cli]
            tok = sum(int(r.get("total_tokens") or 0) for r in rows)
            seg = sum(float(r.get("duracion_s") or 0) for r in rows)
            total += tok
            print(f"  {ui.BOLD}{cli:<12}{R} {tok:>12,} tokens  {len(rows)} turno{'s' if len(rows) != 1 else ''}  "
                  f"{int(seg // 60)} min")
            # Un renglón por bloque (las sesiones con hooks dejan un turno por cada respuesta).
            for bloque in dict.fromkeys(r.get("bloque", "") for r in rows):
                rb = [r for r in rows if r.get("bloque", "") == bloque]
                ult = rb[-1]
                print(f"    {ui.c('tenue')}{ult.get('fin', '')[11:16]}  {bloque or '(sin bloque)':<12} "
                      f"{sum(int(r.get('total_tokens') or 0) for r in rb):>10,}  {len(rb)} turno{'s' if len(rb) != 1 else ''}"
                      f" · {ult.get('modelo', '')} · {ult.get('esfuerzo', '')} · {ult.get('estado', '')}{R}")
    print(f"{ui.c('ia')}Total {total:,} tokens en {len(filas)} turnos (últimos {dias} días){R}")


def comandos(argv):
    ap = argparse.ArgumentParser(prog="dispatch.py", description="Actualiza el tablero (tasks.js).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("evento").add_argument("texto")
    sub.add_parser("ronda").add_argument("texto")
    e = sub.add_parser("ejecutor")
    e.add_argument("nombre")
    for campo in ("fase", "bloque", "detalle", "modelo", "esfuerzo", "terminal", "evento"):
        e.add_argument("--" + campo)
    e.add_argument("--quitar", action="store_true", help="quita ese ejecutor del tablero")
    t = sub.add_parser("para-ti")
    t.add_argument("id")
    t.add_argument("--que")
    t.add_argument("--por-que", dest="por_que")
    t.add_argument("--estado", choices=("pendiente", "aviso", "hecho"))
    sub.add_parser("pausa").add_argument("motivo", nargs="?", default="pausa pedida por el usuario")
    sub.add_parser("reanudar")
    sub.add_parser("extension")
    sub.add_parser("fin-extension")
    w = sub.add_parser("esperar")
    w.add_argument("objetivos", nargs="+", help="estado:<prefijo>-<bloque>, verificacion:<nombre> o archivo:<ruta>")
    w.add_argument("--max-min", type=float, default=0, help="minutos máximos de espera (0 = sin límite)")
    sub.add_parser("uso").add_argument("--dias", type=int, default=7)
    sub.add_parser("revisar")
    n = sub.add_parser("nuevo-proyecto")
    n.add_argument("carpeta", help="carpeta de datos del proyecto nuevo (se crea)")
    n.add_argument("--nombre", required=True)
    n.add_argument("--repo", required=True, help="carpeta del repo del proyecto")
    n.add_argument("--subtitulo", default="orquestación de bloques")
    d = sub.add_parser("detener")
    d.add_argument("turno", help="<prefijo>-<bloque> o verificacion-<nombre>, como en estado/")
    d.add_argument("motivo", nargs="?", default="pedido del orquestador")
    sub.add_parser("fila").add_argument("turnos", nargs="+", help="<prefijo>-<bloque>, como en estado/")
    a = ap.parse_args(argv)

    if a.cmd == "detener":
        vivo = os.path.join(ui.DATOS, "estado", a.turno + ".vivo.json")
        if not os.path.exists(vivo):
            print(f"{a.turno}: no hay nada en curso con ese nombre (falta estado/{a.turno}.vivo.json).")
            return
        with open(os.path.join(ui.DATOS, "estado", a.turno + ".detener"), "w", encoding="utf-8") as f:
            f.write(a.motivo)
        print(f"{a.turno}: pedido de parada enviado; se detiene en unos segundos.")
        return
    if a.cmd == "nuevo-proyecto":  # (aquí es normal no tener datos todavía)
        sys.exit(nuevo_proyecto(a.carpeta, a.nombre, a.repo, a.subtitulo))
    if a.cmd == "revisar":
        sys.exit(revisar())
    if a.cmd == "fila":
        filas_auditoria(a.turnos)
        return
    if a.cmd == "uso":
        reporte_uso(a.dias)
        return
    if a.cmd == "esperar":
        sys.exit(esperar(a.objetivos, a.max_min))
    if a.cmd == "pausa":
        ui.pausar(a.motivo)
        print(f"Pausa creada: {ui.motivo_pausa()}")
        return
    if a.cmd == "reanudar":
        try:
            os.remove(ui.PAUSA)
            print("Pausa quitada: el flujo sigue.")
        except OSError:
            print("No había pausa.")
        return
    if a.cmd == "extension":
        os.makedirs(os.path.dirname(ui.EXTENSION), exist_ok=True)
        with open(ui.EXTENSION, "w", encoding="utf-8") as f:
            f.write(f"{reloj():%Y-%m-%d %H:%M} el usuario dio más tiempo\n")
        print("Tiempo extra activo: el corte de las 02:45 no aplica hasta fin-extension (o 24 h).")
        return
    if a.cmd == "fin-extension":
        try:
            os.remove(ui.EXTENSION)
            print("Tiempo extra terminado.")
        except OSError:
            print("No había tiempo extra.")
        return

    data = load()
    if a.cmd == "evento":
        agregar_evento(data, a.texto)
    elif a.cmd == "ronda":
        data["ronda"] = a.texto
    elif a.cmd == "ejecutor":
        lista = data.setdefault("ejecutores", [])
        ej = next((x for x in lista if x.get("nombre", "").lower() == a.nombre.lower()), None)
        if a.quitar:
            if ej is None:
                sys.exit(f"ejecutor «{a.nombre}» no está en el tablero (hay: {', '.join(x.get('nombre', '') for x in lista)}).")
            lista.remove(ej)
        elif ej is None:
            # Un nombre nuevo que comparte la primera palabra con otro casi siempre es el mismo ejecutor escrito
            # distinto («Gemini» y «Gemini 4 Neon»): se avisa para no duplicarlo.
            primera = a.nombre.split()[0].lower() if a.nombre.split() else ""
            parecidos = [x.get("nombre", "") for x in lista if x.get("nombre", "").split()[:1] == [primera]
                         or x.get("nombre", "").lower().split()[:1] == [primera]]
            if parecidos:
                print(f"Aviso: ya hay {', '.join(parecidos)}; «{a.nombre}» se agrega aparte. Si es el mismo, usa su "
                      f"nombre o quita uno con «ejecutor <nombre> --quitar».")
            ej = {"nombre": a.nombre}
            lista.append(ej)
        for campo in ("fase", "bloque", "detalle", "modelo", "esfuerzo", "terminal"):
            valor = getattr(a, campo)
            if valor is not None and not a.quitar:
                ej[campo] = valor
        if a.fase is not None and not a.quitar:
            ej["cambio"] = time.time()  # la fase escrita a mano manda sobre eventos de hooks anteriores
        if a.evento:
            agregar_evento(data, a.evento)
    elif a.cmd == "para-ti":
        lista = data.setdefault("para_ti", [])
        item = next((x for x in lista if x.get("id") == a.id), None)
        if item is None:
            if not a.que:
                sys.exit(f"para-ti {a.id}: es nuevo; hace falta --que.")
            item = {"id": a.id, "que": "", "por_que": "", "estado": "pendiente"}
            lista.append(item)
        for campo in ("que", "por_que", "estado"):
            valor = getattr(a, campo)
            if valor is not None:
                item[campo] = valor
    guardar(data)
    print(f"tasks.js actualizado a las {data['actualizado'][-5:]}")


def main():
    ui.load_config()  # copia portátil recién extraída: crea su config.json antes de cualquier comando
    if len(sys.argv) > 1:
        comandos(sys.argv[1:])
        return
    mostrar()


def mostrar():
    ui.init_terminal()
    cfg = ui.load_config()
    _, firma = codigo_cambio(None)
    cfg_mtime = os.path.getmtime(os.path.join(ui.DATOS, "config.json"))
    vivos, uso, ultimo_lento = [], {}, 0.0
    sesiones, gits, cache_git = [], {}, {}
    recargar = False
    # Pantalla alterna (como vim o las CLI de IA): el tablero no deja historial y al salir se restaura la consola.
    sys.stdout.write("\033[?1049h\033[2J\033[?25l")
    data, last, start, prev = None, None, time.time(), None
    try:
        while True:
            try:
                mtime = os.path.getmtime(TASKS) if os.path.exists(TASKS) else 0
                if mtime != last:
                    data, last = load(), mtime  # sin tasks.js (proyecto nuevo): tablero vacío
            except (OSError, ValueError):
                last = None  # tasks.js a medio escribir: se reintenta
            ahora = time.time()
            if ahora - ultimo_lento >= 1:  # lo que no necesita revisarse cada cuadro
                ultimo_lento = ahora
                cambio, nueva = codigo_cambio(firma)
                if cambio:
                    if codigo_valido():
                        recargar = True
                        break
                    firma = nueva  # código con error: sigue el tablero actual y espera al siguiente cambio
                m = os.path.getmtime(os.path.join(ui.DATOS, "config.json"))
                if m != cfg_mtime:
                    cfg, cfg_mtime = ui.load_config(), m
                vivos, uso = leer_vivos(), uso_de_hoy()
                sesiones = sesion.leer_sesiones(ui.DATOS)
                gits = gits_de(sesiones, cache_git, cfg.get("rama_principal") or "main")
                ui.pausado(cfg)  # a la hora de cierre crea estado/PAUSA si falta (salvo tiempo extra)
            if data:
                try:
                    frame = render(cfg, data, time.time() - start, vivos, uso, sesiones, gits)
                except Exception as e:  # un dato con forma inesperada en tasks.js no tumba el tablero
                    frame = [f"{ui.c('error')}No se pudo dibujar el tablero: {type(e).__name__}: {e}{ui.RESET}",
                             f"{ui.c('tenue')}Revisa tasks.js; se reintenta al cambiar.{ui.RESET}"]
                if frame != prev:  # solo se redibuja si algo cambió (datos, tamaño o cuadro del indicador)
                    draw(frame)
                    prev = frame
            time.sleep(0.08)
    except KeyboardInterrupt:
        pass
    finally:
        sys.stdout.write("\033[?25h" + ui.RESET + "\033[?1049l")
        sys.stdout.flush()
    if recargar:
        # Código nuevo: se arranca otra vez en la misma pestaña (un proceso hijo; en Windows os.exec* no reemplaza
        # el proceso y la consola quedaría compartida).
        sys.exit(subprocess.call(rutas.comando("tablero", *sys.argv[1:]), env=rutas.entorno()))


if __name__ == "__main__":
    main()
