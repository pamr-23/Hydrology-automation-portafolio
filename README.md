# Hydrology Automation Portfolio

Watershed delineation and morphometry from a DEM and a typed intake point
(punto de captación), built with Python, pysheds, rasterio and GeoPandas.

Dado un DEM y las coordenadas de un punto de captación, el script delimita la
cuenca aguas arriba, calcula su morfometría y entrega un paquete de datos
(shapefiles + GeoPackage + JSON) listo para usar en QGIS/ArcGIS.

## How to run / Cómo correrlo

```bash
pip install pysheds geopandas rasterio shapely pyproj numpy
python Motor_hydrologico.py <ruta_dem.tif> <x> <y> <epsg> [radio_snap_m] [ref_area,ref_perim,ref_cauce,ref_kc,ref_kf]
```

Example / Ejemplo (MAGNA-SIRGAS, EPSG:3116):

```bash
python Motor_hydrologico.py DEM.tif 953240 987793 EPSG:3116
```

- `x`, `y`: intake-point coordinates in the CRS given by `<epsg>`
  (e.g. `EPSG:3116` or `EPSG:4326`). They are transformed to EPSG:3116.
- `radio_snap_m` (optional, default 150): maximum distance to search for the
  stream channel. The point is snapped to the nearest channel cell
  (contributing area ≥ 0.15 km²) inside that radius, searching in growing
  rings so it does not jump to a larger river downstream.
- Reference values (optional): comma-separated area, perimeter, main-channel
  length, Kc, Kf from a technical sheet; the script prints a validation
  table with % differences.

Thresholds are defined in contributing **area** (km²), not cells — stream
network > 0.3 km² — so results stay comparable across DEM resolutions.
Main-channel length is **measured** as the longest D8 flow path from the
outlet to the divide (no empirical floor); the classic 1.4·A^0.6 estimate
is kept in the JSON only as reference. Perimeter is reported raw and
smoothed (simplification ≈0.75 cell); Kc uses the smoothed perimeter.

The DEM is reprojected to EPSG:3116 (MAGNA-SIRGAS / Colombia Bogota zone) if
needed, depressions are filled, flats resolved, and D8 flow direction and
accumulation are computed with pysheds.

## Outputs / Salidas

A folder `Resultados_<dem>/` next to the DEM containing:

| File | Content |
|---|---|
| `cuenca.shp` (+ .shx/.dbf/.prj) | Watershed polygon |
| `punto_captacion.shp` | Typed intake point |
| `punto_ajustado.shp` | Point snapped to the channel |
| `red_hidrica.shp` | Stream network (contributing area > 0.3 km², clipped to the watershed) |
| `cauce_principal.shp` | Main channel (longest flow path) |
| `cuenca.gpkg` | All layers in one GeoPackage |
| `morfometria.json` | Area, perimeter, main-channel length, elevations, slopes, compactness (Kc) and form factor (Kf), snap distance, accumulation |
| `dem_3116.tif` | DEM reprojected to EPSG:3116 |

## Notes

- If the maximum accumulation near the point is very low, the script warns
  that the point is probably not on a channel: check the coordinates or
  increase the snap radius.
- The console prints the typed point, the snapped point and the snap
  distance, so every delineation is auditable.

*Souls can't be automated. Watershed delineation can.*

## Modos nuevos: solo DEM, varias alternativas, coordenadas y mapa

### Solo DEM (punto de captación opcional)

Sin punto: cuenca completa hasta la salida natural del DEM (celda de
máxima acumulación), red hídrica total del DEM y morfometría.

```bash
python Motor_hydrologico.py DEM.tif --solo-dem
python Motor_hydrologico.py DEM.tif --solo-dem --epsg-salida EPSG:9377
```

Agrega `red_hidrica_total_dem.shp` (red de todo el DEM, aporte > 0,3 km²)
además del paquete normal.

### Varios puntos de captación (alternativas)

Archivo CSV `puntos.csv` (o JSON con la misma estructura):

```csv
nombre,x,y,epsg
P1,953240,987793,EPSG:3116
A1,949825,984755,EPSG:3116
A2a,949992,984470,EPSG:3116
```

```bash
python Motor_hydrologico.py DEM.tif --puntos puntos.csv
# o puntos repetidos en la línea de comandos:
python Motor_hydrologico.py DEM.tif --punto P1,953240,987793,EPSG:3116 --punto A1,949825,984755,EPSG:3116
```

