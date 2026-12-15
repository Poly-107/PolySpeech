import datetime
import hashlib
import hmac
import html
import http.cookies
import http.server
import json
import secrets
import socket
import string
import threading
import time
from urllib.parse import parse_qs, urlparse

import config_manager as cm

DEFAULT_WEB_PORT = 8765
DEFAULT_CLIENT_NOTIFY_COOLDOWN = 600.0
REMEMBER_DEVICE_MAX_AGE = 30 * 24 * 60 * 60  # 30 días (2592000 segundos)
ALPHANUM_CHARS = string.ascii_letters + string.digits


def generar_token_sesion(longitud: int = 6) -> str:
    return "".join(secrets.choice(ALPHANUM_CHARS) for _ in range(max(4, int(longitud))))


def obtener_ip_local() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _firmar_payload(exp_epoch: int, modo: str, secret: str) -> str:
    payload = f"{exp_epoch}:{modo}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{exp_epoch}.{modo}.{sig}"


def _parsear_y_verificar_cookie(valor_cookie: str, secret: str) -> tuple[bool, str, int]:
    if not valor_cookie or not secret:
        return False, "", 0
    partes = valor_cookie.strip().split(".")
    if len(partes) != 3:
        return False, "", 0
    exp_str, modo, sig_recibida = partes
    if modo not in ("remember", "session"):
        return False, "", 0
    try:
        exp_epoch = int(exp_str)
    except ValueError:
        return False, "", 0
    if exp_epoch <= int(time.time()):
        return False, modo, exp_epoch
    payload = f"{exp_epoch}:{modo}".encode("utf-8")
    sig_esperada = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig_recibida, sig_esperada):
        return False, modo, exp_epoch
    return True, modo, exp_epoch


def render_login_page(error_msg: str = "") -> str:
    error_html = ""
    if error_msg:
        error_html = f'<div class="err">{html.escape(error_msg)}</div>'

    return f"""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PolySpeech · Acceso Remoto</title>
<style>
  :root {{
    --bg: #121212;
    --card: #1c1c1e;
    --text: #f1f3f5;
    --muted: #9aa0a6;
    --border: #2c2c2e;
    --accent: #38bdf8;
    --accent-hover: #0284c7;
    --err: #ff5555;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    display: flex;
    align-items: center;
    justify-content: center;
    min-height: 100dvh;
    padding: 16px;
  }}
  .box {{
    width: 100%;
    max-width: 360px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 24px 20px;
    text-align: center;
  }}
  h1 {{
    font-size: 1.15rem;
    font-weight: 700;
    margin-bottom: 6px;
  }}
  p {{
    font-size: 0.88rem;
    color: var(--muted);
    margin-bottom: 18px;
  }}
  input[type="text"] {{
    width: 100%;
    background: #141416;
    color: #ffffff;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px;
    font-family: Consolas, monospace;
    font-size: 1.35rem;
    font-weight: 700;
    letter-spacing: 0.25em;
    text-align: center;
    outline: none;
    margin-bottom: 12px;
  }}
  input[type="text"]:focus {{
    border-color: var(--accent);
  }}
  .remember-row {{
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    font-size: 0.85rem;
    color: var(--muted);
    margin-bottom: 16px;
    cursor: pointer;
    user-select: none;
  }}
  .remember-row input[type="checkbox"] {{
    width: 16px;
    height: 16px;
    accent-color: var(--accent);
    cursor: pointer;
  }}
  button {{
    width: 100%;
    background: var(--accent);
    color: #081018;
    border: none;
    border-radius: 10px;
    padding: 11px 16px;
    font-size: 0.95rem;
    font-weight: 700;
    cursor: pointer;
  }}
  button:hover {{
    background: var(--accent-hover);
    color: #ffffff;
  }}
  .err {{
    background: rgba(255, 85, 85, 0.12);
    border: 1px solid rgba(255, 85, 85, 0.4);
    color: var(--err);
    border-radius: 8px;
    padding: 8px 10px;
    font-size: 0.84rem;
    margin-bottom: 14px;
  }}
</style>
</head>
<body>
  <main class="box">
    <h1>PolySpeech · Chat Remoto</h1>
    <p>Ingresa el token de sesión de 6 caracteres para ver el chat.</p>
    {error_html}
    <form method="POST" action="/auth" autocomplete="off">
      <input
        type="text"
        name="token"
        maxlength="6"
        minlength="6"
        placeholder="••••••"
        autofocus
        required
      >
      <label class="remember-row">
        <input type="checkbox" name="remember" value="1">
        <span>Recordar este dispositivo (30 días)</span>
      </label>
      <button type="submit">Entrar</button>
    </form>
  </main>
</body>
</html>
"""


