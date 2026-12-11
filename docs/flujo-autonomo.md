# Flujo autónomo de bloques (desde 2026-11-30)

El orquestador asigna, revisa, audita e integra sin que el usuario copie ni pegue. El usuario solo interviene en lo que
aparece en «Para ti» del tablero.

Para instalarlo con otro orquestador o en otra PC: `INSTALAR.md`, en esta misma carpeta.

## Dónde está cada cosa

- **Código:** `C:\flujo\` es la copia maestra; con ella se arma el ZIP portátil (`flujo.cmd empaquetar`). Un proyecto
  puede tener su propia copia extraída del ZIP en `<proyecto>\flujo\` (código y datos juntos, fuera de git), o usar la
  maestra con una carpeta de datos aparte. Nunca va en el repo de un proyecto.
- **Datos de cada proyecto:** su propia carpeta, con `config.json`, `tasks.js`, `estado\`, `logs\`, `uso-*.csv` y un
  lanzador `flujo.cmd`. La de Cafetería ITCH es `C:\Cafeteria_ITCH\flujo\`.
- **Registros que sí van en el repo del proyecto:** prompts en `Prompts/` y auditorías en `Auditorias/`.

Todo se corre con el lanzador de la carpeta de datos, que fija `FLUJO_DATOS` solo para ese comando. Por ejemplo, para
Cafetería:

```powershell
& 'C:\Cafeteria_ITCH\flujo\flujo.cmd'                      # tablero
& 'C:\Cafeteria_ITCH\flujo\flujo.cmd' tablero revisar      # diagnóstico
& 'C:\Cafeteria_ITCH\flujo\flujo.cmd' ejecutor --cli gemini --bloque T23 --prompt <Prompts\...md>
```

Desde Bash (el orquestador): `FLUJO_DATOS=/c/Cafeteria_ITCH/flujo python /c/flujo/flujo.py <comando> ...`.

## Piezas del código

Desde 2026-12-10 el código está en carpetas por responsabilidad. El mapa está en `README.md` y el detalle en
`docs/ARQUITECTURA.md`. Las secciones de abajo describen cada pieza por su nombre de archivo:
- `harness/ejecutores/ejecutor.py` y `harness/ejecutores/adaptadores.py`;
- `harness/legado/dispatch.py`;
- `harness/hooks/sesion.py`;
- `harness/verificacion/verificar.py`.

Todo se sigue corriendo con `flujo.cmd <comando>`.

### ejecutor.py: un turno

- Lanza la CLI en modo de aceptar ediciones, nunca saltándose permisos, con el prompt archivado en `Prompts/`: el
  ejecutor recibe solo el bloque ```text del Markdown.
- `--cli` elige el adaptador: `gemini` (Gemini 4 Neon por `agy -p`; el de por omisión) o `claude` (Claude Code,
  `claude -p`). Para otra CLI se agrega un adaptador: cómo se lanza, cómo se leen sus eventos y cómo se llaman sus
  herramientas.
- Muestra cada acción en recuadros por tipo (lectura, edición, comandos, navegador, agentes…) y las líneas que cambia
  cada edición (`--detalle` para verlas todas).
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

### dispatch.py: el tablero y sus comandos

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

### sesion.py: el tablero se actualiza solo (desde 2026-12-01)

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

### verificar.py: batería del orquestador

- `verificar <nombre>`: compila (si el proyecto lo define) y corre las pruebas automáticas en cada variante;
  `--interfaz <pruebas>` agrega las de interfaz, una a la vez. Otras opciones: `--variantes`, `--pruebas <variantes>`
  (sin nada, ninguna), `--sin-compilar`, `--solo-interfaz`, `--repo`.
- Espera el turno del candado (si el proyecto usa uno) y lo libera siempre, también si algo falla.
- `--sin-tocar <pruebas>`: las pruebas de interfaz que escriben con el teclado esperan solas a que la PC lleve
  `sin_tocar_s` segundos sin uso.
- Guarda los logs en `logs/verificacion-<nombre>-<fecha>/` y el resultado en `estado/verificacion-<nombre>.json`; cada
  paso muestra una línea de resumen (reconoce la de CTest, cargo, dotnet, Maven, Jest/Vitest, pytest y go test; si no,
  la última línea de la salida).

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

## Ciclo de un bloque

