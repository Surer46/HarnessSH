r"""Estado en vivo de una sesión interactiva de Claude Code (un ejecutor como CafeCH2, o el orquestador) para el tablero.

Lo llaman los hooks de Claude Code: cada evento llega como JSON por la entrada estándar y aquí se escribe
estado/sesion-<nombre>.json. El tablero lo mezcla con la fila de ese ejecutor en tasks.js, así nadie tiene que
actualizarla a mano. Nunca imprime nada (en UserPromptSubmit lo impreso iría al contexto del modelo) y siempre sale
con código 0: un hook que falla no debe estorbar a la sesión.

  flujo.cmd hook <Nombre>                                   (con el lanzador del proyecto)
  python <código>\flujo.py hook <Nombre> --datos <carpeta de datos del proyecto>

Instalación (una vez por carpeta; vale para todo arranque futuro de una sesión ahí):

  flujo.cmd hook --instalar <Nombre> --carpeta <carpeta de la sesión> [--ventana 300000] [--porcentaje 45]

Escribe en .claude/settings.local.json de esa carpeta (sin tocar lo demás y sacándolo de git) los hooks y la
compactación automática (env CLAUDE_CODE_AUTO_COMPACT_WINDOW y CLAUDE_AUTOCOMPACT_PCT_OVERRIDE), y la registra en
config.json («sesiones») para que «tablero revisar» la compruebe. Queda así:

  {"hooks": {
     "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "<comando> hook Claude"}]}],
     "PreToolUse":       [{"matcher": "*", "hooks": [{"type": "command", "command": "<comando> hook Claude"}]}],
     "Notification":     [{"hooks": [{"type": "command", "command": "<comando> hook Claude"}]}],
     "Stop":             [{"hooks": [{"type": "command", "command": "<comando> hook Claude"}]}],
     "SessionEnd":       [{"hooks": [{"type": "command", "command": "<comando> hook Claude"}]}]}}

Fases que escribe: «trabajando» (prompt recibido o herramienta que no es un comando), «ejecutando» (Bash o
PowerShell), «esperando respuesta» (pide permiso o terminó su turno) y «libre» (sesión cerrada).
"""
import datetime
import json
import os
import subprocess
import sys
import time

# Herramientas que corren comandos: el tablero las muestra como «ejecutando».
# Carpeta del código del harness (donde está flujo.py): dos niveles arriba de harness/hooks/.
RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))

COMANDOS = {"Bash", "PowerShell"}
SESION_VIEJA = 12 * 3600  # segundos: una sesión sin eventos en ese tiempo ya no se muestra


def corto(texto, n=70):
    texto = " ".join(str(texto or "").split())
    return texto if len(texto) <= n else texto[: n - 1] + "…"


def describir_herramienta(nombre, entrada):
    """«Bash: ctest --test-dir build_release», «Edit: tax_breakdown.cpp», «Grep: sale_taxes»..."""
    entrada = entrada if isinstance(entrada, dict) else {}
    if nombre in COMANDOS:
        que = entrada.get("description") or entrada.get("command", "")
    elif entrada.get("file_path") or entrada.get("path"):
        que = os.path.basename(str(entrada.get("file_path") or entrada.get("path")).rstrip("\\/"))
    else:
        que = entrada.get("pattern") or entrada.get("query") or entrada.get("description") or entrada.get("to") or ""
    nombre = str(nombre or "herramienta")
    if nombre.startswith("mcp__"):  # mcp__servidor__accion -> accion
        nombre = nombre.rsplit("__", 1)[-1]
    return f"{nombre}: {corto(que, 60)}" if que else nombre