HTML_CHAT_PAGE = """<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PolySpeech · Chat Local</title>
<style>
  :root {
    --bg: #121212;
    --card: #1c1c1e;
    --text: #f1f3f5;
    --muted: #9aa0a6;
    --border: #2c2c2e;
    --twitch: #a970ff;
    --kick: #53fc18;
    --youtube: #ff4e4e;
    --sistema: #38bdf8;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    display: flex;
    flex-direction: column;
    height: 100dvh;
  }
  header {
    background: var(--card);
    border-bottom: 1px solid var(--border);
    padding: 12px 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  header h1 {
    font-size: 1rem;
    font-weight: 700;
  }
  .status {
    font-size: 0.78rem;
    color: #53fc18;
    white-space: nowrap;
  }
  .status.offline { color: #ff5555; }
  #chat-list {
    flex: 1;
    overflow-y: auto;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .msg {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 10px 12px;
    line-height: 1.4;
    word-break: break-word;
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.82rem;
    margin-bottom: 4px;
  }
  .plat {
    font-family: Consolas, monospace;
    font-weight: 700;
    font-size: 0.76rem;
    padding: 2px 6px;
    border-radius: 5px;
    background: rgba(255,255,255,0.06);
  }
  .plat.Twitch { color: var(--twitch); }
  .plat.Kick { color: var(--kick); }
  .plat.YouTube { color: var(--youtube); }
  .plat.Sistema { color: var(--sistema); }
  .user { font-weight: 700; color: #ffffff; }
  .time { margin-left: auto; color: var(--muted); font-size: 0.72rem; }
  .body { font-size: 0.96rem; color: var(--text); }
  .empty {
    color: var(--muted);
    text-align: center;
    margin-top: 32px;
    font-size: 0.92rem;
  }
</style>
</head>
<body>
  <header>
    <h1>PolySpeech · Chat Remoto</h1>
    <span id="status" class="status">Conectado</span>
  </header>
  <main id="chat-list">
    <div id="empty" class="empty">Esperando mensajes del chat...</div>
  </main>

<script>
  const chatList = document.getElementById("chat-list");
  const emptyEl = document.getElementById("empty");
  const statusEl = document.getElementById("status");
  let lastId = 0;
  let forbiddenStreak = 0;

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderMessage(m) {
    if (emptyEl && emptyEl.parentNode) {
      emptyEl.remove();
    }
    const nearBottom = chatList.scrollHeight - chatList.scrollTop - chatList.clientHeight < 90;
    const div = document.createElement("div");
    div.className = "msg";
    const platClass = ["Twitch", "Kick", "YouTube", "Sistema"].includes(m.platform) ? m.platform : "";
    div.innerHTML = `
      <div class="meta">
        <span class="plat ${platClass}">[${escapeHtml(m.platform)}]</span>
        <span class="user">${escapeHtml(m.user)}</span>
        <span class="time">${escapeHtml(m.time)}</span>
      </div>
      <div class="body">${escapeHtml(m.message)}</div>
    `;
    chatList.appendChild(div);
    if (nearBottom) {
      chatList.scrollTop = chatList.scrollHeight;
    }
  }

  async function pollMessages() {
    try {
      const res = await fetch(`/api/messages?since=${lastId}`, {
        cache: "no-store",
        credentials: "same-origin",
      });
      if (res.status === 403) {
        forbiddenStreak += 1;
        statusEl.textContent = "Verificando acceso...";
        statusEl.classList.add("offline");
        if (forbiddenStreak >= 3) {
          window.location.replace("/");
        }
        return;
      }
      if (!res.ok) throw new Error("HTTP " + res.status);
      forbiddenStreak = 0;
      const data = await res.json();
      statusEl.textContent = "Conectado";
      statusEl.classList.remove("offline");
      if (Array.isArray(data.messages)) {
        for (const m of data.messages) {
          renderMessage(m);
          if (typeof m.id === "number" && m.id > lastId) {
            lastId = m.id;
          }
        }
      }
    } catch (e) {
      statusEl.textContent = "Sin conexión";
      statusEl.classList.add("offline");
    }
  }

  pollMessages();
  setInterval(pollMessages, 1000);
</script>
</body>
</html>
"""