Genera un paquete por alternativa en `Resultados_<dem>/<nombre>/`, una
tabla comparativa `comparativa_alternativas.csv` / `.json` (área,
perímetro, cauce, Kc, Kf, cotas, red) y un `mapa_conjunto.png` con todas
las cuencas.

### Coordenadas: entrada en cualquier EPSG, salida configurable

La entrada puede venir en cualquier sistema: `EPSG:3116` (MAGNA-SIRGAS),
`EPSG:4326` (geográficas, x = longitud, y = latitud), `EPSG:9377`
(origen nacional), `EPSG:32618` (UTM 18N), etc. El análisis interno
siempre trabaja en EPSG:3116 (metros). Los shapes/GeoPackage salen en
EPSG:3116 por defecto, o en el sistema que pidas:

```bash
python Motor_hydrologico.py DEM.tif -74.52307 4.43357 EPSG:4326
python Motor_hydrologico.py DEM.tif 4831072 2048080 EPSG:9377 --epsg-salida EPSG:9377
```

El script avisa si las coordenadas parecen invertidas, en kilómetros o
en un sistema distinto al declarado.

### Mapa automático

Cada corrida genera `mapa.png` en el paquete (y `mapa_conjunto.png` en
modo lote): hillshade del DEM, cuenca(s) semitransparentes, red hídrica
recortada, puntos etiquetados y leyenda con áreas, sin título.
Desactivar con `--sin-mapa`. Requiere `matplotlib`.

## Lanzador interactivo (Windows, doble clic)

Para no escribir comandos: deja juntos `Ejecutar_Delimitacion.bat`,
`lanzador_interactivo.py` y `Motor_hydrologico.py` en la misma carpeta y
haz **doble clic en `Ejecutar_Delimitacion.bat`**. El punto de captación
es **opcional**. Flujo de preguntas:

1. *Arrastra el archivo DEM (.tif) a esta ventana y presiona Enter.*
2. *¿Tiene punto de captación? (s/n)*
   - **n** → modo solo DEM: cuenca completa hasta la salida natural,
     red hídrica total, morfometría y mapa.
   - **s** → pide nombre de la alternativa (Enter = P1), coordenada
     X (Este), coordenada Y (Norte) y EPSG (Enter = EPSG:3116; acepta
     4326, 9377, etc.).
3. *¿Otro punto de captación? (s/n)* — se repite para varias
   alternativas; al final genera paquete por punto, tabla comparativa
   y `mapa_conjunto.png`.

Ningún error de digitación cierra el programa: vuelve a preguntar.
Al terminar muestra la carpeta de resultados y la ruta del mapa.
Requiere Python con `pysheds geopandas rasterio shapely pyproj matplotlib`.
También corre en Linux/macOS: `python lanzador_interactivo.py`.

## App de escritorio para Windows (.exe) — sin instalar nada

La forma más fácil para el usuario final: **no necesita Python ni
librerías**, todo va dentro de la app.

**Descarga:** pestaña **Actions** del repo → última corrida de
«Construir app Windows (.exe)» → artefacto
**DelimitarCuencas-Windows** → descargar el `.zip`, descomprimir y
abrir **`DelimitarCuencas.exe`** dentro de la carpeta.

> ⚠️ La primera vez Windows puede mostrar la advertencia azul de
> SmartScreen («Windows protegió tu PC») porque la app no está firmada.
> Dale **«Más información» → «Ejecutar de todas formas»**. Solo pasa
> la primera vez.

La app pesa aprox. 300–600 MB descomprimida (lleva GDAL/PROJ y las
librerías geoespaciales adentro; es normal en herramientas GIS).
Se entrega como carpeta (onedir) y no como un solo archivo porque
con GDAL/PROJ el archivo único es frágil y tarda en abrir.

En la ventana: elige el DEM con **Examinar…**, deja marcada o
desmarca **«Tiene punto de captación»** (es opcional), agrega los
puntos que necesites (nombre, X, Y, EPSG 3116/4326/9377/32618),
presiona **Delimitar cuenca** y al final abre la carpeta de
resultados o el mapa con un botón. Todo corre en tu computador:
ningún dato sale a internet.
