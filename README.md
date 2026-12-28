# Catálogo de Raps para Tic-Tac-Toe (Auto-actualizable)

Script en Python que usa la **YouTube Data API v3** y **GitHub Actions** para revisar todos los días los 25 canales de Rapperland, BDS, LNS y Sin grupo, descartar directos/shorts/no-raps y clasificar cada canción con etiquetas listas para un juego de Tic-Tac-Toe.

## Estructura del proyecto

- `update_raps.py` — Script principal (resolución de canales, filtros, clasificación y exportación).
- `channels.json` — Lista de los 25 canales organizados por grupo.
- `manual_overrides.json` — Lista opcional para excluir videos puntuales (`exclude_ids`), forzar inclusión (`include_ids`) o corregir etiquetas (`tag_overrides`).
- `.github/workflows/update_raps.yml` — Automatización diaria con GitHub Actions (09:00 UTC / 04:00 AM Colombia).
- `data/` — Se genera automáticamente al ejecutar el script:
  - `raps.json` (base de datos estructurada para tu app o web)
  - `raps_catalogo.md` (vista legible en Markdown)
  - `descartados.json` (registro de videos filtrados con el motivo)
  - `state.json` (caché de IDs de canal y playlist de subidas)

## Cómo configurarlo en GitHub

1. Crea una API key de **YouTube Data API v3** en [Google Cloud Console](https://console.cloud.google.com/).
2. Sube estos archivos a un repositorio de GitHub.
3. Ve a **Settings → Secrets and variables → Actions → New repository secret**.
4. Crea el secreto llamado `YOUTUBE_API_KEY` con tu clave.
5. Para la primera carga completa de todo el historial, ve a **Actions → Actualizar catálogo de raps (YouTube) → Run workflow** y marca `full_scan = true`.
   - Después, el workflow se ejecutará solo todos los días en modo incremental (gasta muy poca cuota porque consulta solo los últimos videos y usa `state.json`).

## Uso local (opcional)

```bash
pip install -r requirements.txt
export YOUTUBE_API_KEY="TU_API_KEY"
python update_raps.py --full
```

Para pruebas rápidas sin consumir mucha cuota:

```bash
python update_raps.py --max-per-channel 15
```

## Cómo ajustar un video manualmente

Si un video no debería entrar (por ejemplo, `"ADIÓS Y MUCHAS GRACIAS ❤️"` si se colara) o quieres cambiar sus etiquetas, agrégalo a `manual_overrides.json` usando su ID de YouTube (la parte después de `v=`):

```json
{
  "exclude_ids": ["ID_DEL_VIDEO"],
  "include_ids": [],
  "tag_overrides": {
    "OTRO_ID": ["anime", "bluelock", "mas de 5 minutos", "2026"]
  }
}
```
