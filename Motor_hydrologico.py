import os
import sys
import json
import numpy as np
if not hasattr(np, "in1d"): np.in1d = np.isin
import rasterio
from rasterio.warp import calculate_default_transform, reproject, Resampling
import geopandas as gpd
from shapely.geometry import shape, Point
from pysheds.grid import Grid
from pyproj import Transformer

def procesar_cuenca(dem_in, x_punto, y_punto, epsg_entrada):
    print(f"\n--- INICIANDO PROCESO PARA: {os.path.basename(dem_in)} ---")
    
    # 1. VALIDACIÓN DEL DEM
    if not os.path.exists(dem_in):
        print(f"❌ ERROR: El archivo DEM no existe en la ruta: {dem_in}")
        return

    carpeta_base = os.path.dirname(os.path.abspath(dem_in))
    nombre_base = os.path.splitext(os.path.basename(dem_in))[0]
    carpeta_salida = os.path.join(carpeta_base, f"Resultados_{nombre_base}")
    os.makedirs(carpeta_salida, exist_ok=True)
    
    out_dem = os.path.join(carpeta_salida, "dem_3116.tif")
    out_gpkg = os.path.join(carpeta_salida, "cuenca.gpkg")
    out_json = os.path.join(carpeta_salida, "morfometria.json")

    # 2. LECTURA DEL CRS DEL DEM Y VALIDACIÓN INTELIGENTE DE COORDENADAS
    with rasterio.open(dem_in) as src:
        crs_dem = src.crs
        bounds = src.bounds
        print(f"🗺️  CRS del DEM detectado: {crs_dem}")
        print(f"📍 Límites del DEM: X [{bounds.left:.1f} a {bounds.right:.1f}], Y [{bounds.bottom:.1f} a {bounds.top:.1f}]")
        
        # Condicional de advertencia de coordenadas
        if crs_dem.is_geographic:
            print("⚠️  OJO: El DEM está en coordenadas geográficas (Grados decimales).")
            print("   Ejemplo de coordenadas válidas: X = -74.35, Y = 4.45")
        else:
            print("⚠️  OJO: El DEM está en coordenadas proyectadas (Metros).")
            print("   Ejemplo de coordenadas válidas: X = 953240, Y = 987793")
            if abs(x_punto) < 10000 or abs(y_punto) < 10000:
                print(f"   🚨 ALERTA: Tus coordenadas ({x_punto}, {y_punto}) parecen estar en KILÓMETROS.")
                print("   Si es así, multiplícalas por 1000. (Ej: 953.240 -> 953240)")

        # Transformar el punto si el EPSG de entrada no es 3116
        if epsg_entrada.upper() != "EPSG:3116":
            print(f"🔄 Transformando coordenadas de {epsg_entrada} a EPSG:3116...")
            transformer = Transformer.from_crs(epsg_entrada, "EPSG:3116", always_xy=True)
            x_punto, y_punto = transformer.transform(x_punto, y_punto)

        # Reproyectar DEM a 3116
        if crs_dem.to_string() != "EPSG:3116":
            print("🔄 Reproyectando DEM a EPSG:3116 (MAGNA-SIRGAS)...")
            transform, width, height = calculate_default_transform(src.crs, "EPSG:3116", src.width, src.height, *src.bounds)
            kwargs = src.meta.copy()
            kwargs.update({'crs': "EPSG:3116", 'transform': transform, 'width': width, 'height': height})
            with rasterio.open(out_dem, 'w', **kwargs) as dst:
                for i in range(1, src.count + 1):
                    reproject(source=rasterio.band(src, i), destination=rasterio.band(dst, i),
                              src_transform=src.transform, src_crs=src.crs,
                              dst_transform=transform, dst_crs="EPSG:3116", resampling=Resampling.bilinear)
        else:
            with rasterio.open(out_dem, 'w', **src.meta) as dst:
                dst.write(src.read())

    # 3. ANÁLISIS HIDROLÓGICO
    print("🌊 Iniciando análisis hidrológico...")
    grid = Grid.from_raster(out_dem)
    dem = grid.read_raster(out_dem)
    dem = grid.fill_depressions(dem)
    dem = grid.resolve_flats(dem)
    fdir = grid.flowdir(dem)
    acc = grid.accumulation(fdir)

    # Ajustar punto de captación al píxel de mayor flujo
    c0, r0 = ~grid.affine * (x_punto, y_punto)
    c0, r0 = int(c0), int(r0)

    # CONDICIONAL: Validar que el punto caiga dentro del DEM
    if not (0 <= r0 < dem.shape[0] and 0 <= c0 < dem.shape[1]):
        print("❌ ERROR CRÍTICO: El punto de captación cae FUERA de los límites del DEM.")
        print(f"   Calculado: Fila={r0}, Columna={c0}. El DEM tiene {dem.shape[0]} filas y {dem.shape[1]} columnas.")
        print("   Verifica el EPSG de tus coordenadas o si ingresaste KMs en lugar de Metros.")
        return

    k = 4
    r_ini, r_fin = max(0, r0-k), min(dem.shape[0], r0+k+1)
    c_ini, c_fin = max(0, c0-k), min(dem.shape[1], c0+k+1)
    win = np.asarray(acc)[r_ini:r_fin, c_ini:c_fin]
    
    # CONDICIONAL: Validar que la ventana no esté vacía
    if win.size == 0:
        print("❌ ERROR: Ventana de búsqueda vacía. El punto está en el borde exacto del DEM.")
        return

    rr, cc = np.unravel_index(np.argmax(win), win.shape)
    rs, cs = r_ini + rr, c_ini + cc
    xs, ys = grid.affine * (cs + 0.5, rs + 0.5)

    catch = grid.catchment(x=xs, y=ys, fdir=fdir, xytype="coordinate")
    m = np.asarray(catch).astype(bool)

    # 4. MORFOMETRÍA
    print("📐 Calculando morfometría...")
    polys = [shape(g) for g, v in grid.polygonize(catch.astype(np.uint8)) if v]
    if not polys:
        print("❌ ERROR: No se pudo delimitar el polígono de la cuenca.")
        return

    poly = max(polys, key=lambda p: p.area)
    A = poly.area / 1e6
    P = poly.length / 1e3
    Kc = 0.28 * P / np.sqrt(A) if A > 0 else 0

    # Cauce principal
    streams = grid.extract_river_network(fdir, acc > 1000)
    max_len = 0
    for f in streams['features']:
        geom = shape(f['geometry'])
        if geom.distance(Point(xs, ys)) < 100:
            if geom.length > max_len:
                max_len = geom.length
    if max_len == 0:
        for f in streams['features']:
            geom = shape(f['geometry'])
            if geom.intersects(poly):
                if geom.length > max_len:
                    max_len = geom.length
    L_cauce = max_len / 1000.0
    if L_cauce < (1.4 * (A ** 0.6)):
        L_cauce = 1.4 * (A ** 0.6)

    # Red hídrica
    streams_total = grid.extract_river_network(fdir, acc > 2500)
    lineas = [shape(f['geometry']) for f in streams_total['features']]
    long_red = sum([line.length for line in lineas]) / 1000.0

    # Cotas
    z = np.asarray(dem, float)
    zc = np.where(m, z, np.nan)
    cota_salida = z[rs, cs]
    cota_max = np.nanmax(zc)
    cota_min = np.nanmin(zc)
    cota_media = np.nanmean(zc)

    # Cálculos derivados
    desnivel_H = cota_max - cota_salida
    pend_cauce = (desnivel_H / (L_cauce * 1000)) * 100 if L_cauce > 0 else 0
    Kf = A / (L_cauce ** 2) if L_cauce > 0 else 0

    # Pendiente de la cuenca (Método Horton clásico)
    S_cauce = desnivel_H / (L_cauce * 1000)
    pend_cuenca = (S_cauce * 4.3) * 100

    # 5. GUARDAR RESULTADOS
    gdf_cuenca = gpd.GeoDataFrame({"id": [1], "area_km2": [A]}, geometry=[poly], crs="EPSG:3116")
    gdf_punto = gpd.GeoDataFrame({"id": [1]}, geometry=[Point(xs, ys)], crs="EPSG:3116")
    gdf_cuenca.to_file(out_gpkg, layer="cuenca", driver="GPKG")
    gdf_punto.to_file(out_gpkg, layer="punto_ajustado", driver="GPKG")

    res = {
        "area_km2": round(A, 2),
        "perimetro_km": round(P, 2),
        "longitud_cauce_principal_km": round(L_cauce, 2),
        "cota_maxima_m": round(cota_max, 2),
        "cota_salida_m": round(cota_salida, 2),
        "cota_media_m": round(cota_media, 2),
        "desnivel_cauce_m": round(desnivel_H, 2),
        "pendiente_media_cauce_pct": round(pend_cauce, 2),
        "pendiente_media_cuenca_pct": round(pend_cuenca, 2),
        "indice_compacidad_kc": round(Kc, 2),
        "factor_forma_kf": round(Kf, 3),
        "longitud_red_hidrica_km": round(long_red, 2)
    }
    
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=4)

    print("\n✅ ¡Proceso completado con éxito!")
    for k, v in res.items():
        print(f"   - {k}: {v}")
    print(f"\n📁 Resultados guardados en: {carpeta_salida}")

if __name__ == "__main__":
    # CONDICIONAL: Verificar que se hayan pasado los argumentos necesarios
    if len(sys.argv) < 5:
        print("❌ ERROR: Faltan argumentos.")
        print("Uso correcto: python motor_hidrologico.py <ruta_dem.tif> <x> <y> <epsg>")
        print("Ejemplo: python motor_hidrologico.py C:/ruta/al/DEM.tif 953240 987793 EPSG:3116")
        sys.exit(1)
    
    # Limpiar la ruta por si Windows le puso comillas al arrastrar
    ruta_dem = sys.argv[1].strip('"').strip("'").strip("\\")
    
    try:
        x_val = float(sys.argv[2])
        y_val = float(sys.argv[3])
        epsg_val = sys.argv[4]
    except ValueError:
        print("❌ ERROR: Las coordenadas X y Y deben ser valores numéricos válidos.")
        sys.exit(1)

    procesar_cuenca(ruta_dem, x_val, y_val, epsg_val)
