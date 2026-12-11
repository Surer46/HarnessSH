"""Hook PostToolUse (asyncRewake) del orquestador.

Si la herramienta lanzó `flujo.cmd ejecutor ... --bloque <B>`, espera en segundo plano
(sin gastar tokens) a que el ejecutor termine y sale con código 2 para despertar al
orquestador con un aviso. Cualquier otro comando sale con 0 al instante.

Fin = existe estado/<cli>-<B>.json más nuevo que el lanzamiento y no existe <cli>-<B>.vivo.json.
"""
import json
import os
import re
import sys
import time

# Datos del proyecto: FLUJO_DATOS o, en una copia portátil, la carpeta del harness (dos niveles arriba).
_RAIZ = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ESTADO = os.path.join(os.environ.get("FLUJO_DATOS") or _RAIZ, "estado")
SONDEO = int(os.environ.get("AVISAR_FIN_SONDEO", "20"))
LIMITE = 6 * 3600 - 60


def main() -> int:
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        datos = json.load(sys.stdin)
    except Exception:
        return 0
    entrada = datos.get("tool_input") or {}
    cmd = entrada.get("command") or entrada.get("text") or ""
    if not isinstance(cmd, str) or "flujo" not in cmd or "ejecutor" not in cmd:
        return 0
    m = re.search(r"--bloque\s+[\"']?([A-Za-z0-9_.\-]+)", cmd)
    if not m:
        return 0
    bloque = m.group(1)
    c = re.search(r"--cli\s+[\"']?([A-Za-z0-9_\-]+)", cmd)
    cli = c.group(1) if c else "gemini"
    final = os.path.join(ESTADO, f"{cli}-{bloque}.json")
    vivo = os.path.join(ESTADO, f"{cli}-{bloque}.vivo.json")

    t0 = time.time() - 5
    while time.time() - t0 < LIMITE:
        if (os.path.exists(final) and os.path.getmtime(final) >= t0
                and not os.path.exists(vivo)):
            break
        time.sleep(SONDEO)
    else:
        print(f"[flujo] El ejecutor {cli} {bloque} sigue sin terminar tras 6 h: revisa su pestaña.",
              file=sys.stderr)
        return 2

    status = "?"
    try:
        with open(final, encoding="utf-8") as f:
            status = json.load(f).get("status", "?")
    except Exception as e:
        status = f"ilegible ({e})"
    tipo = "informe entregas/auditoria-" + bloque[4:] + ".md" if bloque.startswith("AUD-") \
        else "entrega en entregas/"
    print(f"[flujo] Terminó el ejecutor {cli} {bloque}: status {status}. Revisa su {tipo} "
          f"y {final}.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
