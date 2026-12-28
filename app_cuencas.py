#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
App de escritorio — Delimitación de cuencas y morfometría.

Interfaz gráfica en español (tkinter, sin dependencias extra) sobre
Motor_hydrologico.py. Pensada para empaquetarse como .exe con
PyInstaller: el usuario final NO instala Python ni librerías.

Flujo: elegir DEM → (opcional) punto(s) de captación → Delimitar →
abrir carpeta de resultados / ver mapa.
"""
import os
import sys
import queue
import threading
import traceback

EPSG_OPCIONES = ["EPSG:3116", "EPSG:4326", "EPSG:9377", "EPSG:32618"]


def cargar_motor():
    """Importa Motor_hydrologico desde la carpeta de la app o del .exe."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    if base not in sys.path:
        sys.path.insert(0, base)
    import Motor_hydrologico
    return Motor_hydrologico


def validar_puntos(filas):
    """filas: lista de dicts {nombre, x, y, epsg} en texto.
    Devuelve (puntos, error): puntos = [(nombre, x, y, epsg), ...]."""
    puntos, nombres = [], set()
    for i, f in enumerate(filas, 1):
        nombre = (f.get("nombre") or "").strip() or f"P{i}"
        if nombre in nombres:
            return None, f"El nombre «{nombre}» está repetido. Usa nombres distintos."
        nombres.add(nombre)
        try:
            x = float(str(f["x"]).strip().replace(",", "."))
            y = float(str(f["y"]).strip().replace(",", "."))
        except (ValueError, KeyError):
            return None, f"Revisa las coordenadas de «{nombre}»: X e Y deben ser números."
        epsg = (f.get("epsg") or "EPSG:3116").strip().upper()
        if not epsg.startswith("EPSG:"):
            epsg = "EPSG:" + epsg
        puntos.append((nombre, x, y, epsg))
    return puntos, None


def ejecutar(dem, tiene_punto, filas, epsg_salida="EPSG:3116"):
    """Corre el motor. Devuelve (carpeta_resultados, ruta_mapa)."""
    motor = cargar_motor()
    carpeta = motor.carpeta_resultados(dem)
    if not tiene_punto:
        motor.procesar_solo_dem(dem, epsg_salida=epsg_salida)
        mapa = os.path.join(carpeta, "mapa.png")
    else:
        puntos, error = validar_puntos(filas)
        if error:
            raise ValueError(error)
        if len(puntos) == 1:
            nombre, x, y, epsg = puntos[0]
            motor.procesar_cuenca(dem, x, y, epsg, nombre=nombre,
                                  epsg_salida=epsg_salida)
            mapa = os.path.join(carpeta, "mapa.png")
        else:
            motor.procesar_lote(dem, puntos, epsg_salida=epsg_salida)
            mapa = os.path.join(carpeta, "mapa_conjunto.png")
    return carpeta, mapa


class EscritorCola:
    """Redirige print() del motor al registro de la ventana."""
    def __init__(self, cola):
        self.cola = cola

    def write(self, texto):
        if texto.strip():
            self.cola.put(texto.rstrip("\n"))

    def flush(self):
        pass


