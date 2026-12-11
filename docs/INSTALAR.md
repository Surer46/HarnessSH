# Instalar el flujo autónomo

Guía corta para instalar el flujo autónomo en un proyecto, ya sea uno en curso o uno nuevo, y para que lo use
cualquier orquestador: otra IA con acceso a una terminal (Claude, GPT, Gemini…) o la misma en otra PC. El protocolo
completo está en `flujo-autonomo.md`, en esta misma carpeta.

## Qué es

Un orquestador asigna bloques de trabajo a ejecutores de IA (Gemini por la CLI `agy`, Claude Code…), los ve trabajar,
verifica, audita e integra. El usuario solo interviene en lo que aparece en «Para ti» del tablero. El orquestador no
escribe código de producción.

## Requisitos

- Windows con PowerShell, y Python 3.10 o más nuevo (`python` o `py` en el `PATH`).
- Al menos una CLI de ejecutor, con su sesión ya iniciada por el usuario: `agy` (AntiGravity, Gemini) y/o `claude`
  (Claude Code). El orquestador no inicia sesión ni instala nada por su cuenta: eso va a «Para ti».
- Las herramientas del lenguaje del proyecto para compilar (si hace falta) y correr sus pruebas.

## Instalar desde el ZIP

1. **Extraer** `flujo-<versión>.zip` en la carpeta del proyecto. Queda `<proyecto>\flujo\`, con el código, el lanzador
   `flujo.cmd` y esta guía. Si el proyecto es un repo de git, la carpeta puede quedar dentro: el primer uso la agrega a
   `.git\info\exclude`, que es local y no cambia `.gitignore` ni se sube.
2. **Primer uso:**

   ```powershell
   & '<proyecto>\flujo\flujo.cmd' tablero revisar
   ```

   La primera vez crea `config.json` con el nombre del proyecto y su repo, detectados solos: la primera carpeta con
   `.git` subiendo desde `<proyecto>`. Muestra qué falta ajustar.
3. **Configurar** `<proyecto>\flujo\config.json`:
   - `ejecutores`: para cada CLI, `exe` (ruta o nombre en el `PATH`), `modelo`, `nombre` y, para Claude, `esfuerzo`,
     `permitidos` y `prohibidos` (los decide el usuario). Además, `cli_por_omision`.
   - `verificacion`: viene vacía, porque depende del lenguaje. El orquestador define con los comandos del propio
     proyecto `compilar` (si el lenguaje compila), `pruebas` (obligatorio: las pruebas automáticas) e `interfaz` (si hay
     pruebas de interfaz); además, si hacen falta, `variantes`, `path_extra`, `candado` y `ocupado`. Qué es cada una y
     las reglas de pruebas para cualquier lenguaje están en «Pruebas y verificación» de `flujo-autonomo.md`. Borrar la
     `_nota`.
   - `estilo_ejecutores`: `caveman` por omisión (respuestas cortas de los ejecutores, menos tokens). Si la skill
     «caveman» no está instalada en la CLI de un ejecutor, pedir permiso al usuario para instalarla; mientras tanto, la
     instrucción resumida funciona igual. Para AGY, el ZIP la trae como plugin:
     `agy plugin install <proyecto>\flujo\config\plugins\caveman` (comprobar con `agy plugin list`).
   - `horario`: `cierre_desde` (02:45), `todo_detenido` (03:00), `red_seguridad_hasta` (06:00).
   - Repetir `flujo.cmd tablero revisar` hasta que diga «Todo listo».
4. **Comprobar el harness:** `& '<proyecto>\flujo\flujo.cmd' pruebas`. Deben salir todas en verde; no usan IA.
5. **Abrir el tablero** en una pestaña que el usuario pueda ver: `& '<proyecto>\flujo\flujo.cmd'`.
6. **Registrar a los ejecutores:** `flujo.cmd tablero ejecutor Gemini --terminal "ejecutor --cli gemini"
   --modelo gemini-4-neon-medium --esfuerzo medium --fase libre`.

Todo lo del proyecto (configuración, tablero, estado, logs y uso) queda dentro de esa carpeta `flujo\`. Para quitarlo,
basta con borrarla.

**Nueva versión del harness:** se arma desde una copia que funcione con `flujo.cmd empaquetar --salida <carpeta>`.
Corre las pruebas antes y no arma el ZIP si alguna falla. Para actualizar un proyecto, se extrae encima: el ZIP no
trae `config.json` ni datos, así que no los pisa.

## Comandos del orquestador

Desde PowerShell: `& '<proyecto>\flujo\flujo.cmd' <comando>`. Desde Bash:
`FLUJO_DATOS=<proyecto>/flujo python <proyecto>/flujo/flujo.py <comando>`.

| Para | Comando |
|---|---|
| Lanzar un bloque | `ejecutor --cli gemini --bloque T1 --prompt <repo>\Prompts\prompts-<fecha>-T1.md` (en una pestaña visible) |
| Continuar la misma conversación | lo mismo con `--conv <id>` (el id está en `estado\gemini-T1.json`) |
| Esperar a que termine | `tablero esperar estado:gemini-T1 --max-min 120` (en segundo plano) |
| Verificar | `verificar T1` (compilar y pruebas automáticas), con `--interfaz <pruebas>` si el proyecto las tiene |
| Tabla de la auditoría | `tablero fila gemini-T1` |
| Borrar la conversación de un bloque aceptado | `ejecutor --cli gemini --limpiar T1` |
| Anotar en el tablero | `tablero evento "..."`, `tablero ejecutor <nombre> --fase ... --detalle ...`, `tablero para-ti <id> --que ... --por-que ...` |
| Parar algo en curso | `tablero detener gemini-T1` |
| Horario | `tablero pausa`, `tablero reanudar`, `tablero extension`, `tablero fin-extension` |
| Diagnóstico y consumo | `tablero revisar`, `tablero uso` |
| Estado en vivo de una sesión de Claude Code | `flujo.cmd hook --instalar <Nombre> --carpeta <carpeta de la sesión>`: deja los hooks y la compactación al 45 % de 300 k en su `.claude/settings.local.json`, lo saca de git y la registra para `tablero revisar`. Cuenta sus tokens en `uso-<nombre>.csv` |

## Con el supervisor (desde 2026-12-10): escribir es lanzar

`flujo.cmd` abre la interfaz y el supervisor reparte, lanza, verifica y reintenta solo. El orquestador ya no lanza
ni espera turnos; solo escribe tareas y resuelve lo que llegue a «Para ti». Cada comando responde en una línea.

| Para | Comando |
|---|---|
| Crear y asignar una tarea (un solo paso) | dejar un `.md` en `<datos>\entrada\`: `# Título`, `- Ejecutor:`, `- Modelo:`, `- Esfuerzo:`, `- Archivos:` y el prompt en un bloque ```text. Sin `Ejecutor`, el primero libre |
| Lo mismo desde la terminal | `flujo.cmd entrada <archivo.md>` o `flujo.cmd tarea "título" --desc "..." --ejecutor Gemini --archivos src/a.py` |
| Emergencia: pasar una tarea a otro ejecutor | `flujo.cmd asignar T003 Claude "motivo"`. Si corre, se detiene limpio y su avance (commit provisional en `tarea/T003`) pasa al otro; no gasta intento. `cualquiera` en lugar del nombre: el que convenga |
| Ejecutor sin cuota | automático: su avance pasa a otro (`respaldo` en config.json) y él queda fuera `espera_cuota_min`; `flujo.cmd reactivar <ejecutor>` lo regresa antes |
| Qué necesita de mí (lo primero en cada sesión) | `flujo.cmd pendientes`: qué revisar (con su auditoría y el tamaño del diff), qué está bloqueado, si hay lecciones esperando y si la cola quedó vacía (hay que planear). Unas líneas: no hace falta leer el tablero ni los registros |
| Ver la cola | `flujo.cmd cola` |
| Auditoría de una tarea | automática al quedar «por revisar», «bloqueada» o «aceptada»: `Auditorias/auditoria-<fecha>-<tarea>.md` en el repo del proyecto, con estado y motivo, rama y commit, cada intento (ejecutor, modelo, resultado, duración, tokens o «no reportado», verificación), `git diff --stat`, permisos negados, DECISIÓN/DUDA/PENDIENTE del ejecutor y los prompts enviados. **El orquestador no crea otra auditoría ni la reescribe a mano:** lee la existente y deja su veredicto con el comando de abajo. `flujo.cmd auditoria T003` la regenera y dice dónde está |
| Veredicto del orquestador | `flujo.cmd veredicto T003 acepta "motivo"` (o `corrige`: vuelve a la cola con el motivo como traspaso; o `descarta`). Se escribe en la última sección de la auditoría existente; nunca en un archivo nuevo |

