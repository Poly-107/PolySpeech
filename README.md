# PolySpeech

Asistente de escritorio para livestreams que lee el chat en tiempo real desde **Twitch**, **Kick** y **YouTube**, muestra los mensajes en pantalla y los reproduce mediante síntesis de voz (**Windows SAPI**) con perfiles personalizables por usuario.

## Características

- **Multichat unificado:** conexión simultánea a Twitch (IRC), Kick (WebSocket) y YouTube Live (`pytchat`), con reconexión automática ante caídas.
- **Motor TTS nativo (SAPI / OneCore):** cola de reproducción asíncrona, control de velocidad/volumen, silenciado instantáneo y limpieza de cola.
- **Gestión de usuarios en caliente:** asignación de alias, voces personalizadas, velocidad, volumen, grupos (`Regular`, `Whitelist`, `Blacklist`, `Text only`) y muteo individual.
- **Moderación y filtros:** prefijo configurable (`!s` por defecto), antispam por repetición, limpieza de texto Zalgo, lista de palabras prohibidas y detección de enlaces.
- **Interfaz personalizable:** temas predefinidos y editor de colores propio, fondo de chat con imagen y panel multimedia compatible con GIF animados.

## Requisitos

- **Sistema operativo:** Windows 10 / 11 (requiere `pywin32` y voces SAPI/OneCore del sistema).
- **Python:** 3.10 o superior.

## Instalación y uso

1. Clona el repositorio:
   ```bash
   git clone [https://github.com/Poly-107/PolySpeech.git](https://github.com/Poly-107/PolySpeech.git)
   cd PolySpeech