def main():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    raiz = tk.Tk()
    raiz.title("Delimitación de cuencas y morfometría — v2026-12-28 (shapefiles corregidos)")
    raiz.geometry("780x640")
    raiz.minsize(680, 560)

    cola = queue.Queue()
    estado = {"carpeta": None, "mapa": None, "corriendo": False}

    marco = ttk.Frame(raiz, padding=14)
    marco.pack(fill="both", expand=True)

    ttk.Label(marco, text="Sistema de delimitación de cuencas y morfometría",
              font=("Segoe UI", 14, "bold")).pack(anchor="w")
    ttk.Label(marco, text="Elige el DEM, agrega el punto de captación si lo "
              "tienes (es opcional) y presiona Delimitar.").pack(anchor="w", pady=(2, 12))

    # --- DEM ---
    fila_dem = ttk.Frame(marco)
    fila_dem.pack(fill="x", pady=4)
    ttk.Label(fila_dem, text="1. Archivo DEM (.tif):").pack(side="left")
    var_dem = tk.StringVar()
    ttk.Entry(fila_dem, textvariable=var_dem).pack(side="left", fill="x",
                                                   expand=True, padx=8)

    def elegir_dem():
        ruta = filedialog.askopenfilename(
            title="Elige el archivo DEM",
            filetypes=[("DEM GeoTIFF", "*.tif *.tiff"), ("Todos", "*.*")])
        if ruta:
            var_dem.set(ruta)

    ttk.Button(fila_dem, text="Examinar…", command=elegir_dem).pack(side="left")

    # --- Punto opcional ---
    var_tiene = tk.BooleanVar(value=True)
    marco_puntos = ttk.LabelFrame(marco, text="2. Puntos de captación (opcional)",
                                  padding=10)
    marco_puntos.pack(fill="x", pady=10)
    ttk.Checkbutton(marco_puntos, text="Tiene punto de captación",
                    variable=var_tiene,
                    command=lambda: refrescar_puntos()).pack(anchor="w")

    encabezado = ttk.Frame(marco_puntos)
    encabezado.pack(fill="x", pady=(8, 2))
    for texto, ancho in [("Nombre", 14), ("X (Este / longitud)", 22),
                         ("Y (Norte / latitud)", 22), ("Sistema (EPSG)", 16), ("", 10)]:
        ttk.Label(encabezado, text=texto, width=ancho).pack(side="left", padx=2)

    contenedor_filas = ttk.Frame(marco_puntos)
    contenedor_filas.pack(fill="x")
    filas_gui = []

    def agregar_fila(nombre=""):
        fila = ttk.Frame(contenedor_filas)
        fila.pack(fill="x", pady=2)
        e_nombre = ttk.Entry(fila, width=14)
        e_nombre.insert(0, nombre or f"P{len(filas_gui) + 1}")
        e_x = ttk.Entry(fila, width=22)
        e_y = ttk.Entry(fila, width=22)
        c_epsg = ttk.Combobox(fila, values=EPSG_OPCIONES, width=15,
                              state="readonly")
        c_epsg.set("EPSG:3116")
        for w in (e_nombre, e_x, e_y, c_epsg):
            w.pack(side="left", padx=2)
        registro = {"frame": fila, "nombre": e_nombre, "x": e_x, "y": e_y,
                    "epsg": c_epsg}
        ttk.Button(fila, text="Quitar", width=9,
                   command=lambda r=registro: quitar_fila(r)).pack(side="left", padx=2)
        filas_gui.append(registro)
        refrescar_puntos()

    def quitar_fila(registro):
        if len(filas_gui) <= 1:
            return
        registro["frame"].destroy()
        filas_gui.remove(registro)

    def refrescar_puntos():
        activo = var_tiene.get()
        for r in filas_gui:
            for clave in ("nombre", "x", "y", "epsg"):
                r[clave].configure(state="normal" if activo else "disabled")
        btn_agregar.configure(state="normal" if activo else "disabled")

    btn_agregar = ttk.Button(marco_puntos, text="+ Agregar otro punto",
                             command=lambda: agregar_fila())
    btn_agregar.pack(anchor="w", pady=(8, 0))
    agregar_fila("P1")

    # --- Salida ---
    fila_salida = ttk.Frame(marco)
    fila_salida.pack(fill="x", pady=4)
    ttk.Label(fila_salida, text="Sistema de salida (shapes):").pack(side="left")
    c_salida = ttk.Combobox(fila_salida, values=EPSG_OPCIONES, width=15,
                            state="readonly")
    c_salida.set("EPSG:3116")
    c_salida.pack(side="left", padx=8)

    # --- Acciones ---
    fila_botones = ttk.Frame(marco)
    fila_botones.pack(fill="x", pady=10)
    btn_delimitar = ttk.Button(fila_botones, text="▶  Delimitar cuenca")
    btn_delimitar.pack(side="left")
    btn_carpeta = ttk.Button(fila_botones, text="Abrir carpeta de resultados",
                             state="disabled")
    btn_carpeta.pack(side="left", padx=8)
    btn_mapa = ttk.Button(fila_botones, text="Ver mapa", state="disabled")
    btn_mapa.pack(side="left")

    progreso = ttk.Progressbar(marco, mode="indeterminate")
    progreso.pack(fill="x", pady=(0, 8))

    ttk.Label(marco, text="Registro del proceso:").pack(anchor="w")
    registro_txt = tk.Text(marco, height=12, wrap="word",
                           font=("Consolas", 9))
    registro_txt.pack(fill="both", expand=True)
    registro_txt.configure(state="disabled")

    def anotar(linea):
        registro_txt.configure(state="normal")
        registro_txt.insert("end", linea + "\n")
        registro_txt.see("end")
        registro_txt.configure(state="disabled")

    def abrir(ruta):
        try:
            if sys.platform.startswith("win"):
                os.startfile(ruta)  # noqa: S606
            elif sys.platform == "darwin":
                os.system(f'open "{ruta}"')
            else:
                os.system(f'xdg-open "{ruta}"')
        except OSError as e:
            messagebox.showerror("No pude abrirlo", str(e))

    btn_carpeta.configure(command=lambda: abrir(estado["carpeta"]))
    btn_mapa.configure(command=lambda: abrir(estado["mapa"]))

    def trabajo(dem, tiene, filas, epsg_salida):
        salida_original = sys.stdout
        sys.stdout = EscritorCola(cola)
        try:
            carpeta, mapa = ejecutar(dem, tiene, filas, epsg_salida)
            cola.put(("OK", carpeta, mapa))
        except Exception as e:  # error claro, sin traceback para el usuario
            detalle = traceback.format_exc()
            cola.put(("ERROR", str(e) or e.__class__.__name__, detalle))
        finally:
            sys.stdout = salida_original

    def delimitar():
        dem = var_dem.get().strip().strip('"')
        if not dem or not os.path.isfile(dem):
            messagebox.showwarning("Falta el DEM",
                                   "Elige primero el archivo DEM (.tif).")
            return
        filas = [{"nombre": r["nombre"].get(), "x": r["x"].get(),
                  "y": r["y"].get(), "epsg": r["epsg"].get()}
                 for r in filas_gui]
        if var_tiene.get():
            _, error = validar_puntos(filas)
            if error:
                messagebox.showwarning("Revisa los puntos", error)
                return
        estado["corriendo"] = True
        btn_delimitar.configure(state="disabled")
        btn_carpeta.configure(state="disabled")
        btn_mapa.configure(state="disabled")
        progreso.start(12)
        anotar("⏳ Delimitando… esto puede tardar unos minutos según el DEM.")
        threading.Thread(target=trabajo,
                         args=(dem, var_tiene.get(), filas, c_salida.get()),
                         daemon=True).start()

    btn_delimitar.configure(command=delimitar)

    def revisar_cola():
        try:
            while True:
                item = cola.get_nowait()
                if isinstance(item, tuple) and item[0] == "OK":
                    _, carpeta, mapa = item
                    estado.update(carpeta=carpeta, mapa=mapa, corriendo=False)
                    progreso.stop()
                    btn_delimitar.configure(state="normal")
                    btn_carpeta.configure(state="normal")
                    btn_mapa.configure(
                        state="normal" if os.path.isfile(mapa) else "disabled")
                    anotar(f"✅ Proceso terminado. Resultados en: {carpeta}")
                    messagebox.showinfo(
                        "Listo",
                        "Cuenca delimitada.\n\nResultados en:\n" + carpeta)
                elif isinstance(item, tuple) and item[0] == "ERROR":
                    estado["corriendo"] = False
                    progreso.stop()
                    btn_delimitar.configure(state="normal")
                    anotar("❌ " + item[1])
                    messagebox.showerror(
                        "Algo salió mal",
                        item[1] + "\n\nRevisa el DEM y las coordenadas e "
                        "inténtalo de nuevo.")
                else:
                    anotar(str(item))
        except queue.Empty:
            pass
        raiz.after(150, revisar_cola)

    raiz.after(150, revisar_cola)
    raiz.mainloop()


if __name__ == "__main__":
    main()
