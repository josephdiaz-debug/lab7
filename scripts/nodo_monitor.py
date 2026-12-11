"""Nodo monitor HMI: supervisa mensajes MQTT, guarda CSV y genera gráfico final."""

import csv
from datetime import datetime
from pathlib import Path
import sys
import threading
import time

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from libs.mqtt_comun import (
    argumentos_comunes,
    cerrar_cliente,
    crear_cliente,
    decodificar_json,
    publicar_json,
    topico,
)


def guardar_csv(ruta_csv: Path, registros: list[dict]) -> None:
    """Exporta los registros de telemetría acumulados a un archivo CSV."""
    ruta_csv.parent.mkdir(parents=True, exist_ok=True)
    campos = ["ts", "t_rel_s", "seq", "temperatura_c", "humedad_pct", "ventilador"]
    with ruta_csv.open("w", newline="", encoding="utf-8") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=campos)
        escritor.writeheader()
        escritor.writerows(registros)


def generar_grafico(
    ruta_fig: Path,
    registros: list[dict],
    t_encender: float,
    t_apagar: float,
    t_alarma: float,
    grupo: str,
) -> bool:
    """Genera un gráfico de temperatura con umbrales y estado del ventilador."""
    if not registros:
        return False

    ruta_fig.parent.mkdir(parents=True, exist_ok=True)
    tiempos = [r["t_rel_s"] for r in registros]
    temperaturas = [r["temperatura_c"] for r in registros]
    ventiladores = [r["ventilador"] for r in registros]

    fig, (ax_temp, ax_vent) = plt.subplots(
        2, 1, figsize=(11, 6.5), sharex=True, gridspec_kw={"height_ratios": [2.2, 1]}
    )

    ax_temp.plot(tiempos, temperaturas, color="tab:blue", lw=1.8, label="Temperatura sala [°C]")
    ax_temp.axhline(
        t_encender, color="tab:orange", linestyle="--", lw=1.3, label=f"Umbral encender ({t_encender:.1f} °C)"
    )
    ax_temp.axhline(
        t_apagar, color="tab:cyan", linestyle="--", lw=1.3, label=f"Umbral apagar ({t_apagar:.1f} °C)"
    )
    ax_temp.axhline(
        t_alarma, color="crimson", linestyle=":", lw=1.5, label=f"Umbral alarma ({t_alarma:.1f} °C)"
    )
    ax_temp.set_title(f"Supervisión Térmica Sala de Servidores (Grupo {grupo})", fontweight="bold")
    ax_temp.set_ylabel("Temperatura [°C]")
    ax_temp.grid(True, linestyle=":", alpha=0.6)
    ax_temp.legend(loc="upper right")

    ax_vent.step(tiempos, ventiladores, where="post", color="forestgreen", lw=1.8, label="Ventilador (0=OFF, 1=ON)")
    ax_vent.fill_between(tiempos, ventiladores, step="post", color="forestgreen", alpha=0.18)
    ax_vent.set_xlabel("Tiempo transcurrido [s]")
    ax_vent.set_ylabel("Estado")
    ax_vent.set_yticks([0, 1])
    ax_vent.set_yticklabels(["OFF (0)", "ON (1)"])
    ax_vent.set_ylim(-0.2, 1.3)
    ax_vent.grid(True, linestyle=":", alpha=0.6)
    ax_vent.legend(loc="upper right")

    plt.tight_layout()
    plt.savefig(ruta_fig, dpi=150)
    plt.close(fig)
    return True


