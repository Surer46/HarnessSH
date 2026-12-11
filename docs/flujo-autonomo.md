# Flujo autónomo de tareas (desde 2026-11-30; con supervisor desde 2026-12-10)

El orquestador **escribe** tareas y **decide** sobre lo que ya pasó las pruebas. Todo lo demás lo hace el código (el
supervisor): repartir, lanzar a los ejecutores, vigilarlos, verificar con las pruebas del proyecto, reintentar,
auditar, aplicar los topes de cuota y, si el proyecto lo activó, publicar en GitHub. El usuario solo interviene en lo que
aparece en «Para ti».

Para instalarlo o usarlo en otra PC: `INSTALAR.md`, en esta misma carpeta. El mapa del código está en `README.md` y
`ARQUITECTURA.md`.

## Dónde está cada cosa

- **Código del harness:** el repositorio de GitHub `Surer46/HarnessSH` (rama `main`). Una copia que sea clon de ese
  repositorio se actualiza sola cuando se publican cambios: avanza solo si no hay cambios locales y la actualización en
  caliente lo valida antes de aplicarlo. También se distribuye como ZIP portátil (`flujo.cmd empaquetar`). El código
  nunca va en el repositorio de un proyecto.
- **Datos de cada proyecto:** su carpeta de datos (en una copia portátil, la misma carpeta del harness):
  - `config.json`: ejecutores, verificación, límites, satélites y publicación;
  - `flujo.db`: cola, intentos, consumo y eventos;
  - `entrada/`: donde el orquestador deja las tareas;
  - `instrucciones.md`: lo propio del proyecto;
  - `LECCIONES.md`: lecciones propuestas;
  - `estado/` y `logs/`.
- **Registros en el repo del proyecto:** cada prompt enviado en `Prompts/` y cada auditoría en `Auditorias/`. Los escribe
  el harness.

Todo se corre con el lanzador de la carpeta de datos: `& '<datos>\flujo.cmd' <comando>`. Desde Bash:
`FLUJO_DATOS=<datos> python <código>/flujo.py <comando>`. Sin comando, abre la interfaz.

## El ciclo de una tarea

