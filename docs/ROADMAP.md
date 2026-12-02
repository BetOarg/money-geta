# Roadmap de implementación de Money-Geta

## Criterio de finalización
Money-Geta se considera centro operativo cuando un usuario puede crear un proyecto, elegir un perfil, investigar con evidencia, preparar un guion, incorporar medios autorizados, editar/renderizar, ejecutar controles de calidad, aprobar un artefacto concreto, distribuirlo por un conector compatible y registrar resultados; todo desde el control plane local, con secretos fuera del repositorio y sin publicación no autorizada.

## Fase 0 — Fundación y arquitectura
- [x] Preservar pipeline local, GUI, CLI, MPT adapter y snapshot GTA VI.
- [x] Documentar arquitectura multipropósito y límites de componentes.
- [x] Crear matriz de capacidades, perfiles y plataformas.
- [x] Registrar contratos de conectores.
- [x] Crear registro declarativo Gaming/Viral/Noticias/Educación.
- [x] Añadir CLI para listar e inspeccionar perfiles.
- [x] Auditar metadata de licencia/actividad de los 20 proyectos candidatos.
- [x] Documentar reglas de distribución Buffer/X/YouTube/Instagram/TikTok.
- [x] Verificar CI del último HEAD y revisar todos los cambios antes de marcar la fase cerrada (run post-merge 44968386754, 6/6 jobs verdes; merge SHA `f6a42d01d52a7b6662f1e52a1bc1dde19bf250b5`).

## Fase 1 — Modelo operativo y proyectos
- [x] Añadir modelo versionado de proyecto/campaña común independiente del perfil.
- [ ] Definir esquema versionado para brief, guion, fuentes, medios, derechos, render, QC, aprobación y publicación.
- [ ] Añadir migraciones/versionado de manifests sin romper sesiones anteriores.
- [ ] Añadir estados de pipeline y recuperación tras fallo.
- [x] Añadir auditoría de sesiones incompletas/interrumpidas, con guía de recuperación manual de solo lectura.
- [x] Fortalecer checkpoints de sesión con schema v1, ID estable, timestamps y escritura atómica; rechazar manifiestos corruptos/symlinks y validar compatibilidad de esquema en auditorías.
- [x] Implementar reanudación explícita y conservadora de sesiones `source_ready` sin redescarga, con validación de hash/tamaño, parámetros originales, aislamiento de salida y bloqueo ante outputs parciales.
- [ ] Generalizar la reanudación idempotente a recording, análisis parcial, corte, render y QC; verificar entradas/salidas por etapa y no repetir operaciones externas o costosas.
- [x] Añadir GUI para crear proyectos, elegir perfil y revisar campañas/estado.
- [x] Integrar radar de investigación y generación de guiones draft-only en la GUI con opt-in de red y confirmación previa.
- [x] Registrar drafts y aprobar/rechazar mediante ledger local ligado a SHA-256, desde CLI y GUI.

## Fase 2 — Servicios de capacidad comunes
- [ ] Extraer interfaces de research, scriptwriting, claim-check, transcription, moment detection, subtitles, reframing, translation y render.
- [x] Implementar adaptador LLM intercambiable compatible con Chat Completions (Gemini/OpenAI API/gateways compatibles), con credenciales locales y opt-in explícito de red.
- [x] Generar guiones estructurados draft-only desde fuentes capturadas y claim ledger; toda afirmación listada debe coincidir exactamente con un claim supported en todos los perfiles; News/Education además exigen claims explícitos.
- [x] Separar ChatGPT web de OpenAI API; nunca asumir API incluida en plan ChatGPT.
- [x] Añadir adaptadores de búsqueda Brave/Tavily con resultados normalizados, URL, extracto, fecha disponible, puntuación e instante de recuperación (separados del LLM).
- [x] Añadir lectura limitada de fuentes originales HTML/XHTML/texto y ledger JSONL versionado por campaña, con opt-in de red y defensas SSRF.
- [x] Añadir radar de descubrimiento web por campaña con consultas múltiples, deduplicación, score transparente y guardado local; no representa popularidad ni valida verdad/derechos.
- [x] Añadir ledger append-only de afirmaciones, referencias a evidencias capturadas y evaluación humana supported/contradicted/unsupported/unverified.
- [ ] Añadir corroboración asistida con revisión humana, detección de contradicciones y controles de independencia; el modelo no puede adjudicar verdad.
- [x] Añadir proveedor de imágenes Openverse con búsqueda opt-in, filtro comercial y ledger local; metadatos de derechos siguen sin verificar.
- [x] TTS configurable y gratuito (espeak-ng/Piper offline, edge-tts online con opt-in) con `money-geta narrate`: voz por escena, duraciones y subtítulos sincronizados. Probado en Linux/CI; pendiente en Windows (`docs/NARRATION_TTS.md`).
- [x] `money-geta preview` con gate previo: guion aprobado + cada asset con derechos/integridad vigentes.
- [x] E2E real en CI: guion aprobado → asset con derechos → timeline → voz → preview → QC central → aprobación → `publication-check` → export local.
- [ ] Importar clips propios (gameplay) a la biblioteca con registro de derechos.
- [ ] Subtítulos por frase y ducking de música bajo la voz.
- [x] `render` narra el guion aprobado exacto (hash-bound) vía `--video-script`, sin BGM implícita y con subtítulos explícitos; guion escrito por MPT solo con opt-in y bloqueado en Noticias/Educación.
- [ ] Benchmarks antes de incorporar ClipsAI, FunClip, WhisperX, Silero VAD, MediaPipe, Auto-Editor o MoviePy.

