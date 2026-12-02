# Narración (TTS), subtítulos y preview local

Estado: implementado y probado en Linux con FFmpeg 6.1.1 + espeak-ng 1.51 (CI y local). **No probado todavía en Windows 11.**

## Flujo

```powershell
# 1. Guion registrado y aprobado (hash exacto)
money-geta script-review approve --project P --campaign C --script-id S --sha256 H --reviewer "Nombre"
# 2. Escenas con assets aprobados: interfaz gráfica (Plan visual) -> Timeline -> Guardar
# 3. Voz por escena + subtítulos sincronizados
money-geta narrate --project P --campaign C --script-id S --sha256 H --provider espeak --voice es-419
# 4. Preview local (no autoriza render final ni publicación)
money-geta preview --project P --campaign C --script-id S --sha256 H --output .\renders\preview-01.mp4
```

Después: registrar el MP4, QC técnico + perceptual + central, revisión humana y `publication-check`
(ver `CENTRAL_QC_ARTIFACT_GATE.md`). Nada se publica.

## Qué hace `narrate`

- Bloquea si el guion no está aprobado para ese hash exacto o si no hay timeline guardado.
- Sintetiza un audio por escena en `campaigns/<C>/narration/<script>_<sha12>/<run>/` (nunca sobrescribe).
- Ajusta la duración de cada escena a la voz (+0,15 s de entrada, +0,35 s de cola; con transición, la voz
  empieza después del fundido).
- Fija `subtitle_start/end` al tramo hablado; si la escena no tenía subtítulo, usa la narración.
- Reemplaza las pistas `Narración …` anteriores y conserva música/efectos.
- Escribe `narration.json` con proveedor, voz, SHA-256 del texto y del audio, y si usó red.

## Qué hace `preview`

- Revalida aprobación del guion y, para cada escena, que el asset siga con derechos aprobados, metadatos
  vigentes, integridad verificada y la misma ruta del archivo de la biblioteca (`scripts/timeline_gate.py`).
- Escenas sin asset revisado bloquean.
- Resolución por defecto 720x1280 (recomendada en 8 GB de RAM); también 540x960 y 1080x1920.

## Proveedores (todos gratuitos)

| Proveedor | Red | Calidad | Instalación en Windows |
|---|---|---|---|
| `espeak` (espeak-ng) | No | Robótica | Instalador MSI de espeak-ng (GitHub releases); agregar a PATH |
| `piper` | No (solo para bajar la voz una vez) | Buena, neural en CPU | Binario `piper` + voz `.onnx` (p. ej. `es_AR` o `es_MX`); `--tts-model ruta.onnx` |
| `edge` | **Sí** (servicio de Microsoft, sin clave) | Muy buena | `pip install edge-tts`; requiere `--allow-network` |

`money-geta doctor` informa cuáles están en PATH. El texto se envía por stdin (espeak/piper), nunca por shell.

## Limitaciones conocidas

- Un único bloque de subtítulo por escena (sin división por frases ni karaoke).
- Sin mezcla automática con ducking de música bajo la voz (ajustar volumen de la pista de música a mano).
- Solo imágenes descargadas con revisión de derechos entran hoy a la biblioteca; clips propios (gameplay)
  todavía no tienen un camino de importación con registro de derechos.
- espeak-ng falla en silencio con rutas de salida largas; Money-Geta sintetiza en una ruta temporal corta y
  mueve el archivo (cubierto por test).

## Rendimiento medido (referencia, no es el equipo objetivo)

Linux, 2 vCPU, 7 GB RAM, FFmpeg 6.1.1, 6 escenas de imagen fija con subtítulos y fundidos, 57,5 s de video:

| Resolución | Tiempo | Tamaño | Pico RAM de FFmpeg |
|---|---|---|---|
| 720x1280 | 27,7 s | 23,6 MB | ~450 MB |
| 1080x1920 | 42,0 s | 52,0 MB | ~450 MB |

En el Ryzen 3 3200 / 8 GB hay que medirlo; ejecutar las tareas pesadas de a una (sin render de MPT en paralelo).
