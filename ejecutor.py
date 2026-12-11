r"""Lanza un turno de un ejecutor de IA por su CLI (Gemini por AGY, Claude Code...) con un prompt archivado y muestra su
avance en vivo, con estilo de CLI de IA (recuadros por tipo de acción, líneas cambiadas, línea de estado animada).

Uso:
  python ejecutor.py --cli gemini --bloque T22 --prompt <repo>\Prompts\prompts-AAAA-MM-DD-T22.md      (conversación nueva)
  python ejecutor.py --cli gemini --bloque T22 --prompt <repo>\Prompts\prompts-...-T22-respuesta.md --conv ID
  python ejecutor.py --replay logs\gemini-T22-....jsonl [--detalle]   (repite una corrida guardada sin llamar a la IA)
  python ejecutor.py --cli gemini --limpiar T22 T22b                   (borra conversaciones de bloques ya aceptados)

--cli elige el adaptador (por omisión, "cli_por_omision" de config.json). Cada adaptador sabe tres cosas de su CLI:
cómo lanzarla, cómo leer sus eventos y cómo se llaman sus herramientas. Todo lo demás (pantalla, medición de cambios,
registros, pausa nocturna) es común. Para otra CLI: copiar un adaptador, cambiar esas tres cosas y registrarlo en
ADAPTADORES y en config.json ("ejecutores").

El prompt es el Markdown archivado en Prompts/; el ejecutor recibe solo su bloque ```text.

- Modo de aceptar ediciones, sin saltarse permisos. Trabaja en el repo de config.json.
- Colores (gama azul): aqua = leer/buscar, cielo = comando, índigo = editar, azul claro = plan,
  violeta = modelo y esfuerzo, ámbar = pregunta o permiso; verde/rojo = líneas añadidas/quitadas.
- Al terminar escribe estado/<prefijo>-<bloque>.json y una fila en uso-<prefijo>.csv (modelo, esfuerzo, duración, tokens).
"""
import argparse
import csv
import datetime
import difflib
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

import estilo
import ui

LOGS = os.path.join(ui.DATOS, "logs")
ESTADO = os.path.join(ui.DATOS, "estado")
REPO_PREFIX = ""
R, B = ui.RESET, ui.BOLD

# etiqueta -> título del recuadro que la agrupa
CATEGORIA = {
    "Lee": "Lectura", "Lista": "Lectura", "Busca": "Lectura", "Web": "Lectura",
    "Edita": "Edición", "Escribe": "Edición",
    "Comando": "Comandos", "Estado": "Comandos", "Entrada": "Comandos",
    "Pregunta": "Pregunta", "Agente": "Agentes", "Navegador": "Navegador", "Espera": "Comandos",
    "Tarea": "Otras", "Mensaje": "Otras", "MCP": "Otras", "Imagen": "Otras", "Memoria": "Otras", "Fin": "Otras",
    "Habilidad": "Otras", "Programa": "Otras",
}
# Herramientas sin estilo propio en un adaptador: se reconocen por partes del nombre (en orden), sea cual sea la CLI.
REGLAS_ESTILO = [
    (("wait", "Monitor", "TaskStop"), ("Espera", "◌", "cielo")),
    (("subagent", "Task", "Agent"), ("Agente", "◆", "ia")),
    (("browser",), ("Navegador", "◎", "cielo")),
    (("notebook_edit", "NotebookEdit"), ("Edita", "✎", "indigo")),
    (("notebook_execution", "run_workflow"), ("Comando", "$", "cielo")),
    (("read_resource", "list_", "search_marketplace", "ToolSearch"), ("Lista", "→", "aqua")),
    (("manage_task", "TodoRead"), ("Tarea", "•", "marca")),
    (("schedule", "Cron", "ScheduleWakeup"), ("Programa", "•", "marca")),
    (("send_message", "SendMessage", "manage_inbox", "PushNotification"), ("Mensaje", "•", "marca")),
    (("mcp",), ("MCP", "•", "marca")),
    (("generate_image",), ("Imagen", "•", "marca")),
    (("knowledge",), ("Memoria", "•", "marca")),
    (("Skill",), ("Habilidad", "•", "marca")),
    (("finish",), ("Fin", "•", "marca")),
]
# claves de parámetros, en orden de preferencia, para describir una acción en una línea
CLAVES_DESC = ("CommandLine", "command", "TargetFile", "AbsolutePath", "Path", "file_path", "notebook_path", "path",
               "SearchPath", "DirectoryPath", "pattern", "Query", "query", "Url", "url", "description")
CLAVES_RUTA = ("Path", "TargetFile", "AbsolutePath", "file_path", "notebook_path")
PREVIEW = 4          # renglones cambiados que se ven por edición en la vista compacta
# Muestra máxima de imágenes que un ejecutor puede leer en un turno («limites.imagenes_por_turno» de config.json;
# 0 = sin límite). Al pasarla, el turno se detiene: es un tope en código para cualquier CLI (corta en la siguiente
# imagen, porque la CLI ya la leyó). En Claude, además, un hook la niega antes de leerla (limite_lecturas.py).
LIMITE_IMAGENES = 5
IMAGENES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".svg", ".psd")
MAX_GUARDADAS = 400  # renglones cambiados que se guardan en el log por edición (para --detalle)


# ----------------------------------------------------------------------------------------------- adaptadores
# Eventos normalizados que entrega traducir():
#   {"t": "init", "conv"}                       conversación o sesión
#   {"t": "tool", "id", "nombre", "params"}     empieza una herramienta
#   {"t": "tool_fin", "id"}                     terminó esa herramienta
#   {"t": "texto", "delta"} / {"t": "texto_fin"} texto de la IA (por partes) y fin del párrafo
#   {"t": "negado", "id", "motivo"}             la CLI negó una herramienta por falta de permiso
#   {"t": "fin", "status", "respuesta", "uso", "duracion", "conv"}   resultado final; status "SUCCESS" si terminó bien

class Adaptador:
    clave = nombre = prefijo = banner = ""
    tools = {}        # herramienta -> (etiqueta, símbolo, color)
    edicion = set()   # herramientas que modifican archivos (se miden sus cambios)
    prompt_por_stdin = False

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        """Línea de comando del turno. `conf` es la entrada de config.json; `ajustes`, una ruta libre en estado/ por si
        la CLI necesita un archivo (permisos, por ejemplo)."""
        raise NotImplementedError

    def traducir(self, ev):
        raise NotImplementedError

    def esfuerzo_por_omision(self, modelo, conf):
        return conf.get("esfuerzo", "por omisión")

    def ajustar(self, modelo, esfuerzo):
        """(modelo, esfuerzo que se pasa a la CLI). Por omisión, sin cambios."""
        return modelo, esfuerzo

    def limpiar(self, exe, conv):
        return False, f"{self.nombre}: esta CLI no tiene comando para borrar conversaciones; no se borra nada."

    def entorno(self, conf, ajustes):
        """Variables de entorno del proceso de la CLI (None = las del orquestador)."""
        return None

    def fin_por_salida(self, codigo, acc):
        """Para CLIs sin evento de resultado: estado a partir del código de salida. None = no aplica."""
        return None

    def estilo(self, nombre):
        if nombre.startswith("ask_") or nombre == "AskUserQuestion":
            return ("Pregunta", "?", "aviso")
        if nombre in self.tools:
            return self.tools[nombre]
        for partes, estilo in REGLAS_ESTILO:
            if any(x in nombre for x in partes):
                return estilo
        return (nombre, "•", "marca")


