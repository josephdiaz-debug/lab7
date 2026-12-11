"""Módulo común de utilidades MQTT y configuración CLI para el Laboratorio 7."""

import argparse
import json
import paho.mqtt.client as mqtt

TOPICO_BASE = "ucn/hcpi/{grupo}/sala"


def topico(grupo: str, *partes: str) -> str:
    """Construye la ruta completa de un tópico MQTT bajo la base del grupo."""
    base = TOPICO_BASE.format(grupo=grupo)
    limpias = [p.strip("/") for p in partes if p.strip("/")]
    return f"{base}/{'/'.join(limpias)}" if limpias else base


def argumentos_comunes(descripcion: str) -> argparse.ArgumentParser:
    """Define los argumentos de línea de comandos compartidos por todos los nodos."""
    ap = argparse.ArgumentParser(description=descripcion)
    ap.add_argument("--broker", default="localhost", help="IP o nombre del broker MQTT")
    ap.add_argument("--puerto", type=int, default=1883, help="Puerto TCP del broker")
    ap.add_argument("--grupo", default="g00", help="Identificador único del grupo")
    return ap


def publicar_json(
    cliente: mqtt.Client,
    topico: str,
    datos: dict,
    qos: int = 0,
    retain: bool = False,
):
    """Serializa un diccionario a JSON UTF-8 y lo publica en el tópico indicado."""
    payload = json.dumps(datos, ensure_ascii=False)
    return cliente.publish(topico, payload, qos=qos, retain=retain)


def decodificar_json(mensaje) -> dict | None:
    """Decodifica el payload JSON de un mensaje MQTT; retorna None si es inválido."""
    try:
        crudo = mensaje.payload if hasattr(mensaje, "payload") else mensaje
        if isinstance(crudo, bytes):
            crudo = crudo.decode("utf-8")
        datos = json.loads(crudo)
        return datos if isinstance(datos, dict) else None
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError, AttributeError):
        return None


def crear_cliente(
    nodo: str,
    args,
    suscripciones: list[tuple[str, int]] | None = None,
    on_message=None,
) -> mqtt.Client:
    """Crea, configura Last Will, conecta e inicia el hilo de red de un cliente MQTT v2."""
    client_id = f"hcpi-{args.grupo}-{nodo}"
    topico_estado = topico(args.grupo, "estado", nodo)

    cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    cliente.will_set(topico_estado, "offline", qos=1, retain=True)

    def al_conectar(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            print(f"[{nodo.upper()}] Conexión rechazada: {reason_code}")
            return
        client.publish(topico_estado, "online", qos=1, retain=True)
        for tema, qos in (suscripciones or []):
            client.subscribe(tema, qos=qos)

    cliente.on_connect = al_conectar
    if on_message is not None:
        cliente.on_message = on_message

    cliente.connect(args.broker, args.puerto, keepalive=30)
    cliente.loop_start()
    return cliente


def cerrar_cliente(cliente: mqtt.Client, nodo: str, grupo: str) -> None:
    """Publica estado 'offline' retenido, detiene el loop y cierra la conexión."""
    topico_estado = topico(grupo, "estado", nodo)
    info = cliente.publish(topico_estado, "offline", qos=1, retain=True)
    info.wait_for_publish(timeout=2.0)
    cliente.loop_stop()
    cliente.disconnect()


if __name__ == "__main__":
    class _MensajePrueba:
        def __init__(self, payload: bytes):
            self.payload = payload

    assert topico("g01", "estado", "sensor") == "ucn/hcpi/g01/sala/estado/sensor"
    assert topico("g01", "telemetria") == "ucn/hcpi/g01/sala/telemetria"
    assert decodificar_json(_MensajePrueba(b'{"temperatura_c": 25.4}')) == {"temperatura_c": 25.4}
    assert decodificar_json(_MensajePrueba(b"{json_roto")) is None
    assert decodificar_json(_MensajePrueba(b"\xff\xfe")) is None
    print("Pruebas locales de mqtt_comun.py superadas correctamente.")