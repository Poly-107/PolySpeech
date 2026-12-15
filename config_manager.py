import json
import os
import sys
import tempfile
import time

DEFAULT_MEDIA = "animacion.gif"
LOGS_DIR = "logs"


def _directorio_base() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _resolver_ruta(ruta: str) -> str:
    if os.path.isabs(ruta):
        return ruta
    return os.path.join(_directorio_base(), ruta)


CONFIG_FILE = _resolver_ruta("config.json")
USERS_FILE = _resolver_ruta("users.json")

DEFAULT_CONFIG = {
    "twitch_channel": "",
    "kick_chatroom_id": "",
    "youtube_video_id": "",
    "command_prefix": "!s",
    "speech_format": "$user$ dijo $msg$",
    "char_limit": 200,
    "voice_name": "",
    "voice_rate": 0,
    "voice_volume": 100,
    "enable_personality_voice": False,
    "streamer_name": "",
    "streamer_pronunciation": "",
    "banned_words": [],
    "media_path": DEFAULT_MEDIA,
    "show_media": True,
    "tts_enabled": True,
    "accent_color": "#1f6aa5",
    "theme_name": "Deep Midnight",
    "chat_bg_path": "",
    "logs_dir": LOGS_DIR,
    "custom_themes": {},
}


def asegurar_carpeta_logs(config_data: dict | None = None) -> str:
    ruta = LOGS_DIR
    if isinstance(config_data, dict):
        candidata = str(config_data.get("logs_dir") or "").strip()
        if candidata:
            ruta = candidata
    ruta_resuelta = _resolver_ruta(ruta)
    os.makedirs(ruta_resuelta, exist_ok=True)
    return ruta_resuelta


def _reemplazar_con_reintentos(ruta_temporal: str, ruta_archivo: str, intentos: int = 6, espera: float = 0.15) -> None:
    ultimo_error: Exception | None = None
    for intento in range(intentos):
        try:
            os.replace(ruta_temporal, ruta_archivo)
            return
        except PermissionError as e:
            ultimo_error = e
            if intento < intentos - 1:
                time.sleep(espera * (intento + 1))
    if ultimo_error is not None:
        raise ultimo_error


def _escribir_json_atomico(ruta_archivo: str, datos: dict) -> None:
    ruta_final = _resolver_ruta(ruta_archivo)
    carpeta = os.path.dirname(os.path.abspath(ruta_final)) or "."
    os.makedirs(carpeta, exist_ok=True)
    fd, ruta_temporal = tempfile.mkstemp(dir=carpeta, suffix=".tmp", text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(datos, f, indent=4, ensure_ascii=False)
        _reemplazar_con_reintentos(ruta_temporal, ruta_final)
    except Exception:
        if os.path.exists(ruta_temporal):
            try:
                os.remove(ruta_temporal)
            except OSError:
                pass
        raise


def cargar_config() -> dict:
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cargado = json.load(f)
            if isinstance(cargado, dict):
                merged = {**DEFAULT_CONFIG, **cargado}
                if isinstance(cargado.get("custom_themes"), dict):
                    merged["custom_themes"] = cargado["custom_themes"]
                asegurar_carpeta_logs(merged)
                return merged
        except Exception:
            pass
    config = DEFAULT_CONFIG.copy()
    asegurar_carpeta_logs(config)
    return config


def guardar_config(datos: dict) -> None:
    if not isinstance(datos, dict):
        return
    _escribir_json_atomico(CONFIG_FILE, datos)


def cargar_usuarios() -> dict:
    if os.path.exists(USERS_FILE):
        try:
            with open(USERS_FILE, "r", encoding="utf-8") as f:
                cargado = json.load(f)
            if isinstance(cargado, dict):
                return cargado
        except Exception:
            pass
    return {}


def guardar_usuarios(datos: dict) -> None:
    if not isinstance(datos, dict):
        return
    _escribir_json_atomico(USERS_FILE, datos)


def asegurar_registro_usuario(users_data: dict, user_key: str) -> dict:
    actual = users_data.get(user_key)
    if not isinstance(actual, dict):
        actual = {}
        users_data[user_key] = actual
    actual.setdefault("alias", "")
    actual.setdefault("group", "Regular")
    actual.setdefault("voice", "")
    actual.setdefault("muted", False)
    return actual


def esta_usuario_muteado(users_data: dict, user_key: str) -> bool:
    info = users_data.get(user_key)
    if not isinstance(info, dict):
        return False
    return bool(info.get("muted", False))


def alternar_mute_usuario(
    users_data: dict,
    user_key: str,
    estado_forzado: bool | None = None,
    persistir: bool = True,
) -> bool:
    info = asegurar_registro_usuario(users_data, user_key)
    nuevo_estado = (not bool(info.get("muted", False))) if estado_forzado is None else bool(estado_forzado)
    info["muted"] = nuevo_estado
    if persistir:
        guardar_usuarios(users_data)
    return nuevo_estado


def buscar_usuarios(users_data: dict, consulta: str = "") -> list[tuple[str, dict]]:
    if not isinstance(users_data, dict):
        return []

    termino = consulta.strip().lower()
    resultados: list[tuple[str, dict]] = []

    for user_key, info in users_data.items():
        if not isinstance(info, dict):
            continue
        if not termino:
            resultados.append((user_key, info))
            continue

        alias = str(info.get("alias", "")).lower()
        grupo = str(info.get("group", "")).lower()
        plataforma = str(info.get("platform", "")).lower()

        if (
            termino in str(user_key).lower()
            or termino in alias
            or termino in grupo
            or termino in plataforma
        ):
            resultados.append((user_key, info))

    return resultados