class AdaptadorGemini(Adaptador):
    """Gemini 4 Neon por la CLI de AntiGravity (agy). Los registros anteriores al 2026-12-01 se llamaban neon-*."""
    clave, nombre, prefijo, banner = "gemini", "Gemini", "gemini", "GEMINI"
    tools = {
        "read_file": ("Lee", "→", "aqua"), "view_file": ("Lee", "→", "aqua"), "list_dir": ("Lista", "→", "aqua"),
        "grep_search": ("Busca", "⌕", "aqua"), "find_by_name": ("Busca", "⌕", "aqua"),
        "read_url_content": ("Web", "⌕", "aqua"), "search_web": ("Web", "⌕", "aqua"),
        "run_command": ("Comando", "$", "cielo"), "command_status": ("Estado", "$", "cielo"),
        "send_command_input": ("Entrada", "$", "cielo"),
        "write_to_file": ("Escribe", "✎", "indigo"), "write_file": ("Escribe", "✎", "indigo"),
        "create_file": ("Escribe", "✎", "indigo"), "edit_file": ("Edita", "✎", "indigo"),
        "replace_file_content": ("Edita", "✎", "indigo"), "multi_replace_file_content": ("Edita", "✎", "indigo"),
        "sed_file": ("Edita", "✎", "indigo"),
        "update_steps": ("Plan", "≡", "marca_clara"),
    }
    edicion = {"edit_file", "write_file", "write_to_file", "create_file", "replace_file_content",
               "multi_replace_file_content", "sed_file"}

    ESFUERZOS = ("low", "medium", "high", "xhigh", "max")

    def ajustar(self, modelo, esfuerzo):
        """AGY tiene un modelo por esfuerzo (gemini-4-neon-low, -medium, -high, -xhigh) y rechaza --effort junto con
        uno de ellos: el esfuerzo pedido se aplica cambiando el final del nombre del modelo."""
        base, _, fin = modelo.rpartition("-")
        if esfuerzo and base and fin in self.ESFUERZOS:
            return f"{base}-{esfuerzo}", ""
        return modelo, esfuerzo

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        cmd = [exe, "-p", prompt, "--mode", "accept-edits", "--output-format", "stream-json", "--model", modelo]
        if conv:
            cmd += ["--conversation", conv]
        if esfuerzo:  # solo con un modelo sin esfuerzo en el nombre
            cmd += ["--effort", esfuerzo]
        return cmd

    def esfuerzo_por_omision(self, modelo, conf):
        return modelo.rsplit("-", 1)[-1]  # gemini-4-neon-medium -> medium

    def traducir(self, ev):
        kind = ev.get("event")
        if kind == "init":
            return [{"t": "init", "conv": ev.get("conversation_id", ""), "modelo": (ev.get("init") or {}).get("model", "")}]
        if kind == "step_update":
            su = ev.get("step_update", {})
            stype, state, sid = su.get("step_type"), su.get("state"), su.get("step_index")
            if stype == "tool":
                if state == "ACTIVE":
                    params = (su.get("tool_info") or {}).get("parameters") or {}
                    return [{"t": "tool", "id": sid, "nombre": su.get("tool_name", ""), "params": params}]
                if state == "DONE":
                    return [{"t": "tool_fin", "id": sid}]
            elif stype == "agent_response":
                out = [{"t": "texto", "delta": su["text_delta"]}] if su.get("text_delta") else []
                return out + ([{"t": "texto_fin"}] if state == "DONE" else [])
        if kind == "result":
            res = ev.get("result", {})
            return [{"t": "fin", "status": res.get("status", "SIN_RESULTADO"), "error": res.get("error", ""),
                     "respuesta": res.get("response", "") or res.get("error", ""),
                     "uso": res.get("usage", {}) or {}, "duracion": res.get("duration_seconds", 0.0) or 0.0,
                     "conv": res.get("conversation_id", "")}]
        return []

    def limpiar(self, exe, conv):
        res = subprocess.run([exe, "conversations", "clean", "-y", conv],
                             capture_output=True, text=True, encoding="utf-8", errors="replace")
        return res.returncode == 0, (res.stdout.strip().splitlines() or [res.stderr.strip()])[-1]


