# bscode-trend-radar — Diseño

Fecha: 2026-11-23 · Dueño: Edgar (`benedetto597`) · Estado: **aprobado por Edgar (2026-11-24)**
Diseño padre: `Documents\Emprendimiento\BSCode\docs\superpowers\specs\2026-11-23-bscode-relaunch-design.md` (secciones 2, 4, 5, 7).

## 1. Intención
Radar de tendencias propio, gratuito y conforme a los términos de cada plataforma, que **sustituye a vidIQ** (plan gratis) y produce cada semana ideas puntuadas para las 4 líneas de BSCode (educación, lyrics, productos, repos) en español e inglés. Tiene dos usos:
1. **Alimentar a la fábrica `bscode-studio`** mediante la tabla `ideas` del contrato SQLite (sección 7 del diseño padre).
2. **Pieza central del portafolio de Data Engineering** de Edgar: ingesta multi-fuente, arquitectura medallion, modelos SQL con tests, CI y documentación de nivel profesional.

## 2. Objetivos, no-objetivos y anti-objetivos
**Objetivos**
- Ingesta automática de YouTube y GitHub (fase 1), TikTok e Instagram vía vidIQ (fase 2) y APIs propias de Meta/TikTok cuando haya acceso (fases 3–5).
- Ideas puntuadas (0–100) con evidencia (URLs y métricas) escritas en `ideas`.
- Lote semanal de vidIQ medido, en caché y con un tope duro de créditos.
- Reporte semanal local con las 10 mejores ideas por línea.
- `docs/sources.md`: qué permite cada plataforma, límites y términos de uso (ToS).
- CI gratuita (GitHub Actions) y README en inglés con un diagrama del pipeline.

**No-objetivos**
- Publicar contenido, escribir guiones o títulos finales (eso lo hace la fábrica).
- Un dashboard web o un servidor siempre encendido.
- Analítica histórica de videos ajenos de YouTube más allá de 30 días (lo prohíbe la política, ver §4).

**Anti-objetivos** (fracaso aunque "funcione")
- Pasarse de los 150 créditos/mes de vidIQ o agotar la cuota de YouTube.
- Cualquier scraping o automatización fuera de las APIs oficiales.
- Tokens o datos personales en el código, los logs, los commits o los fixtures.
- Inundar `ideas` de ruido: como máximo 10 ideas nuevas por línea e idioma a la semana.

## 3. Restricciones
Las del diseño padre §4: solo herramientas gratuitas, `.env` + `.env.example` y GitHub Secrets, MIT, Windows 11 en un i5 sin GPU, términos de uso de cada plataforma. No se toca `bscode-studio`. Los cambios al contrato se proponen a Edgar y se reflejan en §7 del diseño padre.

## 4. Fuentes por plataforma (resumen; el detalle con enlaces va en `docs/sources.md`)
| Plataforma | Vía permitida | Qué da | Límites / ToS clave | Fase |
|---|---|---|---|---|
| YouTube (público) | Data API v3 con API key | `videos.list chart=mostPopular` por región y categoría; `search.list` por semilla; `videos.list` y `channels.list` para estadísticas y suscriptores | 10.000 unidades/día; `search.list` cuesta 100 y el resto 1. **Las estadísticas públicas no se guardan más de 30 días.** Las métricas derivadas formalmente requieren la enmienda analítica (riesgo aceptado, ver §8) | 1 |
| YouTube (propio) | Analytics API con OAuth | Rendimiento del canal BSCode | Se puede guardar más de 30 días si se verifica la autorización cada 30 días | 5 |
| YouTube sugerencias | — | — | `suggestqueries` no es una API oficial: **excluida** | — |
| GitHub | REST Search API con token de solo lectura | Repos nuevos por tema y estrellas; fotos diarias de estrellas → velocidad | Trending no tiene API (no se scrapea). Límite de búsqueda autenticada: verificar en la documentación al construir | 1 |
| TikTok | vidIQ (`vidiq_instagram_tiktok_outlier_search`, `vidiq_tiktok_trending_sound_search`) | Outliers y sonidos en tendencia | La Research API excluye el uso comercial; Creative Center no tiene API y los ToS prohíben el scraping | 2 |
| TikTok (propio) | Display API (`video.list`, `user.info.stats`) | Rendimiento de la futura cuenta BSCode | Requiere una app de TikTok for Developers y la cuenta BSCode | 5 |
| Instagram | vidIQ (outliers de Reels) → Graph API Hashtag Search | Top/recent media por hashtag | 30 hashtags únicos por 7 días móviles; requiere App Review (Instagram Public Content Access + `instagram_basic`) y una cuenta Business/Creator | 2 → 3 |
| Facebook | Graph API Page Insights (página BSCode) | Solo rendimiento propio (no tendencias) | `page_views*` está deprecado (nov-2025); en jun-2026 se pasa a Media Views/Viewers | 4 |
| Google Trends | API oficial en alfa (solicitar acceso) | — | `pytrends` es scraping: **excluido**. Mientras tanto: CSV descargado a mano a `manual/` | — |
| Manual | Carpeta `manual/` con CSV | Notas de Creative Center o Trends que Edgar baje a mano | Uso humano, permitido | 2 |

