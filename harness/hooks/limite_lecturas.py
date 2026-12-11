"""Hook PreToolUse de Claude Code (lo instala ejecutor.py en los ajustes de cada turno): muestra máxima de imágenes.

Cuenta las imágenes que el ejecutor lee en el turno. Pasada la muestra (FLUJO_LIMITE_IMAGENES, por omisión 5), niega
la lectura antes de que ocurra (código 2: Claude Code no corre la herramienta y le muestra el motivo). Para otras CLIs,
ejecutor.py corta el turno al pasarla (después de leer la de más).
El contador vive en FLUJO_CONTADOR_IMAGENES (un archivo por turno en estado/); sin esas variables no hace nada.
"""
import json
import os
import sys

IMAGENES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff", ".ico", ".svg", ".psd")


def main():
    contador = os.environ.get("FLUJO_CONTADOR_IMAGENES")
    limite = int(os.environ.get("FLUJO_LIMITE_IMAGENES", "5") or 0)
    if not contador or not limite:
        return 0
    try:
        datos = json.load(sys.stdin)
    except ValueError:
        return 0
    entrada = datos.get("tool_input") or {}
    ruta = str(entrada.get("file_path") or entrada.get("path") or "")
    if not ruta.lower().endswith(IMAGENES):
        return 0
    try:
        with open(contador, encoding="utf-8") as f:
            n = int(f.read().strip() or 0)
    except (OSError, ValueError):
        n = 0
    if n >= limite:
        sys.stderr.write(f"Límite del harness: ya revisaste {n} imágenes en este turno (muestra máxima {limite}). "
                         "No leas más: trabaja con la muestra y, si de verdad hace falta ampliarla, explícalo en DUDA "
                         "para que el orquestador lo decida.\n")
        return 2
    with open(contador, "w", encoding="utf-8") as f:
        f.write(str(n + 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