class AdaptadorClaude(Adaptador):
    """Claude Code (claude -p --output-format stream-json). El prompt va por la entrada estándar: en Windows la CLI
    es un .cmd y cmd.exe alteraría comillas, % o & de un prompt largo pasado como argumento."""
    clave, nombre, prefijo, banner = "claude", "Claude", "claude", "CLAUDE"
    tools = {
        "Read": ("Lee", "→", "aqua"), "LS": ("Lista", "→", "aqua"),
        "Glob": ("Busca", "⌕", "aqua"), "Grep": ("Busca", "⌕", "aqua"),
        "WebFetch": ("Web", "⌕", "aqua"), "WebSearch": ("Web", "⌕", "aqua"),
        "Bash": ("Comando", "$", "cielo"), "PowerShell": ("Comando", "$", "cielo"),
        "BashOutput": ("Estado", "$", "cielo"), "KillShell": ("Estado", "$", "cielo"),
        "Edit": ("Edita", "✎", "indigo"), "MultiEdit": ("Edita", "✎", "indigo"),
        "NotebookEdit": ("Edita", "✎", "indigo"), "Write": ("Escribe", "✎", "indigo"),
        "TodoWrite": ("Plan", "≡", "marca_clara"), "Task": ("Agente", "◆", "ia"), "Agent": ("Agente", "◆", "ia"),
    }
    edicion = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
    prompt_por_stdin = True
    _vistos = set()  # ids de mensajes ya contados en el consumo parcial (un turno por proceso)

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
               "--model", modelo]
        if esfuerzo:
            cmd += ["--effort", esfuerzo]
        if conv:
            cmd += ["--resume", conv]
        # «reglas_sistema» de config.json: archivo (relativo a flujo/) con las formas de comando permitidas; se añade
        # al prompt del sistema para que el ejecutor no gaste cuota en órdenes que se van a negar.
        reglas_md = conf.get("reglas_sistema")
        if reglas_md:
            ruta = reglas_md if os.path.isabs(reglas_md) else os.path.join(os.path.dirname(os.path.abspath(__file__)), reglas_md)
            if os.path.isfile(ruta):
                with open(ruta, encoding="utf-8") as f:
                    cmd += ["--append-system-prompt", f.read()]
        # En modo -p nadie aprueba permisos: lo que no esté permitido se niega. "permitidos" y "prohibidos" de
        # config.json (reglas como "Bash(cmake --build *)") van en un archivo de ajustes, sin escapes en la línea.
        reglas = {k: conf[c] for k, c in (("allow", "permitidos"), ("deny", "prohibidos")) if conf.get(c)}
        datos = {"permissions": reglas} if reglas else {}
        # Cada bloque es una conversación nueva y desechable: usa la ventana entera («ventana» de config.json, 1M
        # con «sonnet[1m]») en vez de la compactación al 45 % de 300 k que «hook --instalar» deja en la carpeta, y
        # sin los hooks de la sesión interactiva de esa carpeta (el estado lo lleva estado/<prefijo>-<bloque>).
        # --settings pesa más que el .claude/settings.local.json de la carpeta.
        if conf.get("ventana"):
            datos["env"] = {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(conf["ventana"]),
                            "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": str(conf.get("porcentaje", 95))}
        if conf.get("sin_hooks"):
            datos["disableAllHooks"] = True  # también apaga el hook de imágenes: queda el corte de ejecutor.py
        elif LIMITE_IMAGENES:
            hook = os.path.join(os.path.dirname(os.path.abspath(__file__)), "limite_lecturas.py")
            datos["hooks"] = {"PreToolUse": [{"matcher": "Read", "hooks": [
                {"type": "command", "command": f'"{sys.executable}" "{hook}"'}]}]}
        if datos:
            with open(ajustes, "w", encoding="utf-8") as f:
                json.dump(datos, f, ensure_ascii=False, indent=2)
            cmd += ["--settings", ajustes]
        return cmd

    def limpiar(self, exe, conv):
        """Claude Code no tiene comando para borrar una conversación: se borra su transcript
        (~/.claude/projects/<carpeta>/<id>.jsonl) y la carpeta <id>/ de sus subagentes, si existe."""
        if not re.fullmatch(r"[0-9a-fA-F-]{36}", conv or ""):
            return False, f"id de conversación no válido: {conv!r}; no se borra nada."
        base = os.path.join(os.path.expanduser("~"), ".claude", "projects")
        hallados = glob.glob(os.path.join(base, "*", conv + ".jsonl"))
        if not hallados:
            return True, f"{conv}: no hay transcript (ya borrado)."
        for p in hallados:
            os.remove(p)
            carpeta = p[:-len(".jsonl")]
            if os.path.isdir(carpeta):
                shutil.rmtree(carpeta)
        return True, f"{conv}: conversación borrada ({len(hallados)} transcript)."

    def traducir(self, ev):
        t = ev.get("type")
        if t == "system" and ev.get("subtype") == "init":
            return [{"t": "init", "conv": ev.get("session_id", ""), "modelo": ev.get("model", "")}]
        if t == "system" and ev.get("subtype") == "permission_denied":
            return [{"t": "negado", "id": ev.get("tool_use_id"), "motivo": ev.get("decision_reason") or ev.get("message", "")}]
        msg = ev.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if t == "assistant" and isinstance(content, list):
            out = []
            u, mid = msg.get("usage"), msg.get("id")
            if u and mid and mid not in self._vistos:  # un mensaje llega en varios eventos con el mismo usage
                self._vistos.add(mid)
                out.append({"t": "uso_parcial", "uso": {
                    "input": (u.get("input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0),
                    "output": u.get("output_tokens") or 0, "cache": {"read": u.get("cache_read_input_tokens") or 0}}})
            for c in content:
                if c.get("type") == "text" and c.get("text"):
                    out += [{"t": "texto", "delta": c["text"]}, {"t": "texto_fin"}]
                elif c.get("type") == "tool_use":
                    inp = c.get("input") or {}
                    out.append({"t": "tool", "id": c.get("id"), "nombre": c.get("name", ""), "params": inp,
                                "padre": ev.get("parent_tool_use_id"), "fondo": bool(inp.get("run_in_background"))})
            return out
        if t == "user" and isinstance(content, list):
            return [{"t": "tool_fin", "id": c.get("tool_use_id"), "padre": ev.get("parent_tool_use_id")}
                    for c in content if c.get("type") == "tool_result"]
        if t == "result":
            u = ev.get("usage") or {}
            uso = {"input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
                   "output_tokens": u.get("output_tokens", 0), "thinking_tokens": 0,
                   "cache_read_tokens": u.get("cache_read_input_tokens", 0)}
            uso["total_tokens"] = uso["input_tokens"] + uso["output_tokens"]
            ok = ev.get("subtype") == "success" and not ev.get("is_error")
            return [{"t": "fin", "status": "SUCCESS" if ok else str(ev.get("subtype") or "ERROR").upper(),
                     "error": "" if ok else str(ev.get("result") or ev.get("subtype") or ""),
                     "respuesta": ev.get("result", "") or "", "uso": uso,
                     "duracion": (ev.get("duration_ms") or 0) / 1000, "conv": ev.get("session_id", "")}]
        return []


class AdaptadorOpenCode(Adaptador):
    """DeepSeek (u otro modelo) por OpenCode (opencode run --format json). Sin evento de resultado: el estado sale
    del código de salida. Los permisos van en un opencode.json propio (OPENCODE_CONFIG): «permitidos» y
    «prohibidos» de config.json son patrones de orden de shell; todo lo demás se niega."""
    clave, nombre, prefijo, banner = "opencode", "OpenCode", "opencode", "OPENCODE"
    tools = {
        "read": ("Lee", "→", "aqua"), "list": ("Lista", "→", "aqua"), "glob": ("Busca", "⌕", "aqua"),
        "grep": ("Busca", "⌕", "aqua"), "shell": ("Comando", "$", "cielo"), "bash": ("Comando", "$", "cielo"),
        "write": ("Escribe", "✎", "indigo"), "edit": ("Edita", "✎", "indigo"), "patch": ("Edita", "✎", "indigo"),
        "todowrite": ("Plan", "≡", "marca_clara"), "webfetch": ("Web", "⌕", "aqua"),
    }
    edicion = {"write", "edit", "patch"}
    prompt_por_stdin = True  # opencode.cmd pasaría por cmd.exe: comillas, % y & del prompt se alterarían

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        cmd = [exe, "run", "--format", "json", "-m", modelo]
        if conv:
            cmd += ["--session", conv]
        return cmd

    def entorno(self, conf, ajustes):
        bash = {"*": "deny"}
        for p in conf.get("permitidos", []):
            bash[p] = "allow"
        for p in conf.get("prohibidos", []):
            bash[p] = "deny"
        datos = {"$schema": "https://opencode.ai/config.json",
                 "permission": {"bash": bash, "webfetch": "deny", "edit": "allow"}}
        with open(ajustes, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False, indent=2)
        env = dict(os.environ)
        env["OPENCODE_CONFIG"] = ajustes
        return env

    def traducir(self, ev):
        t, part = ev.get("type"), ev.get("part") or {}
        out = []
        if t == "step_start" and ev.get("sessionID"):
            out.append({"t": "init", "conv": ev.get("sessionID"), "modelo": ""})
        if t == "tool_use":
            st = part.get("state") or {}
            out.append({"t": "tool", "id": part.get("id"), "nombre": part.get("tool", ""), "params": st.get("input") or {}})
            if st.get("status") == "error" and "Permission denied" in str(st.get("error", "")):
                out.append({"t": "negado", "id": part.get("id"), "motivo": str((st.get("input") or {}).get("command", ""))})
            out.append({"t": "tool_fin", "id": part.get("id")})
        elif t == "text" and part.get("text"):
            out += [{"t": "texto", "delta": part["text"]}, {"t": "texto_fin"}]
        elif t == "step_finish":
            tk = part.get("tokens") or {}
            out.append({"t": "uso_parcial", "uso": tk})
        elif t == "error":
            # Error del proveedor (p. ej. provider.quota / 429): se muestra el motivo
            # en lugar de un ERROR_1 sin explicación.
            err = ev.get("error") or {}
            tipo = "CUOTA" if "quota" in str(err.get("type", "")) or err.get("status") == 429 else "ERROR"
            msg = str(err.get("message") or err.get("type") or "error del proveedor")
            out.append({"t": "fin", "status": tipo, "error": msg, "respuesta": msg, "uso": {}, "duracion": 0, "conv": ev.get("sessionID", "")})
        return out

    def fin_por_salida(self, codigo, acc):
        return "SUCCESS" if codigo == 0 else f"ERROR_{codigo}"


class AdaptadorFalso(Adaptador):
    """CLI falsa (falso_cli.py) para probar el harness y la interfaz sin gastar cuota. Sus eventos ya vienen casi
    normalizados: tool, tool_fin, texto, fin; un subagente es la herramienta «Agent» y sus acciones traen «padre»."""
    clave, nombre, prefijo, banner = "falso", "Falso", "falso", "FALSO"
    tools = {"Read": ("Lee", "→", "aqua"), "Grep": ("Busca", "⌕", "aqua"), "Bash": ("Comando", "$", "cielo"),
             "Edit": ("Edita", "✎", "indigo"), "Agent": ("Agente", "◆", "ia")}
    edicion = {"Edit"}
    prompt_por_stdin = True

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "falso_cli.py")]

    def ajustar(self, modelo, esfuerzo):
        return modelo or "falso-1", esfuerzo

    def esfuerzo_por_omision(self, modelo, conf):
        return "simulado"

    def traducir(self, ev):
        t = ev.get("tipo")
        if t == "init":
            return [{"t": "init", "conv": ev.get("conv", ""), "modelo": ev.get("modelo", "")}]
        if t == "tool":
            p = ev.get("params") or {}
            return [{"t": "tool", "id": ev.get("id"), "nombre": ev.get("nombre", ""), "params": p,
                     "padre": ev.get("padre"), "fondo": bool(p.get("run_in_background"))}]
        if t == "tool_fin":
            return [{"t": "tool_fin", "id": ev.get("id"), "padre": ev.get("padre")}]
        if t == "texto":
            return [{"t": "texto", "delta": ev.get("texto", "")}, {"t": "texto_fin"}]
        if t == "uso":
            return [{"t": "uso_parcial", "uso": ev.get("uso") or {}}]
        if t == "fin":
            return [{"t": "fin", "status": ev.get("status", "SIN_RESULTADO"), "respuesta": ev.get("respuesta", ""),
                     "error": "" if ev.get("status") == "SUCCESS" else ev.get("respuesta", ""),
                     "uso": ev.get("uso") or {}, "duracion": ev.get("duracion", 0), "conv": ev.get("conv", "")}]
        return []

    def fin_por_salida(self, codigo, acc):
        return "SUCCESS" if codigo == 0 else f"ERROR_{codigo}"


ADAPTADORES = {a.clave: a for a in (AdaptadorGemini(), AdaptadorClaude(), AdaptadorOpenCode(), AdaptadorFalso())}


class AdaptadorGenerico(Adaptador):
    """Cualquier CLI de IA declarada en config.json, sin escribir Python (por ejemplo, ChatGPT por la CLI de Codex):

      "ejecutores": {"codex": {"nombre": "ChatGPT", "exe": "codex", "modelo": "gpt-5",
                               "comando": ["{exe}", "exec", "--model", "{modelo}", "{prompt}"],
                               "banner": "CHATGPT"}}

    En «comando» van {exe}, {modelo}, {esfuerzo} y {prompt}; sin {prompt}, el prompt va por la entrada estándar
    («prompt_por_stdin»). Un argumento con un marcador vacío se quita (y la opción que lo precede, si empieza por -).
    Lo que imprime la CLI se ve como texto de la IA; los cambios se miden con git al terminar; el resultado sale del
    código de salida y el consumo queda «no reportado». Para ver herramientas y tokens, se escribe su adaptador propio
    (ver AdaptadorGemini o AdaptadorClaude) y se registra en ADAPTADORES."""
    texto_de_salida = True

    def __init__(self, clave, conf):
        self.clave, self.prefijo = clave, clave
        self.nombre = conf.get("nombre") or clave.title()
        self.banner = conf.get("banner") or clave.upper()
        self.plantilla = list(conf.get("comando") or [])
        self.prompt_por_stdin = bool(conf.get("prompt_por_stdin", not any("{prompt}" in x for x in self.plantilla)))
        self.tools, self.edicion = {}, set()

    def comando(self, exe, prompt, modelo, esfuerzo, conv, conf, ajustes):
        valores = {"exe": exe, "modelo": modelo or "", "esfuerzo": esfuerzo or "", "prompt": prompt}
        out = []
        for arg in self.plantilla:
            marcas = re.findall(r"\{(exe|modelo|esfuerzo|prompt)\}", arg)
            if marcas and any(not valores[m] for m in marcas):
                if out and out[-1].startswith("-") and not re.search(r"\{", out[-1]):
                    out.pop()  # «--model {modelo}» sin modelo: se quitan los dos
                continue
            for m in marcas:
                arg = arg.replace("{" + m + "}", valores[m])
            out.append(arg)
        return out

    def esfuerzo_por_omision(self, modelo, conf):
        return conf.get("esfuerzo") or "—"

    def traducir(self, ev):
        # Si la CLI imprime JSON, se muestra resumido como texto (sin adaptador propio no se sabe qué significa).
        return [{"t": "texto", "delta": json.dumps(ev, ensure_ascii=False)[:300]}, {"t": "texto_fin"}]

    def fin_por_salida(self, codigo, acc):
        return "SUCCESS" if codigo == 0 else f"ERROR_{codigo}"


