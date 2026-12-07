# 0001 — Formalizar un monolito modular con capas explícitas

- **Estado:** Aceptada
- **Fecha:** 2026-12-05

## Contexto

VD es una herramienta local de descarga y conversión de medios. Su código
funciona, tiene una suite de pruebas amplia y una disciplina de calidad sólida,
pero la auditoría de arquitectura de 2026-12-05 concluyó que las fronteras entre
capas son implícitas: `vd/web.py` concentra composición, construcción de
comandos y utilidades del sistema; existen ciclos controlados con imports
tardíos; los datos circulan como diccionarios; y la persistencia SQLite está
repartida en varios módulos sin repositorios formales.

La auditoría recomendó no reescribir el proyecto ni adoptar microservicios o
DDD completo. La opción proporcionada al tamaño y al propósito actual es
formalizar un **monolito modular con capas explícitas y puertos/adaptadores
ligeros** —una Hexagonal pragmática— y evolucionar con el patrón strangler.

## Decisión

Adoptar una arquitectura de monolito modular con las siguientes reglas:

1. **Capas explícitas:** interfaces (CLI y web), aplicación (casos de uso),
   dominio (modelos y reglas puras) e infraestructura (SQLite, yt-dlp, ffmpeg,
   Playwright, sitios).
2. **Regla de dependencias:** las capas exteriores pueden depender de las
   interiores; el dominio no importa FastAPI, SQLite, yt-dlp ni Playwright; la
   infraestructura implementa puertos definidos por la aplicación o el dominio.
3. **Sin reescritura big-bang:** los módulos actuales se migran por pasos
   pequeños y verificables, manteniendo la compatibilidad del CLI y la API.
4. **Guardarraíles desde la Fase 0:** documentar las decisiones en ADRs y
   verificar las fronteras con `import-linter` en CI.

En esta fase no se reorganizan carpetas ni se cambia comportamiento funcional.
Solo se establecen la decisión, los contratos de dependencias y la base para
las fases posteriores.

## Consecuencias

**Positivas**

- Las fronteras dejan de depender de convenciones y pasan a comprobarse
  automáticamente.
- Los cambios futuros se pueden hacer por pasos, con menor riesgo de regresión.
- Se preservan las fortalezas actuales: pruebas, CLI, SQLite local y una sola
  implementación de la lógica de descarga/conversión.
- La arquitectura sigue siendo proporcionada: no se introducen microservicios,
  event sourcing ni DDD completo.

**Negativas y riesgos**

- `import-linter` añade una dependencia de desarrollo y una verificación más en
  CI.
- Durante la transición convivirán módulos antiguos y nuevos; hay que evitar
  que la deuda se consolide.
- El contrato de capas debe ajustarse a la realidad actual sin convertirse en
  una lista de excepciones permanentes.
- La extracción de responsabilidades de `web.py`, `history.py`, `converter.py`
  y los adaptadores de sitios requiere tiempo y pruebas de contrato.

**Cumplimiento**

- `lint-imports` se ejecutará en local y en CI.
- Cualquier excepción al contrato deberá documentarse en este ADR o en un ADR
  posterior y tener una fecha de revisión.
- La migración se guiará por las fases descritas en la auditoría de
  arquitectura, manteniendo cada paso desplegable y con la suite en verde.
