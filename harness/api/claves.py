"""Las claves de API del usuario: cifradas con su cuenta de Windows (DPAPI) en ~/.flujo/claves.json.

Nunca van en config.json, ni en el proyecto, ni en el ZIP, ni en los registros. Cada una queda atada al servidor con el
que se dio de alta: cambiar la «url» en config.json no alcanza para mandarla a otro lado. La variable de entorno del
proveedor también sirve, solo con su servidor oficial. El cifrado protege el archivo (copias, respaldos, otra cuenta);
no protege de un programa que corra con la sesión del usuario.
"""
import base64
import datetime
import json
import os

from harness.api import proveedores


class SinClave(Exception):
    pass


def ruta():
    return os.environ.get("FLUJO_CLAVES") or os.path.join(os.path.expanduser("~"), ".flujo", "claves.json")


def _dpapi(datos, cifrar):
    if os.name != "nt":
        raise ValueError("guardar claves necesita Windows; en otro sistema usa la variable de entorno del proveedor")
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("n", wintypes.DWORD), ("p", ctypes.c_void_p)]
    buf = ctypes.create_string_buffer(datos, len(datos))
    entra, sale = Blob(len(datos), ctypes.cast(buf, ctypes.c_void_p)), Blob()
    f = ctypes.windll.crypt32.CryptProtectData if cifrar else ctypes.windll.crypt32.CryptUnprotectData
    if not f(ctypes.byref(entra), None, None, None, None, 1, ctypes.byref(sale)):  # 1: sin ventanas
        raise ValueError("Windows no pudo " + ("cifrar" if cifrar else "descifrar (¿es de otra cuenta o de otra PC?)")
                         + " la clave")
    try:
        return ctypes.string_at(sale.p, sale.n)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(sale.p))


def _leer():
    try:
        with open(ruta(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise ValueError(f"no se puede leer {ruta()}: {e}")


def _guardar(d):
    p = ruta()
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    with open(p + ".tmp", "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(p + ".tmp", p)


def poner(nombre, clave, url):
    clave = (clave or "").strip()
    if not clave or any(ord(c) < 33 or ord(c) > 126 for c in clave):
        raise ValueError("la clave está vacía o trae espacios o caracteres raros: cópiala de nuevo")
    if not proveedores.es_local(url) and not url.lower().startswith("https://"):
        raise ValueError("una clave solo se usa con https (o con un servidor de esta misma PC)")
    d = _leer()
    d[nombre] = {"servidor": proveedores.servidor(url), "guardada": datetime.date.today().isoformat(),
                 "cifrada": base64.b64encode(_dpapi(clave.encode(), True)).decode()}
    _guardar(d)


def quitar(nombre):
    d = _leer()
    if nombre not in d:
        raise ValueError(f"no hay una clave «{nombre}» guardada")
    del d[nombre]
    _guardar(d)


def lista():
    """[(nombre, servidor, fecha)]; nunca la clave."""
    return [(n, x.get("servidor", ""), x.get("guardada", "")) for n, x in sorted(_leer().items())]


def obtener(p):
    """La clave para esa conexión (proveedores.resolver), o "" si es un servidor local sin clave."""
    x = _leer().get(p["clave"])
    if x:
        if x.get("servidor") != proveedores.servidor(p["url"]):
            raise SinClave(f"la clave «{p['clave']}» es de {x.get('servidor')} y config.json apunta a "
                           f"{proveedores.servidor(p['url'])}: no se manda. Si el cambio es tuyo, guárdala de nuevo")
        return _dpapi(base64.b64decode(x["cifrada"]), False).decode()
    if p["variable"] and os.environ.get(p["variable"]) \
            and proveedores.servidor(p["url"]) == proveedores.servidor(p["oficial"]):
        return os.environ[p["variable"]].strip()
    if proveedores.es_local(p["url"]):
        return ""
    raise SinClave(f"falta la clave de {p['nombre']}: guárdala con «flujo.cmd clave poner {p['clave']}»")


def limpiar_entorno(env):
    """El entorno de los comandos que pide el modelo: sin las claves de los proveedores."""
    fuera = {v[3] for v in proveedores.PROVEEDORES.values()}
    return {k: v for k, v in env.items() if k.upper() not in fuera}