## Fase 3 — Perfiles temáticos
- [ ] Completar Gaming general, manteniendo GTA VI como subperfil.
- [x] Añadir auditoría declarativa de capacidades y gaps de perfiles (no certifica readiness ni E2E).
- [ ] Crear subperfiles Minecraft, Fortnite, Roblox y otros juegos sin duplicar motores.
- [x] Compartir entre perfiles la base de captura de fuentes, claim ledger, borradores de guion y validación de afirmaciones factuales (no equivale a perfiles terminados).
- [ ] Implementar Viral con verificación de tendencias, afirmaciones y derechos específicas del perfil.
- [ ] Implementar Noticias con fuentes primarias, corroboración independiente, timestamps y correcciones.
- [ ] Implementar Educación con referencias, precisión, revisión de ejemplos y bibliografía.
- [ ] Añadir pruebas de aislamiento para demostrar que reglas de GTA VI no afectan otros perfiles.

## Fase 4 — Control de calidad y derechos
- [ ] Validar integridad de audio/video, duración, ratio, resolución, FPS, códec y subtítulos.
- [x] Detectar segmentos de pantalla negra y silencios con FFmpeg (opt-in; observaciones para revisión humana).
- [x] Comprobar ausencia de stream de audio cuando el perfil exige audio (`--require-audio`).
- [x] Detectar muestras de audio recortadas (clipping) mediante FFmpeg `astats`.
- [ ] Evaluar distorsión, silencios no deseados según guion y errores perceptuales de render.
- [ ] Crear revisión editorial/factual específica por perfil.
- [x] Crear ledger hash-bound de revisión humana de derechos/atribución para candidatos Openverse (parcial: no cubre todos los assets ni certifica licencias).
- [ ] Crear ledger de licencias, permisos, atribuciones y procedencia por asset.
- [x] Ligar aprobación humana del artefacto final al SHA-256 exacto; los hallazgos `REVIEW_REQUIRED` exigen reconocimiento humano ligado al evento QC y una nueva aprobación posterior.
- [x] Añadir `publication-check` local que bloquea sin campaign gate, QC técnico, QC central y aprobación exacta del artefacto (todavía no controla un canal externo).
- [ ] Ligar aprobación humana al hash exacto de guion, cada medio y render, y cubrir derechos/procedencia de todos los assets.
- [ ] Bloquear distribución en todos los conectores si falta cualquier evidencia o aprobación.

## Fase 5 — Distribución y analítica
- [ ] Implementar Buffer API GraphQL en modo borrador primero.
- [ ] Listar canales reales de la cuenta y validar capacidades antes de preparar un post.
- [ ] Añadir aprobación explícita para programar; deshabilitar publicación inmediata en primera versión.
- [ ] Implementar formatos y validaciones específicas por canal.
- [ ] Implementar X Research API solo con presupuesto, límite diario, caché y autorización.
- [ ] Evaluar X Publishing directo solo si Buffer no cubre un requisito.
- [ ] Añadir YouTube, Instagram y TikTok a través de canales compatibles con Buffer.
- [ ] Registrar ID, URL, estado y métricas devueltas; no inventar métricas faltantes.

## Fase 6 — End-to-end y release
- [ ] Probar flujo completo con medios propios/autorizados y perfiles distintos.
- [ ] Probar fallo de proveedor, límite de API, credenciales ausentes, archivo corrupto y reanudación.
- [ ] Probar que no se publica ante falta de aprobación y que no se sobrescriben archivos.
- [ ] Verificar instalación Windows, GUI, diagnóstico, render MPT real y conectores con cuentas de prueba.
- [ ] Revisar dependencias, licencias, secretos, permisos y empaquetado.
- [ ] Solo al terminar todas las fases, redactar README raíz completo.
- [ ] Publicación/release solo con aprobación explícita del propietario.

## Gates que no se automatizan
No se autoriza por sí solo: comprar créditos, aceptar términos comerciales, activar X API de pago, usar material sin permiso, publicar/programar, borrar ramas/archivos, fusionar PR o publicar una release. Requieren aprobación explícita.
