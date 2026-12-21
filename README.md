# Hydrology Automation Portfolio

Watershed delineation and morphometry from a DEM and a typed intake point
(punto de captación), built with Python, pysheds, rasterio and GeoPandas.

Dado un DEM y las coordenadas de un punto de captación, el script delimita la
cuenca aguas arriba, calcula su morfometría y entrega un paquete de datos
(shapefiles + GeoPackage + JSON) listo para usar en QGIS/ArcGIS.

## How to run / Cómo correrlo

```bash
pip install pysheds geopandas rasterio shapely pyproj numpy
python Motor_hydrologico.py <ruta_dem.tif> <x> <y> <epsg> [radio_snap_m]
```

Example / Ejemplo (MAGNA-SIRGAS, EPSG:3116):

```bash
python Motor_hydrologico.py DEM.tif 953240 987793 EPSG:3116
```

- `x`, `y`: intake-point coordinates in the CRS given by `<epsg>`
  (e.g. `EPSG:3116` or `EPSG:4326`). They are transformed to EPSG:3116.
- `radio_snap_m` (optional, default 150): maximum distance to search for the
  stream channel. The point is snapped to the nearest channel cell
  (flow accumulation ≥ 1000 cells) inside that radius, searching in growing
  rings so it does not jump to a larger river downstream.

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
| `red_hidrica.shp` | Stream network |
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
