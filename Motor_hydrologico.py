import os
import sys
import json
import numpy as np
if not hasattr(np, "in1d"): np.in1d = np.isin
import rasterio
from rasterio.warp import calculate_default_transform, reproject, Resampling
import geopandas as gpd
from shapely.geometry import shape, Point, LineString
from shapely.ops import unary_union
from pysheds.grid import Grid
from pyproj import Transformer

# Umbrales en ÁREA (km²), no en celdas: así el resultado no cambia cuando
# se cambia de DEM (un umbral en celdas significa áreas distintas a 5 m,
# 12,5 m o 30 m). La ficha técnica de referencia dibuja cauces con área
# de aporte > 0,3 km².
UMBRAL_RED_KM2 = 0.3      # red hídrica
UMBRAL_CAUCE_KM2 = 0.15   # celda considerada cauce para el ajuste (snap)

# Códigos D8 de pysheds y desplazamiento (fila, columna) de cada dirección
D8 = {64: (-1, 0), 128: (-1, 1), 1: (0, 1), 2: (1, 1),
      4: (1, 0), 8: (1, -1), 16: (0, -1), 32: (-1, -1)}

def camino_flujo_mas_largo(fdir, acc, mascara_cuenca, res_x, res_y):
    """Longitud real del cauce principal: camino de flujo más largo desde
    la salida hasta la divisoria, siguiendo las direcciones D8 dentro de
    la cuenca, con distancias reales (ortogonal y diagonal).

    Se procesan las celdas de la cuenca en orden creciente de acumulación
    (aguas arriba primero): la distancia aguas arriba de cada celda es el
    máximo sobre sus vecinas que drenan hacia ella, más el paso.
    Devuelve (longitud_m, (fila, columna) de la cabecera, distancias).
    """
    fdir = np.asarray(fdir)
    acc = np.asarray(acc, dtype=float)
    filas, cols = np.nonzero(mascara_cuenca)
    orden = np.argsort(acc[filas, cols], kind="stable")
    dist = np.zeros(fdir.shape, dtype=float)
    paso_ort_x, paso_ort_y = res_x, res_y
    paso_diag = float(np.hypot(res_x, res_y))
    # Para cada vecina: desplazamiento desde la celda y código D8 que
    # debe tener la vecina para drenar hacia la celda.
    vecinas = [(-1, 0, 4, paso_ort_y), (-1, 1, 8, paso_diag),
               (0, 1, 16, paso_ort_x), (1, 1, 32, paso_diag),
               (1, 0, 64, paso_ort_y), (1, -1, 128, paso_diag),
               (0, -1, 1, paso_ort_x), (-1, -1, 2, paso_diag)]
    n_filas, n_cols = fdir.shape
    for idx in orden:
        r, c = int(filas[idx]), int(cols[idx])
        mejor = 0.0
        for dr, dc, codigo, paso in vecinas:
            nr, nc = r + dr, c + dc
            if 0 <= nr < n_filas and 0 <= nc < n_cols \
                    and mascara_cuenca[nr, nc] and fdir[nr, nc] == codigo:
                cand = dist[nr, nc] + paso
                if cand > mejor:
                    mejor = cand
        dist[r, c] = mejor
    # La distancia acumulada es máxima en la SALIDA: esa es la longitud
    # del cauce principal. La cabecera se encuentra remontando desde la
    # salida, eligiendo siempre la vecina aguas arriba de mayor distancia.
    i_max = int(np.argmax(dist[filas, cols]))
    salida = (int(filas[i_max]), int(cols[i_max]))
    longitud = float(dist[salida])
    r, c = salida
    while dist[r, c] > 0:
        mejor_vecina, mejor_dist = None, -1.0
        for dr, dc, codigo, paso in vecinas:
            nr, nc = r + dr, c + dc
            if 0 <= nr < n_filas and 0 <= nc < n_cols \
                    and mascara_cuenca[nr, nc] and fdir[nr, nc] == codigo \
                    and dist[nr, nc] > mejor_dist:
                mejor_vecina, mejor_dist = (nr, nc), float(dist[nr, nc])
        if mejor_vecina is None:
            break
        r, c = mejor_vecina
    cabecera = (r, c)
    return longitud, cabecera, dist