def nuevo_estado(previo, evento, ahora=None):
    """Estado siguiente de la sesión a partir del anterior y un evento de hook. None si el evento no cambia nada."""
    ahora = ahora or time.time()
    hora = datetime.datetime.fromtimestamp(ahora).strftime("%H:%M")
    tipo = evento.get("hook_event_name", "")
    est = dict(previo or {})
    if evento.get("cwd"):
        est["cwd"] = evento["cwd"]
    if tipo == "UserPromptSubmit":
        est.update(fase="trabajando", accion="leyendo el prompt", inicio=ahora)
    elif tipo == "PreToolUse":
        nombre = evento.get("tool_name", "")
        est.update(fase="ejecutando" if nombre in COMANDOS else "trabajando",
                   accion=describir_herramienta(nombre, evento.get("tool_input")))
        est.setdefault("inicio", ahora)
    elif tipo == "Notification":
        est.update(fase="esperando respuesta", accion=corto(evento.get("message") or "pide algo al usuario"))
    elif tipo == "Stop":
        est.update(fase="esperando respuesta", accion=f"turno terminado {hora}")
        est.pop("inicio", None)
    elif tipo == "SessionEnd":
        est.update(fase="libre", accion=f"sesión cerrada {hora}")
        est.pop("inicio", None)
    else:
        return None
    est["evento"] = tipo
    est["actualizado"] = ahora
    return est


def ruta(datos, nombre):
    seguro = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in nombre.lower())
    return os.path.join(datos, "estado", f"sesion-{seguro}.json")