def main() -> None:
    """Punto de entrada del nodo monitor."""
    ap = argumentos_comunes("Nodo monitor HMI, registro CSV y graficación")
    ap.add_argument("--t-encender", type=float, default=26.0, help="Temperatura para encender ventilador [°C]")
    ap.add_argument("--t-apagar", type=float, default=24.0, help="Temperatura para apagar ventilador [°C]")
    ap.add_argument("--t-alarma", type=float, default=28.0, help="Temperatura de alarma alta [°C]")
    ap.add_argument("--duracion", type=float, default=120.0, help="Duración de monitoreo en segundos")
    args = ap.parse_args()

    if args.duracion <= 0:
        ap.error("--duracion debe ser positivo")

    topico_raiz = topico(args.grupo, "#")
    topico_telemetria = topico(args.grupo, "telemetria")
    topico_comandos = topico(args.grupo, "comandos")
    topico_alarmas = topico(args.grupo, "alarmas")
    topico_config = topico(args.grupo, "config")
    prefijo_estado = topico(args.grupo, "estado") + "/"

    registros: list[dict] = []
    lock = threading.Lock()
    t_inicio = time.monotonic()

    def al_recibir(client, userdata, mensaje) -> None:
        tema = mensaje.topic

        if tema.startswith(prefijo_estado):
            nodo_remoto = tema[len(prefijo_estado) :]
            estado = mensaje.payload.decode("utf-8", errors="replace").strip().upper()
            print(f"[MONITOR] Nodo '{nodo_remoto}' -> {estado}")
            return

        datos = decodificar_json(mensaje)
        if datos is None:
            print(f"[MONITOR] Mensaje no JSON en '{tema}': {mensaje.payload!r}")
            return

        if tema == topico_telemetria:
            seq = datos.get("seq", 0)
            temp = float(datos.get("temperatura_c", 0.0))
            hum = float(datos.get("humedad_pct", 0.0))
            vent = int(datos.get("ventilador", 0))
            ts = str(datos.get("ts", datetime.now().isoformat(timespec="milliseconds")))
            estado_txt = "ON" if vent == 1 else "OFF"
            print(f"[MONITOR] seq={seq:4d} | T={temp:6.2f} °C | H={hum:5.1f} % | ventilador={estado_txt}")

            with lock:
                registros.append(
                    {
                        "ts": ts,
                        "t_rel_s": round(time.monotonic() - t_inicio, 2),
                        "seq": seq,
                        "temperatura_c": temp,
                        "humedad_pct": hum,
                        "ventilador": vent,
                    }
                )

        elif tema == topico_comandos:
            vent = datos.get("ventilador")
            origen = datos.get("origen", "desconocido")
            print(f"[MONITOR]   comando -> ventilador={vent} (origen {origen})")

        elif tema == topico_alarmas:
            nivel = datos.get("nivel", "ALTA")
            temp = float(datos.get("temperatura_c", 0.0))
            umbral = float(datos.get("umbral_c", args.t_alarma))
            print(f"[MONITOR]   *** ALARMA {nivel}: T={temp:.2f} °C > {umbral:.1f} °C ***")

        elif tema == topico_config:
            print(
                f"[MONITOR]   config retenida -> "
                f"t_encender={datos.get('t_encender')} °C, "
                f"t_apagar={datos.get('t_apagar')} °C, "
                f"t_alarma={datos.get('t_alarma')} °C"
            )

    cliente = crear_cliente(
        nodo="monitor",
        args=args,
        suscripciones=[(topico_raiz, 1)],
        on_message=al_recibir,
    )

    config_inicial = {
        "t_encender": args.t_encender,
        "t_apagar": args.t_apagar,
        "t_alarma": args.t_alarma,
    }
    publicar_json(cliente, topico_config, config_inicial, qos=1, retain=True)
    print(f"[MONITOR] Supervisando '{topico_raiz}' durante {args.duracion:.0f} s (Ctrl+C para terminar antes)")

    try:
        fin = time.monotonic() + args.duracion
        while time.monotonic() < fin:
            time.sleep(0.25)
    except KeyboardInterrupt:
        print("\n[MONITOR] Monitoreo interrumpido por el usuario...")
    finally:
        cerrar_cliente(cliente, "monitor", args.grupo)

    marca_tiempo = datetime.now().strftime("%Y%m%d_%H%M%S")
    ruta_csv = RAIZ / "datos" / f"telemetria_{args.grupo}_{marca_tiempo}.csv"
    ruta_fig = RAIZ / "figuras" / f"grafico_{args.grupo}_{marca_tiempo}.png"

    with lock:
        copia_registros = list(registros)

    guardar_csv(ruta_csv, copia_registros)
    print(f"[MONITOR] CSV guardado ({len(copia_registros)} muestras): {ruta_csv}")

    if generar_grafico(ruta_fig, copia_registros, args.t_encender, args.t_apagar, args.t_alarma, args.grupo):
        print(f"[MONITOR] Gráfico guardado: {ruta_fig}")
    else:
        print("[MONITOR] No se recibieron muestras de telemetría; gráfico omitido.")


if __name__ == "__main__":
    main()