def trazar_cauce(fdir, cabecera, salida, affine):
    """Línea del cauce principal siguiendo D8 desde la cabecera a la salida."""
    fdir = np.asarray(fdir)
    puntos = []
    r, c = cabecera
    for _ in range(fdir.size):
        puntos.append(affine * (c + 0.5, r + 0.5))
        if (r, c) == salida:
            break
        paso = D8.get(int(fdir[r, c]))
        if paso is None:
            break
        r, c = r + paso[0], c + paso[1]
        if not (0 <= r < fdir.shape[0] and 0 <= c < fdir.shape[1]):
            break
    return LineString(puntos) if len(puntos) > 1 else None

def comparar_referencia(res, referencia):
    """Tabla de validación contra valores de referencia (ficha técnica).
    referencia: dict con area_km2, perimetro_km, longitud_cauce_principal_km,
    indice_compacidad_kc, factor_forma_kf (los que se tengan)."""
    print("\n📏 VALIDACIÓN CONTRA REFERENCIA")
    print(f"   {'Variable':<28}{'Calculado':>12}{'Referencia':>12}{'Dif. %':>9}")
    for clave, ref in referencia.items():
        if clave in res and ref:
            dif = 100.0 * (res[clave] - ref) / ref
            print(f"   {clave:<28}{res[clave]:>12.3f}{ref:>12.3f}{dif:>+8.1f}%")


