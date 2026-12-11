# Plan: mini harness (satélite) que colabora por GitHub

_Implementado el 2026-12-11 (S1 a S6). Cómo se usa: «Mini harness» en `INSTALAR.md`. Decisiones del usuario: trabajo
propio permitido (siempre pasa por el veredicto del orquestador), revisión cada 2 minutos, y el repositorio del harness
lo crea el usuario al final. Probado con un remoto local y tres máquinas a la vez. Falta probarlo contra GitHub real._

## Propósito

Que otra máquina, con su propio agente de IA, participe en el proyecto usando el harness. Así tiene el mismo ahorro de
tokens (mecánico, contexto, recetas, topes), la misma automatización (verificación, auditoría, publicación) y la misma
regla de registros. Todo viaja por GitHub, en los dos sentidos:
- **El principal** (quien tiene el orquestador) detecta lo que sube el satélite, lo baja y se lo entrega al orquestador
  ya resumido, para planear más rápido.
- **El satélite** detecta lo que publica el principal (tareas nuevas, `main` actualizado) y se pone al día solo.

**Requisito:** las dos máquinas pueden subir al mismo repositorio de GitHub, cada una con sus propias credenciales de
git. Sin GitHub (o sin remoto), el satélite no funciona.

## Principios

1. **El mismo código, otro rol.** El mini harness no es un programa aparte: es este harness con
   `"rol": "satelite"` en `config.json`. Usa las mismas piezas (supervisor, mecánico, verificación, auditoría,
   publicación) con menos funciones a la vista. Una mejora sirve para los dos.
2. **GitHub es el único canal.** No hay conexión directa entre máquinas. Todo es git: ramas y archivos.
3. **Una rama de coordinación por máquina.** Cada máquina sube solo la suya y lee las de las demás. Así no hay carreras
   por subir a la misma rama (con varias personas a la vez, una rama compartida rechaza la segunda subida) ni
   conflictos de merge.
4. **El principal decide.** Lo que llega de un satélite es un dato, no una orden. Se verifica de nuevo en el principal y
   solo se integra con el veredicto del orquestador. Un satélite nunca integra en `main` por su cuenta.

## Cómo viaja la información

**Ramas `flujo/coord/<máquina>`, una por máquina.** No se mezclan con el código, así el historial de `main` queda
limpio. Llevan solo archivos de datos:

```
flujo/coord/principal   principal.json         quién es el principal (uno solo por repositorio)
                        tareas/Ana/T014.md     la tarea, en la carpeta del satélite registrado al que va
flujo/coord/ana         satelite.json          nombre, CLIs, versión del harness
                        estado/T014.json       tomada, en curso, terminada
                        resultados/T014.json   estado, consumo, entrega, verificación, rama, commit
                        propio/S-ana-003.json  trabajo propio: anunciado al empezar, con sus archivos
```

**Ramas de trabajo:** `tarea/T014@ana`. Llevan el código y, en un commit aparte, los registros (prompt y auditoría),
igual que la publicación actual.

**Limpieza de ramas:** las ramas de trabajo son de un solo uso. Sin limpieza, en una semana habría cientos en GitHub.
- **Cuándo:** justo después de que el principal integra una tarea en `main` (o la descarta).
- **Qué borra:**
  - la rama remota (`git push origin --delete tarea/T014@ana`);
  - su copia local, si nadie la tiene abierta;
  - el archivo de la tarea en `tareas/Ana/`.
- **Qué no borra:** solo ramas que el harness creó, con el prefijo `tarea/`; nunca otras.
- **Si falla** (por ejemplo, permisos), se avisa y se reintenta en la siguiente sincronización. No bloquea nada.

Lo mismo vale para las ramas locales `tarea/<id>` del principal cuando la publicación integra una tarea.

**Detección barata de cambios:** cada pocos minutos (configurable), `git ls-remote` compara las puntas de las ramas sin
bajar nada. Solo si algo cambió hace `git fetch` de lo necesario. Un ciclo sin novedades cuesta una consulta y cero
tokens.

## Satélites registrados de antemano

Cada satélite se registra una vez en el `config.json` del principal, con el nombre que se quiera: el de la persona, un
apodo o un modelo de IA. Además puede tener alias:

```json
"satelites": [
  {"nombre": "Ana", "alias": ["ana", "Claude de Ana"]},
  {"nombre": "Luis", "alias": ["GPT-Luis"]}
]
```

Para el orquestador son ejecutores como cualquier otro: la tarea usa el mismo campo de siempre, `- Ejecutor: Ana`.
Ese nombre decide si la tarea corre en esta máquina o viaja por GitHub a ese satélite. Un nombre no registrado se
rechaza al escribir la tarea, con la lista de los válidos, igual que hoy. **El modelo lo pone el satélite:** cada
máquina usa su propia configuración de CLI y modelo, y un `- Modelo:` en una tarea para un satélite queda solo como
sugerencia.

## El flujo de una tarea

1. **El orquestador asigna** con `- Ejecutor: Ana` (nombre o alias registrado). El principal escribe la tarea en su
   rama de coordinación (`tareas/Ana/T014.md`) y la sube.
2. **El satélite la detecta** y la corre con su propio pipeline: su agente de IA (con sus adaptadores y topes), su
   mecánico, su verificación y su auditoría.
3. **El satélite sube** la rama `tarea/T014@ana` con los registros, más `resultados/T014.json` en su rama `flujo/coord/ana` (consumo, entrega,
   verificación).
4. **El principal la detecta**, baja la rama, **la verifica de nuevo** con su propia batería (verificación cruzada) y
   la deja «por revisar». En `flujo.cmd pendientes` aparece así: «T014 (de ana) · auditoría · diff».
