"""Nodo sensor MQTT que simula la dinámica térmica de una sala de servidores."""

from datetime import datetime
from pathlib import Path
import random
import sys
import threading
import time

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


class SalaServidores:
    """Modelo térmico de la sala con acceso concurrente protegido por Lock."""

    def __init__(self, temp_inicial: float = 25.0, hum_inicial: float = 45.0) -> None:
        self.temperatura_c = temp_inicial
        self.humedad_pct = hum_inicial
        self.ventilador = 0
        self._lock = threading.Lock()

    def establecer_ventilador(self, estado: int) -> bool:
        """Actualiza el estado del actuador (0 o 1) y retorna True si cambió."""
        with self._lock:
            cambio = self.ventilador != estado
            self.ventilador = estado
            return cambio

    def avanzar(self, dt: float) -> tuple[float, float, int]:
        """Avanza la simulación térmica en dt segundos y retorna (T, H, ventilador)."""
        with self._lock:
            tasa = -0.25 if self.ventilador == 1 else 0.15
            self.temperatura_c += tasa * dt + random.gauss(0.0, 0.03)
            hum_objetivo = 45.0 - 0.4 * (self.temperatura_c - 25.0)
            self.humedad_pct = max(20.0, min(80.0, hum_objetivo + random.gauss(0.0, 0.15)))
            return round(self.temperatura_c, 2), round(self.humedad_pct, 1), self.ventilador


def main() -> None:
    """Punto de entrada del nodo sensor."""
    ap = argumentos_comunes("Nodo sensor térmico de la sala de servidores")
    ap.add_argument(
        "--periodo",
        type=float,
        default=1.0,
        help="Intervalo de publicación de telemetría en segundos (default: 1.0)",
    )
    args = ap.parse_args()
    if args.periodo <= 0:
        ap.error("--periodo debe ser positivo")

    planta = SalaServidores()
    topico_telemetria = topico(args.grupo, "telemetria")
    topico_comandos = topico(args.grupo, "comandos")

    def al_recibir(client, userdata, mensaje) -> None:
        datos = decodificar_json(mensaje)
        if datos is None or "ventilador" not in datos:
            print(f"[SENSOR] Aviso: comando ignorado (JSON inválido): {mensaje.payload!r}")
            return

        valor = datos["ventilador"]
        if isinstance(valor, bool) or valor not in (0, 1):
            print(f"[SENSOR] Aviso: valor de ventilador inválido ({valor!r}); debe ser 0 o 1")
            return

        planta.establecer_ventilador(int(valor))
        origen = datos.get("origen", "desconocido")
        print(f"[SENSOR] Comando aplicado -> ventilador={valor} (origen={origen})")

    cliente = crear_cliente(
        nodo="sensor",
        args=args,
        suscripciones=[(topico_comandos, 1)],
        on_message=al_recibir,
    )

    print(f"[SENSOR] Publicando en '{topico_telemetria}' cada {args.periodo} s (Ctrl+C para salir)")
    seq = 0
    try:
        while True:
            time.sleep(args.periodo)
            seq += 1
            temp, hum, vent = planta.avanzar(args.periodo)
            payload = {
                "seq": seq,
                "ts": datetime.now().isoformat(timespec="milliseconds"),
                "temperatura_c": temp,
                "humedad_pct": hum,
                "ventilador": vent,
            }
            publicar_json(cliente, topico_telemetria, payload, qos=0, retain=False)
            print(f"[SENSOR] seq={seq:4d} | T={temp:6.2f} °C | H={hum:5.1f} % | ventilador={vent}")
    except KeyboardInterrupt:
        print("\n[SENSOR] Deteniendo nodo sensor...")
    finally:
        cerrar_cliente(cliente, "sensor", args.grupo)


if __name__ == "__main__":
    main()