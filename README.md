# HiveAI

**Un harness que pone a varias IA a trabajar en tu proyecto, en paralelo y con las pruebas como filtro.**

Un orquestador (una IA o tú) escribe las tareas. HiveAI las reparte entre los ejecutores, cada uno en su propia copia de
trabajo de git, corre las pruebas del proyecto, reintenta lo que falla y deja una auditoría de cada tarea. Nada se acepta
sin pasar las pruebas y sin un veredicto.

## Qué hace

- **Reparte el trabajo.** Dos tareas no tocan los mismos archivos a la vez, y una puede esperar el resultado de otra.
- **Usa las IA que ya tienes.** Gemini (`agy`), Claude Code, OpenCode o cualquier otra CLI que declares.
- **MECAI: también directo por API.** Anthropic, Gemini, OpenAI, NVIDIA, OpenRouter, DeepSeek, Groq, Mistral, y modelos
  locales con LM Studio u Ollama. Las claves quedan cifradas con tu cuenta de Windows, fuera del proyecto.
- **Verifica siempre.** Corre las pruebas de tu proyecto, en cualquier lenguaje, antes de dejar algo por revisar.
- **Cuida la cuota.** Topes por tarea y por día. Si un ejecutor se queda sin cuota, su avance pasa a otro.
- **Ahorra IA.** Los comandos que no la necesitan los corre un ejecutor mecánico, con 0 tokens.
- **Publica en GitHub,** si lo activas: solo lo aceptado, de una en una y sin forzar nunca.
- **Muestra todo en vivo** en una interfaz de terminal, y se actualiza sin detener a los ejecutores.

## Requisitos

- Windows con PowerShell, git y Python 3.10 o más nuevo, con `textual` para la interfaz.
- Al menos un ejecutor: una CLI de IA con la sesión iniciada, una clave de API o un servidor local.
- Un proyecto con pruebas automáticas, o una primera tarea que las cree.

## Empezar

1. Extrae el ZIP en la carpeta de tu proyecto. Queda `<proyecto>\flujo\`.
2. Corre la revisión. La primera vez crea `config.json` y te dice qué falta ajustar:

   ```powershell
   & '<proyecto>\flujo\flujo.cmd' revisar
   ```

3. Abre la interfaz:

   ```powershell
   & '<proyecto>\flujo\flujo.cmd'
   ```

4. Suma ejecutores con la tecla `n` (por CLI) o `k` (por API, con MECAI), y cambia modelos, topes y tiempos con `c`. `?` muestra todas las teclas.

5. Opcional: `flujo.cmd instalar-cli` deja el comando `hiveai` en tu PATH. Desde la carpeta de cualquier proyecto (o una de
   sus subcarpetas), `hiveai <comando>` hace lo mismo que su `flujo.cmd`.

Para verlo funcionar sin gastar cuota, con ejecutores falsos: `flujo.cmd demo`. La guía completa está en
[docs/INSTALAR.md](docs/INSTALAR.md).

## Documentación

| Documento | Para qué |
|---|---|
| [INSTALAR.md](docs/INSTALAR.md) | Instalar, configurar y usar, con todos los comandos |
| [flujo-autonomo.md](docs/flujo-autonomo.md) | El protocolo: el ciclo de una tarea y lo que hace el orquestador |
| [ARQUITECTURA.md](docs/ARQUITECTURA.md) | Cómo está hecho y dónde se extiende |

## Mapa del código

| Carpeta | Qué hay |
|---|---|
| `flujo.py`, `flujo.cmd` | Punto de entrada único: todos los comandos pasan por aquí |
| `harness/nucleo/` | El supervisor y sus comandos: cola, tareas, cuota, lecciones, auditorías, publicación y satélites |
| `harness/ejecutores/` | Un turno de un ejecutor y un adaptador por CLI |
| `harness/api/` | MECAI: los ejecutores por API, sus herramientas, sus permisos y las claves cifradas |
| `harness/mecanico/` | Comandos sin IA, el extracto de salidas largas y las tiras de capturas |
| `harness/verificacion/` | La batería de pruebas del proyecto |
| `harness/interfaz/` | La interfaz de terminal (Textual) |
| `harness/hooks/` | Hooks de Claude Code: límite de imágenes y autonomía del orquestador |
| `harness/comun/` | Configuración, tiempos límite, paleta y dibujo |
| `config/` | Instrucciones base de los ejecutores y el plugin «caveman» |
| `pruebas/` | Las pruebas del harness, sin IA: `flujo.cmd pruebas` |

Los datos de cada proyecto (`config.json`, `ajustes/`, `flujo.db`, `estado/`, `logs/`, `entrada/`) van en su carpeta, nunca
en el código ni en git.
