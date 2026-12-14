r"""Tiras comparativas de imágenes: varias capturas recortadas a la misma zona, una al lado de la otra y con su nombre,
en una sola imagen chica. Así el prompt apunta a una tira en vez de pedirle al ejecutor que abra cada captura entera
(las imágenes dispararon el gasto de A45 en SXGPC; la tira de A46 se hizo a mano). Sin IA y sin tokens.

  flujo.cmd tira <salida.png> <imagen> [<imagen> ...] [--recorte X,Y,ANCHO,ALTO] [--alto 360] [--ancho-max 1600]
                 [--etiquetas "antes,después,..."] [--columnas N]

  --recorte      la misma zona de cada imagen (en píxeles de la imagen original); sin recorte, la imagen entera
  --alto         alto de cada cuadro en la tira (se escala manteniendo la proporción)
  --ancho-max    si la tira queda más ancha, se reduce entera (menos píxeles = menos tokens al leerla)
  --columnas     cuadros por fila (por omisión, todos en una fila)
Necesita Pillow (pip install pillow); si falta, lo dice y no hace nada.
"""
import argparse
import os
import sys


def armar(salida, imagenes, recorte=None, alto=360, ancho_max=1600, etiquetas=None, columnas=0):
    from PIL import Image, ImageDraw, ImageFont
    cuadros = []
    for i, ruta in enumerate(imagenes):
        with Image.open(ruta) as im:
            im = im.convert("RGB")
            if recorte:
                x, y, an, al = recorte
                im = im.crop((x, y, min(x + an, im.width), min(y + al, im.height)))
            esc = alto / im.height
            im = im.resize((max(1, round(im.width * esc)), alto))
            nombre = (etiquetas[i] if etiquetas and i < len(etiquetas) else os.path.splitext(os.path.basename(ruta))[0])
            cuadros.append((im, nombre))
    columnas = columnas or len(cuadros)
    filas = [cuadros[i:i + columnas] for i in range(0, len(cuadros), columnas)]
    margen, rotulo = 6, 22
    ancho = max(sum(c[0].width for c in f) + margen * (len(f) + 1) for f in filas)
    total_alto = len(filas) * (alto + rotulo + margen) + margen
    tira = Image.new("RGB", (ancho, total_alto), (24, 24, 27))
    dibujo = ImageDraw.Draw(tira)
    try:
        fuente = ImageFont.truetype("arial.ttf", 15)
    except OSError:
        fuente = ImageFont.load_default()
    y = margen
    for f in filas:
        x = margen
        for im, nombre in f:
            dibujo.text((x + 2, y + 2), nombre, fill=(226, 232, 240), font=fuente)
            tira.paste(im, (x, y + rotulo))
            x += im.width + margen
        y += alto + rotulo + margen
    if ancho_max and tira.width > ancho_max:
        tira = tira.resize((ancho_max, round(tira.height * ancho_max / tira.width)))
    os.makedirs(os.path.dirname(os.path.abspath(salida)), exist_ok=True)
    tira.save(salida)
    return tira.size


def main(argv=None):
    ap = argparse.ArgumentParser(prog="flujo.cmd tira", description="Tira comparativa de imágenes (sin IA).")
    ap.add_argument("salida")
    ap.add_argument("imagenes", nargs="+")
    ap.add_argument("--recorte", help="X,Y,ANCHO,ALTO")
    ap.add_argument("--alto", type=int, default=360)
    ap.add_argument("--ancho-max", type=int, default=1600)
    ap.add_argument("--etiquetas", help="nombres separados por comas, en el orden de las imágenes")
    ap.add_argument("--columnas", type=int, default=0)
    a = ap.parse_args(argv)
    import importlib.util
    if importlib.util.find_spec("PIL") is None:
        print("Falta Pillow para armar tiras: «pip install pillow» (instalarlo lo decide el usuario).")
        return 1
    faltan = [x for x in a.imagenes if not os.path.isfile(x)]
    if faltan:
        print(f"No existen: {', '.join(faltan)}")
        return 1
    recorte = None
    if a.recorte:
        try:
            recorte = [int(v) for v in a.recorte.split(",")]
            assert len(recorte) == 4
        except (ValueError, AssertionError):
            print("--recorte va como X,Y,ANCHO,ALTO (cuatro números)")
            return 1
    etiquetas = [x.strip() for x in a.etiquetas.split(",")] if a.etiquetas else None
    an, al = armar(a.salida, a.imagenes, recorte, a.alto, a.ancho_max, etiquetas, a.columnas)
    print(f"Tira lista: {a.salida} ({len(a.imagenes)} imágenes, {an}×{al} px)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