1. **Escribir (un solo paso).** El orquestador deja un Markdown en `entrada/` con el título, `- Ejecutor:` (nombre o
   alias; sin esta línea, el primero libre), y si hace falta `- Modelo:`, `- Esfuerzo:`, `- Archivos:` (lo que toca;
   sin esta línea corre sola) y `- Depende de:`, seguido del prompt en un bloque ```text. El harness lo encola para ese
   ejecutor y lo lanza cuando esté libre. Un nombre de ejecutor que no existe se rechaza con el motivo
   (`entrada/rechazadas/`). **Sin pedir visto bueno:** el orquestador elige y escribe las tareas (también las
   correcciones) sin mostrarle el prompt al usuario. Solo le pregunta lo de «Cuándo se detiene y pasa a «Para ti»» y
   las dudas que los datos del proyecto no resuelven.
2. **Lo que hace el harness solo:**
   - **Prepara el prompt.** Antepone las instrucciones base (`config/instrucciones/base.md`, con las lecciones
     aprobadas) y las del proyecto, y archiva el prompt tal cual se envía.
   - **Lanza al ejecutor** en su worktree, en una rama `tarea/<id>`.
   - **Verifica** con las pruebas del proyecto. Si fallan, reintenta hasta 2 veces con un traspaso breve y contexto
     nuevo; si pasan, hace commit.
   - **Escribe la auditoría** (`Auditorias/auditoria-<fecha>-<tarea>.md`).
3. **Revisar.** En cada sesión, lo primero es `flujo.cmd pendientes`, que en pocas líneas muestra:
   - qué está «por revisar», con su auditoría y el tamaño del diff;
   - qué está bloqueado;
   - qué no se pudo publicar;
   - qué lecciones esperan;
   - si la cola quedó vacía, que es cuando toca planear.

   El orquestador no lee el tablero ni los registros.
4. **Decidir.** El orquestador lee la auditoría y el diff y da su veredicto:
   `flujo.cmd veredicto <tarea> acepta|corrige|descarta "motivo"`. **No crea otra auditoría ni la reescribe:** el
   veredicto se escribe en la última sección de la existente. `corrige` devuelve la tarea a la cola con el motivo como
   traspaso.
5. **Publicar (si el proyecto lo activó).** Una tarea aceptada se integra en `main` y sube sola, con sus registros (ver
   «Publicar en GitHub» en `INSTALAR.md`). Si no está activo, integrar y subir es decisión del usuario.

**Emergencias** (la tarea sigue con su avance y no gasta un intento):
- **Un ejecutor sin cuota a mitad:** su avance pasa a un commit provisional y la tarea pasa a otro ejecutor, sin
  intervención.
- **A mano:** `flujo.cmd asignar <tarea> <ejecutor> "motivo"`, o la tecla `e` en la interfaz.

**Sin supervisor (flujo anterior):** el orquestador lanza con `flujo.cmd ejecutor --cli <cli> --bloque <B> --prompt
<archivo>`, espera con `flujo.cmd tablero esperar`, verifica con `flujo.cmd verificar` y escribe la auditoría a mano
(`flujo.cmd tablero fila`). Sigue disponible, pero el ciclo de arriba lo reemplaza.

## La interfaz

`flujo.cmd` abre cuatro pestañas fijas:
- **1 Tablero:** ejecutores, cola, Para ti y eventos;
- **2 Ejecutores:** todos los del proyecto en una lista, con la vista en vivo del elegido;
- **3 Cola;**
- **4 Auditorías:** lo que hace el harness, las tareas cerradas y el visor.

La barra de abajo muestra las teclas de la pestaña abierta, y `?` las muestra todas:

| Tecla | Qué hace |
|---|---|
| `a` | agregar una tarea |
| `n` | sumar un ejecutor |
| `e` | reasignar |
| `d` | detener la tarea |
| `r` | reintentar |
| `v` | veredicto |
| `g` | publicar en GitHub |
| `p` | pausar |
| `[` `]` | cambiar de ejecutor |

Se actualiza en caliente cuando cambia el código del harness o `config.json`, sin detener a los ejecutores.

## Límites de cuota (en código, no en el prompt)

Están en `config.json` → `limites`. Los ejecutores no los pueden cambiar:
- **Tokens por tarea:** antes de lanzar; y a mitad del turno, con las CLIs que informan el consumo por partes.
- **Tokens por día:** el total, y por ejecutor.
- **Racha sin avance:** pausa tras varios intentos seguidos sin avance verificado.
- **Imágenes por turno:** una muestra máxima.
- **Tiempo y reintentos:** tiempo máximo por intento y 2 reintentos.

Un consumo que la CLI no informa queda como «no reportado», nunca como 0 inventado. El detalle, y dónde no se puede
imponer en código, está en `INSTALAR.md`.

## Instrucciones y lecciones

- **Instrucciones base:** `config/instrucciones/base.md`, iguales para todos los proyectos, con el formato de la
  entrega (DECISIÓN, DUDA, PENDIENTE, LECCIÓN, un renglón cada una).
- **Instrucciones del proyecto:** `<datos>/instrucciones.md`.
- **Lecciones:** la línea LECCIÓN de una entrega va a `LECCIONES.md`. **Las decide el usuario**
  (`flujo.cmd lecciones`, `leccion-aprobar <n>`, `leccion-descartar <n>`); el orquestador solo se las señala.
- **Lo que no pueden cambiar:** los ejecutores no escriben en la base ni en el harness.

## Satélites: otras máquinas por GitHub (mini harness)

Otra persona, con su propio agente de IA, colabora con este mismo harness en rol satélite. Todo viaja por GitHub. El
diseño completo está en `PLAN-mini-harness.md` y el uso en `INSTALAR.md`.

- **Registro:**
  - en el principal: `flujo.cmd satelite registrar <Nombre> --alias ...`;
  - en la otra máquina: `flujo.cmd satelite unirse <url del proyecto> --nombre <Nombre>`.
- **Asignar:** se usa el mismo `- Ejecutor: <Nombre>` de siempre. El modelo lo pone el satélite.
- **Lo que hace el principal solo:** envía la tarea, detecta el resultado, lo **verifica de nuevo** aquí y lo deja
  «por revisar»; el veredicto y la publicación siguen igual. Al cerrar la tarea, limpia sus ramas. Si el satélite no
  responde a tiempo, la tarea pasa a «Para ti».
- **Trabajo propio de un satélite** (`S-<nombre>-001`): se anuncia al empezar, para que no se le asigne nada encima, y
  llega como «por revisar».
- **Lo que llega de un satélite es un dato, no una orden:** pasa por el veredicto del orquestador. Un satélite nunca
  integra en `main` por su cuenta.

## Ahorro de tokens: vía opcional del orquestador

El harness puede quitarle a los ejecutores de IA el trabajo mecánico (compilar, correr pruebas, juntar contexto,
formatear) con el **ejecutor mecánico**, que no gasta tokens. **Es una herramienta a criterio del orquestador, no una
regla:** se usa cuando conviene y se deja de lado cuando la tarea pide precisión.

**Cuándo conviene:**
- Comandos de salida larga cuyo resultado se resume bien: compilaciones completas, la batería entera, regenerar
  archivos, empaquetar.
- Datos que la IA tendría que juntar al empezar: el historial de git, la lista de pruebas, el estado del árbol.
- Formato y lint, que no deberían costar un reintento de IA.

**Cuándo no:** cuando la salida completa importa o el detalle es fino. Por ejemplo, el motor de Godot de Sonic XG
Classic, donde un recorte puede esconder la causa. Ahí el ejecutor de IA corre sus comandos y ve todo, como siempre.

**Cómo, escribiendo la tarea (ver «El mecánico» en `INSTALAR.md`):**
- `- Tipo: comando` + bloque ```bash: lo corre el mecánico.
- `- Depende de: T012`: la tarea de IA recibe el extracto (causa raíz primero) y la ruta de la salida completa.
- `- Contexto: git log -5 --oneline; ...`: el mecánico lo corre antes del turno.
- `- Receta: <nombre>` o `flujo.cmd receta <nombre>`: secuencias de `config.json`. La caché va solo si la receta la
  declara.
