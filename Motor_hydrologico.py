import os
import sys
import json
import csv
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


def validar_coordenadas(x, y, epsg_entrada):
    """Avisos si las coordenadas parecen invertidas, en km o en otro sistema."""
    from pyproj import CRS
    try:
        crs = CRS.from_user_input(epsg_entrada)
    except Exception:
        print(f"⚠️  No reconozco el EPSG '{epsg_entrada}'. Ejemplos: EPSG:3116, EPSG:4326, EPSG:9377, EPSG:32618.")
        return
    if crs.is_geographic:
        if abs(x) > 180 or abs(y) > 90:
            print(f"🚨 ALERTA: declaraste {epsg_entrada} (grados) pero ({x}, {y}) no cabe en grados.")
            print("   ¿Son metros de un sistema proyectado (3116/9377/UTM)? Revisa el EPSG.")
        elif abs(x) <= 90 and abs(y) > 90:
            print("🚨 ALERTA: X parece latitud y Y longitud: ¿coordenadas invertidas? El orden es X=longitud, Y=latitud.")
    else:
        if abs(x) <= 180 and abs(y) <= 90:
            print(f"🚨 ALERTA: declaraste {epsg_entrada} (metros) pero ({x}, {y}) parece geográfico (grados).")
            print("   Si son grados, usa EPSG:4326.")
        elif abs(x) < 10000 or abs(y) < 10000:
            print(f"🚨 ALERTA: Tus coordenadas ({x}, {y}) parecen estar en KILÓMETROS.")
            print("   Si es así, multiplícalas por 1000. (Ej: 953.240 -> 953240)")

def transformar_punto(x, y, epsg_origen, epsg_destino="EPSG:3116"):
    if epsg_origen.upper() == epsg_destino.upper():
        return x, y
    print(f"🔄 Transformando coordenadas de {epsg_origen} a {epsg_destino}...")
    t = Transformer.from_crs(epsg_origen, epsg_destino, always_xy=True)
    return t.transform(x, y)