## 5. Enfoques considerados (elegido: B)
- **A. Solo Python + SQLite.** Lo más simple, pero poco valor de portafolio y la lógica queda escondida en pandas.
- **B. Medallion ligero (elegido por Edgar).** Bronze en JSON → DuckDB con modelos dbt (silver/gold) → exportación a la tabla `ideas` en SQLite. Es lo que mejor sirve a "ideas útiles + portafolio de Data Engineering" sin cargar la laptop.
- **C. B + Dagster.** Lo más vistoso, pero pesado para el i5, con un daemon permanente y excesivo para 1 ingesta diaria y 1 semanal.

## 6. Arquitectura
```
fuentes ──► conectores Python ──► bronze (JSON crudo, particionado source/fecha)
                                     │
                                     ▼
                         DuckDB warehouse (dbt-duckdb)
                 staging (1 modelo por fuente) → silver (items normalizados,
                 topics) → gold (features, idea_scores)
                                     │
                     ┌───────────────┴───────────────┐
                     ▼                               ▼
          SQLite bscode.db: tabla `ideas`    reporte semanal MD + HTML
          (contrato con bscode-studio)
```
- **Rutas.** `BSCODE_DATA_DIR` (por defecto `C:\Users\bened\Documents\Repositorios\bscode-data`) contiene `bscode.db`. Los datos propios del radar van en `RADAR_DATA_DIR` (por defecto `%BSCODE_DATA_DIR%\radar`): `bronze/`, `warehouse.duckdb`, `ledgers/`, `reports/` y `manual/`. Nada de datos dentro del repo.
- **CLI** (`radar`, Typer): `ingest [--source]`, `transform` (dbt build), `score`, `export-ideas`, `report`, `purge`, `run` (todo en orden), `vidiq plan` y `vidiq ingest`, `quota`.
- **Conectores.** Cada uno es una función pura de *respuesta de la API → registros bronze*, con un cliente HTTP inyectable. Escriben sobre bronze de forma idempotente (la clave es fuente + endpoint + parámetros + fecha).
- **Modelo silver común** (`items`): `source, platform, item_id, url, title, language, published_at, observed_at, views, likes, comments, followers_of_owner, stars, star_delta_1d, keywords[], raw_ref`.
- **Topics** *(decisión del builder)*. Se **descubren en los datos**: tags de YouTube, n-gramas de títulos (1–3), hashtags, topics y nombres de repos de GitHub, keywords de vidIQ. Se normalizan (minúsculas, sin acentos, stopwords ES/EN, singular simple) → `topic_key`. Después se **filtran y asignan** a una línea con la taxonomía `config/lines.yaml` (keywords por línea e idioma); un topic que no encaja en ninguna línea se descarta. Un topic presente en 2 o más plataformas se marca `multi`.
- **Idioma** *(aprobado por Edgar)*. `language` = idioma del público donde nació la señal: títulos/regiones ES → `es`, EN → `en`. GitHub cuenta como `en`. Un topic fuerte en ambos idiomas genera dos ideas.
- **Concurrencia con la fábrica.** `bscode.db` se abre con `journal_mode=WAL` y `busy_timeout=5000`. La fábrica solo hace `SELECT` y actualiza `status` (new→selected→used, o vuelve a new si rechaza el borrador).

### 6.1 Scoring (en gold; pesos en `config/scoring.yaml`)
`score = 100 · Σ wᵢ · fᵢ`, con cada fᵢ ∈ [0,1] como percentil dentro de su fuente y semana:
- **velocidad**: vistas por hora (YouTube, vidIQ) o estrellas por día (GitHub);
- **outlier**: vistas ÷ suscriptores o seguidores del dueño (escala logarítmica); en vidIQ se usa su breakout/outlier score;
- **encaje**: grado de coincidencia con la taxonomía de la línea;
- **competencia** (inversa): número de videos recientes con muchas vistas sobre el topic; si hay `competition` de vidIQ, se usa ese;
- **frescura**: decae con la edad del item;
- **bonus multi-plataforma**.