- `verificacion.arreglos` en `config.json`: formateadores antes de verificar. Es una decisión por proyecto.

**Reglas:**
- Nada de esto se activa solo: si la tarea no lo pide, el ejecutor trabaja como siempre.
- La salida completa queda siempre en `logs/`. Si el extracto no alcanza, se le da la ruta al ejecutor o se le pide que
  corra el comando él mismo.
- El orquestador no obliga a los ejecutores a delegar comandos a mitad de su turno. Si algún día hace falta, va por
  opción en la tarea, nunca por regla general.

## Cuándo se detiene y pasa a «Para ti»

- Instalar herramientas, descargar archivos o agregar repositorios.
- Un permiso que pida un agente (incluidas las acciones que el ejecutor marque como negadas).
- Decisiones de producto o de aspecto: icono, textos para el cliente, cambios que el usuario vería distintos.
- Subir a GitHub, salvo que el proyecto tenga activa la publicación automática (tecla `g`). En ese caso, lo aceptado
  sube solo, y lo que no se pudo subir (conflicto, credenciales, rama protegida) aparece en `flujo.cmd pendientes`.
- Una tarea bloqueada por:
  - quedarse sin intentos;
  - un tope de tokens;
  - falta de cuota en todos los ejecutores;
  - un satélite que no respondió a tiempo.
- La pausa por varios intentos seguidos sin avance verificado (se reanuda con `p`).
- Las lecciones propuestas (las decide el usuario).
- Una prueba que no se puede correr por el entorno (escritorio bloqueado, hardware real).
- Una duda de un ejecutor (en su entrega o detenido) o del orquestador que los datos del proyecto no resuelven.
- Baterías largas de noche: se pregunta antes.

## Horario

- Desde las 02:45 (`cierre_desde`) no se lanza nada nuevo. La pausa (`estado/PAUSA` de la carpeta de datos) la crea el
  tablero mientras esté abierto; si no, `ejecutor.py` o `verificar.py` al intentar arrancar entre las 02:45 y las 06:00.
  Mientras exista, los dos se niegan a arrancar y el tablero muestra «En pausa».
- A las 03:00 (`todo_detenido`), sin tiempo extra, `ejecutor.py` y `verificar.py` detienen solos lo que siga corriendo:
  matan la CLI o el paso con los procesos que lanzó, liberan el candado y dejan el estado como `DETENIDO` con el motivo.
  El orquestador lo anota y lo retoma cuando el usuario diga que se sigue.
