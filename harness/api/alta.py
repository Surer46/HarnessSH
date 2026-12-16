"""Dar de alta un ejecutor por API y comprobar que su servidor responde. Lo usan «flujo.cmd», la interfaz y «revisar»."""
import json
import os
import re

from harness.api import claves, proveedores
from harness.api.clientes import ErrorApi, cliente

# Lo mínimo para trabajar; el resto de los comandos los permite cada proyecto.
PERMITIDOS = ["git status*", "git diff*", "git log*", "git show*"]
PROHIBIDOS = ["git push*", "git reset*", "git checkout*", "git merge*", "git rebase*"]
# «Get-Content», «Select-String»...: órdenes de PowerShell. Los comandos de una API corren en cmd, que no las tiene.
RE_POWERSHELL = re.compile(r"^[A-Z][a-z]+-[A-Z][A-Za-z]+\b")


def de_esta_consola(patrones):
    return [x for x in patrones if not (os.name == "nt" and RE_POWERSHELL.match(x))]


def entrada_de(proveedor):
    return "api-" + proveedor.lower()


def conexion(cfg, proveedor, url=""):
    """Los datos de conexión de un proveedor: los de su entrada en config.json, si ya está, o los de siempre."""
    conf = dict((cfg.get("ejecutores") or {}).get(entrada_de(proveedor)) or {"api": proveedor.lower()})
    if url:
        conf["url"] = url
    return proveedores.resolver(conf)


def modelos(p, clave=None):
    """Los modelos que ofrece. Con `clave`, prueba esa en vez de la guardada. No gasta tokens."""
    return cliente(p, claves.obtener(p) if clave is None else clave).modelos()


def _lista_publica(p):
    try:
        modelos(p, "")
        return True
    except ErrorApi:
        return False


def guardar_clave(p, clave):
    """Comprueba la clave con su servidor y la guarda. Si el servidor la rechaza, no la guarda. Devuelve una línea."""
    clave = (clave or "").strip()
    if not proveedores.es_local(p["url"]) and not p["url"].lower().startswith("https://"):
        raise ValueError("una clave solo se usa con https (o con un servidor de esta misma PC)")
    try:
        n = len(modelos(p, clave))
        nota = f"{p['nombre']} responde ({n} modelos)"
        if not proveedores.es_local(p["url"]) and _lista_publica(p):
            nota += ", pero da esa lista sin pedir clave: si la clave sirve se sabrá en la primera tarea"
    except ErrorApi as e:
        if e.tipo == "sesion":
            raise ValueError(f"no se guardó: {e}")
        nota = f"no se pudo comprobar: {e}"
    claves.poner(p["clave"], clave, p["url"])
    return f"Clave «{p['clave']}» guardada y cifrada en {claves.ruta()} · {nota}"


def agregar_api(datos, proveedor, modelo, nombre="", url="", esfuerzo="", tope_dia=0):
    """Suma a config.json un ejecutor que trabaja por API. La clave no va ahí. Rige en segundos, sin detener a nadie."""
    from harness.nucleo.comandos import _guardar_config, _leer_config, agregar_ejecutor
    if not modelo:
        raise ValueError("falta el modelo")
    if tope_dia < 0:
        raise ValueError("el tope diario es un número de tokens")
    proveedor = proveedor.lower()
    path, cfg = _leer_config(datos)
    p = conexion(cfg, proveedor, url)
    entrada, clis = entrada_de(proveedor), cfg.setdefault("ejecutores", {})
    nombre = nombre or f"{p['nombre']} API"
    previa = json.dumps(clis.get(entrada), ensure_ascii=False) if entrada in clis else None
    if previa is None:
        otro = clis.get("opencode") or {}  # sus permisos se escriben igual
        clis[entrada] = {"api": proveedor, "nombre": f"{p['nombre']} (API)", "modelo": modelo,
                         "max_contexto": proveedores.MAX_CONTEXTO,  # escrito, para que se vea dónde se cambia
                         "permitidos": de_esta_consola(otro.get("permitidos") or []) or PERMITIDOS,
                         "prohibidos": de_esta_consola(otro.get("prohibidos") or []) or PROHIBIDOS}
        if url:
            clis[entrada]["url"] = p["url"]
        if not p["imagenes"] and proveedores.RE_VE.search(modelo):
            clis[entrada]["imagenes"] = True
        _guardar_config(path, cfg)
    elif url and proveedores.resolver(json.loads(previa))["url"] != p["url"]:
        raise ValueError(f"«{entrada}» ya usa otra dirección: cámbiala en config.json, o usa otro nombre de proveedor")
    try:
        texto = agregar_ejecutor(datos, nombre, entrada, modelo, esfuerzo, proveedor=entrada)
    except ValueError:
        if previa is None:
            del clis[entrada]
            _guardar_config(path, cfg)
        raise
    if tope_dia:
        path, cfg = _leer_config(datos)
        limites = cfg.setdefault("limites", {})
        limites["tokens_por_dia_ejecutor"] = {**(limites.get("tokens_por_dia_ejecutor") or {}), nombre: tope_dia}
        _guardar_config(path, cfg)
    avisos = [f"tope diario: {tope_dia:,} tokens".replace(",", " ")] if tope_dia else []
    try:
        claves.obtener(p)
    except claves.SinClave as e:
        avisos.append(str(e))
    if not tope_dia and not proveedores.es_local(p["url"]):
        avisos.append(f"se cobra por uso: pon su tope diario en «limites.tokens_por_dia_ejecutor», como «{nombre}»")
    avisos.append(f"sus comandos permitidos están en ejecutores.{entrada}.permitidos")
    return texto + "".join(f"\n· {x}" for x in avisos)