Pesos iniciales (mi propuesta): velocidad 0,30 · outlier 0,25 · encaje 0,20 · competencia 0,15 · frescura 0,10, más un bonus de +5 para `multi` (con tope de 100). Cada idea guarda en `evidence` el desglose del score.

Agregación *(decisión del builder)*: velocidad, outlier y frescura se calculan **por item** y el topic toma la **media de sus 3 mejores items**. Encaje y competencia se calculan **por topic**.

### 6.2 Escritura en `ideas` (contrato sin cambios)
- `id` = `uuid5(NS, content_line|language|topic_key|iso_week)` → reejecutar no duplica.
- Upsert: si la fila existe y `status='new'`, se actualizan `score`, `evidence`, `keywords` y `title_hint`. Si `status` es `selected`, `used` o `discarded`, **no se toca**.
- `title_hint`: plantilla determinista por línea e idioma a partir del topic (p. ej. "¿Cómo funciona {topic}? explicado en 60 s"); el título final lo escribe la fábrica.
- Tope: las 10 mejores por línea × idioma × semana. **`ideas` se escribe solo una vez por semana** (lote del domingo); la corrida diaria ingiere y transforma pero no exporta.
- Supresión: un `topic_key` con `status` `selected`, `used` o `discarded` en las últimas 8 semanas no se vuelve a proponer.
- DDL: el radar crea `bscode.db` y `ideas` si no existen (`CREATE TABLE IF NOT EXISTS`) con **exactamente** las columnas de §7 del diseño padre, y `created_at` se conserva en el upsert.
- `evidence` *(aprobado por Edgar; detalle del contrato reflejado en §7 del diseño padre)*: JSON array de objetos tipados: `{"type":"url","platform","url"}`, `{"type":"metric","platform","name","value","observed_at"}`, `{"type":"score","components":{...}}`.

### 6.3 Retención (cumplimiento de YouTube)
`radar purge` corre en cada `run`. Hace tres cosas:
- borra el bronze y las filas silver/gold de **YouTube público** con más de 30 días;
- en `ideas` con más de 30 días, elimina de `evidence` los elementos `metric` de YouTube y deja las URLs y el `score`;
- la ingesta de vidIQ con datos de videos de YouTube (`outliers`, `trending_videos`, `youtube_search`) recibe el mismo trato.

Se conservan:
- los volúmenes y la competencia de `keyword_research`, que son estimaciones propias de vidIQ;
- el `score`, que es un número interno;
- GitHub, el manual y los datos propios autorizados.

Los reportes semanales de más de 30 días se borran; las ideas quedan en SQLite.

### 6.4 Presupuesto de YouTube
Un ledger local de unidades por día (zona horaria del Pacífico), con tope configurable (por defecto 5.000/día, la mitad de la cuota). Con ese tope cabe lo siguiente:
- `mostPopular` en 5 regiones (MX, CO, AR, ES, US) × categorías 27/28/10, unas 15 u;
- ~30 `search.list` por semilla (rotando semillas a diario), 3.000 u;
- estadísticas y canales en lotes de 50 IDs.

Si se alcanza el tope, el conector se detiene y lo registra.

## 7. Estrategia vidIQ sin pagar
- **Hecho verificado (2026-11-23):** 150 créditos renovables, 0 usados, se renuevan el 14 de cada mes (`renewableResetsAt` 2026-12-14). Las herramientas usadas cuestan 5 créditos por llamada; `vidiq_balance`, `vidiq_credit_usage_list` y `vidiq_trend_categories` cuestan 0.
- **Interpretación** (el encargo decía "≤ 130 por semana", imposible con 150 al mes): **tope de 130 créditos por ciclo mensual**, con 20 de reserva para uso manual. La meta semanal es de 30 créditos (6 llamadas). El tope duro lo calcula el ledger.
- **vidIQ solo existe como MCP**, así que el lote es una **tarea programada local de Claude Code** en la app de escritorio (gratis con la tarifa fija). Es local, y no una rutina en la nube, porque necesita leer y escribir en `RADAR_DATA_DIR`. Tiene activado "ejecutar si se perdió" y el acceso del conector desde una corrida programada se valida con una ejecución real en la fase 2. Pasos:
  1. `radar vidiq plan` genera `vidiq_plan.json`: las llamadas de la semana, deduplicadas contra la caché y recortadas al presupuesto restante.
  2. La tarea llama a `vidiq_balance` (costo 0), ejecuta **exactamente** las llamadas del plan, guarda cada respuesta cruda en `bronze/vidiq/<fecha>/<hash>.json` y registra en el ledger el saldo antes y después.
  3. `radar vidiq ingest` y `radar run` procesan lo recibido.
