r"""El ejecutor mecánico: corre comandos de la cola sin IA y sin tokens, y deja un extracto para quien lo necesite.

Lo lanza ejecutor.py como si fuera una CLI más (adaptador «mecanico»): así tiene su lugar en la lista de ejecutores,
su worktree, su registro en vivo, la parada limpia y la medición de cambios con git, igual que los de IA.

Entrada (stdin, JSON): {"tarea": "T003", "pasos": ["cmake --build build", ...], "timeout_s": 1800}
Salida: eventos JSON por renglón (init, tool, tool_fin, texto, fin) y la salida completa en
<datos>/logs/mecanico-<tarea>-<hora>.salida.txt. El resultado (fin.respuesta) es el extracto: causa raíz primero.
Los pasos van en orden; el primero que falla corta la serie (como «&&»).
"""
import datetime
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
from harness.mecanico.extracto import extracto  # noqa: E402

LINEAS_EN_VIVO = 30  # renglones de cada paso que se ven en vivo; el resto queda en la salida completa


def e(**x):
    print(json.dumps(x, ensure_ascii=False), flush=True)


def main():
    for f in (sys.stdin, sys.stdout):
        try:
            f.reconfigure(encoding="utf-8")
        except Exception:
            pass
    spec = json.loads(sys.stdin.read() or "{}")
    pasos, tarea = spec.get("pasos") or [], spec.get("tarea", "x")
    limite = float(spec.get("timeout_s") or 1800)
    datos = os.environ.get("FLUJO_DATOS") or os.getcwd()
    os.makedirs(os.path.join(datos, "logs"), exist_ok=True)
    salida_path = os.path.join(datos, "logs", f"mecanico-{tarea}-{datetime.datetime.now():%Y%m%d-%H%M%S}.salida.txt")
    t0, codigo, todo, fallo = time.time(), 0, [], ""
    e(tipo="init", conv=f"mecanico-{tarea}", modelo="sin IA")
    with open(salida_path, "w", encoding="utf-8", errors="replace") as sal:
        for i, paso in enumerate(pasos):
            e(tipo="tool", id=f"p{i}", nombre="Comando", params={"command": paso})
            sal.write(f"$ {paso}\n")
            ini = time.time()
            proc = subprocess.Popen(paso, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
            propias, vistas = [], 0
            for linea in proc.stdout:
                sal.write(linea)
                propias.append(linea.rstrip("\n"))
                if vistas < LINEAS_EN_VIVO:
                    e(tipo="texto", texto=linea.rstrip("\n"))
                    vistas += 1
                if time.time() - ini > limite:
                    proc.kill()
                    propias.append(f"[detenido: superó {limite:.0f} s]")
                    break
            codigo = proc.wait()
            if len(propias) > LINEAS_EN_VIVO:
                e(tipo="texto", texto=f"… {len(propias) - LINEAS_EN_VIVO} renglones más en la salida completa")
            sal.write(f"[código {codigo} · {time.time() - ini:.1f} s]\n\n")
            todo += propias
            e(tipo="tool_fin", id=f"p{i}")
            if codigo != 0:
                fallo = paso
                break
    resumen = extracto("\n".join(todo))
    cab = (f"Código {codigo}" + (f" en «{fallo}»" if fallo else "") + f" · {len(pasos)} paso(s) · "
           f"{time.time() - t0:.1f} s\nSalida completa: {salida_path}")
    cero = {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0, "cache_read_tokens": 0, "total_tokens": 0}
    e(tipo="fin", status="SUCCESS" if codigo == 0 else f"CODIGO_{codigo}", respuesta=f"{cab}\n\n{resumen}",
      uso=cero, duracion=round(time.time() - t0, 2), conv=f"mecanico-{tarea}")


if __name__ == "__main__":
    main()