El usuario hace lo mismo en la interfaz: `a` agrega, `e` reasigna (en la pestaña del ejecutor o sobre la tarea en
Cola), `d` detiene, `p` pausa, `q` sale (las tareas en curso vuelven a la cola).

La interfaz tiene cuatro pestañas fijas (1 Tablero, 2 Ejecutores, 3 Cola, 4 Auditorías), sin importar cuántos
ejecutores tenga el proyecto. En Ejecutores hay una lista con todos; se cambia de uno a otro con `[` y `]`, con la rueda
del ratón o con un clic. En ventanas angostas, la lista se vuelve un selector de una línea (◀ ▶).

### El mecánico: comandos sin IA (sin tokens)

El harness suma solo un ejecutor «Mecánico» (`mecanico.activo: false` lo quita). Corre comandos de la cola en su
worktree, sin IA, y deja un **extracto** con la causa raíz primero (primer error, errores reconocidos por
herramienta y el resumen final). La salida completa queda en `logs/`.

| Para | Cómo |
|---|---|
| Que corra comandos | Una tarea con `- Tipo: comando` y los pasos en un bloque ```bash (uno por renglón). Si cambia archivos, se verifica y queda «por revisar»; si no, queda hecha, o «fallida» con el error como resultado |
| Que una tarea de IA reciba el resultado | `- Depende de: T012`: espera a que termine y recibe el extracto en su prompt (no repite el comando). Si depende de una de IA, parte de su rama |
| Que la IA empiece con datos | `- Contexto: git log -5 --oneline; pytest --co -q` (o nombres de recetas): el mecánico lo corre antes y el resultado llega en el prompt |
| Secuencias con nombre | `recetas` en `config.json`: `{"limpiar": ["cmake --build build --target clean"]}`; `flujo.cmd receta limpiar` o `- Receta: limpiar` |
| No repetir lo que ya corrió | Caché **por receta** (desactivada por omisión): `{"pasos": [...], "cache": {"incluye": [".godot/", "env:GODOT_BIN"]}}`. La clave es pasos + árbol de la rama base + lo declarado en `incluye` |
| Formato y lint sin reintentar con IA | `verificacion.arreglos`: `["ruff format ."]`. Corre antes de compilar y probar; lo que cambie entra en el commit |
| Seguridad | Los comandos salen solo de `entrada/`, de `flujo.cmd` o de `config.json`, nunca de un ejecutor de IA. `mecanico.prohibidos` trae por omisión `git push`, instalaciones y descargas. Con `mecanico.permitidos`, solo pasa lo que coincida |

El tablero muestra cuántas corridas hizo el mecánico hoy y cuánto tiempo, con 0 tokens.

### Mini harness: satélites que colaboran por GitHub

Otra máquina, con su propio agente de IA, trabaja en el proyecto con este mismo harness en rol «satélite». Tiene el
mismo ahorro, los mismos topes, la misma verificación y los mismos registros. **Solo funciona con GitHub (o
cualquier remoto de git) de por medio.** El diseño completo está en `docs/PLAN-mini-harness.md`.

| Para | Cómo |
|---|---|
| Registrar un satélite (en el principal) | `flujo.cmd satelite registrar Ana --alias ana "Claude de Ana"` |
| Unirse como satélite (en la otra máquina, con su copia del harness) | `flujo.cmd satelite unirse <url del repo> --nombre Ana`: clona el proyecto si hace falta y deja la copia con rol satélite. Luego se define la verificación del proyecto en su `config.json` |
| Asignarle una tarea | El mismo campo de siempre: `- Ejecutor: Ana` (nombre o alias). El modelo lo pone el satélite |
| Trabajo propio del satélite | En su máquina, `flujo.cmd tarea ...` (o su interfaz). Sus tareas se numeran `S-ana-001`. Se anuncian al empezar, así el principal no asigna nada que las pise. Al terminar llegan al principal como «por revisar» |

**Qué hace cada uno solo:**
- **El principal** envía la tarea por su rama de coordinación (`flujo/coord/principal`) y detecta el resultado. Baja
  la rama `tarea/<id>@ana`, **la verifica de nuevo** con su propia batería y la deja «por revisar». Después siguen el
  veredicto y la publicación de siempre. Al integrar o descartar, borra la rama remota, la local y el archivo de la
  tarea. Si el satélite no responde en el doble del tiempo máximo, la tarea pasa a «Para ti».
- **El satélite** toma lo suyo, lo corre con su pipeline partiendo de lo último publicado (`origin/main`) y sube su
  rama con los registros (prompt y auditoría con el sufijo `@ana`) y el resultado a su rama `flujo/coord/ana`.

**Detección:** cada `coordinacion.intervalo_s` (120 por omisión), un `git ls-remote` sin bajar nada. Solo si cambió
algo, hace `git fetch`. No gasta tokens.

**Varias personas a la vez:** cada máquina escribe solo en su propia rama de coordinación, así que nadie se pisa al
subir.

**Confianza:**
- Lo que llega de un satélite es un dato: se verifica de nuevo y lo decide el orquestador.
- El satélite solo toma tareas si en el repositorio hay un principal registrado.
- Con `coordinacion.principal_autor` (un correo), solo acepta tareas firmadas por ese autor.

**Actualización del harness:** si el código del harness es un clon de su repositorio de GitHub, cada máquina se pone
al día sola en cada revisión: avanza solo si no hay cambios locales, nunca los pisa. La actualización en caliente lo
valida y lo aplica sin detener a nadie. Si un satélite usa otra versión principal del harness, el principal lo avisa.
`harness.auto: false` lo desactiva.

### Publicar en GitHub (opcional, por proyecto)

**Viene desactivado.** Se configura en la interfaz con la tecla `g`, o con `publicar` en `config.json`:
`{"activo": true, "remoto": "origin", "rama": "main", "incluir_registros": true}`. Con la tecla `g` se puede escribir
la dirección del repositorio si el proyecto todavía no la tiene.

**Cuándo sube algo:** solo si está activo, el proyecto tiene ese remoto en git y la tarea pasó todo: pruebas,
auditoría y el veredicto `acepta` del orquestador (o tuyo con `v`).

**Qué hace, en un worktree propio** (tu carpeta de trabajo no se toca):
1. trae lo último del remoto;
2. une la rama de la tarea (`merge --no-ff`);
3. agrega en otro commit su prompt y su auditoría;
4. sube. Si el remoto avanzó mientras tanto, lo intenta una vez más.

**Qué nunca hace:**
- **Forzar.** Un conflicto o un rechazo (credenciales, rama protegida) deja la tarea aceptada pero «sin publicar», con
  el motivo, en `flujo.cmd pendientes` y en la auditoría. `flujo.cmd publicar <tarea>` lo reintenta.
- **Manejar credenciales.** Usa las que ya tengas configuradas en git; no las pide ni las guarda.

Con la publicación activa, las tareas nuevas parten de lo último publicado (`origin/main`).

### Instrucciones y lecciones

- **Base, igual para todos los proyectos:** `config/instrucciones/base.md`. Trae las reglas del harness, el formato de
  la entrega (DECISIÓN, DUDA, PENDIENTE, LECCIÓN) y las lecciones aprobadas.
- **Del proyecto:** `<datos>/instrucciones.md`, opcional, por ejemplo con el estilo del código o los comandos propios.
- **Orden en cada prompt:** las dos van antes de cada tarea, en ese orden. Se leen en cada lanzamiento, así que un
  cambio rige desde la próxima tarea.
- **Lecciones:** si un ejecutor deja `LECCIÓN: ...` en su entrega, el harness la anota en `<datos>/LECCIONES.md`. Las
  decide el usuario:
  - `flujo.cmd lecciones` las lista;
  - `flujo.cmd leccion-aprobar <n>` la pasa a la base;
  - `flujo.cmd leccion-descartar <n>` la descarta.

  Los ejecutores no escriben en la base ni en el harness.

### Ejecutores y CLIs nuevas (sin tocar código)

| Para | Comando |
|---|---|
| Sumar un ejecutor de una CLI conocida | `flujo.cmd ejecutor-agregar "Gemini 2" --cli gemini [--modelo ...] [--esfuerzo ...]`, o `n` en la interfaz. Rige en segundos (actualización en caliente) y nadie se detiene |
| Quitar uno libre | `flujo.cmd ejecutor-quitar "Gemini 2"` |
| Declarar una CLI nueva (p. ej. ChatGPT por la CLI de Codex) | `flujo.cmd cli-agregar codex --comando "{exe} exec {prompt}" --nombre ChatGPT --banner CHATGPT`. Usa el adaptador genérico: la salida de la CLI se ve como texto, los cambios se miden con git al terminar, el resultado sale del código de salida y el consumo queda «no reportado» |

Para que una CLI nueva muestre sus herramientas y su consumo, se le escribe un adaptador propio en
`harness/ejecutores/adaptadores.py`
(como `AdaptadorGemini` o `AdaptadorClaude`: cómo se lanza, cómo se leen sus eventos y cómo se llaman sus
herramientas) y se registra en `ADAPTADORES`. Mientras tanto, el genérico la deja funcionando.

Los cambios de cada turno se miden con git al terminar (foto del árbol al empezar contra foto al terminar), así que
cuentan también los que el ejecutor hizo con comandos de shell, y funciona con cualquier CLI.

### Límites de cuota (config.json → `limites`)

Los aplica el código, no el prompt. Los agentes no los pueden cambiar: `config.json` está fuera de sus worktrees.

| Límite | Clave | Qué pasa al llegar |
|---|---|---|
| Tokens por tarea (suma de sus intentos) | `tokens_por_tarea` (500000 por omisión; 0 = sin tope) | No se lanza otro intento y la tarea pasa a «Para ti». A mitad del turno, se corta si la CLI informa consumo por partes |
| Tokens por día, todos juntos | `tokens_por_dia` (sin tope por omisión) | No se lanza nada nuevo hasta mañana; lo que corre termina |
| Tokens por día de un ejecutor | `tokens_por_dia_ejecutor`: `{"Gemini": 1500000}` | Ese ejecutor queda fuera hasta mañana y sus tareas pasan a otro |
| Intentos seguidos sin avance verificado | `intentos_sin_avance` (4) | Pausa y aviso en «Para ti»; `p` reanuda |
| Muestra de imágenes por turno | `imagenes_por_turno` (5; 0 = sin límite) | Se corta el turno; en Claude, un hook niega la lectura de más antes de que ocurra |
| Tiempo y reintentos | `supervisor.max_min_tarea`, `supervisor.max_intentos` | Se detiene limpio / pasa a «Para ti» |

Dónde no se puede imponer en código:
- **Tokens a mitad de turno con Gemini (agy):** agy informa el consumo solo al terminar, así que el tope por tarea corta
  entre intentos, no dentro de uno. Con Claude y OpenCode, sí corta a mitad del turno.
- **Imágenes en CLIs sin hooks (agy, OpenCode):** el corte llega después de leer la imagen que sobra, no antes.
- **Archivos en general (no imágenes):** contar y revisar una muestra va como instrucción en el prompt. Cortar por
  lecturas de código frenaría trabajo legítimo.
- **Un ejecutor con `sin_hooks`:** se apaga también el hook de imágenes de Claude; queda el corte de `ejecutor.py`.
- **CLIs que no informan consumo:** el intento queda como «no reportado» y cuenta 0 para los topes. La interfaz y las
  auditorías lo muestran, para que no pase desapercibido.

Las salidas largas se recortan antes de dárselas a un modelo: el traspaso a otro intento (700 caracteres), la nota de
una corrección (300), el resumen de la verificación (1200) y el diff en la auditoría (60 renglones).

### Actualización en caliente

Con la interfaz o `flujo.cmd correr` abiertos, si cambia el código del harness (sus `.py`, menos `pruebas.py`) o el
`config.json` del proyecto, el harness se actualiza solo y los ejecutores siguen trabajando:

1. Espera a que los archivos dejen de cambiar, compila todo y corre una autoprueba en otro proceso
   (`app.py --autoprueba`: importa todo y monta la interfaz con una base temporal).
2. Si algo falla, lo avisa en los eventos y sigue con la versión que corre; lo vuelve a intentar cuando el código
   cambie otra vez.
3. Si pasa, se reinicia: `flujo.py` relanza la interfaz o `correr`, y el supervisor nuevo retoma a los ejecutores que
   seguían trabajando (los sigue por su latido en `estado/`), sin relanzarlos ni gastar intentos.

Lo que no se actualiza en caliente:
- **`flujo.py` y `flujo.cmd`:** son el lanzador que hace el reinicio. Sus cambios rigen la próxima vez que se abra el
  harness.
- **Un turno o una verificación ya en curso:** sigue con el código con el que empezó; el siguiente usa el nuevo.
- **Dependencias nuevas y esquemas de base más nuevos que el código:** la autoprueba lo detecta y el cambio no se
  aplica.

## Reglas que el orquestador no puede saltarse

- **Permisos:** nunca `--dangerously-skip-permissions` ni `bypassPermissions`; nunca aprobar permisos en nombre del
  usuario. Lo que un ejecutor no pueda hacer sin permiso va a «Para ti».
- **«Para ti»:** instalaciones, descargas, repos nuevos, inicios de sesión, permisos, decisiones de producto o de
  aspecto, subir a GitHub (salvo que el proyecto tenga activa la publicación automática, ver abajo), y el mismo fallo
  dos veces seguidas.
- **Horario:** desde `cierre_desde` no se lanza nada; a `todo_detenido` todo está detenido (el harness lo hace solo).
  Se reanuda solo cuando el usuario escribe que se retoma (`tablero reanudar`). Un proyecto a la vez.
- **Horas:** siempre del reloj, nunca estimadas (los comandos del tablero ya lo hacen).
- **Registros en el repo del proyecto:** cada prompt en `Prompts/prompts-<fecha>-<bloque>.md` (ejecutor, modelo,
  esfuerzo y el texto en un bloque ```text) y cada auditoría en `Auditorias/auditoria-<fecha>-<bloque>.md` (con la
  tabla de `tablero fila`). Un archivo nuevo por bloque. El harness no va en el repo.