1. **Redactar.** El prompt se guarda en `Prompts/prompts-<fecha>-<bloque>.md`, con ejecutor, modelo, esfuerzo y el
   texto en un bloque ```text.
   **Sin pedir visto bueno:** el orquestador elige, redacta y lanza los bloques (también correcciones y auditorías)
   sin preguntar al usuario ni mostrarle el prompt antes. Solo le pregunta lo de «Cuándo se detiene y pasa a «Para
   ti»», las dudas de los ejecutores que no pueda resolver con los datos del proyecto y sus propias dudas de diseño.
   Después de lanzar, le dice en una o dos líneas qué hace cada ejecutor.
2. **Lanzar.** Gemini con `flujo.cmd ejecutor --cli gemini` (una conversación nueva por bloque) en su pestaña, y en
   segundo plano `flujo.cmd tablero esperar estado:gemini-<bloque> --max-min 120`. Claude Terminal (en Cafetería, la
   sesión `CafeCH2`) recibe el prompt por mensaje entre sesiones, y el orquestador se suscribe a su aviso de «quedó
   libre».
3. **Plan (si el bloque lo pide).** El ejecutor responde y se detiene. El orquestador revisa y guarda la respuesta en
   `Prompts/prompts-<fecha>-<bloque>-respuesta.md`. Gemini la recibe en su misma conversación (`--conv`) y Claude
   Terminal por mensaje.
4. **Implementar.** El ejecutor deja la entrega en `entregas/entrega-<fecha>-<bloque>.md`.
5. **Auditar.** Con el supervisor (desde 2026-12-10) la auditoría ya existe: el harness la escribe sola en
   `Auditorias/auditoria-<fecha>-<tarea>.md` al cerrar la tarea. **El orquestador no crea otra auditoría ni la reescribe:**
   lee esa, revisa el diff y deja su veredicto en ella con
   `flujo.cmd veredicto <tarea> acepta|corrige|descarta "motivo"`, que lo escribe en su última sección (y acumula los
   veredictos si hubo correcciones). `corrige` devuelve la tarea a la cola con el motivo como traspaso. Si aparece una
   segunda auditoría de la misma tarea, el harness lo avisa en «Para ti».
   Sin supervisor (flujo anterior): el orquestador verifica con `flujo.cmd verificar` (una batería a la vez; ver «Pruebas
   y verificación») y escribe `Auditorias/auditoria-<fecha>-<bloque>.md` con ejecutor, modelo, esfuerzo y tokens
   (`flujo.cmd tablero fila gemini-<bloque>`).
   Después hace el commit o la fusión en `main`, actualiza `docs/ORQUESTADOR.md` y, si el bloque era
   de Gemini y no espera corrección, borra su conversación con `flujo.cmd ejecutor --cli gemini --limpiar <bloque>`.
6. **Corrección.** Si algo no pasa, se escribe un bloque corto (`<bloque>b`) y se vuelve al paso 2.
7. **Siguiente.** Al aceptar, el orquestador redacta el siguiente bloque para ese ejecutor. Una ronda es un B (Claude
   Terminal) y un T (Gemini) en paralelo sobre archivos distintos. Se sigue hasta que el usuario diga que se para.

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
- Un permiso que pida un agente (incluidas las acciones que `ejecutor.py` marque como negadas).
- Decisiones de producto o de aspecto: icono, textos para el cliente, cambios que el usuario vería distintos.
- Subir a GitHub, salvo que el proyecto tenga activa la publicación automática (tecla `g`; ver «Publicar en GitHub»
  en `INSTALAR.md`). En ese caso, lo aceptado sube solo y lo que no se pudo subir aparece en `flujo.cmd pendientes`.
- Una prueba que no se puede correr por el entorno (escritorio bloqueado, hardware real).
- El mismo fallo dos veces seguidas en un bloque.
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

1. **Crear los datos del proyecto:**
   `& 'C:\Cafeteria_ITCH\flujo\flujo.cmd' tablero nuevo-proyecto <carpeta de datos> --nombre "Proyecto X" --repo <repo>`.
   Copia de la configuración actual lo que no depende del proyecto (ejecutores, horario, paleta), deja `verificacion`
   vacía con una nota y crea el `flujo.cmd` de esa carpeta. No pisa un proyecto que ya existe.
2. **Ajustar `config.json`** de esa carpeta: `verificacion`, que empieza vacía porque depende del lenguaje (cómo se
   compila si hace falta, cómo corren las pruebas automáticas y, si hay, las de interfaz; ver «Pruebas y verificación»),
   y borrar su `_nota`. Repetir `flujo.cmd tablero revisar` hasta que diga «Todo listo».
3. **Abrir el tablero** de ese proyecto con su `flujo.cmd` y registrar a los ejecutores con `flujo.cmd tablero
   ejecutor <nombre> ...`.
4. **Otra CLI de IA:** agregar un adaptador en `ejecutor.py` y su entrada en `ejecutores`, correr `flujo.cmd pruebas` y
   hacer una corrida real corta con `--repo` en una carpeta temporal.
5. **Registros:** los prompts y auditorías van en el repo del proyecto, con el mismo formato. El harness no.

## Lo que no cambia

- Las reglas de `AGENTS.md` del proyecto, las de seguridad y las de cada prompt.
- El orquestador no escribe código de producción ni aprueba permisos en nombre del usuario.
- `--dangerously-skip-permissions` y `bypassPermissions` no se usan nunca.