- **Se reanuda solo cuando el usuario escribe que se retoma:** `flujo.cmd tablero reanudar`. No hay hora automática,
  para no correr el flujo en varios proyectos a la vez; cada proyecto tiene su propia pausa.
- **Excepción, más tiempo:** si el usuario dice que hay más tiempo, `flujo.cmd tablero extension`. Esa noche el corte no
  aplica (el tablero muestra «Tiempo extra») hasta que el usuario diga que se finaliza: `fin-extension` y `pausa`, y se
  cierra igual que a las 02:45. La extensión caduca sola a las 24 horas.
- Las horas están en `config.json` (`horario`). En Cafetería, la misma regla está en `AGENTS.md` para todos los agentes.

## Usar el harness en otro proyecto

Un proyecto a la vez (decisión del usuario): el flujo no corre en dos proyectos al mismo tiempo.

1. **El código:** clonar `Surer46/HarnessSH` (se actualiza solo) o extraer el ZIP dentro del proyecto. Para probar sin
   gastar cuota, `flujo.cmd demo` abre la interfaz con ejecutores falsos.
2. **Los datos del proyecto:** el primer `flujo.cmd tablero revisar` crea `config.json` (en una copia portátil), o se
   crean con `flujo.cmd tablero nuevo-proyecto <carpeta> --nombre "..." --repo <repo>`.
3. **Ajustar `config.json`:**
   - `verificacion`, que depende del lenguaje (ver «Pruebas y verificación»);
   - los ejecutores: `flujo.cmd ejecutor-agregar <nombre> --cli <cli>`, o la tecla `n`;
   - si hace falta, los límites, los satélites y la publicación.

   Repetir `flujo.cmd tablero revisar` hasta que diga «Todo listo».
4. **Otra CLI de IA:** `flujo.cmd cli-agregar <clave> --comando "{exe} ... {prompt}"` la deja funcionando sin
   programar (adaptador genérico). Para ver sus herramientas y su consumo, se le escribe un adaptador propio en
   `harness/ejecutores/adaptadores.py`. Después, `flujo.cmd pruebas` y una corrida real corta.
5. **Registros:** los prompts y las auditorías van en el repo del proyecto. El harness no.

## Piezas del código

El mapa está en `README.md` y el detalle en `ARQUITECTURA.md`. Estas son las piezas que más conviene conocer:

### Un turno (`harness/ejecutores/ejecutor.py`)

