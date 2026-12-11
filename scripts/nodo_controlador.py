"""Nodo controlador MQTT con lógica ON/OFF por histéresis y gestión de alarmas."""

from datetime import datetime
from pathlib import Path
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


class ControladorHisteresis:
    """Lógica pura de control ON/OFF con histéresis y detección de alarma por evento."""

    def __init__(
        self,
        t_encender: float = 26.0,
        t_apagar: float = 24.0,
        t_alarma: float = 28.0,
    ) -> None:
        if t_apagar >= t_encender:
            raise ValueError("t_apagar debe ser estrictamente menor que t_encender")
        self.t_encender = float(t_encender)
        self.t_apagar = float(t_apagar)
        self.t_alarma = float(t_alarma)
        self.estado_ventilador = 0
        self.alarma_activa = False
        self._sincronizado = False
        self._lock = threading.Lock()

    def actualizar_config(self, t_encender: float, t_apagar: float, t_alarma: float) -> bool:
        """Valida y actualiza los umbrales; retorna False si la configuración es incoherente."""
        if t_apagar >= t_encender:
            return False
        with self._lock:
            self.t_encender = float(t_encender)
            self.t_apagar = float(t_apagar)
            self.t_alarma = float(t_alarma)
            self.alarma_activa = False
        return True

    def sincronizar_estado(self, ventilador_sensor: int) -> None:
        """Alinea el estado inicial del controlador con el reportado por el sensor."""
        with self._lock:
            if not self._sincronizado and ventilador_sensor in (0, 1):
                self.estado_ventilador = int(ventilador_sensor)
                self._sincronizado = True

    def evaluar(self, temperatura_c: float) -> tuple[int, bool]:
        """Evalúa histéresis y alarma; retorna (estado_deseado, nueva_alarma)."""
        with self._lock:
            if temperatura_c > self.t_encender:
                self.estado_ventilador = 1
            elif temperatura_c < self.t_apagar:
                self.estado_ventilador = 0

            nueva_alarma = False
            if temperatura_c > self.t_alarma:
                if not self.alarma_activa:
                    self.alarma_activa = True
                    nueva_alarma = True
            else:
                self.alarma_activa = False

            return self.estado_ventilador, nueva_alarma


def probar_histeresis() -> None:
    """Ejecuta pruebas aisladas de la lógica de histéresis y alarmas sin broker."""
    ctrl = ControladorHisteresis(t_encender=26.0, t_apagar=24.0, t_alarma=28.0)

    casos = [
        (25.0, 0),  # Dentro de banda muerta -> mantiene 0
        (26.2, 1),  # Supera t_encender -> enciende (1)
        (25.0, 1),  # Dentro de banda muerta -> mantiene 1 (histéresis)
        (23.9, 0),  # Bajo t_apagar -> apaga (0)
    ]
    for temp, esperado in casos:
        salida, _ = ctrl.evaluar(temp)
        assert salida == esperado, f"Fallo en T={temp}: esperado {esperado}, obtenido {salida}"

    # Verificación de alarma única por evento y rechazo de configuración inválida
    _, alarma_1 = ctrl.evaluar(28.1)
    _, alarma_2 = ctrl.evaluar(28.5)
    _, alarma_3 = ctrl.evaluar(27.5)
    _, alarma_4 = ctrl.evaluar(28.2)
    assert alarma_1 is True and alarma_2 is False and alarma_3 is False and alarma_4 is True
    assert ctrl.actualizar_config(t_encender=24.0, t_apagar=25.0, t_alarma=28.0) is False
    print("Pruebas aisladas de ControladorHisteresis superadas correctamente.")


def main() -> None:
    """Punto de entrada del nodo controlador."""
    ap = argumentos_comunes("Nodo controlador ON/OFF con histéresis")
    ap.add_argument(
        "--test",
        action="store_true",
        help="Ejecuta las pruebas unitarias de histéresis sin conectarse al broker",
    )
    args = ap.parse_args()

    if args.test:
        probar_histeresis()
        return

    controlador = ControladorHisteresis()
    topico_telemetria = topico(args.grupo, "telemetria")
    topico_config = topico(args.grupo, "config")
    topico_comandos = topico(args.grupo, "comandos")
    topico_alarmas = topico(args.grupo, "alarmas")

    def procesar_config(datos: dict) -> None:
        claves = ("t_encender", "t_apagar", "t_alarma")
        if not all(k in datos for k in claves):
            print(f"[CONTROLADOR] Config ignorada (faltan campos): {datos}")
            return

        valores = [datos[k] for k in claves]
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in valores):
            print(f"[CONTROLADOR] Config ignorada (tipos no numéricos): {datos}")
            return

        t_enc, t_apa, t_ala = float(datos["t_encender"]), float(datos["t_apagar"]), float(datos["t_alarma"])
        if controlador.actualizar_config(t_enc, t_apa, t_ala):
            print(
                f"[CONTROLADOR] Config aplicada -> "
                f"t_encender={t_enc:.1f} °C, t_apagar={t_apa:.1f} °C, t_alarma={t_ala:.1f} °C"
            )
        else:
            print(
                f"[CONTROLADOR] Config RECHAZADA (t_apagar={t_apa} >= t_encender={t_enc})"
            )

    def procesar_telemetria(client, datos: dict) -> None:
        temp = datos.get("temperatura_c")
        vent_reportado = datos.get("ventilador")
        if isinstance(temp, bool) or not isinstance(temp, (int, float)):
            return
        if isinstance(vent_reportado, bool) or vent_reportado not in (0, 1):
            return

        controlador.sincronizar_estado(int(vent_reportado))
        deseado, nueva_alarma = controlador.evaluar(float(temp))
        ahora = datetime.now().isoformat(timespec="milliseconds")

        if deseado != int(vent_reportado):
            cmd = {"ventilador": deseado, "origen": "controlador", "ts": ahora}
            publicar_json(client, topico_comandos, cmd, qos=1, retain=False)
            print(
                f"[CONTROLADOR] T={temp:6.2f} °C | Cambio estado {vent_reportado} -> {deseado} "
                f"(comando publicado)"
            )

        if nueva_alarma:
            alarma = {
                "nivel": "ALTA",
                "temperatura_c": round(float(temp), 2),
                "umbral_c": controlador.t_alarma,
                "ts": ahora,
            }
            publicar_json(client, topico_alarmas, alarma, qos=1, retain=False)
            print(
                f"[CONTROLADOR] *** ALARMA ALTA: T={temp:.2f} °C > {controlador.t_alarma:.1f} °C ***"
            )

    def al_recibir(client, userdata, mensaje) -> None:
        datos = decodificar_json(mensaje)
        if datos is None:
            print(f"[CONTROLADOR] Mensaje JSON inválido en '{mensaje.topic}'")
            return

        if mensaje.topic == topico_config:
            procesar_config(datos)
        elif mensaje.topic == topico_telemetria:
            procesar_telemetria(client, datos)

    cliente = crear_cliente(
        nodo="controlador",
        args=args,
        suscripciones=[(topico_telemetria, 0), (topico_config, 1)],
        on_message=al_recibir,
    )

    print(f"[CONTROLADOR] Activo en grupo '{args.grupo}' esperando telemetría y config (Ctrl+C para salir)")
    try:
        while True:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n[CONTROLADOR] Deteniendo nodo controlador...")
    finally:
        cerrar_cliente(cliente, "controlador", args.grupo)


if __name__ == "__main__":
    main()