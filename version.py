import re

APP_VERSION = "0.1.3"
GITHUB_REPO = "Poly-107/PolySpeech"


def parsear_version(version_str: str) -> tuple[int, ...]:
    limpio = re.sub(r"^[vV]", "", str(version_str or "").strip())
    numeros = re.findall(r"\d+", limpio)
    if not numeros:
        return (0, 0, 0)
    return tuple(int(n) for n in numeros)


def hay_actualizacion_disponible(version_actual: str, version_remota: str) -> bool:
    if not str(version_remota or "").strip():
        return False
    return parsear_version(version_remota) > parsear_version(version_actual)