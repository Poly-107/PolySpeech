import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

from version import APP_VERSION, GITHUB_REPO

EXCLUIDOS_ACTUALIZACION = {"config.json", "users.json", "logs"}


def _parsear_version(tag_str: str) -> tuple[int, ...]:
    limpio = re.sub(r"^[vV]", "", str(tag_str or "").strip())
    numeros = re.findall(r"\d+", limpio)
    if not numeros:
        return (0, 0, 0)
    return tuple(int(n) for n in numeros)


def obtener_directorio_app() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def consultar_ultima_version() -> dict:
    url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": f"PolySpeech/{APP_VERSION}",
            "Accept": "application/vnd.github+json",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {
                "ok": False,
                "hay_actualizacion": False,
                "version_actual": APP_VERSION,
                "version_remota": None,
                "zip_url": None,
                "notas": "",
                "error": "No hay actualizaciones disponibles.",
            }
        return {
            "ok": False,
            "hay_actualizacion": False,
            "version_actual": APP_VERSION,
            "version_remota": None,
            "zip_url": None,
            "notas": "",
            "error": f"Error HTTP {e.code} al consultar GitHub.",
        }
    except Exception as e:
        return {
            "ok": False,
            "hay_actualizacion": False,
            "version_actual": APP_VERSION,
            "version_remota": None,
            "zip_url": None,
            "notas": "",
            "error": f"No se pudo conectar con GitHub: {e}",
        }

    tag_name = str(data.get("tag_name") or "").strip()
    version_remota = re.sub(r"^[vV]", "", tag_name)
    v_actual = _parsear_version(APP_VERSION)
    v_remota = _parsear_version(version_remota)

    zip_url = None
    for asset in data.get("assets", []):
        nombre = str(asset.get("name") or "").lower()
        if nombre.endswith(".zip"):
            zip_url = asset.get("browser_download_url")
            break

    return {
        "ok": True,
        "hay_actualizacion": v_remota > v_actual,
        "version_actual": APP_VERSION,
        "version_remota": version_remota or tag_name,
        "zip_url": zip_url,
        "notas": str(data.get("body") or "").strip(),
        "error": None,
    }


def descargar_y_aplicar_actualizacion(zip_url: str, log_func=None) -> tuple[bool, str]:
    def _log(msg: str):
        if callable(log_func):
            log_func("Sistema", msg)

    if not zip_url:
        return False, "El release no incluye un archivo .zip adjunto."

    try:
        tmp_base = tempfile.mkdtemp(prefix="polyspeech_update_")
        zip_path = os.path.join(tmp_base, "release.zip")
        extract_dir = os.path.join(tmp_base, "extraido")
        os.makedirs(extract_dir, exist_ok=True)

        _log("Descargando paquete de actualización...")
        req = urllib.request.Request(zip_url, headers={"User-Agent": f"PolySpeech/{APP_VERSION}"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(zip_path, "wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)

        _log("Extrayendo archivos...")
        with zipfile.ZipFile(zip_path, "r") as zf:
            zf.extractall(extract_dir)

        entradas = os.listdir(extract_dir)
        origen_dir = extract_dir
        if len(entradas) == 1 and os.path.isdir(os.path.join(extract_dir, entradas[0])):
            origen_dir = os.path.join(extract_dir, entradas[0])

        destino_dir = obtener_directorio_app()

        if getattr(sys, "frozen", False):
            exe_actual = os.path.abspath(sys.executable)
            bat_path = os.path.join(tmp_base, "aplicar_update.bat")

            contenido_bat = f"""@echo off
chcp 65001 >nul
timeout /t 2 /nobreak >nul
:espera
tasklist /FI "IMAGENAME eq PolySpeech.exe" 2>nul | find /I "PolySpeech.exe" >nul
if not errorlevel 1 (
    timeout /t 1 /nobreak >nul
    goto espera
)
robocopy "{origen_dir}" "{destino_dir}" /E /XD "logs" /XF "config.json" "users.json" >nul
start "" "{exe_actual}"
exit
"""
            with open(bat_path, "w", encoding="utf-8") as bf:
                bf.write(contenido_bat)

            subprocess.Popen(
                ["cmd.exe", "/c", bat_path],
                creationflags=subprocess.CREATE_NO_WINDOW,
                close_fds=True,
            )
            return True, "Actualización lista. Cerrando PolySpeech para aplicar cambios..."

        for item in os.listdir(origen_dir):
            if item in EXCLUIDOS_ACTUALIZACION:
                continue
            src_item = os.path.join(origen_dir, item)
            dst_item = os.path.join(destino_dir, item)
            if os.path.isdir(src_item):
                subprocess.run(["robocopy", src_item, dst_item, "/E"], capture_output=True)
            else:
                os.makedirs(os.path.dirname(dst_item), exist_ok=True)
                with open(src_item, "rb") as sf, open(dst_item, "wb") as df:
                    df.write(sf.read())

        return True, "Archivos actualizados. Reinicia PolySpeech para cargar la nueva versión."
    except Exception as e:
        return False, f"Error al aplicar actualización: {e}"