def procesar_cuenca(dem_in, x_punto, y_punto, epsg_entrada, radio_snap_m=150, referencia=None):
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
    # Nodata: las celdas nodata (p. ej. 0 fuera del área del DEM) no son terreno;
    # si se dejan, el relleno las trata como valles y contaminan la acumulación.
    if dem.nodata is not None:
        arr = np.asarray(dem, dtype=float)
        n_nodata = int(np.sum(arr == dem.nodata))
        if n_nodata:
            print(f"🧹 Celdas nodata ({dem.nodata}): {n_nodata} ({100*n_nodata/arr.size:.0f}% del DEM). Se excluyen del análisis.")
            # pysheds ya respeta el nodata del raster; solo se avisa, no se
            # convierte a float/NaN porque eso rompe fill_depressions.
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

    res_x = abs(grid.affine.a)
    res_y = abs(grid.affine.e)
    area_celda_km2 = res_x * res_y / 1e6
    umbral_cauce_celdas = UMBRAL_CAUCE_KM2 / area_celda_km2
    umbral_red_celdas = UMBRAL_RED_KM2 / area_celda_km2
    print(f"📐 Resolución DEM: {res_x:.1f} x {res_y:.1f} m; umbral cauce "
          f"{UMBRAL_CAUCE_KM2} km² = {umbral_cauce_celdas:.0f} celdas; "
          f"umbral red {UMBRAL_RED_KM2} km² = {umbral_red_celdas:.0f} celdas")
    # Búsqueda por anillos crecientes: se usa el radio más pequeño que ya
    # encuentra un cauce (área de aporte >= UMBRAL_CAUCE_KM2), para no
    # saltar aguas abajo a un río mayor. radio_snap_m es el máximo permitido.
    acc_arr = np.asarray(acc)
    k_max = max(1, int(round(radio_snap_m / res_x)))
    k = k_max
    for radio in [25, 50, 75, 100, 125, 150, 200, 250, 300, 400, 500]:
        if radio > radio_snap_m:
            break
        kk = max(1, int(round(radio / res_x)))
        if acc_arr[max(0, r0-kk):r0+kk+1, max(0, c0-kk):c0+kk+1].max() >= umbral_cauce_celdas:
            k = kk
            break
    print(f"🧲 Buscando el cauce en un radio de {k*res_x:.0f} m (máximo permitido: {radio_snap_m} m)...")
    r_ini, r_fin = max(0, r0-k), min(dem.shape[0], r0+k+1)
    c_ini, c_fin = max(0, c0-k), min(dem.shape[1], c0+k+1)
    win = acc_arr[r_ini:r_fin, c_ini:c_fin]
    
    # CONDICIONAL: Validar que la ventana no esté vacía
    if win.size == 0:
        print("❌ ERROR: Ventana de búsqueda vacía. El punto está en el borde exacto del DEM.")
        return

    # Dentro del anillo, la celda de cauce (área de aporte >= umbral) MÁS
    # CERCANA al punto digitado, no la de mayor acumulación: así no se salta
    # a un río mayor aguas abajo. Si ninguna alcanza el umbral, se usa la
    # de mayor acumulación.
    cand = np.argwhere(win >= umbral_cauce_celdas)
    if len(cand):
        dists = np.hypot((cand[:, 0] + r_ini - r0) * res_x, (cand[:, 1] + c_ini - c0) * res_x)
        rr, cc = cand[int(np.argmin(dists))]
    else:
        rr, cc = np.unravel_index(np.argmax(win), win.shape)
    rs, cs = r_ini + rr, c_ini + cc
    xs, ys = grid.affine * (cs + 0.5, rs + 0.5)
    acc_punto = float(np.asarray(acc)[r0, c0])
    acc_ajustado = float(np.asarray(acc)[rs, cs])
    dist_snap = float(np.hypot(xs - x_punto, ys - y_punto))
    print(f"📍 Punto digitado: ({x_punto:.0f}, {y_punto:.0f}) acumulación={acc_punto:.0f} celdas")
    print(f"📍 Punto ajustado al cauce: ({xs:.0f}, {ys:.0f}) acumulación={acc_ajustado:.0f} celdas, desplazamiento={dist_snap:.0f} m")
    if acc_ajustado < 100:
        print("⚠️  ALERTA: la acumulación máxima cerca del punto es muy baja;")
        print("   el punto probablemente NO está sobre un cauce. Revisa las coordenadas")
        print(f"   o aumenta el radio de búsqueda (actual: {radio_snap_m} m).")

    # snap='center' es clave: el valor por defecto de pysheds ('corner') desplaza
    # el punto de salida a la esquina de la celda y la cuenca sale de la celda
    # vecina (1-6 celdas en valles planos). Con 'center' cae en la celda ajustada.
    catch = grid.catchment(x=xs, y=ys, fdir=fdir, xytype="coordinate", snap="center")
    m = np.asarray(catch).astype(bool)

    # 4. MORFOMETRÍA
    print("📐 Calculando morfometría...")
    polys = [shape(g) for g, v in grid.polygonize(catch.astype(np.uint8)) if v]
    if not polys:
        print("❌ ERROR: No se pudo delimitar el polígono de la cuenca.")
        return

    poly = unary_union(polys)
    if not poly.is_valid:
        poly = poly.buffer(0)
    if poly.geom_type == "MultiPolygon":
        con_punto = [g for g in poly.geoms if g.contains(Point(xs, ys)) or g.touches(Point(xs, ys))]
        poly = con_punto[0] if con_punto else max(poly.geoms, key=lambda g: g.area)
    print(f"🗺️  Cuenca delimitada: {int(m.sum())} celdas, área polígono={poly.area/1e6:.2f} km², contiene el punto ajustado: {poly.contains(Point(xs, ys)) or poly.touches(Point(xs, ys))}")
    A = poly.area / 1e6
    P_crudo = poly.length / 1e3
    # Perímetro suavizado: el polígono de píxeles tiene "dientes" que
    # inflan el perímetro según la resolución del DEM. Simplificar con
    # tolerancia de ~0,75 celdas acerca el perímetro al de una delimitación
    # cartográfica (ficha técnica) y lo hace comparable entre DEMs.
    poly_suave = poly.simplify(0.75 * res_x, preserve_topology=True)
    if poly_suave.geom_type == "MultiPolygon":
        poly_suave = max(poly_suave.geoms, key=lambda g: g.area)
    P = poly_suave.length / 1e3
    Kc = 0.28 * P / np.sqrt(A) if A > 0 else 0
    print(f"📐 Perímetro crudo={P_crudo:.2f} km, suavizado={P:.2f} km (Kc con el suavizado)")

    # Cauce principal: longitud MEDIDA como camino de flujo más largo
    # desde la salida hasta la divisoria (sin piso empírico). La estimación
    # clásica 1,4*A^0,6 se guarda solo como referencia en el JSON.
    L_cauce_m, cabecera, _dist = camino_flujo_mas_largo(fdir, acc, m, res_x, res_y)
    L_cauce = L_cauce_m / 1000.0
    L_estimada = 1.4 * (A ** 0.6)
    linea_cauce = trazar_cauce(fdir, cabecera, (rs, cs), grid.affine)
    print(f"🌊 Cauce principal medido (camino de flujo más largo): {L_cauce:.2f} km "
          f"(estimación 1,4*A^0,6 de referencia: {L_estimada:.2f} km)")

    # Red hídrica: se extrae de todo el DEM pero se RECORTA a la cuenca.
    # Sin recorte, los bordes/nodata/flats generan segmentos rectos espurios
    # fuera de la cuenca y la longitud sería la de todo el DEM (igual en
    # todas las alternativas), no la de esta cuenca.
    streams_total = grid.extract_river_network(fdir, acc > umbral_red_celdas)
    lineas = []
    for f in streams_total['features']:
        geom = shape(f['geometry'])
        if not geom.intersects(poly):
            continue
        recorte = geom.intersection(poly)
        partes = recorte.geoms if recorte.geom_type in ("MultiLineString", "GeometryCollection") else [recorte]
        for parte in partes:
            # Solo líneas y fuera segmentos muy cortos (ruido de borde)
            if parte.geom_type == "LineString" and parte.length >= 25:
                lineas.append(parte)
    long_red = sum([line.length for line in lineas]) / 1000.0
    print(f"🌊 Red hídrica (aporte > {UMBRAL_RED_KM2} km²) recortada a la cuenca: {len(lineas)} segmentos, {long_red:.2f} km")

    # Cotas
    z = np.asarray(dem, float)
    zc = np.where(m, z, np.nan)
    cota_salida = z[rs, cs]
    cota_max = np.nanmax(zc)
    cota_min = np.nanmin(zc)
    cota_media = np.nanmean(zc)

    # Cálculos derivados: el desnivel del cauce se mide entre su cabecera
    # real y la salida, no contra la cota máxima de la cuenca.
    cota_inicio_cauce = float(z[cabecera])
    desnivel_H = cota_inicio_cauce - cota_salida
    pend_cauce = (desnivel_H / (L_cauce * 1000)) * 100 if L_cauce > 0 else 0
    Kf = A / (L_cauce ** 2) if L_cauce > 0 else 0

    # Pendiente de la cuenca (Método Horton clásico)
    S_cauce = desnivel_H / (L_cauce * 1000)
    pend_cuenca = (S_cauce * 4.3) * 100

    # 5. GUARDAR RESULTADOS
    gdf_cuenca = gpd.GeoDataFrame({"id": [1], "area_km2": [A]}, geometry=[poly], crs="EPSG:3116")
    gdf_punto = gpd.GeoDataFrame({"id": [1], "acumulacion": [acc_ajustado]}, geometry=[Point(xs, ys)], crs="EPSG:3116")
    gdf_captacion = gpd.GeoDataFrame({"id": [1]}, geometry=[Point(x_punto, y_punto)], crs="EPSG:3116")
    gdf_red = gpd.GeoDataFrame({"id": range(1, len(lineas) + 1)}, geometry=lineas, crs="EPSG:3116")
    gdf_cauce = gpd.GeoDataFrame({"id": [1], "long_km": [round(L_cauce, 2)]},
                                 geometry=[linea_cauce], crs="EPSG:3116") if linea_cauce else None
    # Shapefile de la cuenca (.shp + .shx + .dbf + .prj)
    gdf_cuenca.to_file(os.path.join(carpeta_salida, "cuenca.shp"), driver="ESRI Shapefile")
    gdf_punto.to_file(os.path.join(carpeta_salida, "punto_ajustado.shp"), driver="ESRI Shapefile")
    gdf_captacion.to_file(os.path.join(carpeta_salida, "punto_captacion.shp"), driver="ESRI Shapefile")
    if len(gdf_red):
        gdf_red.to_file(os.path.join(carpeta_salida, "red_hidrica.shp"), driver="ESRI Shapefile")
    if gdf_cauce is not None:
        gdf_cauce.to_file(os.path.join(carpeta_salida, "cauce_principal.shp"), driver="ESRI Shapefile")
    # GeoPackage con todas las capas
    gdf_cuenca.to_file(out_gpkg, layer="cuenca", driver="GPKG")
    gdf_punto.to_file(out_gpkg, layer="punto_ajustado", driver="GPKG")
    gdf_captacion.to_file(out_gpkg, layer="punto_captacion", driver="GPKG")
    if len(gdf_red):
        gdf_red.to_file(out_gpkg, layer="red_hidrica", driver="GPKG")
    if gdf_cauce is not None:
        gdf_cauce.to_file(out_gpkg, layer="cauce_principal", driver="GPKG")

    res = {
        "area_km2": round(A, 2),
        "perimetro_km": round(P, 2),
        "perimetro_crudo_km": round(P_crudo, 2),
        "longitud_cauce_principal_km": round(L_cauce, 2),
        "longitud_cauce_estimada_km": round(L_estimada, 2),
        "cota_inicio_cauce_m": round(cota_inicio_cauce, 2),
        "cota_maxima_m": round(cota_max, 2),
        "cota_salida_m": round(cota_salida, 2),
        "cota_media_m": round(cota_media, 2),
        "desnivel_cauce_m": round(desnivel_H, 2),
        "pendiente_media_cauce_pct": round(pend_cauce, 2),
        "pendiente_media_cuenca_pct": round(pend_cuenca, 2),
        "indice_compacidad_kc": round(Kc, 2),
        "factor_forma_kf": round(Kf, 3),
        "longitud_red_hidrica_km": round(long_red, 2),
        "punto_captacion": [x_punto, y_punto],
        "punto_ajustado": [round(xs, 1), round(ys, 1)],
        "desplazamiento_snap_m": round(dist_snap, 1),
        "acumulacion_celdas": int(acc_ajustado),
        "celdas_cuenca": int(m.sum()),
        "resolucion_dem_m": round(res_x, 2),
        "umbral_red_km2": UMBRAL_RED_KM2
    }
    
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=4)

    print("\n✅ ¡Proceso completado con éxito!")
    for k, v in res.items():
        print(f"   - {k}: {v}")
    print(f"\n📁 Resultados guardados en: {carpeta_salida}")
    if referencia:
        comparar_referencia(res, referencia)
    return res

if __name__ == "__main__":
    # CONDICIONAL: Verificar que se hayan pasado los argumentos necesarios
    if len(sys.argv) < 5:
        print("❌ ERROR: Faltan argumentos.")
        print("Uso correcto: python Motor_hydrologico.py <ruta_dem.tif> <x> <y> <epsg> [radio_snap_m] [ref_area,ref_perim,ref_cauce,ref_kc,ref_kf]")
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

    radio_val = float(sys.argv[5]) if len(sys.argv) > 5 else 150
    referencia = None
    if len(sys.argv) > 6:
        claves = ["area_km2", "perimetro_km", "longitud_cauce_principal_km",
                  "indice_compacidad_kc", "factor_forma_kf"]
        valores = [float(v) for v in sys.argv[6].split(",")]
        referencia = dict(zip(claves, valores))
    procesar_cuenca(ruta_dem, x_val, y_val, epsg_val, radio_val, referencia)
