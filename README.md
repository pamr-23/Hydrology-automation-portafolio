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