def adaptador(clave, cfg=None):
    """El adaptador de una CLI: uno propio (ADAPTADORES) o el genérico si config.json la declara con «comando»."""
    if clave in ADAPTADORES:
        return ADAPTADORES[clave]
    conf = ((cfg if cfg is not None else ui.load_config()).get("ejecutores") or {}).get(clave) or {}
    return AdaptadorGenerico(clave, conf) if conf.get("comando") else None


def clis_disponibles(cfg):
    """Las CLIs que se pueden usar: las de adaptador propio y las genéricas de config.json."""
    propias = [k for k in ADAPTADORES if k != "falso"]
    genericas = [k for k, c in (cfg.get("ejecutores") or {}).items() if c.get("comando") and k not in ADAPTADORES]
    return propias + genericas + ["falso"]


def adaptador_de_log(path):
    """Adivina el adaptador por el prefijo del nombre del log (gemini-..., claude-...; neon-... es el nombre anterior de gemini)."""
    base = os.path.basename(path)
    if base.startswith("neon-"):
        return ADAPTADORES["gemini"]
    return next((a for a in ADAPTADORES.values() if base.startswith(a.prefijo + "-")), ADAPTADORES["gemini"])


# ----------------------------------------------------------------------------------------------- utilidades

ANCHO = None  # la interfaz lo fija al ancho de la pestaña del ejecutor mientras dibuja su historial


def cols():
    if ANCHO:
        return ANCHO
    return max(40, shutil.get_terminal_size((100, 40)).columns - 1)


def fit(text, width):
    """Recorta texto plano a `width` columnas (una sola línea) con elipsis."""
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: max(0, width - 1)] + "…"


def short_path(p):
    """Ruta relativa al repo; si está fuera del repo pero junto a él (p. ej. entregas), relativa a su carpeta padre."""
    p = str(p)
    for base in (REPO_PREFIX, os.path.dirname(REPO_PREFIX) if REPO_PREFIX else ""):
        if base and p.lower().startswith(base.lower() + os.sep):
            return p[len(base):].lstrip("\\/")
    return p


def plan_de(params):
    """Pasos de un plan (agy: steps[title,status]; Claude: todos[content,activeForm,status]) -> (hechos, total, título)."""
    steps = params.get("steps") or params.get("todos")
    if not isinstance(steps, list):
        return None
    cur = next((x for x in steps if x.get("status") == "in_progress"), None)
    done = sum(1 for x in steps if x.get("status") in ("done", "completed"))
    title = (cur.get("title") or cur.get("activeForm") or cur.get("content") or "") if cur else "listo"
    return done, len(steps), title


def describir(params):
    for key in CLAVES_DESC:
        if params.get(key):
            return str(params[key])
    return json.dumps(params, ensure_ascii=False)


def ruta_editada(params):
    return next((str(params[k]) for k in CLAVES_RUTA if params.get(k)), "")


