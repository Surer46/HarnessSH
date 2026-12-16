"""Los proveedores conocidos: dónde está su API, qué protocolo habla y cómo se llama su variable de entorno.

Hay dos protocolos: «anthropic» (Messages API) y «openai» (chat/completions), que hablan casi todos los demás, también
Gemini y los servidores locales. Otro proveedor compatible se declara con su dirección, sin escribir código.
"""
import re
import urllib.parse

# clave: nombre, protocolo, url, variable de entorno, ¿ve imágenes?
PROVEEDORES = {
    "anthropic": ("Anthropic", "anthropic", "https://api.anthropic.com/v1", "ANTHROPIC_API_KEY", True),
    "gemini": ("Gemini", "openai", "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY", True),
    "openai": ("OpenAI", "openai", "https://api.openai.com/v1", "OPENAI_API_KEY", True),
    "nvidia": ("NVIDIA", "openai", "https://integrate.api.nvidia.com/v1", "NVIDIA_API_KEY", False),
    "openrouter": ("OpenRouter", "openai", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", False),
    "deepseek": ("DeepSeek", "openai", "https://api.deepseek.com", "DEEPSEEK_API_KEY", False),
    "groq": ("Groq", "openai", "https://api.groq.com/openai/v1", "GROQ_API_KEY", False),
    "mistral": ("Mistral", "openai", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", False),
    "lmstudio": ("LM Studio", "openai", "http://localhost:1234/v1", "LMSTUDIO_API_KEY", False),
    "ollama": ("Ollama", "openai", "http://localhost:11434/v1", "OLLAMA_API_KEY", False),
}
# Modelos que dicen en su nombre que ven imágenes («qwen3-vl-8b», «llama-3.2-11b-vision»).
RE_VE = re.compile(r"(?:^|[-_/.:])(?:vl|vision)(?:$|[-_/.:])", re.I)
MAX_CONTEXTO = 80000  # tokens de conversación antes de recortar resultados viejos («max_contexto»; 0 = no recortar)
LOCALES = ("localhost", "127.0.0.1", "::1")


def servidor(url):
    """«https://host:puerto»: a quién se le puede mandar una clave."""
    p = urllib.parse.urlsplit(url or "")
    return f"{p.scheme}://{p.netloc}".lower()


def es_local(url):
    return (urllib.parse.urlsplit(url or "").hostname or "").lower() in LOCALES


def resolver(conf):
    """Los datos de conexión de una entrada de config.json con «api»: {"api": "gemini", "url": ..., "clave": ...}."""
    prov = (conf.get("api") or "").lower()
    nombre, protocolo, url, variable, imagenes = PROVEEDORES.get(prov, (prov, "openai", "", "", False))
    r = {"proveedor": prov, "nombre": nombre, "protocolo": conf.get("protocolo") or protocolo,
         "url": (conf.get("url") or url).rstrip("/"), "oficial": url, "variable": variable,
         "clave": conf.get("clave") or prov, "imagenes": bool(conf.get("imagenes", imagenes)),
         "max_contexto": conf.get("max_contexto", MAX_CONTEXTO)}
    if isinstance(r["max_contexto"], bool) or not isinstance(r["max_contexto"], int) or r["max_contexto"] < 0:
        raise ValueError(f"«max_contexto» es un número de tokens (0 = no recortar), no {r['max_contexto']!r}")
    if not r["url"]:
        raise ValueError(f"«{prov}» no es un proveedor conocido ({', '.join(PROVEEDORES)}): falta su «url»")
    if r["protocolo"] not in ("anthropic", "openai"):
        raise ValueError(f"protocolo «{r['protocolo']}» desconocido (anthropic u openai)")
    partes = urllib.parse.urlsplit(r["url"])
    if partes.scheme not in ("http", "https") or not partes.hostname or partes.username or partes.password:
        raise ValueError(f"dirección no válida: {r['url']}")
    return r
