#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Lanzador interactivo — Sistema de delimitación de cuencas y morfometría.

Doble clic en Ejecutar_Delimitacion.bat (Windows) o:
    python lanzador_interactivo.py

Flujo de preguntas:
  1. Arrastra el archivo DEM (.tif) a esta ventana y presiona Enter.
  2. ¿Tiene punto de captación? (s/n)
       - No  -> corre en modo SOLO DEM (cuenca completa hasta la salida
                natural, red hídrica total, morfometría y mapa).
       - Sí  -> pide nombre, coordenada X (Este), coordenada Y (Norte)
                y EPSG (Enter = EPSG:3116; acepta 4326, 9377, etc.).
  3. ¿Otro punto de captación? (s/n)  (se repite para varias alternativas)

Al final corre el motor (Motor_hydrologico.py, en esta misma carpeta) y
muestra dónde quedaron los resultados y el mapa. Ningún error de
digitación cierra el programa: se vuelve a preguntar.
"""
import importlib
import importlib.util
import os
import re
import subprocess
import sys

CARPETA = os.path.dirname(os.path.abspath(__file__))

# Librerías que necesita el motor: módulo importable -> paquete pip.
DEPENDENCIAS = {
    "numpy": "numpy>=1.24",
    "rasterio": "rasterio>=1.3",
    "geopandas": "geopandas>=0.14",
    "shapely": "shapely>=2.0",
    "pyproj": "pyproj>=3.6",
    "pysheds": "pysheds>=0.3.5",
    "matplotlib": "matplotlib>=3.7",
}


def dependencias_faltantes():
    """Lista de paquetes pip cuyas librerías no están en este Python."""
    faltantes = []
    for modulo, paquete in DEPENDENCIAS.items():
        try:
            encontrado = importlib.util.find_spec(modulo) is not None
        except (ImportError, ValueError):
            encontrado = False
        if not encontrado:
            faltantes.append(paquete)
    return faltantes


def comando_manual():
    req = os.path.join(CARPETA, "requirements.txt")
    if os.path.isfile(req):
        return f'"{sys.executable}" -m pip install -r "{req}"'
    paquetes = " ".join(DEPENDENCIAS.values())
    return f'"{sys.executable}" -m pip install {paquetes}'


def instalar_dependencias(faltantes):
    """Instala con el pip de ESTE Python. True si al final están todas."""
    req = os.path.join(CARPETA, "requirements.txt")
    if os.path.isfile(req):
        cmd = [sys.executable, "-m", "pip", "install", "-r", req]
    else:
        cmd = [sys.executable, "-m", "pip", "install"] + faltantes
    print("\n   Instalando librerías (puede tardar unos minutos, "
          "solo es la primera vez)...")
    print("   " + " ".join(cmd) + "\n")
    try:
        resultado = subprocess.run(cmd)
    except OSError as e:
        print(f"❌ No pude ejecutar pip: {e}")
        return False
    if resultado.returncode != 0:
        print("\n❌ La instalación no terminó bien.")
        return False
    importlib.invalidate_caches()
    return not dependencias_faltantes()


def verificar_dependencias():
    """Antes de importar el motor: si faltan librerías, ofrece
    instalarlas. True si se puede continuar."""
    faltantes = dependencias_faltantes()
    if not faltantes:
        return True
    print("⚠️  A este Python le faltan librerías para correr el motor:")
    for paquete in faltantes:
        print(f"     - {paquete}")
    print("   Es normal la primera vez: se instalan una sola vez.")
    if preguntar_si_no("\n¿Las instalo automáticamente ahora? (s/n): "):
        if instalar_dependencias(faltantes):
            print("✅ Librerías instaladas. Seguimos.\n")
            return True
        print("   Inténtalo manualmente abriendo una ventana de comandos "
              "(cmd) y pegando:")
    else:
        print("\n   Sin las librerías el motor no puede correr.")
        print("   Para instalarlas manualmente, abre una ventana de "
              "comandos (cmd) y pega:")
    print(f"\n   {comando_manual()}\n")
    print("   Luego vuelve a hacer doble clic en Ejecutar_Delimitacion.bat.")
    return False


def cargar_motor():
    """Importa Motor_hydrologico.py desde esta carpeta (acepta variantes
    de nombre: motor_hidrologico.py, Motor_hidrologico.py, ...)."""
    candidatos = [f for f in os.listdir(CARPETA)
                  if f.lower().replace("_", "") in
                  ("motorhydrologico.py", "motorhidrologico.py")]
    if not candidatos:
        print("❌ No encontré Motor_hydrologico.py en esta carpeta:")
        print("   " + CARPETA)
        print("   Deja lanzador_interactivo.py junto al motor y vuelve a intentar.")
        return None
    ruta = os.path.join(CARPETA, sorted(candidatos)[0])
    spec = importlib.util.spec_from_file_location("motor_hydrologico", ruta)
    motor = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(motor)
    except ModuleNotFoundError as e:
        print(f"❌ Falta la librería «{e.name}» en este Python.")
        print("   Instálala abriendo una ventana de comandos (cmd) y pegando:")
        print(f"\n   {comando_manual()}\n")
        print("   Luego vuelve a hacer doble clic en Ejecutar_Delimitacion.bat.")
        return None
    return motor


def preguntar(texto):
    try:
        return input(texto).strip()
    except EOFError:
        return ""


def preguntar_si_no(texto):
    """True/False; repite la pregunta si la respuesta no se entiende."""
    while True:
        r = preguntar(texto).lower()
        if r in ("s", "si", "sí", "y", "yes"):
            return True
        if r in ("n", "no"):
            return False
        print("   ⚠️  Responde s (sí) o n (no), por favor.")


def pedir_dem():
    while True:
        ruta = preguntar(
            "1. Arrastra el archivo DEM (.tif) a esta ventana y presiona Enter: ")
        # Windows pega la ruta entre comillas al arrastrar; también puede
        # traer espacios. Limpiamos comillas y barras sobrantes.
        ruta = ruta.strip().strip('"').strip("'").strip()
        if not ruta:
            print("   ⚠️  No escribiste ninguna ruta. Inténtalo de nuevo.")
            continue
        if not os.path.isfile(ruta):
            print(f"   ⚠️  No existe ese archivo: {ruta}")
            print("      Revisa la ruta o arrastra el .tif de nuevo.")
            continue
        if not ruta.lower().endswith((".tif", ".tiff")):
            print("   ⚠️  Ese archivo no parece un DEM (.tif/.tiff). "
                  "Elige el archivo del modelo de elevación.")
            continue
        return ruta


def pedir_numero(texto, ejemplo):
    while True:
        valor = preguntar(texto)
        # Acepta decimal con coma (ej. -74,52307) además de punto.
        limpio = valor.replace(" ", "")
        if "," in limpio and "." not in limpio:
            limpio = limpio.replace(",", ".")
        try:
            return float(limpio)
        except ValueError:
            print(f"   ⚠️  «{valor}» no es un número válido. Ejemplo: {ejemplo}")


def pedir_epsg():
    while True:
        valor = preguntar(
            "   EPSG de las coordenadas [Enter = EPSG:3116; "
            "ej. 4326 geográficas, 9377 origen nacional]: ")
        if not valor:
            return "EPSG:3116"
        m = re.fullmatch(r"(?i)(epsg\s*:\s*)?(\d{4,6})", valor.strip())
        if m:
            return "EPSG:" + m.group(2)
        print(f"   ⚠️  «{valor}» no parece un EPSG. Escribe solo el código, "
              "ej. 3116, 4326 o 9377, o presiona Enter para EPSG:3116.")


def pedir_punto(numero, nombres_usados):
    print(f"\n   --- Punto de captación {numero} ---")
    while True:
        nombre = preguntar(f"   Nombre de la alternativa [Enter = P{numero}]: ")
        nombre = nombre or f"P{numero}"
        # Nombre seguro para carpeta: sin caracteres raros ni espacios.
        nombre = re.sub(r"[^\w\-]+", "_", nombre).strip("_") or f"P{numero}"
        if nombre.lower() in nombres_usados:
            print(f"   ⚠️  Ya usaste el nombre «{nombre}». Elige otro.")
            continue
        nombres_usados.add(nombre.lower())
        break
    x = pedir_numero("   Coordenada X (Este):  ", "953240  (o -74.52307 en geográficas)")
    y = pedir_numero("   Coordenada Y (Norte): ", "987793  (o 4.43357 en geográficas)")
    epsg = pedir_epsg()
    print(f"   ✔ {nombre}: X={x}, Y={y}, {epsg}")
    return (nombre, x, y, epsg)


def main():
    print("=" * 62)
    print("   SISTEMA DE DELIMITACIÓN DE CUENCAS Y MORFOMETRÍA")
    print("=" * 62)
    print("\nPor favor, sigue las instrucciones en pantalla.\n")

    if not verificar_dependencias():
        return 1
    motor = cargar_motor()
    if motor is None:
        return 1

    ruta_dem = pedir_dem()
    print(f"   ✔ DEM: {os.path.basename(ruta_dem)}\n")

    puntos = []
    if preguntar_si_no("2. ¿Tiene punto de captación? (s/n): "):
        nombres = set()
        while True:
            puntos.append(pedir_punto(len(puntos) + 1, nombres))
            if not preguntar_si_no("\n3. ¿Otro punto de captación? (s/n): "):
                break
    else:
        print("\n   Sin punto de captación: se corre en modo SOLO DEM")
        print("   (cuenca completa hasta la salida natural del DEM).")

    carpeta = motor.carpeta_resultados(ruta_dem)
    print("\n" + "-" * 62)
    try:
        if not puntos:
            motor.procesar_solo_dem(ruta_dem)
        elif len(puntos) == 1:
            nombre, x, y, epsg = puntos[0]
            motor.procesar_cuenca(ruta_dem, x, y, epsg, nombre=nombre)
        else:
            motor.procesar_lote(ruta_dem, puntos)
    except Exception as e:  # no cerrar con traceback crudo
        print(f"\n❌ Ocurrió un error durante el proceso: {e}")
        print("   Revisa el DEM y las coordenadas, y vuelve a intentarlo.")
        return 1

    print("\n" + "=" * 62)
    print("✅ Proceso terminado.")
    print(f"📁 Resultados en: {carpeta}")
    for mapa in ("mapa_conjunto.png", "mapa.png"):
        ruta_mapa = os.path.join(carpeta, mapa)
        if os.path.isfile(ruta_mapa):
            print(f"🗺️  Mapa: {ruta_mapa}")
            break
    if len(puntos) > 1:
        print("📊 Comparativa de alternativas: "
              + os.path.join(carpeta, "comparativa_alternativas.csv"))
    print("=" * 62)
    return 0


if __name__ == "__main__":
    try:
        codigo = main()
    except KeyboardInterrupt:
        print("\nProceso cancelado por el usuario.")
        codigo = 130
    # En Windows (doble clic) la ventana se cierra al terminar: pausa final.
    if os.name == "nt" and sys.stdin.isatty():
        preguntar("\nPresiona Enter para cerrar...")
    sys.exit(codigo)