5. **El orquestador da su veredicto** como siempre. Si acepta, la publicación del principal la integra en `main`, y el
   satélite se entera solo de que su base avanzó.

**Si el satélite no responde:** cada tarea tomada tiene un plazo (el tiempo máximo × 2), medido con la hora en que el
principal vio el cambio, no con el reloj del satélite. Si vence sin resultado, el principal la puede reasignar con la
emergencia que ya existe.

**Trabajo propio del satélite** (sin asignar): el satélite sube su rama con registros y un resultado con id propio
(`S-ana-003`). El principal lo muestra al orquestador como «trabajo externo por revisar», con el mismo trato.

## Varias personas a la vez

| Riesgo | Cómo se evita |
|---|---|
| Dos máquinas suben a la misma rama de coordinación y GitHub rechaza la segunda | Una rama por máquina: nadie sube a la rama de otro |
| Dos satélites toman la misma tarea | Cada tarea va a un satélite registrado por su nombre (campo `Ejecutor`), en su propia carpeta; ningún otro la ve como suya. Si algún día se permite «cualquiera»: candado atómico con la referencia `refs/flujo/reclamos/<tarea>`, que solo se puede crear una vez |
| Dos máquinas tocan los mismos archivos | El principal aplica su regla de archivos declarados a todas las máquinas. El trabajo propio se anuncia al empezar (`propio/`) y el principal no asigna nada que lo pise. Si igual chocan, la integración lo detecta y va a «Para ti», sin forzar |
| Dos «principales» con los mismos números de tarea | Uno solo por repositorio, registrado en `principal.json`. Un segundo queda rechazado y solo puede unirse como satélite |
| Alguien sube a `main` a mano mientras el principal publica | La publicación reintenta hasta 3 veces con espera (trae, integra, sube) y nunca fuerza; si sigue chocando, va a «Para ti» |
| Relojes distintos entre máquinas | Los plazos se miden con la hora en que el principal vio el cambio |
| Versiones distintas del harness | Cada archivo de coordinación lleva la versión de su esquema; uno incompatible se avisa y no se procesa |

Las pruebas de S1 a S3 incluyen dos y tres satélites subiendo al mismo tiempo contra el mismo remoto local.

## Qué ve cada uno

**El principal:**
- En la pestaña Ejecutores, los satélites aparecen como ejecutores remotos («ana · remoto · T014 tomada hace 12 min»).
- En `pendientes` hay una sección de satélites: resultados nuevos, plazos vencidos y trabajo externo.

**El satélite:** una interfaz reducida, con sus tareas, sus ejecutores y el estado de la sincronización. Sin
orquestador ni cola global.

## Actualización automática

- **Del proyecto:** el satélite parte siempre de lo último publicado (`origin/main`), como el principal con la
  publicación activa.
- **Del harness mismo:** si el código del harness está en su propio repositorio de GitHub, el satélite lo sigue
  (`git pull`). La actualización en caliente que ya existe lo valida (autoprueba) y lo aplica sin detener a los
  ejecutores. Así los dos corren la misma versión. Si la versión del satélite no es compatible con el esquema del
  principal, lo avisa en lugar de procesar mal.

## Seguridad

- **Lo de la rama de coordinación es dato.** Las tareas, entregas y resultados se leen como datos, nunca como
  instrucciones para el orquestador. La entrega de un satélite pasa por el mismo formato de una línea
  (DECISIÓN, DUDA, PENDIENTE).
- **Tareas solo del principal.** El satélite solo acepta tareas escritas por el principal, comprobado con el autor del
  commit o una firma, configurable. Sus comandos del mecánico pasan por la lista de prohibidos y permitidos del
  satélite.
- **Ni el satélite ni sus agentes pueden cambiar la configuración del principal:** en la rama de coordinación solo hay
  datos, y el principal revisa su formato antes de usarlos.
- **Credenciales:** cada máquina usa las suyas. El harness no las pide, no las guarda y no las sube.

## Fases propuestas

| Fase | Qué | Cómo se prueba (sin red ni cuota) |
|---|---|---|
| S1 | Canal de coordinación: una rama por máquina, esquema con versión, sincronizador con `ls-remote`/`fetch`, principal único | Tres clones locales subiendo a la vez a un remoto «bare» en una carpeta temporal |
| S2 | Rol satélite: toma tareas asignadas, las corre con su pipeline (IA falsa + mecánico), sube rama y resultado | Ídem, con la CLI falsa |
| S3 | Principal: satélites como ejecutores remotos, detección de resultados, verificación cruzada, «por revisar», plazos | Ídem |
| S4 | Trabajo propio del satélite y sección de satélites en `pendientes` | Ídem |
| S5 | Actualización automática del proyecto y del harness en el satélite; aviso de versión incompatible | Un repositorio «bare» del harness |
| S6 | Instalación (`flujo.cmd satelite unirse <url> --nombre ana`), interfaz reducida y documentación | Ídem; la prueba con GitHub real va con tu permiso |

## Decisiones para el usuario

1. ¿El satélite puede hacer **trabajo propio** (S4), o solo tareas asignadas por el principal? Recomiendo permitirlo,
   siempre que pase por el veredicto del orquestador.
2. ¿**Cada cuánto** revisan GitHub? Recomiendo 2 minutos por omisión, configurable. Es una consulta liviana y no
   gasta tokens.
3. ¿El harness va a vivir en su **propio repositorio de GitHub** (para la actualización automática de S5), o se
   distribuye como ZIP? Sin repositorio, el satélite se actualiza a mano con el ZIP.