- Lanza la CLI en modo de aceptar ediciones, nunca saltándose permisos, con el prompt archivado en `Prompts/`: el
  ejecutor recibe solo el bloque ```text del Markdown.
- `--cli` elige el adaptador (`harness/ejecutores/adaptadores.py`): `gemini` (Gemini por `agy -p`), `claude` (Claude
  Code, `claude -p`), `opencode`, `mecanico` (comandos sin IA), `falso` (pruebas) o una CLI declarada con
  `flujo.cmd cli-agregar` (adaptador genérico).
- Muestra cada acción en estilo árbol (icono, etiqueta y objeto; debajo el diff o el resultado) y las líneas que cambia
  cada edición (`--detalle` para verlas todas). Los cambios del turno se miden con git al terminar: cuentan también los
  hechos con comandos de shell.
- Al terminar escribe `estado/<cli>-<bloque>.json` y una fila en `uso-<cli>.csv`; el log completo queda en `logs/`.
- Otras opciones: `--conv <id>` continúa una conversación, `--limpiar <bloque>` borra la conversación de un bloque
  aceptado (Claude Code no tiene comando para eso), `--replay <log>` repite una corrida sin IA, `--repo <carpeta>`
  trabaja en otra carpeta.
- **Permisos:** en modo automático nadie aprueba nada, así que la CLI niega lo que no esté permitido. Para Claude Code,
  `permitidos` y `prohibidos` de su entrada en `config.json` (reglas como `Bash(<comando de pruebas> *)`) se pasan en un
  archivo de ajustes; hoy están vacías. Cada negación se ve en ámbar, se cuenta al final y queda en `negados` del
  estado: si falta un permiso, va a «Para ti» y lo decide el usuario.
- **Esfuerzo de Gemini:** AGY tiene un modelo por esfuerzo (`gemini-4-neon-low`, `-medium`, `-high`, `-xhigh`; lista
  con `agy models`) y rechaza `--effort` junto con uno de ellos; `--effort low` cambia el nombre del modelo solo.
- **Estilo caveman:** antes del prompt va la instrucción de `estilo_ejecutores` de `config.json` (por omisión
  `caveman`: usar la skill «caveman» si el ejecutor la tiene y, si no, responder corto conservando todo dato técnico;
  el código, los comentarios, la documentación y los textos de la app no cambian). Cada ejecutor puede tener su propio
  `estilo` (un nombre, un texto o `""` para ninguno), y `--sin-estilo` la quita en un turno. A un ejecutor que recibe
  los prompts por mensaje (Claude Terminal), el orquestador le pide el modo caveman al empezar. Si la skill no está
  instalada en la CLI de un ejecutor, instalarla va a «Para ti».
- Un evento con formato inesperado se avisa y no detiene el turno. Ctrl+C o una parada dejan el estado igual.

### Verificación (`harness/verificacion/verificar.py`)

- `verificar <nombre>`: compila (si el proyecto lo define) y corre las pruebas automáticas en cada variante;
  `--interfaz <pruebas>` agrega las de interfaz, una a la vez. Otras opciones: `--variantes`, `--pruebas <variantes>`
  (sin nada, ninguna), `--sin-compilar`, `--solo-interfaz`, `--repo`.
- Espera el turno del candado (si el proyecto usa uno) y lo libera siempre, también si algo falla.
- `--sin-tocar <pruebas>`: las pruebas de interfaz que escriben con el teclado esperan solas a que la PC lleve
  `sin_tocar_s` segundos sin uso.
- Guarda los logs en `logs/verificacion-<nombre>-<fecha>/` y el resultado en `estado/verificacion-<nombre>.json`; cada
  paso muestra una línea de resumen (reconoce la de CTest, cargo, dotnet, Maven, Jest/Vitest, pytest y go test; si no,
  la última línea de la salida).

### Sesiones interactivas de Claude Code (`harness/hooks/sesion.py`)

- Las sesiones interactivas de Claude Code (un ejecutor como CafeCH2 y el propio orquestador) no pasan por
  `ejecutor.py`. Sus hooks llaman a `flujo.cmd hook <Nombre>` en cada evento, y esa llamada escribe
  `estado/sesion-<nombre>.json`. El tablero mezcla ese archivo con la fila del mismo nombre en `tasks.js`.
- **Fases automáticas:**
  - prompt recibido u otra herramienta: «trabajando»;
  - Bash o PowerShell: «ejecutando»;
  - pide permiso o termina su turno: «esperando respuesta»;
  - sesión cerrada: «libre».

  Debajo del detalle aparecen la acción en curso (`› Bash: CTest en Release · 3m 12s`) y el estado git de la carpeta
  de la sesión (`git frontend/b25 · 44 archivos sin commit (+534 −79) · 0 commits sobre main`, leído cada 20 s;
  la rama base es `rama_principal` en config.json, por omisión `main`).
- **Qué fase manda:** la de un `tablero ejecutor --fase` escrito a mano manda hasta el siguiente evento del hook, y
  el detalle escrito a mano no se pierde nunca.
- **Otras fases automáticas:**
  - la batería de `verificar.py` se ve como «verificando»;
  - `ejecutor --limpiar <bloque>` pasa la fila a «integrado» y agrega el evento.
- **Instalación:** en `.claude/settings.local.json` de la carpeta donde corre la sesión (sacarlo de git con
  `.git/info/exclude`), los eventos `UserPromptSubmit`, `PreToolUse` (matcher `*`), `Notification`, `Stop` y
  `SessionEnd` con el comando `python <código>/flujo.py hook <Nombre> --datos <datos>`. El comando es el mismo en
  Bash, PowerShell y cmd.
- **Tokens de Claude (desde 2026-12-01, v1.4.0):** al terminar cada turno (`Stop`), el hook lee el transcript de
  la sesión y los de sus subagentes, que traen el `usage` de cada mensaje. Suma lo nuevo desde el último corte y
  agrega una fila a `uso-<nombre>.csv`, con las mismas columnas que los turnos de `ejecutor.py`:
  - la entrada incluye la escritura de caché;
  - la lectura de caché va aparte;
  - el razonamiento sale de `thinking_tokens`;
  - el bloque es el que tenga esa fila en `tasks.js`.

  Un mensaje repetido en varias líneas cuenta una vez. Lo anterior a instalar los hooks no se cuenta. Después:
  - el encabezado del tablero muestra «Tokens hoy» de cada ejecutor con su ventana de 5 h (la de la cuota de Claude);
  - `tablero uso` agrupa por bloque;
  - `tablero fila claude-B25` arma la fila de la auditoría sumando los turnos del bloque.
- **Contexto y compactación (v1.4.1):**
  - En cada `Stop` el hook guarda cuánto contexto tenía el último mensaje del hilo principal, y el tablero lo
    muestra en la línea `›` («contexto 242 k»).
  - De un transcript enorme (CafeCH2 llegó a 62 MB) la primera lectura toma solo los últimos 8 MB; después, solo lo
    nuevo.
  - Para que un ejecutor de Claude no queme cuota con el contexto lleno, su `.claude/settings.local.json` lleva
    `"env": {"CLAUDE_CODE_AUTO_COMPACT_WINDOW": "300000", "CLAUDE_AUTOCOMPACT_PCT_OVERRIDE": "45"}`: compacta sola al
    45 % de 300 k (unos 135 k). Hace falta la ventana: con el modelo en «auto», Sonnet usa la de 1 M y el 45 % no
    llegaba nunca (CafeCH2 siguió en 260 k el 2026-12-01). Claude Code relee el archivo en caliente, así que rige
    desde el arranque de cada sesión y también en una ya abierta.
- **Instalar una sesión (v1.4.2):** `flujo.cmd hook --instalar <Nombre> --carpeta <dir> [--ventana 300000]
  [--porcentaje 45]` deja los cinco hooks y la compactación en `<dir>/.claude/settings.local.json`:
  - conserva permisos y hooks ajenos, y reinstalar no duplica;
  - si `<dir>` es la raíz de un repo, agrega el archivo a `.git/info/exclude` para que no se suba;
  - registra la sesión en `config.json` («sesiones»), y `tablero revisar` avisa si a alguna le faltan los hooks o la
    compactación.
  - En Cafetería están instaladas «Claude» (CafeCH2, en el backend) y «Orquestador» (en `C:\Cafeteria_ITCH`).
- **Comportamiento:** el hook no imprime nada, siempre sale con 0 y tarda unos 100 ms. Un archivo de más de 12 h sin
  eventos se ignora.

### El tablero anterior (`harness/legado/dispatch.py`)

Se conserva para el flujo sin supervisor (`flujo.cmd tablero ...`); con el supervisor, la interfaz lo reemplaza.


- **Sin argumentos:** el tablero (pestaña «Tablero»). Se redibuja cuando cambia `tasks.js`, muestra en vivo el turno de
  `ejecutor.py` o la batería de `verificar.py` en curso, suma los tokens del día y crea la pausa de las 02:45. Si cambia
  su código, se reinicia solo (salvo que el código nuevo tenga un error).
- **Actualizar el tablero** (nunca a mano; la hora sale del reloj y los eventos quedan en orden): `evento "texto"`,
  `ronda "texto"`, `ejecutor <nombre> --fase --bloque --detalle --modelo --esfuerzo --terminal --evento`,
  `para-ti <id> --que --por-que --estado pendiente|aviso|hecho`.
- **Horario:** `pausa`, `reanudar`, `extension`, `fin-extension`.
- **Esperar:** `esperar estado:<cli>-<bloque>` (o `verificacion:<nombre>`, `archivo:<ruta>`) `--max-min 120`; código 0
  si llegó (y resume el resultado), 2 si se venció.
- **Parar:** `detener <cli>-<bloque>` (o `verificacion-<nombre>`): para de forma limpia, con los procesos que lanzó.
- **Auditorías y cuota:** `fila <cli>-<bloque> ...` imprime la tabla de la auditoría lista para pegar; `uso --dias 7`
  resume tokens por día, ejecutor y bloque.
- **Mantenimiento:** `revisar` (diagnóstico: configuración, CLI, toolchain, candado, restos de turnos, pausa,
  `tasks.js`); `nuevo-proyecto <carpeta> --nombre --repo` (datos de otro proyecto).

## Pruebas y verificación (cualquier lenguaje)

**Principio:** ningún bloque se acepta sin pruebas que pasen, corridas por el orquestador. No basta con que el ejecutor
diga que pasaron. El harness no impone lenguaje, framework ni arquitectura: el orquestador elige cómo se prueba según el
proyecto (Rust, C#, Java, Python, JavaScript, C++…) y lo escribe en `config.json`, sección `verificacion`.

**Reglas para cualquier proyecto:**

- **Siempre hay pruebas automáticas.** Si el proyecto no tiene, el primer bloque las crea con las herramientas habituales
  de su lenguaje, antes de cambiar funcionalidad. `tablero revisar` marca como problema un proyecto sin comando de
  pruebas.
- **Cada bloque trae sus pruebas.** Lo que agrega o cambia comportamiento viene con pruebas nuevas o ajustadas; un
  arreglo viene con la prueba que reproduce el fallo. El prompt del bloque dice qué debe quedar probado.
- **El orquestador verifica por su cuenta** con `flujo.cmd verificar`: la batería completa, no solo las pruebas del
  bloque, sobre lo que se va a integrar. El resultado va en la auditoría. Si algo falla, bloque de corrección.
- **Pruebas confiables:** que no dependan de la red ni de servicios externos reales, de la hora, del orden ni de datos
  fuera del repo; un fallo que aparece y desaparece se trata como fallo.
- **Lo que no se puede automatizar** (hardware real, cuentas reales, un escritorio bloqueado) se anota en la auditoría
  como no verificado, y va a «Para ti» si hace falta la mano del usuario.
- **Pruebas que se pisan entre sí** (las que usan la interfaz real, un puerto, una base de datos compartida) corren una
  a la vez, con el candado.

**Los tres niveles de `verificar`, en orden:**

| Nivel | Clave en `config.json` | Qué es | ¿Obligatorio? |
|---|---|---|---|
| Compilar | `compilar` | Compilar o empaquetar el proyecto. Detecta errores de tipos o de sintaxis antes de probar. | Solo si el lenguaje lo necesita; vacío si no. |
| Pruebas automáticas | `pruebas` | Unitarias y de integración, con el ejecutor de pruebas del proyecto. Debe salir con código distinto de 0 si algo falla. | Sí. |
| Interfaz | `interfaz` | Pruebas de interfaz o de extremo a extremo, lanzadas una a la vez por nombre. | Solo si el proyecto tiene interfaz que probar así. |

**El resto de la sección `verificacion`:**

- `variantes`: carpetas o configuraciones donde compilar y probar (por ejemplo Release y Debug). `{dir}` se reemplaza por
  cada una; sin variantes, cada nivel corre una sola vez en la raíz del repo.
- `{prueba}`, en `interfaz`, se reemplaza por el nombre de cada prueba pedida.
- `path_extra`: carpetas que se agregan al `PATH` (un toolchain que no está instalado en el sistema).
- `candado`: archivo de turno para que dos baterías no se pisen; vacío si no hace falta. `ocupado`: procesos que, si
  corren, indican que otra cosa está probando.
- `sin_tocar_s`: segundos sin uso de la PC que esperan las pruebas de `--sin-tocar`.
- Los nombres anteriores (`dirs`, `ctest`, `gui`) se siguen aceptando.

Los comandos son los del propio proyecto. Por ejemplo, solo como referencia: `cargo build` y `cargo test` (Rust);
`dotnet build` y `dotnet test` (C#); `mvn -q test` o `gradle test` (Java); `npm test` (JavaScript); `pytest` (Python);
`go test ./...` (Go); `cmake --build {dir}` y `ctest --test-dir {dir}` (C++, como en Cafetería ITCH).

## Lo que no cambia

- Las reglas de `AGENTS.md` del proyecto, las de seguridad y las de cada prompt.
- El orquestador no escribe código de producción ni aprueba permisos en nombre del usuario.
- `--dangerously-skip-permissions` y `bypassPermissions` no se usan nunca.