def revisar(cfg):
    """[(nivel, texto)] para «flujo.cmd revisar»: conexión, clave, modelo, tope y permisos de cada ejecutor por API."""
    out, topes = [], (cfg.get("limites") or {})
    ejecutores = (cfg.get("supervisor") or {}).get("ejecutores") or []
    for entrada, conf in (cfg.get("ejecutores") or {}).items():
        if not conf.get("api"):
            continue
        usan = [x for x in ejecutores if x.get("cli") == entrada]
        if not usan and ejecutores:
            continue  # declarada, pero nadie la usa
        pedidos = {x.get("modelo") or conf.get("modelo") for x in usan} or {conf.get("modelo")}
        try:
            p = proveedores.resolver(conf)
            hay = modelos(p)
        except (claves.SinClave, ErrorApi, ValueError) as e:
            out.append(("mal", f"MECAI · {entrada}: {e}"))
            continue
        out.append(("ok", f"MECAI · {entrada}: {p['url']} responde ({len(hay)} modelos)"))
        for m in sorted(x or "" for x in pedidos):
            if not m:
                out.append(("mal", f"MECAI · {entrada}: falta el «modelo»"))
            elif hay and m not in hay:
                out.append(("aviso", f"el modelo «{m}» de {entrada} no está en la lista del servidor"))
        if not conf.get("permitidos"):
            out.append(("aviso", f"MECAI · {entrada} sin «permitidos»: no podrá correr ningún comando"))
        ajenos = [x for x in conf.get("permitidos") or [] if x not in de_esta_consola([x])]
        if ajenos:
            out.append(("aviso", f"MECAI · {entrada} permite órdenes de PowerShell, pero sus comandos corren en cmd y "
                                 f"fallarían: {', '.join(ajenos)}"))
        sin_tope = [x["nombre"] for x in usan if not (topes.get("tokens_por_dia_ejecutor") or {}).get(x["nombre"])]
        if sin_tope and not topes.get("tokens_por_dia") and not proveedores.es_local(p["url"]):
            out.append(("aviso", f"{', '.join(sin_tope)} se cobra por uso y no tiene tope diario "
                                 "(limites.tokens_por_dia_ejecutor)"))
    return out


def pedir_clave(p):
    """La escribe el usuario en su propia terminal, sin verse. Nunca por argumento: quedaría en el historial."""
    import getpass
    import sys
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        raise ValueError("la clave la escribe el usuario en su terminal (o en la interfaz, tecla k); no se recibe por "
                         "argumento ni por tubería")
    return getpass.getpass(f"Clave de {p['nombre']} para {proveedores.servidor(p['url'])} (no se ve al escribir): ")


def mandar(cfg, accion, proveedor="", url=""):
    """«flujo.cmd clave ...». Devuelve el texto que se muestra."""
    if accion == "lista":
        xs = [f"{n} · {s} · guardada el {f}" for n, s, f in claves.lista()]
        xs += [f"{v[3]} · variable de entorno ({v[0]})" for v in proveedores.PROVEEDORES.values() if os.environ.get(v[3])]
        return "\n".join(xs) or "No hay claves guardadas."
    if not proveedor:
        raise ValueError("falta el proveedor: " + ", ".join(proveedores.PROVEEDORES))
    if accion == "quitar":
        claves.quitar(proveedor)
        return f"Clave «{proveedor}» borrada"
    p = conexion(cfg, proveedor, url)
    if accion == "poner":
        return guardar_clave(p, pedir_clave(p))
    try:
        hay = modelos(p)
    except (claves.SinClave, ErrorApi) as e:
        raise ValueError(str(e))
    return f"{p['nombre']} responde en {p['url']}. Modelos:\n" + "\n".join(f"  {x}" for x in sorted(hay))
