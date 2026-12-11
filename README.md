# Laboratorio 7: Comunicación MQTT entre Tres Programas de Python (Industrial IoT)

Sistema de supervisión y control ON/OFF con histéresis para una sala de servidores utilizando `paho-mqtt` (API v2) y broker Mosquitto.

## Estructura del Proyecto

- `libs/mqtt_comun.py`: construcción de tópicos, argumentos CLI comunes, manejo JSON y ciclo de vida del cliente MQTT.
- `scripts/nodo_sensor.py`: simulación térmica de la sala y recepción de comandos del actuador.
- `scripts/nodo_controlador.py`: lógica de control por histéresis y emisión de alarmas.
- `scripts/nodo_monitor.py`: publicación de configuración retenida, supervisión en terminal, exportación CSV y graficación.
- `datos/`: registros CSV de telemetría generados por el monitor.
- `figuras/`: gráficos de temperatura y estado del ventilador generados al finalizar.

## Ejecución (4 Terminales en Conda `hcpi12`)

1. **Terminal 1 — Broker Mosquitto:**
   ```bat
   conda activate hcpi12
   "%CONDA_PREFIX%\Library\sbin\mosquitto.exe" -v