def read_lines(path):
    """Contenido del archivo en líneas; None si todavía no existe (archivo nuevo)."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()
    except OSError:
        return None


def diff_lines(before, after):
    """Renglones quitados y añadidos entre dos versiones, como en git diff: [signo, número, texto].
    El número es el de la versión anterior para '-' y el de la nueva para '+'."""
    before, after, out = before or [], after or [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes():
        if op != "equal":
            out += [["-", i + 1, before[i]] for i in range(i1, i2)]
            out += [["+", j + 1, after[j]] for j in range(j1, j2)]
    return out


_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
_CODE = re.compile(r"`([^`]+)`")


def md_inline(text):
    """Markdown en línea a colores de terminal: enlace -> solo su texto, **negrita**, `código` en aqua."""
    text = _LINK.sub(lambda m: m.group(1), text)
    text = _BOLD.sub(lambda m: f"{B}{m.group(1)}{R}{ui.c('texto')}", text)
    return _CODE.sub(lambda m: f"{ui.c('aqua')}{m.group(1)}{R}{ui.c('texto')}", text)


def dur(secs):
    secs = int(secs)
    return f"{secs // 60}m {secs % 60:02d}s" if secs >= 60 else f"{secs}s"


# ----------------------------------------------------------------------------------------------- pantalla

class Screen:
    """Salida tipo CLI de IA: acciones en estilo árbol (icono, etiqueta, objeto; debajo ⎿ o el diff) y un renglón de
    estado animado al pie (carga braille y texto con brillo). Mismo estilo que la interfaz (estilo.py)."""

    def __init__(self, animate=True, detalle=False):
        self.kind, self.text, self.since = "pensando", "Pensando", time.time()
        self.lock, self.stop, self.start = threading.Lock(), False, time.time()
        self.animate = animate
        self.detalle = detalle  # True: todas las líneas cambiadas; False: las primeras PREVIEW
        self.buf = ""           # texto de la IA en curso; se imprime completo al cerrar el párrafo
        self.box = None         # grupo de acciones del mismo tipo: {"cat", "sym", "col", "label", "last", "n", ...}
        self.last_plan = ""
        self.nlines = 0
        self.on_tick = None     # función que se llama cada segundo (progreso en vivo para el tablero)

    def set(self, kind, text):
        with self.lock:
            self.kind, self.text, self.since = kind, text, time.time()

    def _status(self):
        return estilo.recortar(estilo.estado(self.text, time.time(), self.since, self.start), cols() - 1)

    def line(self, s=""):
        self.nlines += 1
        with self.lock:
            sys.stdout.write("\r\033[K" + estilo.recortar(s, cols() - 1) + "\n")
            sys.stdout.flush()

    def rewrite_last(self, s):
        """Reemplaza el último renglón impreso (para ir sumando acciones del mismo tipo). Los renglones se recortan al
        ancho, así que nunca se parten y subir uno basta."""
        with self.lock:
            sys.stdout.write("\r\033[K\033[1A\r\033[K" + estilo.recortar(s, cols() - 1) + "\n")
            sys.stdout.flush()

    # Acciones del mismo tipo seguidas van juntas; al cambiar de tipo, un renglón en blanco las separa.
    def close_box(self):
        if self.box:
            self.line()
            self.box = None

    def open_box(self, cat, sym, col, label=""):
        if not self.box or self.box["cat"] != cat:
            self.close_box()
            self.box = {"cat": cat, "sym": sym, "col": col, "label": label, "last": None, "n": 0, "stats": None,
                        "at": -1}
        self.box.update(sym=sym, col=col, label=label or self.box["label"])

    def _item(self, text, n, stats=None):
        extra = f" {ui.c('tenue')}×{n}{R}" if n > 1 else ""
        if stats is not None:
            extra += estilo.cambios(stats[0], stats[1])
        b = self.box
        return estilo.accion(b["sym"], b["col"], b["label"], text, extra)

    def plan(self, hechos, total, title):
        if title == self.last_plan:
            return  # mismo paso: no repetir
        self.last_plan = title
        self.close_box()
        self.line(estilo.accion("≡", "marca_clara", f"Paso {hechos}/{total}", title))
        self.line()

    def tool(self, label, sym, col, desc):
        self.flush_text()
        item = desc if label in ("Comando", "Estado", "Entrada") else short_path(desc)
        self.set("comando" if col == "cielo" else "pensando", f"{label} {item}")
        self.open_box(CATEGORIA.get(label, label), sym, col, label)
        if item == self.box["last"] and self.box["at"] == self.nlines and self.box["label"] == label:
            self.box["n"] += 1
            self.rewrite_last(self._item(item, self.box["n"], self.box["stats"]))
        else:
            self.box["last"], self.box["n"], self.box["stats"] = item, 1, None
            self.line(self._item(item, 1))
            self.box["at"] = self.nlines

    def edit_done(self, path, added, removed, lines=(), total_lines=0):
        """Suma las líneas añadidas y quitadas al renglón del archivo y, debajo, muestra qué cambió. Si entre medio se
        imprimió otra cosa (herramientas en paralelo), abre un renglón nuevo para el archivo."""
        item = short_path(path)
        b = self.box
        if b and b["cat"] == "Edición" and b["last"] == item and b["at"] == self.nlines:
            st = b["stats"] or [0, 0]
            b["stats"] = [st[0] + added, st[1] + removed]
            self.rewrite_last(self._item(item, b["n"], b["stats"]))
        else:
            self.flush_text()
            self.open_box("Edición", "✎", "indigo", "Edita")
            self.box["last"], self.box["n"], self.box["stats"] = item, 1, [added, removed]
            self.line(self._item(item, 1, self.box["stats"]))
            self.box["at"] = self.nlines
        if not lines:
            return
        shown = lines if self.detalle else lines[:PREVIEW]
        width = len(str(max(x[1] for x in shown)))
        for sign, num, text in shown:
            self.line(estilo.renglon_diff(sign, num, text, cols(), width))
        resto = max(total_lines, len(lines)) - len(shown)
        if resto > 0:
            pista = "más en el log" if self.detalle else "más · --detalle para verlas"
            self.line(estilo.detalle(ui.c("tenue") + f"… {resto} {pista}" + R))
        # el diff ocupa renglones: la siguiente edición del mismo archivo abre renglón propio
        self.box["at"] = -1

    def negado(self, que, motivo):
        """Una acción que la CLI negó por permisos: va aparte, en ámbar, para que el orquestador vea qué falta."""
        self.flush_text()
        self.close_box()
        self.line(estilo.negado(que, fit(motivo, 40)))
        self.line()

    def text_delta(self, s):
        self.buf += s
        self.set("pensando", "Escribiendo respuesta")

    def flush_text(self):
        """Imprime el texto de la IA con barra lateral, envuelto al ancho de la pestaña."""
        text, self.buf = self.buf.strip(), ""
        if not text:
            return
        self.close_box()
        width = cols() - 4
        for para in text.split("\n"):
            for ln in (ui.wrap(md_inline(para), width) if para.strip() else [""]):
                self.line(f"{ui.c('marca')}┃{R} {ui.c('texto')}{ln}{R}")
        self.line()

    def run(self):
        last_tick = 0.0
        while not self.stop:
            if self.animate:
                with self.lock:
                    sys.stdout.write("\r\033[K" + self._status())
                    sys.stdout.flush()
            if self.on_tick and time.time() - last_tick >= 1:
                last_tick = time.time()
                try:
                    self.on_tick()
                except OSError:
                    pass
            time.sleep(1 / 30)


def mostrar_banner(palabra, cfg=None):
    """Banner del agente con el brillo de entrada (una pasada de ~0.8 s si la salida es una terminal)."""
    ancho = cols()
    filas = estilo.banner_adaptativo(palabra, ancho, cfg=cfg)
    if not filas:
        return
    print()
    escala = estilo.escala_banner(palabra, ancho)
    if sys.stdout.isatty() and escala:
        w = estilo.ancho_banner(palabra, escala)
        sys.stdout.write("\033[?25l")
        pasos = 40
        for i in range(pasos + 1):
            banda = -8 + (w + 16) * i / pasos
            sys.stdout.write("".join("  " + x + "\n" for x in estilo.banner_adaptativo(palabra, ancho, banda, cfg)))
            sys.stdout.flush()
            time.sleep(0.8 / pasos)
            if i < pasos:
                sys.stdout.write("\033[3F")
        sys.stdout.write("\033[?25h")
    else:
        print("\n".join("  " + x for x in filas))
    print()
    print("  " + estilo.subtitulo_banner(palabra, cfg))
    print()


def header(ad, bloque, model, effort, prompt_name, conv):
    now = datetime.datetime.now().strftime("%H:%M:%S")
    mostrar_banner(ad.banner, ui.load_config())
    left = f"{ui.c('marca')}▌{R} {B}{ui.c('texto')}{ad.nombre}{R}  {ui.c('marca_clara')}{bloque}{R}"
    pad = max(2, cols() - ui.visible_len(left) - len(now) - 1)
    print(left + " " * pad + f"{ui.c('tenue')}{now}{R}")
    print(f"{ui.c('marca')}▌{R} {ui.c('ia')}{fit(f'{model} · esfuerzo {effort}', cols() - 3)}{R}")
    print(f"{ui.c('marca')}▌{R} {ui.c('tenue')}{fit(prompt_name + ' · ' + (('continúa ' + conv[:8]) if conv else 'conversación nueva'), cols() - 3)}{R}")
    print()


def footer(ok, status, code, duration, tools, usage, resp_rel, diff=None, negados=()):
    col = "ok" if ok else "error"
    print()
    print(f"{ui.c(col)}▌{R} {B}{ui.c(col)}{'✔' if ok else '✖'} {status}{R}  {ui.c('tenue')}código {code} · {dur(duration)} · {tools} acciones{R}")
    if negados:
        print(f"{ui.c(col)}▌{R} {ui.c('aviso')}⊘ {len(negados)} negada{'s' if len(negados) != 1 else ''} por permisos{R}  "
              f"{ui.c('tenue')}{fit(' · '.join(x['accion'] for x in negados), cols() - 30)}{R}")
    if diff:
        add, rem = sum(v[0] for v in diff.values()), sum(v[1] for v in diff.values())
        print(f"{ui.c(col)}▌{R} {ui.c('tenue')}cambios{R} {ui.c('ok')}+{add}{R} {ui.c('error')}-{rem}{R}  "
              f"{ui.c('tenue')}en {len(diff)} archivo{'s' if len(diff) != 1 else ''}{R}")
    print(f"{ui.c(col)}▌{R} {ui.c('tenue')}tokens{R} {B}{ui.c('texto')}{usage.get('total_tokens', 0):,}{R}  "
          f"{ui.c('tenue')}{fit('entrada %s · salida %s · razonamiento %s · caché %s' % tuple(format(usage.get(k, 0), ',') for k in ('input_tokens', 'output_tokens', 'thinking_tokens', 'cache_read_tokens')), cols() - 24)}{R}")
    print(f"{ui.c(col)}▌{R} {ui.c('tenue')}respuesta {fit(resp_rel, cols() - 13)}{R}")


# ----------------------------------------------------------------------------------------------- procesamiento

def nuevo_acc(conv=""):
    return {"conv_id": conv, "status": "SIN_RESULTADO", "response": "", "usage": {}, "duration": 0.0, "tools": 0,
            "diff": {}, "snap": {}, "edits": {}, "descs": {}, "negados": [], "base": {}, "fondo": {}}


# ----------------------------------------------------------------------------------------------- medición de cambios
# Antes se copiaba el archivo cuando la CLI anunciaba la edición y se comparaba al terminar. AGY (y OpenCode) aplican
# la edición antes de que el anuncio llegue, así que la copia ya traía el cambio y salía «+0 -0» (35 de 80 ediciones
# en una muestra de logs de SXGPC, 2026-12-10). Ahora la base de cada archivo no depende de cuándo llega el anuncio:
# la primera vez es el archivo tal como estaba al empezar el turno (foto del árbol con git, también lo no seguido;
# vacía si el archivo no existía) y después, lo último que se midió. Sin git (o un archivo ignorado por .gitignore)
# se usa la copia al anunciar (el método anterior).
SIN_BASE = object()


def _git(cwd, *args):
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def preparar_base(acc, repo):
    """Foto del árbol de trabajo al empezar el turno (ver foto_arbol)."""
    top = (_git(repo, "rev-parse", "--show-toplevel") or "").strip()
    if not top:
        return
    ref = foto_arbol(top)
    if ref:
        acc["git"] = {"top": os.path.normcase(os.path.abspath(top)), "ref": ref, "sin_seguir": set()}


def cambios_del_turno(acc):
    """Lo que cambió en el árbol durante el turno, según git (foto al empezar contra foto al terminar). Es la fuente de
    verdad del resultado: cuenta también lo que se cambió con comandos de shell y funciona con cualquier CLI, aunque no
    anuncie sus ediciones. None si no hay git."""
    g = acc.get("git")
    if not g:
        return None
    nueva = foto_arbol(g["top"])
    if not nueva:
        return None
    salida = _git(g["top"], "diff-tree", "-r", "--numstat", "--no-renames", g["ref"], nueva) or ""
    out = {}
    for linea in salida.splitlines():
        partes = linea.split("\t", 2)
        if len(partes) != 3:
            continue
        mas, menos, ruta = partes
        out[ruta.replace("/", os.sep)] = {"añadidas": int(mas) if mas.isdigit() else 0,
                                          "quitadas": int(menos) if menos.isdigit() else 0}
    return out


def foto_arbol(top):
    """El árbol de trabajo como un «tree» de git: incluye cambios sin commit y archivos sin seguimiento (respeta
    .gitignore). Se arma con un índice temporal, así no toca el índice ni el árbol del repo."""
    indice = os.path.join(ESTADO, f"indice-{os.getpid()}-{time.time_ns()}.tmp")
    env = dict(os.environ, GIT_INDEX_FILE=indice)
    try:
        if _git(top, "rev-parse", "--verify", "-q", "HEAD") is not None:
            subprocess.run(["git", "-C", top, "read-tree", "HEAD"], env=env, capture_output=True, timeout=60)
        subprocess.run(["git", "-C", top, "add", "-A"], env=env, capture_output=True, timeout=120)
        r = subprocess.run(["git", "-C", top, "write-tree"], env=env, capture_output=True, timeout=60)
        ref = r.stdout.decode().strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        ref = ""
    finally:
        try:
            os.remove(indice)
        except OSError:
            pass
    return ref


def contenido_base(acc, path):
    """Renglones del archivo al empezar el turno; None si no existía; SIN_BASE si no se puede saber por git."""
    g = acc.get("git")
    if not g:
        return SIN_BASE
    full = os.path.normcase(os.path.abspath(path))
    if not full.startswith(g["top"] + os.sep) or full in g["sin_seguir"]:
        return SIN_BASE
    rel = os.path.relpath(full, g["top"]).replace(os.sep, "/")
    texto = _git(g["top"], "show", f"{g['ref']}:{rel}")
    return None if texto is None else texto.splitlines()


def ruta_completa(path):
    """Las CLIs a veces dan rutas relativas al repo; el harness corre en otra carpeta."""
    return path if not path or os.path.isabs(path) else os.path.join(REPO_PREFIX or ".", path)


def record_diff(scr, acc, ev):
    path = ev.get("path", "")
    tot = acc["diff"].setdefault(short_path(path), [0, 0])
    tot[0] += ev.get("added", 0)
    tot[1] += ev.get("removed", 0)
    scr.edit_done(path, ev.get("added", 0), ev.get("removed", 0), ev.get("lines") or [], ev.get("total_lines", 0))


def procesar(ad, ev, scr, acc):
    """Procesa un evento crudo de la CLI. En una corrida real (acc tiene "raw") mide los cambios de cada edición:
    guarda el archivo al empezar la herramienta, lo compara al terminar y escribe un evento "cambio_medido" en el log
    para que --replay lo muestre igual ("neon_diff" en los logs anteriores al 2026-12-01)."""
    if ev.get("event") in ("cambio_medido", "neon_diff"):
        record_diff(scr, acc, ev)
        return
    if ev.get("event") == "ejecutor_inicio":
        return
    if ev.get("event") == "salida_texto":
        texto = ev.get("texto", "")
        if hasattr(ad, "texto_de_salida"):  # el adaptador genérico la trata como texto de la IA
            scr.text_delta(texto + "\n")
        else:
            scr.line(f"  {ui.c('tenue')}{fit(texto, cols() - 4)}{R}")
        return
    for n in ad.traducir(ev):
        t = n["t"]
        if t == "init":
            acc["conv_id"] = n["conv"] or acc["conv_id"]
        elif t == "tool":
            acc["tools"] += 1
            nombre, params = n["nombre"], n["params"]
            label, sym, col = ad.estilo(nombre)
            padre = acc["fondo"].get(n.get("padre"))
            if padre is not None:  # acción de un subagente: va a su rama del panel de segundo plano, no al flujo
                padre["ultimo"] = f"{label} {short_path(describir(params))}"
                if n.get("id") is not None:
                    padre["hijos"].add(n["id"])
                continue
            if label == "Agente" or n.get("fondo"):
                acc["fondo"][n["id"]] = {"tipo": "Subagente" if label == "Agente" else "Comando",
                                         "nombre": str(params.get("description") or describir(params)),
                                         "inicio": time.time(), "fin": None, "ultimo": "", "hijos": set(),
                                         "persiste": label != "Agente"}
            if label == "Plan":
                p = plan_de(params)
                if p:
                    scr.flush_text()
                    scr.set("pensando", f"Plan {p[0]}/{p[1]} · {p[2]}")
                    scr.plan(*p)
                continue
            acc["descs"][n["id"]] = f"{nombre} {describir(params)}"
            leida = ruta_editada(params) if label == "Lee" else ""
            if leida.lower().endswith(IMAGENES):
                acc["imagenes"] = acc.get("imagenes", 0) + 1
                if LIMITE_IMAGENES and acc["imagenes"] > LIMITE_IMAGENES and "raw" in acc and not acc.get("detener"):
                    # Se corta en el momento (no en el próximo latido). Si la CLI ya había terminado, el intento queda
                    # igual como DETENIDO: superó la muestra aunque no hubiera nada que cortar.
                    acc["detener"] = (f"leyó más de {LIMITE_IMAGENES} imágenes en el turno (la muestra máxima es "
                                      f"{LIMITE_IMAGENES}; ampliar requiere justificarlo)")
                    scr.set("comando", f"Deteniendo: {acc['detener']}")
                    if "proc" in acc:
                        ui.matar_arbol(acc["proc"])
            path = ruta_completa(ruta_editada(params)) if nombre in ad.edicion else ""
            if path and "raw" in acc:
                clave = os.path.normcase(os.path.abspath(path))
                base = acc["base"].get(clave, SIN_BASE)
                if base is SIN_BASE:
                    base = contenido_base(acc, path)
                if base is SIN_BASE:
                    base = read_lines(path)
                acc["snap"][n["id"]] = base
                acc["edits"][n["id"]] = path
            scr.tool(label, sym, col, describir(params))
        elif t == "tool_fin":
            f = acc["fondo"].get(n["id"])
            if f is not None and not f["persiste"]:
                f["fin"] = time.time()  # un comando en segundo plano sigue hasta el final del turno
            if any(n["id"] in x["hijos"] for x in acc["fondo"].values()):
                continue
            if "raw" in acc and n["id"] in acc["snap"]:
                path = acc["edits"].pop(n["id"])
                ahora = read_lines(path)
                lines = diff_lines(acc["snap"].pop(n["id"]), ahora)
                acc["base"][os.path.normcase(os.path.abspath(path))] = ahora
                ev_diff = {"event": "cambio_medido", "path": path, "added": sum(x[0] == "+" for x in lines),
                           "removed": sum(x[0] == "-" for x in lines), "lines": lines[:MAX_GUARDADAS],
                           "total_lines": len(lines)}
                acc["raw"].write(json.dumps(ev_diff, ensure_ascii=False) + "\n")
                record_diff(scr, acc, ev_diff)
            scr.set("pensando", "Pensando")
        elif t == "negado":
            que = acc["descs"].get(n["id"], "herramienta")
            acc["negados"].append({"accion": que, "motivo": n.get("motivo", "")})
            scr.negado(que, n.get("motivo", ""))
        elif t == "texto":
            scr.text_delta(n["delta"])
            acc["ultimo_texto"] = n["delta"]
        elif t == "uso_parcial":
            u, tot = n.get("uso") or {}, acc.setdefault("usage", {})
            tot["input_tokens"] = tot.get("input_tokens", 0) + int(u.get("input", 0) or 0)
            tot["output_tokens"] = tot.get("output_tokens", 0) + int(u.get("output", 0) or 0)
            tot["thinking_tokens"] = tot.get("thinking_tokens", 0) + int(u.get("reasoning", 0) or 0)
            tot["cache_read_tokens"] = tot.get("cache_read_tokens", 0) + int((u.get("cache") or {}).get("read", 0) or 0)
            tot["total_tokens"] = tot["input_tokens"] + tot["output_tokens"]
        elif t == "texto_fin":
            scr.flush_text()
            scr.set("pensando", "Pensando")
        elif t == "fin":
            if n.get("error"):
                scr.flush_text()
                scr.close_box()
                for ln in ui.wrap(f"✖ {n['error']}", cols() - 4):
                    scr.line(f"  {ui.c('error')}{ln}{R}")
            acc["conv_id"] = n.get("conv") or acc["conv_id"]
            for f in acc["fondo"].values():
                f["fin"] = f["fin"] or time.time()
            acc["status"], acc["response"] = n["status"], n["respuesta"]
            acc["usage"], acc["duration"] = n["uso"], n["duracion"]


def escribir_vivo(path, ad, bloque, model, effort, scr, acc):
    """Progreso en vivo para el tablero (dispatch.py). Se reescribe cada segundo y se borra al terminar; si queda uno
    viejo (el proceso murió), el tablero lo ignora porque no se actualiza."""
    data = {"cli": ad.clave, "nombre": ad.nombre, "bloque": bloque, "modelo": model, "esfuerzo": effort,
            "inicio": scr.start, "actualizado": time.time(), "tipo": scr.kind, "accion": scr.text,
            "acciones": acc["tools"], "añadidas": sum(v[0] for v in acc["diff"].values()),
            "quitadas": sum(v[1] for v in acc["diff"].values()), "archivos": len(acc["diff"]),
            "tokens": (acc.get("usage") or {}).get("total_tokens"), "imagenes": acc.get("imagenes", 0)}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    ui.reemplazar(tmp, path, obligatorio=False)  # un latido perdido no importa; detener el turno, sí


# ----------------------------------------------------------------------------------------------- modos

def limpiar(ad, exe, bloques):
    """Borra la conversación de cada bloque aceptado, para no acumular caché en la PC.
    Solo toca la conversación registrada en estado/<prefijo>-<bloque>.json; los logs y el CSV de uso se conservan."""
    for bloque in bloques:
        path = os.path.join(ESTADO, f"{ad.prefijo}-{bloque}.json")
        try:
            with open(path, encoding="utf-8") as f:
                est = json.load(f)
        except (OSError, ValueError):
            print(f"{ui.c('aviso')}▌{R} {bloque}: sin estado/{ad.prefijo}-{bloque}.json; no se borra nada.")
            continue
        conv = est.get("conversation_id", "")
        if not conv or est.get("conversacion_borrada"):
            print(f"{ui.c('tenue')}▌ {bloque}: {'ya estaba borrada' if conv else 'sin conversation_id'}.{R}")
            continue
        ok, out = ad.limpiar(exe, conv)
        print(f"{ui.c('ok' if ok else 'error')}▌{R} {bloque}: {out}")
        if ok:
            est["conversacion_borrada"] = True
            with open(path, "w", encoding="utf-8") as f:
                json.dump(est, f, ensure_ascii=False, indent=2)
            marcar_integrado(ad.nombre, bloque)


def marcar_turno(nombre, bloque, fase, detalle, modelo=None, esfuerzo=None, evento=None):
    """Fila del ejecutor en el tablero (tasks.js) al empezar y al terminar un turno, para que no dependa de que el
    orquestador la escriba a mano. El tablero es un extra: si falla, el turno sigue."""
    try:
        import dispatch
        data = dispatch.load()
        lista = data.setdefault("ejecutores", [])
        ej = next((x for x in lista if x.get("nombre", "").lower() == nombre.lower()), None)
        if ej is None:
            ej = {"nombre": nombre}
            lista.append(ej)
        ej.update(fase=fase, bloque=bloque, detalle=detalle, cambio=time.time())
        if modelo:
            ej["modelo"] = modelo
        if esfuerzo:
            ej["esfuerzo"] = esfuerzo
        if evento:
            dispatch.agregar_evento(data, evento)
        dispatch.guardar(data)
    except Exception as e:
        print(f"{ui.c('aviso')}▌{R} {bloque}: no se pudo actualizar el tablero ({type(e).__name__}: {e})")


def marcar_integrado(nombre, bloque):
    """Al limpiar un bloque aceptado, su fila del tablero pasa a «integrado» (si el ejecutor sigue en ese bloque)."""
    try:
        import dispatch
        data = dispatch.load()
        ej = next((x for x in data.get("ejecutores", []) if x.get("nombre", "").lower() == nombre.lower()), None)
        if ej is None or (ej.get("bloque") not in (bloque, "", "-", None)):
            return
        ahora = datetime.datetime.now().strftime("%H:%M")
        ej.update(fase="integrado", bloque=bloque, detalle=f"{bloque} aceptado; conversación borrada {ahora}",
                  cambio=time.time())
        dispatch.agregar_evento(data, f"{nombre}: {bloque} aceptado y su conversación borrada")
        dispatch.guardar(data)
    except Exception as e:  # el tablero es un extra: limpiar ya hizo su trabajo
        print(f"{ui.c('aviso')}▌{R} {bloque}: no se pudo marcar en el tablero ({type(e).__name__}: {e})")


def replay(ad, path, detalle=False):
    """Reproduce una corrida guardada (para ver el formato sin gastar cuota)."""
    acc = nuevo_acc()
    scr = Screen(animate=False, detalle=detalle)
    bloque = re.sub(r"-\d{8}-\d{6}\.jsonl$", "", os.path.basename(path))[len(ad.prefijo) + 1:]
    eventos = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                eventos.append(json.loads(line))
            except ValueError:
                continue
    global REPO_PREFIX
    inicio = next((ev for ev in eventos if ev.get("event") == "ejecutor_inicio"), {})
    REPO_PREFIX = inicio.get("repo", REPO_PREFIX)
    modelo = next((n.get("modelo") for ev in eventos for n in ad.traducir(ev) if n["t"] == "init"), "") or "?"
    esfuerzo = inicio.get("esfuerzo") or ad.esfuerzo_por_omision(modelo, {})
    header(ad, bloque, modelo, esfuerzo, "repetición de " + os.path.basename(path), inicio.get("conv", ""))
    for ev in eventos:
        procesar(ad, ev, scr, acc)
    scr.flush_text()
    scr.close_box()
    footer(acc["status"] == "SUCCESS", acc["status"], 0, acc["duration"], acc["tools"], acc["usage"], "(repetición)",
           acc["diff"], acc["negados"])


def resolver_exe(exe):
    """Ruta del ejecutable de la CLI. Si es un .cmd de npm que solo llama a un .exe (claude.cmd), devuelve ese .exe:
    así no pasa por cmd.exe, que altera comillas, paréntesis, % o & en los argumentos."""
    path = shutil.which(exe) or exe
    if path.lower().endswith(".cmd") and os.path.exists(path):
        with open(path, encoding="utf-8", errors="replace") as f:
            m = re.search(r'"%dp0%\\([^"]+\.exe)"', f.read(), re.I)
        if m:
            real = os.path.join(os.path.dirname(path), m.group(1))
            if os.path.exists(real):
                return real
    return path


def main():
    global REPO_PREFIX
    cfg = ui.load_config()
    ap = argparse.ArgumentParser(description="Lanza un turno de un ejecutor de IA por su CLI.")
    ap.add_argument("--cli", default="", help="adaptador: " + ", ".join(ADAPTADORES))
    ap.add_argument("--repo", default="", help="carpeta donde trabaja el ejecutor (por omisión, \"repo\" de config.json)")
    ap.add_argument("--bloque")
    ap.add_argument("--prompt", help="Markdown archivado en Prompts/ (o texto plano)")
    ap.add_argument("--conv", default="", help="conversación o sesión para continuar")
    ap.add_argument("--model", default="")
    ap.add_argument("--effort", default="", help="low|medium|high|xhigh|max; vacío = el del modelo o de config.json")
    ap.add_argument("--replay", default="", help="reproduce un logs/*.jsonl sin llamar a la IA")
    ap.add_argument("--detalle", action="store_true", help="muestra todas las líneas cambiadas, no solo las primeras")
    ap.add_argument("--limpiar", nargs="+", metavar="BLOQUE", help="borra la conversación de esos bloques")
    ap.add_argument("--log", default="", help="ruta del registro jsonl del turno (la elige el supervisor)")
    ap.add_argument("--sin-estilo", action="store_true",
                    help="no antepone la instrucción de estilo de respuesta (estilo_ejecutores de config.json)")
    args = ap.parse_args()
    global LIMITE_IMAGENES
    LIMITE_IMAGENES = int((cfg.get("limites") or {}).get("imagenes_por_turno", LIMITE_IMAGENES) or 0)
    repo = os.path.abspath(args.repo) if args.repo else cfg.get("repo", "")
    REPO_PREFIX = repo
    ui.init_terminal()

    if args.replay:
        ad = ADAPTADORES[args.cli] if args.cli else adaptador_de_log(args.replay)  # la ruta del repo sale del log
        replay(ad, args.replay, args.detalle)
        return
    clave = args.cli or cfg.get("cli_por_omision", "gemini")
    ad = adaptador(clave, cfg)
    if ad is None:
        ap.error(f"--cli {clave}: no hay adaptador ni «comando» en config.json (hay: {', '.join(clis_disponibles(cfg))})")
    conf = cfg.get("ejecutores", {}).get(clave, {})
    exe = resolver_exe(conf.get("exe", clave))
    if args.limpiar:
        limpiar(ad, exe, args.limpiar)
        return
    if not args.bloque or not args.prompt:
        ap.error("--bloque y --prompt son obligatorios (o usa --replay / --limpiar)")
    if ui.pausado(cfg):
        sys.exit(f"Flujo en pausa ({ui.motivo_pausa()}). Se reanuda cuando el usuario lo indique.")
    os.makedirs(LOGS, exist_ok=True)
    os.makedirs(ESTADO, exist_ok=True)

    with open(args.prompt, encoding="utf-8") as f:
        prompt = f.read()
    # Prompt archivado en Markdown (Prompts/prompts-<fecha>-<bloque>.md): el ejecutor recibe solo el bloque ```text.
    if args.prompt.lower().endswith(".md"):
        m = re.search(r"```text\s*\n(.*?)\n```", prompt, re.S)
        if not m:
            sys.exit(f"{args.prompt}: no tiene un bloque ```text con el prompt.")
        prompt = m.group(1)
    prompt = prompt.strip()
    # Estilo de respuesta del ejecutor (por omisión «caveman», para gastar menos tokens): va antes del prompt.
    estilo = "" if args.sin_estilo else ui.texto_estilo(cfg, conf)
    if estilo:
        prompt = f"{estilo}\n\n{prompt}"
    model = args.model or conf.get("modelo", "")
    effort_flag = args.effort or (conf.get("esfuerzo", "") if clave != "gemini" else "")
    model, effort_flag = ad.ajustar(model, effort_flag)
    effort = effort_flag or ad.esfuerzo_por_omision(model, conf)
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    raw_path = os.path.abspath(args.log) if args.log else os.path.join(LOGS, f"{ad.prefijo}-{args.bloque}-{stamp}.jsonl")
    resp_path = raw_path[:-len(".jsonl")] + ".md" if raw_path.endswith(".jsonl") else raw_path + ".md"
    os.makedirs(os.path.dirname(raw_path), exist_ok=True)
    estado_path = os.path.join(ESTADO, f"{ad.prefijo}-{args.bloque}.json")
    if os.path.exists(estado_path):
        os.remove(estado_path)
    ajustes = os.path.join(ESTADO, f"{ad.prefijo}-{args.bloque}.ajustes.json")
    contador_imagenes = os.path.join(ESTADO, f"{ad.prefijo}-{args.bloque}.imagenes")
    os.environ["FLUJO_CONTADOR_IMAGENES"] = contador_imagenes  # para el hook de Claude (limite_lecturas.py)
    os.environ["FLUJO_LIMITE_IMAGENES"] = str(LIMITE_IMAGENES)
    if os.path.exists(contador_imagenes):
        os.remove(contador_imagenes)
    cmd = ad.comando(exe, prompt, model, effort_flag, args.conv, conf, ajustes)

    marcar_turno(ad.nombre, args.bloque, "trabajando", f"{args.bloque} en curso · {os.path.basename(args.prompt)}",
                 model, effort, f"{ad.nombre}: {args.bloque} lanzado ({model})")
    header(ad, args.bloque, model, effort, os.path.basename(args.prompt), args.conv)
    scr = Screen(detalle=args.detalle)
    acc = nuevo_acc(args.conv)
    vivo_path = os.path.join(ESTADO, f"{ad.prefijo}-{args.bloque}.vivo.json")
    detener_path = os.path.join(ESTADO, f"{ad.prefijo}-{args.bloque}.detener")

    def latido():
        escribir_vivo(vivo_path, ad, args.bloque, model, effort, scr, acc)
        # Parada limpia: «dispatch.py detener <prefijo>-<bloque>» o la hora de todo_detenido (03:00) sin tiempo extra.
        if "proc" in acc and not acc.get("detener"):
            motivo = ui.motivo_para_detener(cfg, detener_path)
            if motivo:
                acc["detener"] = motivo
                scr.set("comando", f"Deteniendo: {motivo}")
                ui.matar_arbol(acc["proc"])

    scr.on_tick = latido
    th = threading.Thread(target=scr.run, daemon=True)
    th.start()
    preparar_base(acc, repo)
    with open(raw_path, "w", encoding="utf-8") as raw:
        acc["raw"] = raw
        raw.write(json.dumps({"event": "ejecutor_inicio", "cli": clave, "repo": repo, "modelo": model,
                              "esfuerzo": effort, "conv": args.conv, "prompt": os.path.basename(args.prompt)},
                             ensure_ascii=False) + "\n")
        proc = subprocess.Popen(cmd, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ad.entorno(conf, ajustes),
                                stdin=subprocess.PIPE if ad.prompt_por_stdin else subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace")
        acc["proc"] = proc
        try:
            if ad.prompt_por_stdin:
                proc.stdin.write(prompt)
                proc.stdin.close()
            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                    if not isinstance(ev, dict):
                        raise ValueError
                    raw.write(line)
                except ValueError:  # salida de texto (CLIs sin JSON): se guarda como evento para verla después
                    if not line.strip():
                        continue
                    ev = {"event": "salida_texto", "texto": line.rstrip("\r\n")}
                    raw.write(json.dumps(ev, ensure_ascii=False) + "\n")
                raw.flush()
                try:
                    procesar(ad, ev, scr, acc)
                except Exception as e:  # un evento con formato inesperado no debe dejar a la IA trabajando sin nadie
                    scr.line(f"{ui.c('aviso')}⚠ evento no reconocido ({type(e).__name__}: {fit(e, 60)}); sigue en el log{R}")
            proc.wait()
            st = ad.fin_por_salida(proc.returncode, acc)
            if st and acc.get("status") == "SIN_RESULTADO":
                acc["status"] = st
                acc["response"] = acc.get("response") or acc.get("ultimo_texto", "")
        except KeyboardInterrupt:
            # Ctrl+C: se detiene la CLI y se escribe el estado igual, para que nadie se quede esperando.
            acc["status"] = "INTERRUMPIDO"
            ui.matar_arbol(proc)
            proc.wait()
    if acc.get("detener"):
        acc["status"] = "DETENIDO"
        acc["response"] = (acc["response"] + "\n\n" if acc["response"] else "") + f"Detenido: {acc['detener']}."
        scr.flush_text()
        scr.close_box()
        scr.line(f"  {ui.c('aviso')}⏹ Detenido{R}  {ui.c('texto')}{acc['detener']}{R}")
    scr.flush_text()
    scr.close_box()
    scr.stop = True
    th.join(timeout=1)
    sys.stdout.write("\r\033[K")
    for tmp in (ajustes, detener_path, contador_imagenes):
        try:
            os.remove(tmp)
        except OSError:
            pass

    usage, duration, status, conv_id = acc["usage"], acc["duration"], acc["status"], acc["conv_id"]
    cambios = cambios_del_turno(acc)
    with open(resp_path, "w", encoding="utf-8") as f:
        f.write(acc["response"])
    with open(estado_path, "w", encoding="utf-8") as f:
        json.dump({"cli": clave, "bloque": args.bloque, "modelo": model, "esfuerzo": effort, "uso": usage,
                   "duracion_s": round(duration, 1), "conversation_id": conv_id, "status": status,
                   "exit_code": proc.returncode, "respuesta": resp_path, "log": raw_path,
                   "cambios": cambios if cambios is not None else
                   {k: {"añadidas": v[0], "quitadas": v[1]} for k, v in acc["diff"].items()},
                   "negados": acc["negados"], "uso_reportado": bool(usage),
                   "fin": datetime.datetime.now().isoformat(timespec="seconds")}, f, ensure_ascii=False, indent=2)
    # El latido se borra recién con el resultado escrito: quien siga este turno por archivos (un supervisor que se
    # reinició) nunca ve un momento sin latido ni resultado (antes lo daba por muerto mientras se medían los cambios).
    try:
        os.remove(vivo_path)
    except OSError:
        pass
    uso_csv = os.path.join(ui.DATOS, f"uso-{ad.prefijo}.csv")
    nuevo = not os.path.exists(uso_csv)
    with open(uso_csv, "a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        if nuevo:
            w.writerow(["fin", "bloque", "modelo", "esfuerzo", "estado", "duracion_s", "input_tokens", "output_tokens",
                        "thinking_tokens", "cache_read_tokens", "total_tokens", "conversation_id", "prompt"])
        w.writerow([datetime.datetime.now().isoformat(timespec="seconds"), args.bloque, model, effort, status,
                    round(duration, 1), usage.get("input_tokens", 0), usage.get("output_tokens", 0),
                    usage.get("thinking_tokens", 0), usage.get("cache_read_tokens", 0), usage.get("total_tokens", 0),
                    conv_id, os.path.basename(args.prompt)])
    fase = {"SUCCESS": "entregado", "CUOTA": "sin cuota", "DETENIDO": "detenido",
            "INTERRUMPIDO": "detenido"}.get(status, "error")
    total = usage.get("total_tokens", 0) or 0
    marcar_turno(ad.nombre, args.bloque, fase,
                 f"{args.bloque}: {status} · {total:,} tokens · {round(duration / 60)} min · {datetime.datetime.now():%H:%M}",
                 evento=f"{ad.nombre}: {args.bloque} terminó ({status})")
    footer(status == "SUCCESS" and proc.returncode == 0, status, proc.returncode, duration, acc["tools"], usage,
           os.path.relpath(resp_path, ui.DATOS), acc["diff"], acc["negados"])


if __name__ == "__main__":
    main()