- **Caché.** La clave es `sha256(tool + args canónicos)`. Una consulta idéntica no se repite dentro de su TTL: 7 días para herramientas de tendencia y outliers, 90 días para `keyword_research` de una semilla. Las semillas rotan para no repetir argumentos.
- **Mezcla semanal propuesta (6 llamadas):**
  - 2× `instagram_tiktok_outlier_search` (1 ES y 1 EN; la línea rota cada semana);
  - 1× `tiktok_trending_sound_search` (línea lyrics);
  - 1× `keyword_research mode=rising` (nicho rotativo);
  - 1× `outliers` (Shorts de educación o repos);
  - 1× rotativa.
- **Medición.** `radar quota` muestra los créditos consumidos en el ciclo según el ledger y `vidiq_credit_usage_list`; el reporte semanal lo incluye.

## 8. Riesgos y decisiones
- **Métricas derivadas de YouTube.** El score es de uso interno y privado (no se publica ni se expone a terceros). La política exige formalmente la enmienda analítica para métricas derivadas; se acepta el riesgo para uso personal. Si algún día se publica un dashboard, primero hay que solicitarla.
- **App Review de Meta.** Edgar está dispuesto a hacerlo. Hasta que se apruebe, Instagram entra solo vía vidIQ.
- **Cuentas a crear (acción de Edgar, gratis):** Instagram **BSCode** tipo Creator vinculado a la página de Facebook BSCode, y TikTok **BSCode**.
- **vidIQ puede cambiar costos o límites del plan gratis.** El plan de llamadas lee el costo de cada herramienta del ledger y aborta si el saldo real no cuadra.
- **dbt-core en Python 3.13:** verificar la compatibilidad al construir. Si no es compatible, se usa un entorno con Python 3.12.

## 9. Fases y criterio de éxito
1. **Fase 1:** esqueleto, YouTube y GitHub, dbt, scoring, `ideas`, reporte, purga, CI y README → ideas reales en `ideas`.
2. **Fase 2:** lote vidIQ (TikTok e Instagram) más la carpeta `manual/` → se cumple el criterio "YouTube + GitHub + Meta o TikTok".
3. **Fase 3:** Instagram Graph Hashtag Search (tras el App Review; ledger de 30 hashtags/7 días con un tope propio de 25).
4. **Fase 4:** Facebook Page Insights (rendimiento propio como señal de retroalimentación).
5. **Fase 5:** TikTok Display API y YouTube Analytics de la cuenta propia.

**Éxito:**
- `ideas` recibe ideas con evidencia de YouTube, GitHub y TikTok o Instagram;
- `docs/sources.md` completo;
- consumo de vidIQ medido y ≤ 150 al mes (objetivo ≤ 130);
- CI en verde;
- README en inglés con diagrama Mermaid.

## 10. Programación
- **Diaria (Programador de tareas de Windows):** `radar run` a las 08:00 con "ejecutar lo antes posible si se perdió". Ingiere YouTube y GitHub, transforma, puntúa y purga; no escribe en `ideas`.
- **Semanal (tarea programada de Claude Code, domingo):** `vidiq plan` → llamadas MCP → `vidiq ingest` → `radar run` → `radar report`. El reporte queda en `reports/YYYY-Www.md` y `.html`.
- **Scripts de instalación de las tareas** (`scripts/schedule/*.ps1`), con instrucciones para desinstalarlas.

## 11. Calidad
- **pytest** con respuestas grabadas como fixtures (sin red en CI, sin datos personales). Cubre los conectores, el ledger y la caché de vidIQ, el upsert de `ideas` y la purga.
- **Tests de dbt** (`unique`, `not_null`, `accepted_values` para platform, line y language) sobre los fixtures, más un test de contrato que valida el esquema de `ideas` contra §7 del diseño padre.
- **Ruff** para lint y formato. CI en GitHub Actions: lint, pytest y `dbt build` sobre los fixtures.

## 12. Lo que queda al builder
Estructura exacta de módulos, librerías HTTP y de plantillas, uso de uv o pip, contenido inicial de `config/lines.yaml` y `config/seeds.yaml` (propuesta inicial que Edgar revisa), diseño visual del reporte HTML y nombres de los modelos dbt.