def leer(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def leer_sesiones(datos):
    """Sesiones con eventos recientes (estado/sesion-*.json), para el tablero."""
    import glob
    res = []
    for path in glob.glob(os.path.join(datos, "estado", "sesion-*.json")):
        s = leer(path)
        if s.get("nombre") and time.time() - s.get("actualizado", 0) < SESION_VIEJA:
            res.append(s)
    return res


def git(cwd, *args):
    r = subprocess.run(["git", "-C", cwd] + list(args), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise OSError(r.stderr.strip())
    return r.stdout


def resumen_git(cwd, base="main"):
    """«frontend/b25 · 43 archivos sin commit (+526 −79) · 2 commits sobre main», o "" si cwd no es un repo."""
    if not cwd or not os.path.isdir(cwd):
        return ""
    try:
        rama = git(cwd, "rev-parse", "--abbrev-ref", "HEAD").strip()
        estado = [ln for ln in git(cwd, "status", "--porcelain").splitlines() if ln.strip()]
        add = rem = 0
        for ln in git(cwd, "diff", "HEAD", "--numstat").splitlines():
            partes = ln.split("\t")
            if len(partes) >= 2 and partes[0].isdigit() and partes[1].isdigit():
                add, rem = add + int(partes[0]), rem + int(partes[1])
    except (OSError, subprocess.SubprocessError):
        return ""
    trozos = [rama]
    if estado:
        trozos.append(f"{len(estado)} archivo{'s' if len(estado) != 1 else ''} sin commit (+{add} −{rem})")
    else:
        trozos.append("sin cambios pendientes")
    if rama != base:
        try:
            n = int(git(cwd, "rev-list", "--count", f"{base}..HEAD").strip() or 0)
            trozos.append(f"{n} commit{'s' if n != 1 else ''} sobre {base}")
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return " · ".join(trozos)


PRIMERA_LECTURA = 8 * 1024 * 1024  # bytes del final de un transcript que se leen la primera vez

COLUMNAS = ["fin", "bloque", "modelo", "esfuerzo", "estado", "duracion_s", "input_tokens", "output_tokens",
            "thinking_tokens", "cache_read_tokens", "total_tokens", "conversation_id", "prompt"]


def epoch(iso):
    """«2026-12-02T00:05:54.745Z» -> segundos desde 1970 (los transcripts guardan la hora en UTC)."""
    try:
        return datetime.datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def bloque_de(datos, nombre):
    """Bloque que tasks.js tiene para ese ejecutor (a qué se cargan sus tokens)."""
    try:
        with open(os.path.join(datos, "tasks.js"), encoding="utf-8") as f:
            texto = f.read()
        data = json.loads(texto[texto.index("{"): texto.rindex("}") + 1])
    except (OSError, ValueError):
        return ""
    ej = next((x for x in data.get("ejecutores", []) if x.get("nombre", "").lower() == nombre.lower()), {})
    return "" if ej.get("bloque") in (None, "-") else ej.get("bloque", "")


def mensajes_nuevos(est, transcript, corte):
    """Mensajes del modelo con uso, escritos después de `corte`, en el transcript y en los de sus subagentes.

    Guarda en est["offsets"] hasta dónde se leyó cada archivo, para no releer megas en cada turno. Un mismo mensaje
    aparece varias veces (una por bloque de contenido): se toma una vez por id.
    """
    archivos = [transcript]
    sub = os.path.join(os.path.splitext(transcript)[0], "subagents")
    if os.path.isdir(sub):
        import glob
        archivos += sorted(glob.glob(os.path.join(sub, "*.jsonl")))
    offsets = est.setdefault("offsets", {})
    por_id = {}
    for path in archivos:
        try:
            with open(path, "rb") as f:
                tam = os.path.getsize(path)
                inicio = offsets.get(path)
                if inicio is None or inicio > tam:  # primera lectura (o archivo reescrito)
                    # Lo que cuenta es lo reciente: un transcript de decenas de MB se lee solo desde el final.
                    inicio = max(0, tam - PRIMERA_LECTURA)
                f.seek(inicio)
                datos = f.read()
        except OSError:
            continue
        if inicio and offsets.get(path) is None:
            datos = datos[datos.find(b"\n") + 1:]  # se descarta la línea cortada
            inicio = tam - len(datos)
        completo = datos.rfind(b"\n") + 1  # una línea a medio escribir se lee la próxima vez
        offsets[path] = inicio + completo
        for linea in datos[:completo].splitlines():
            try:
                e = json.loads(linea)
            except ValueError:
                continue
            msg = e.get("message") if isinstance(e, dict) else None
            if e.get("type") != "assistant" or not isinstance(msg, dict) or not msg.get("usage"):
                continue
            ts = epoch(e.get("timestamp"))
            if path == transcript and not e.get("isSidechain") and ts >= est.get("contexto_ts", 0):
                u = msg["usage"]  # lo que el modelo tenía en contexto en su último mensaje
                est["contexto"] = sum(int(u.get(k) or 0) for k in (
                    "input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                est["contexto_ts"] = ts
            clave = msg.get("id") or e.get("uuid")
            if ts <= corte or clave in est.get("ids", []):
                continue
            por_id[clave] = (msg, e.get("effort", ""), ts)
    # Ids ya contados: un mensaje partido entre dos turnos no se cuenta dos veces.
    est["ids"] = (est.get("ids", []) + list(por_id))[-200:]
    return list(por_id.values())


def contabilizar(previo, est, evento, datos, nombre, ahora=None):
    """Al terminar un turno (Stop) suma los tokens que gastó desde el último corte y agrega una fila a
    uso-<nombre>.csv, con las mismas columnas que los turnos de ejecutor.py. Devuelve la fila o None."""
    ahora = ahora or time.time()
    transcript = evento.get("transcript_path")
    if not transcript or not os.path.exists(transcript):
        return None
    if previo.get("transcript") != transcript:  # sesión nueva o reanudada con otro archivo
        est["offsets"] = {}
    est["transcript"] = transcript
    # Desde cuándo contar: el último corte; si no hay (primer turno con hooks), el inicio del turno; si tampoco,
    # nada de lo anterior (no se sabe a qué bloque pertenecía).
    corte = previo.get("corte") or previo.get("inicio") or ahora
    msgs = mensajes_nuevos(est, transcript, corte)
    # El corte es la hora del último mensaje contado: lo que se escriba tarde al transcript entra en el siguiente.
    est["corte"] = max([corte] + [m[2] for m in msgs])
    if not msgs:
        return None
    suma = dict.fromkeys(("input", "cache_creation", "output", "thinking", "cache_read"), 0)
    for msg, _, _ in msgs:
        u = msg["usage"]
        suma["input"] += int(u.get("input_tokens") or 0)
        suma["cache_creation"] += int(u.get("cache_creation_input_tokens") or 0)
        suma["output"] += int(u.get("output_tokens") or 0)
        suma["thinking"] += int((u.get("output_tokens_details") or {}).get("thinking_tokens") or 0)
        suma["cache_read"] += int(u.get("cache_read_input_tokens") or 0)
    entrada = suma["input"] + suma["cache_creation"]  # la escritura de caché se cobra como entrada
    fila = [datetime.datetime.fromtimestamp(ahora).isoformat(timespec="seconds"), bloque_de(datos, nombre),
            msgs[-1][0].get("model", ""), msgs[-1][1], "Stop", round(ahora - (previo.get("inicio") or corte), 1),
            entrada, suma["output"], suma["thinking"], suma["cache_read"], entrada + suma["output"],
            evento.get("session_id", ""), f"{len(msgs)} mensajes"]
    seguro = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in nombre.lower())
    csv_path = os.path.join(datos, f"uso-{seguro}.csv")
    import csv
    for _ in range(20):  # el tablero puede estar leyéndolo
        try:
            nuevo = not os.path.exists(csv_path)
            with open(csv_path, "a", encoding="utf-8", newline="") as f:
                w = csv.writer(f, lineterminator="\n")
                if nuevo:
                    w.writerow(COLUMNAS)
                w.writerow(fila)
            return fila
        except PermissionError:
            time.sleep(0.05)
    return None


EVENTOS = ("UserPromptSubmit", "PreToolUse", "Notification", "Stop", "SessionEnd")
VENTANA, PORCENTAJE = 300000, 45  # compacta sola cerca de los 135 k: lo que más cuota ahorra


def comando_hook(nombre, datos, codigo=None):
    codigo = (codigo or RAIZ).replace("\\", "/")
    nombre = f'"{nombre}"' if " " in nombre else nombre
    return f'python "{codigo}/flujo.py" hook {nombre} --datos "{datos.replace(chr(92), "/")}"'


def es_nuestro(entrada):
    return any("flujo.py" in h.get("command", "") and " hook " in h.get("command", "")
               for h in (entrada.get("hooks") or []))


def ajustes_de(carpeta):
    return os.path.join(carpeta, ".claude", "settings.local.json")


def instalar(carpeta, nombre, datos, ventana=VENTANA, porcentaje=PORCENTAJE, codigo=None):
    """Deja una carpeta lista para que toda sesión de Claude Code que se abra ahí, ahora o en cualquier arranque
    futuro, informe al tablero, cuente sus tokens y compacte sola. Todo va en .claude/settings.local.json (local, se
    saca de git); se conserva lo que ya hubiera. Devuelve las líneas para el informe."""
    carpeta = os.path.abspath(carpeta)
    if not os.path.isdir(carpeta):
        raise OSError(f"no existe la carpeta {carpeta}")
    path = ajustes_de(carpeta)
    try:
        with open(path, encoding="utf-8") as f:
            ajustes = json.load(f)
    except FileNotFoundError:
        ajustes = {}
    cmd = comando_hook(nombre, datos, codigo)
    hooks = ajustes.setdefault("hooks", {})
    for ev in EVENTOS:
        lista = [x for x in hooks.get(ev, []) if not es_nuestro(x)]  # un hook anterior del harness se reemplaza
        entrada = {"hooks": [{"type": "command", "command": cmd, "timeout": 10}]}
        if ev == "PreToolUse":
            entrada = {"matcher": "*", **entrada}
        hooks[ev] = lista + [entrada]
    env = ajustes.setdefault("env", {})
    env["CLAUDE_CODE_AUTO_COMPACT_WINDOW"] = str(ventana)
    env["CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"] = str(porcentaje)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ajustes, f, ensure_ascii=False, indent=2)
    lineas = [f"{path}: hooks de «{nombre}» y compactación al {porcentaje} % de {ventana // 1000} k"]
    try:  # en un repo, el archivo es solo de esta PC
        raiz = os.path.abspath(git(carpeta, "rev-parse", "--show-toplevel").strip())
        if os.path.normcase(raiz) == os.path.normcase(carpeta):
            comun = git(carpeta, "rev-parse", "--git-common-dir").strip()
            exclude = os.path.join(comun if os.path.isabs(comun) else os.path.join(carpeta, comun), "info", "exclude")
            actual = open(exclude, encoding="utf-8").read() if os.path.exists(exclude) else ""
            if "/.claude/settings.local.json" not in actual.split():
                os.makedirs(os.path.dirname(exclude), exist_ok=True)
                with open(exclude, "a", encoding="utf-8") as f:
                    f.write(("" if actual.endswith("\n") or not actual else "\n") + "/.claude/settings.local.json\n")
                lineas.append("fuera de git (.git/info/exclude)")
    except (OSError, subprocess.SubprocessError):
        pass
    # Se registra en config.json para que «tablero revisar» la compruebe.
    cfg_path = os.path.join(datos, "config.json")
    try:
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        lista = [s for s in cfg.get("sesiones", []) if s.get("nombre", "").lower() != nombre.lower()]
        cfg["sesiones"] = lista + [{"nombre": nombre, "carpeta": carpeta}]
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        lineas.append("registrada en config.json (sesiones)")
    except (OSError, ValueError):
        lineas.append("aviso: no se pudo registrar en config.json")
    return lineas


def problemas_de(carpeta, nombre):
    """Lo que le falta a la carpeta de una sesión registrada (para «tablero revisar»)."""
    try:
        with open(ajustes_de(carpeta), encoding="utf-8") as f:
            ajustes = json.load(f)
    except (OSError, ValueError):
        return [f"sin {ajustes_de(carpeta)}"]
    faltan = [ev for ev in EVENTOS if not any(es_nuestro(x) for x in (ajustes.get("hooks") or {}).get(ev, []))]
    res = [f"faltan hooks: {', '.join(faltan)}"] if faltan else []
    env = ajustes.get("env") or {}
    if not env.get("CLAUDE_CODE_AUTO_COMPACT_WINDOW") or not env.get("CLAUDE_AUTOCOMPACT_PCT_OVERRIDE"):
        res.append("sin compactación automática (CLAUDE_CODE_AUTO_COMPACT_WINDOW y CLAUDE_AUTOCOMPACT_PCT_OVERRIDE)")
    return res


def main_instalar(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="flujo.cmd hook --instalar")
    ap.add_argument("--instalar", required=True, metavar="NOMBRE", help="fila del tablero (Claude, Orquestador...)")
    ap.add_argument("--carpeta", required=True, help="carpeta donde se abre la sesión de Claude Code")
    ap.add_argument("--datos", default=os.environ.get("FLUJO_DATOS", ""))
    ap.add_argument("--ventana", type=int, default=VENTANA)
    ap.add_argument("--porcentaje", type=int, default=PORCENTAJE)
    a = ap.parse_args(argv)
    datos = os.path.abspath(a.datos or RAIZ)
    try:
        for ln in instalar(a.carpeta, a.instalar, datos, a.ventana, a.porcentaje):
            print(ln)
    except (OSError, ValueError) as e:
        print(f"No se pudo: {e}")
        return 1
    print("Listo. Una sesión ya abierta suele tomarlo en caliente; si no, al reiniciarla.")
    return 0


def main(argv):
    nombre, datos = "", os.environ.get("FLUJO_DATOS", "")
    resto = list(argv)
    if "--datos" in resto:
        i = resto.index("--datos")
        datos = resto[i + 1] if i + 1 < len(resto) else ""
        del resto[i: i + 2]
    if resto:
        nombre = " ".join(resto)
    datos = os.path.abspath(datos or RAIZ)
    if not nombre:
        return
    try:
        evento = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        return
    path = ruta(datos, nombre)
    previo = leer(path)
    est = nuevo_estado(previo, evento)
    if est is None:
        return
    est["nombre"] = nombre
    if evento.get("hook_event_name") in ("Stop", "SessionEnd"):
        try:
            contabilizar(previo, est, evento, datos, nombre)
        except Exception:  # sin la cuenta de tokens, el estado se escribe igual
            pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(est, f, ensure_ascii=False)
    for _ in range(20):  # el tablero puede tener el archivo abierto un instante
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    try:
        os.remove(tmp)
    except OSError:
        pass


if __name__ == "__main__":
    if "--instalar" in sys.argv[1:]:  # uso a mano: este sí imprime y puede fallar
        sys.exit(main_instalar(sys.argv[1:]))
    try:
        main(sys.argv[1:])
    except Exception:  # un hook nunca debe estorbar a la sesión
        pass
    sys.exit(0)