class LocalChatWebServer:
    def __init__(
        self,
        port: int = DEFAULT_WEB_PORT,
        log_func=None,
        notify_cooldown: float = DEFAULT_CLIENT_NOTIFY_COOLDOWN,
    ):
        self.port = int(port or DEFAULT_WEB_PORT)
        self.log_func = log_func
        self.notify_cooldown = float(notify_cooldown)
        self._lock = threading.Lock()
        self._messages: list[dict] = []
        self._next_id = 1
        self._server: http.server.ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._seen_clients: dict[str, float] = {}
        self._last_debug_log: dict[str, float] = {}
        self.session_token: str = ""
        self._cookie_secret: str = ""
        self._active_session_cookies: set[str] = set()
        self.running = False

    def _log(self, etiqueta: str, msg: str):
        if callable(self.log_func):
            self.log_func(etiqueta, msg)

    def _log_debug_throttled(self, clave: str, msg: str, min_interval: float = 5.0):
        ahora = time.monotonic()
        with self._lock:
            prev = self._last_debug_log.get(clave, 0.0)
            if ahora - prev < min_interval:
                return
            self._last_debug_log[clave] = ahora
        self._log("Debug", msg)

    def _notificar_cliente_conectado(self, client_ip: str = ""):
        ip = (client_ip or "desconocido").strip()
        ahora = time.monotonic()
        debe_avisar = False

        with self._lock:
            ultima_vez = self._seen_clients.get(ip)
            if ultima_vez is None or (ahora - ultima_vez) >= self.notify_cooldown:
                debe_avisar = True
            self._seen_clients[ip] = ahora

        if debe_avisar:
            self._log("Sistema", "Se conectó un dispositivo al chat remoto.")

    def _asegurar_secreto_cookie(self) -> str:
        with self._lock:
            if len(self._cookie_secret) >= 32:
                return self._cookie_secret

        cfg = cm.cargar_config()
        secret = str(cfg.get("remote_cookie_secret") or "").strip()
        if len(secret) < 32:
            secret = secrets.token_hex(32)
            cfg["remote_cookie_secret"] = secret
            cm.guardar_config(cfg)
            self._log_debug_throttled("secret_init", "Generada nueva clave secreta para cookies remotas.", 1.0)
        with self._lock:
            self._cookie_secret = secret
        return secret

    def _emitir_cookie_auth(self, recordar: bool = False) -> str:
        secret = self._asegurar_secreto_cookie()
        ahora = int(time.time())
        if recordar:
            exp = ahora + REMEMBER_DEVICE_MAX_AGE
            firmada = _firmar_payload(exp, "remember", secret)
            self._log_debug_throttled("cookie_set", "Emitida cookie 'recuerdame' (30 días).", 1.0)
            return f"polyspeech_auth={firmada}; Path=/; Max-Age={REMEMBER_DEVICE_MAX_AGE}; HttpOnly; SameSite=Lax"

        exp_sesion = ahora + (24 * 60 * 60)
        firmada_sesion = _firmar_payload(exp_sesion, "session", secret)
        with self._lock:
            self._active_session_cookies.add(firmada_sesion)
        self._log_debug_throttled("cookie_set", "Emitida cookie de sesión temporal.", 1.0)
        return f"polyspeech_auth={firmada_sesion}; Path=/; HttpOnly; SameSite=Lax"

    def _cookie_valida(self, cookie_header: str, client_ip: str = "") -> bool:
        ip = (client_ip or "desconocida").strip()
        if not self.running:
            self._log_debug_throttled(f"not_running:{ip}", f"Cookie rechazada ({ip}): servidor apagado.", 3600.0)
            return False
        if not cookie_header:
            self._log_debug_throttled(f"no_hdr:{ip}", f"Sin cabecera Cookie en petición desde {ip}.", 3600.0)
            return False

        cookie = http.cookies.SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception as e:
            self._log_debug_throttled(f"parse_err:{ip}", f"Error al leer Cookie desde {ip}: {e}", 3600.0)
            return False

        morsel = cookie.get("polyspeech_auth")
        if not morsel:
            self._log_debug_throttled(f"no_cookie:{ip}", f"No se encontró cookie 'polyspeech_auth' desde {ip}.", 3600.0)
            return False

        valor = (morsel.value or "").strip()
        secret = self._asegurar_secreto_cookie()
        with self._lock:
            es_sesion_actual = valor in self._active_session_cookies

        valida, modo, exp_epoch = _parsear_y_verificar_cookie(valor, secret)
        if not valida:
            self._log_debug_throttled(
                f"invalid_sig:{ip}",
                f"Cookie 'polyspeech_auth' inválida o expirada desde {ip} (modo={modo or 'desconocido'}).",
                3600.0,
            )
            return False

        if modo == "remember":
            self._log_debug_throttled(
                f"remember_ok:{ip}",
                f"Dispositivo recordado autorizado desde {ip} (vence {datetime.datetime.fromtimestamp(exp_epoch).strftime('%Y-%m-%d %H:%M')}).",
                3600.0,
            )
            return True

        if not es_sesion_actual:
            self._log_debug_throttled(
                f"old_session:{ip}",
                f"Cookie de sesión anterior rechazada desde {ip} tras reinicio del servidor.",
                3600.0,
            )
            return False

        self._log_debug_throttled(f"session_ok:{ip}", f"Cookie de sesión activa válida desde {ip}.", 3600.0)
        return True

    def get_token(self) -> str:
        with self._lock:
            return self.session_token if self.running else ""

    def get_url(self) -> str:
        ip = obtener_ip_local()
        return f"http://{ip}:{self.port}"

    def _token_sesion_valido(self, token_candidato: str) -> bool:
        if not token_candidato or not self.running:
            return False
        with self._lock:
            actual = self.session_token
        if not actual:
            return False
        return secrets.compare_digest(token_candidato.strip(), actual)

    def add_message(self, platform: str, user: str, message: str):
        now_str = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            item = {
                "id": self._next_id,
                "platform": str(platform or "Chat"),
                "user": str(user or "Anon"),
                "message": str(message or ""),
                "time": now_str,
            }
            self._next_id += 1
            self._messages.append(item)
            if len(self._messages) > 200:
                self._messages = self._messages[-200:]

    def get_messages_since(self, since_id: int) -> list[dict]:
        with self._lock:
            return [m for m in self._messages if m["id"] > since_id]

    def _build_handler(self):
        parent = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def _enviar_html(self, contenido_html: str, status: int = 200, cookie_str: str = ""):
                body = contenido_html.encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                if cookie_str:
                    self.send_header("Set-Cookie", cookie_str)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                parsed = urlparse(self.path)
                client_ip = self.client_address[0] if self.client_address else ""
                qs = parse_qs(parsed.query)

                if parsed.path in ("/", "/index.html"):
                    query_token = (qs.get("token", [""])[0] or "").strip()
                    recordar = qs.get("remember", ["0"])[0] in ("1", "true", "on")
                    cookie_ok = parent._cookie_valida(self.headers.get("Cookie", ""), client_ip=client_ip)
                    query_ok = parent._token_sesion_valido(query_token)

                    if not (query_ok or cookie_ok):
                        aviso = "Token inválido o expirado." if query_token else ""
                        self._enviar_html(render_login_page(aviso), status=200)
                        return

                    parent._notificar_cliente_conectado(client_ip)
                    cookie_hdr = parent._emitir_cookie_auth(recordar=recordar) if query_ok else ""
                    self._enviar_html(HTML_CHAT_PAGE, status=200, cookie_str=cookie_hdr)
                    return

                if parsed.path == "/api/messages":
                    if not parent._cookie_valida(self.headers.get("Cookie", ""), client_ip=client_ip):
                        self.send_response(403)
                        self.send_header("Content-Type", "application/json; charset=utf-8")
                        self.end_headers()
                        self.wfile.write(b'{"error":"forbidden"}')
                        return

                    try:
                        since_id = int(qs.get("since", ["0"])[0])
                    except ValueError:
                        since_id = 0
                    msgs = parent.get_messages_since(since_id)
                    payload = json.dumps({"messages": msgs}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return

                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                parsed = urlparse(self.path)
                if parsed.path != "/auth":
                    self.send_response(404)
                    self.end_headers()
                    return

                try:
                    content_length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    content_length = 0

                raw_body = self.rfile.read(min(content_length, 2048)).decode("utf-8", errors="ignore")
                form_data = parse_qs(raw_body)
                token_ingresado = (form_data.get("token", [""])[0] or "").strip()
                recordar = "remember" in form_data

                if parent._token_sesion_valido(token_ingresado):
                    self.send_response(303)
                    self.send_header("Set-Cookie", parent._emitir_cookie_auth(recordar=recordar))
                    self.send_header("Location", "/")
                    self.end_headers()
                    return

                self._enviar_html(
                    render_login_page("Token incorrecto. Verifica el código en PolySpeech."),
                    status=401,
                )

        return Handler

    def start(self, port: int | None = None) -> tuple[bool, str]:
        if self.running:
            return True, self.get_url()

        if port is not None:
            self.port = int(port)

        try:
            self._asegurar_secreto_cookie()
            nuevo_token = generar_token_sesion(6)
            handler_cls = self._build_handler()
            self._server = http.server.ThreadingHTTPServer(("0.0.0.0", self.port), handler_cls)
            self._server.daemon_threads = True
            with self._lock:
                self.session_token = nuevo_token
                self._active_session_cookies.clear()
            self.running = True
            self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
            self._thread.start()
            self._log("Sistema", "Servidor web de chat remoto iniciado.")
            return True, self.get_url()
        except Exception as e:
            with self._lock:
                self.session_token = ""
            self.running = False
            self._log("Error", f"No se pudo iniciar el servidor web de chat remoto: {e}")
            return False, str(e)

    def stop(self):
        was_running = self.running
        self.running = False
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        with self._lock:
            self.session_token = ""
            self._active_session_cookies.clear()
            self._seen_clients.clear()
        if was_running:
            self._log("Sistema", "Servidor web de chat remoto detenido.")