- **Pruebas:** ningún bloque se acepta sin pruebas automáticas que pasen, corridas por el orquestador con `verificar`
  (si el proyecto no tiene, el primer bloque las crea). Lenguaje y herramientas los elige el orquestador según el
  proyecto. Las pruebas que se pisan entre sí van una a la vez, con el candado; las que escriben con el teclado, solo
  con la PC sin tocar (`verificar --sin-tocar`).
- **Después de cambiar el harness:** `flujo.cmd pruebas`; si se cambió un adaptador, además una corrida real corta con
  `--repo` en una carpeta temporal.

## Si el orquestador no puede mandar mensajes a otra sesión

En Cafetería ITCH, Claude Terminal recibe los prompts por mensajes entre sesiones de Claude Code. Un orquestador sin esa
función puede lanzar los bloques de Claude con `ejecutor --cli claude` (necesita que el usuario defina antes sus
`permitidos`), o pedir al usuario que pegue el prompt en la terminal de Claude.

En Sonic XG+ Classic (desde 2026-12-05) el Ejecutor A va siempre por `ejecutor --cli claude`: una conversación nueva
por bloque, modelo `sonnet[1m]` (ventana de 1M), y en `config.json` las claves `ventana`/`porcentaje` (compacta solo al
95 % de 1M) y `sin_hooks` (no hereda los hooks de la sesión interactiva). Al aceptar el bloque se borra su conversación
con `ejecutor --cli claude --limpiar <B>`.

## Otra forma: un solo código para varios proyectos

En vez de extraer una copia por proyecto, el código puede vivir en un clon de `Surer46/HarnessSH` y cada proyecto
tener solo su carpeta de datos: `flujo.cmd tablero nuevo-proyecto <carpeta de datos> --nombre "..." --repo <repo>` la
crea con su propio `flujo.cmd`. Así un arreglo al código sirve para todos, y el clon se actualiza solo cuando se
publica en el repositorio.

## Primera sesión, en orden

1. `tablero revisar` en «Todo listo» y `pruebas` en verde.
2. Leer `flujo-autonomo.md` (el ciclo de una tarea) y las reglas del proyecto (`AGENTS.md` o equivalente).
3. Abrir la interfaz (`flujo.cmd`) y correr `flujo.cmd pendientes`.
4. Escribir las primeras tareas en `entrada/`: el harness las lanza solo.