def generar_mapa(ruta_dem_3116, cuencas, ruta_png):
    """Mapa PNG sin título: hillshade + cuenca(s) + red recortada + puntos.
    cuencas: lista de dicts {nombre, area_km2, poly, lineas, punto} en EPSG:3116."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    with rasterio.open(ruta_dem_3116) as src:
        z = src.read(1).astype(float)
        nodata = src.nodata
        b = src.bounds
    if nodata is not None:
        z = np.where(z == nodata, np.nan, z)
    gy, gx = np.gradient(np.where(np.isnan(z), np.nanmean(z), z))
    sombra = np.clip(1.0 - (gx + gy) / (np.nanstd(gx + gy) * 6 + 1e-9), 0, 1)
    sombra = np.where(np.isnan(z), np.nan, sombra)
    fig, ax = plt.subplots(figsize=(10, 9), dpi=160)
    ax.imshow(sombra, cmap="gray", extent=[b.left, b.right, b.bottom, b.top],
              origin="upper", vmin=0, vmax=1)
    colores = ["#e05570", "#4e7a30", "#2a7fbf", "#e08a00", "#7a4ebf", "#009688", "#c2185b", "#5d4037"]
    leyenda = []
    for i, c in enumerate(cuencas):
        color = colores[i % len(colores)]
        gpd.GeoSeries([c["poly"]]).plot(ax=ax, facecolor=color, alpha=0.35,
                                        edgecolor=color, linewidth=1.6)
        if c.get("lineas"):
            gpd.GeoSeries(c["lineas"]).plot(ax=ax, color="#14486e", linewidth=0.35, alpha=0.75)
        px, py = c["punto"]
        ax.plot(px, py, marker="o", color=color, markeredgecolor="white",
                markeredgewidth=1.2, markersize=8, zorder=5)
        ax.annotate(c["nombre"], (px, py), textcoords="offset points", xytext=(7, 7),
                    fontsize=10, fontweight="bold", color="#1e2818",
                    bbox=dict(boxstyle="round,pad=0.25", fc="white", alpha=0.75, ec="none"))
        leyenda.append(Patch(facecolor=color, alpha=0.5, edgecolor=color,
                             label=f"{c['nombre']} — {c['area_km2']:.2f} km²"))
    ax.legend(handles=leyenda, loc="best", fontsize=10, framealpha=0.9)
    ax.set_xlabel("Este (EPSG:3116)")
    ax.set_ylabel("Norte (EPSG:3116)")
    ax.ticklabel_format(useOffset=False, style="plain")
    plt.setp(ax.get_xticklabels(), rotation=30, ha="right", fontsize=8)
    plt.setp(ax.get_yticklabels(), fontsize=8)
    fig.tight_layout()
    fig.savefig(ruta_png)
    plt.close(fig)
    print(f"🗺️  Mapa guardado: {ruta_png}")


def procesar_cuenca(dem_in, x_punto, y_punto, epsg_entrada, radio_snap_m=150, referencia=None,
                    nombre=None, epsg_salida="EPSG:3116", carpeta_salida=None,
                    generar_mapa_png=True, red_total_dem=False):
    print(f"\n--- INICIANDO PROCESO PARA: {os.path.basename(dem_in)} ---")
    
    # 1. VALIDACIÓN DEL DEM
    if not os.path.exists(dem_in):
        print(f"❌ ERROR: El archivo DEM no existe en la ruta: {dem_in}")
        return

    carpeta_base = os.path.dirname(os.path.abspath(dem_in))
    nombre_base = os.path.splitext(os.path.basename(dem_in))[0]
    if carpeta_salida is None:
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
        
        validar_coordenadas(x_punto, y_punto, epsg_entrada)
        # El análisis interno siempre trabaja en EPSG:3116 (metros);
        # la entrada puede venir en cualquier EPSG y la salida se
        # configura con epsg_salida.
        x_original, y_original = x_punto, y_punto
        x_punto, y_punto = transformar_punto(x_punto, y_punto, epsg_entrada, "EPSG:3116")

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
        # El mayor de los que contienen el punto; pero si el polígono
        # mayor es muchísimo más grande (salida en el borde del DEM, el
        # punto solo toca fragmentos mínimos), ese es la cuenca.
        mayor = max(poly.geoms, key=lambda g: g.area)
        candidato = max(con_punto, key=lambda g: g.area) if con_punto else mayor
        poly = mayor if mayor.area > 10 * max(candidato.area, 1.0) else candidato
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
    lineas_red_total = [shape(f['geometry']) for f in streams_total['features']
                        if shape(f['geometry']).length >= 25] if red_total_dem else []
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
    gdf_red_total = gpd.GeoDataFrame({"id": range(1, len(lineas_red_total) + 1)},
                                     geometry=lineas_red_total, crs="EPSG:3116") if lineas_red_total else None
    # CRS de salida configurable (defecto EPSG:3116). El análisis y el
    # mapa quedan en 3116; los shapes/GPKG salen en epsg_salida.
    if epsg_salida.upper() != "EPSG:3116":
        print(f"🔄 Shapes de salida en {epsg_salida} (análisis interno en EPSG:3116)...")
        gdf_cuenca = gdf_cuenca.to_crs(epsg_salida)
        gdf_punto = gdf_punto.to_crs(epsg_salida)
        gdf_captacion = gdf_captacion.to_crs(epsg_salida)
        if len(gdf_red):
            gdf_red = gdf_red.to_crs(epsg_salida)
        if gdf_cauce is not None:
            gdf_cauce = gdf_cauce.to_crs(epsg_salida)
        if gdf_red_total is not None and len(gdf_red_total):
            gdf_red_total = gdf_red_total.to_crs(epsg_salida)
    # Shapefile de la cuenca (.shp + .shx + .dbf + .prj)
    gdf_cuenca.to_file(os.path.join(carpeta_salida, "cuenca.shp"), driver="ESRI Shapefile")
    gdf_punto.to_file(os.path.join(carpeta_salida, "punto_ajustado.shp"), driver="ESRI Shapefile")
    gdf_captacion.to_file(os.path.join(carpeta_salida, "punto_captacion.shp"), driver="ESRI Shapefile")
    if len(gdf_red):
        gdf_red.to_file(os.path.join(carpeta_salida, "red_hidrica.shp"), driver="ESRI Shapefile")
    if gdf_cauce is not None:
        gdf_cauce.to_file(os.path.join(carpeta_salida, "cauce_principal.shp"), driver="ESRI Shapefile")
    if gdf_red_total is not None and len(gdf_red_total):
        gdf_red_total.to_file(os.path.join(carpeta_salida, "red_hidrica_total_dem.shp"), driver="ESRI Shapefile")
    # GeoPackage con todas las capas
    gdf_cuenca.to_file(out_gpkg, layer="cuenca", driver="GPKG")
    gdf_punto.to_file(out_gpkg, layer="punto_ajustado", driver="GPKG")
    gdf_captacion.to_file(out_gpkg, layer="punto_captacion", driver="GPKG")
    if len(gdf_red):
        gdf_red.to_file(out_gpkg, layer="red_hidrica", driver="GPKG")
    if gdf_cauce is not None:
        gdf_cauce.to_file(out_gpkg, layer="cauce_principal", driver="GPKG")
    if gdf_red_total is not None and len(gdf_red_total):
        gdf_red_total.to_file(out_gpkg, layer="red_hidrica_total_dem", driver="GPKG")

    res = {
        "nombre": nombre,
        "epsg_entrada": epsg_entrada,
        "epsg_salida": epsg_salida,
        "punto_original": [x_original, y_original],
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
        "umbral_red_km2": UMBRAL_RED_KM2,
        "longitud_red_total_dem_km": round(sum(l.length for l in lineas_red_total) / 1000.0, 2) if lineas_red_total else None
    }
    
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=4)

    print("\n✅ ¡Proceso completado con éxito!")
    for k, v in res.items():
        print(f"   - {k}: {v}")
    print(f"\n📁 Resultados guardados en: {carpeta_salida}")
    if referencia:
        comparar_referencia(res, referencia)
    if generar_mapa_png:
        generar_mapa(out_dem, [{"nombre": nombre or "Cuenca", "area_km2": A,
                                "poly": poly, "lineas": lineas, "punto": (xs, ys)}],
                     os.path.join(carpeta_salida, "mapa.png"))
    res["_geo"] = {"nombre": nombre or "Cuenca", "area_km2": A, "poly": poly,
                   "lineas": lineas, "punto": (xs, ys), "dem_3116": out_dem,
                   "carpeta": carpeta_salida}
    return res

def carpeta_resultados(dem_in):
    carpeta_base = os.path.dirname(os.path.abspath(dem_in))
    nombre_base = os.path.splitext(os.path.basename(dem_in))[0]
    return os.path.join(carpeta_base, f"Resultados_{nombre_base}")

def procesar_solo_dem(dem_in, epsg_salida="EPSG:3116", generar_mapa_png=True):
    """Modo solo DEM, sin punto de captación: cuenca completa hasta la
    salida natural (celda de máxima acumulación), red hídrica total del
    DEM (umbral 0,3 km²), morfometría y mapa."""
    print("\n--- MODO SOLO DEM (sin punto de captación) ---")
    carpeta = carpeta_resultados(dem_in)
    os.makedirs(carpeta, exist_ok=True)
    out_dem = os.path.join(carpeta, "dem_3116.tif")
    with rasterio.open(dem_in) as src:
        if src.crs.to_string() != "EPSG:3116":
            transform, width, height = calculate_default_transform(
                src.crs, "EPSG:3116", src.width, src.height, *src.bounds)
            kwargs = src.meta.copy()
            kwargs.update({'crs': "EPSG:3116", 'transform': transform,
                           'width': width, 'height': height})
            with rasterio.open(out_dem, 'w', **kwargs) as dst:
                for i in range(1, src.count + 1):
                    reproject(source=rasterio.band(src, i), destination=rasterio.band(dst, i),
                              src_transform=src.transform, src_crs=src.crs,
                              dst_transform=transform, dst_crs="EPSG:3116",
                              resampling=Resampling.bilinear)
        else:
            with rasterio.open(out_dem, 'w', **src.meta) as dst:
                dst.write(src.read())
    grid = Grid.from_raster(out_dem)
    dem = grid.read_raster(out_dem)
    dem = grid.resolve_flats(grid.fill_depressions(dem))
    fdir = grid.flowdir(dem)
    acc = np.asarray(grid.accumulation(fdir))
    r, c = np.unravel_index(np.argmax(acc), acc.shape)
    x, y = grid.affine * (c + 0.5, r + 0.5)
    print(f"🌊 Salida natural del DEM: ({x:.0f}, {y:.0f}) en EPSG:3116, "
          f"acumulación={acc[r, c]:.0f} celdas")
    return procesar_cuenca(dem_in, x, y, "EPSG:3116", radio_snap_m=25,
                           nombre="salida_natural", epsg_salida=epsg_salida,
                           carpeta_salida=carpeta,
                           generar_mapa_png=generar_mapa_png, red_total_dem=True)

def leer_puntos(ruta):
    """Lista de puntos desde CSV (nombre,x,y,epsg) o JSON
    [{"nombre": "P1", "x": ..., "y": ..., "epsg": "EPSG:3116"}, ...]."""
    puntos = []
    if ruta.lower().endswith(".json"):
        with open(ruta, encoding="utf-8") as f:
            for p in json.load(f):
                puntos.append((str(p["nombre"]), float(p["x"]), float(p["y"]),
                               p.get("epsg", "EPSG:3116")))
    else:
        with open(ruta, newline="", encoding="utf-8") as f:
            for fila in csv.DictReader(f):
                puntos.append((fila["nombre"].strip(), float(fila["x"]),
                               float(fila["y"]), (fila.get("epsg") or "EPSG:3116").strip()))
    return puntos

def procesar_lote(dem_in, puntos, radio_snap_m=150, epsg_salida="EPSG:3116",
                  generar_mapa_png=True):
    """Varios puntos en una corrida: paquete por punto, tabla comparativa
    de alternativas (CSV/JSON) y mapa conjunto."""
    carpeta = carpeta_resultados(dem_in)
    os.makedirs(carpeta, exist_ok=True)
    resultados = []
    for nombre, x, y, epsg in puntos:
        print(f"\n===== Alternativa {nombre} =====")
        res = procesar_cuenca(dem_in, x, y, epsg, radio_snap_m=radio_snap_m,
                              nombre=nombre, epsg_salida=epsg_salida,
                              carpeta_salida=os.path.join(carpeta, nombre),
                              generar_mapa_png=generar_mapa_png)
        if res:
            resultados.append(res)
    claves = ["nombre", "area_km2", "perimetro_km", "longitud_cauce_principal_km",
              "indice_compacidad_kc", "factor_forma_kf", "cota_maxima_m",
              "cota_salida_m", "cota_media_m", "pendiente_media_cauce_pct",
              "longitud_red_hidrica_km", "desplazamiento_snap_m"]
    tabla = [{k: r.get(k) for k in claves} for r in resultados]
    ruta_csv = os.path.join(carpeta, "comparativa_alternativas.csv")
    with open(ruta_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=claves)
        w.writeheader()
        w.writerows(tabla)
    with open(os.path.join(carpeta, "comparativa_alternativas.json"), "w", encoding="utf-8") as f:
        json.dump(tabla, f, indent=4, ensure_ascii=False)
    print(f"\n📊 Tabla comparativa: {ruta_csv}")
    for fila in tabla:
        print("   " + " · ".join(f"{k}={fila[k]}" for k in claves[:6]))
    if generar_mapa_png and resultados:
        generar_mapa(resultados[0]["_geo"]["dem_3116"],
                     [r["_geo"] for r in resultados],
                     os.path.join(carpeta, "mapa_conjunto.png"))
    return resultados

USO = """Uso:
  Un punto (como siempre):
    python Motor_hydrologico.py <DEM.tif> <x> <y> <epsg> [radio_snap_m] [ref_area,ref_perim,ref_cauce,ref_kc,ref_kf]
  Solo DEM, sin punto de captación:
    python Motor_hydrologico.py <DEM.tif> --solo-dem [--epsg-salida EPSG:9377]
  Varios puntos (alternativas):
    python Motor_hydrologico.py <DEM.tif> --puntos puntos.csv
    python Motor_hydrologico.py <DEM.tif> --punto P1,953240,987793,EPSG:3116 --punto A1,949825,984755,EPSG:3116
  Opciones: --epsg-salida EPSG:xxxx (defecto EPSG:3116), --radio 150, --sin-mapa
  Coordenadas de entrada en cualquier EPSG: EPSG:3116, EPSG:4326 (grados,
  x=longitud, y=latitud), EPSG:9377 (origen nacional), EPSG:32618 (UTM 18N)..."""

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print(USO)
        sys.exit(1)
    ruta_dem = args[0].strip('"').strip("'").strip("\\")
    resto = args[1:]
    epsg_salida = "EPSG:3116"
    radio_val = 150.0
    mapa = True
    solo_dem = False
    puntos = []
    posicionales = []
    i = 0
    while i < len(resto):
        a = resto[i]
        if a == "--solo-dem":
            solo_dem = True
        elif a == "--sin-mapa":
            mapa = False
        elif a == "--epsg-salida":
            i += 1
            epsg_salida = resto[i]
        elif a == "--radio":
            i += 1
            radio_val = float(resto[i])
        elif a == "--puntos":
            i += 1
            puntos.extend(leer_puntos(resto[i]))
        elif a == "--punto":
            i += 1
            partes = resto[i].split(",")
            # EPSG puede venir como EPSG:3116 (sin coma interna)
            nombre_p, x_p, y_p = partes[0], float(partes[1]), float(partes[2])
            epsg_p = partes[3] if len(partes) > 3 else "EPSG:3116"
            puntos.append((nombre_p, x_p, y_p, epsg_p))
        else:
            posicionales.append(a)
        i += 1

    if solo_dem:
        procesar_solo_dem(ruta_dem, epsg_salida=epsg_salida, generar_mapa_png=mapa)
    elif puntos:
        procesar_lote(ruta_dem, puntos, radio_snap_m=radio_val,
                      epsg_salida=epsg_salida, generar_mapa_png=mapa)
    elif len(posicionales) >= 3:
        try:
            x_val = float(posicionales[0])
            y_val = float(posicionales[1])
        except ValueError:
            print("❌ ERROR: Las coordenadas X y Y deben ser valores numéricos válidos.")
            sys.exit(1)
        epsg_val = posicionales[2]
        if len(posicionales) > 3:
            radio_val = float(posicionales[3])
        referencia = None
        if len(posicionales) > 4:
            claves = ["area_km2", "perimetro_km", "longitud_cauce_principal_km",
                      "indice_compacidad_kc", "factor_forma_kf"]
            valores = [float(v) for v in posicionales[4].split(",")]
            referencia = dict(zip(claves, valores))
        procesar_cuenca(ruta_dem, x_val, y_val, epsg_val, radio_val, referencia,
                        epsg_salida=epsg_salida, generar_mapa_png=mapa)
    else:
        print("❌ ERROR: Faltan argumentos.")
        print(USO)
        sys.exit(1)
