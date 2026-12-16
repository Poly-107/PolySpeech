import json
import re
import socket
import threading
import time
import urllib.request
import websocket


def resolver_video_id_youtube(entrada: str) -> str | None:
    valor = (entrada or "").strip()
    if not valor:
        return None

    if re.fullmatch(r"[A-Za-z0-9_-]{11}", valor):
        return valor

    m_url = re.search(r"(?:v=|youtu\.be/|/live/)([A-Za-z0-9_-]{11})", valor)
    if m_url:
        return m_url.group(1)

    if valor.startswith("http"):
        base = valor.rstrip("/")
        url_live = base if base.endswith("/live") else f"{base}/live"
    elif valor.startswith("UC") and len(valor) >= 20:
        url_live = f"https://www.youtube.com/channel/{valor}/live"
    else:
        handle = valor if valor.startswith("@") else f"@{valor}"
        url_live = f"https://www.youtube.com/{handle}/live"

    req = urllib.request.Request(
        url_live,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read().decode("utf-8", errors="ignore")

    if '"isLive":true' not in html and '"isUpcoming":true' not in html:
        return None

    m_canon = re.search(
        r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([A-Za-z0-9_-]{11})"',
        html,
    )
    if m_canon:
        return m_canon.group(1)

    m_vid = re.search(r'"videoId":"([A-Za-z0-9_-]{11})"', html)
    return m_vid.group(1) if m_vid else None


class ChatReaderManager:
    def __init__(self, mensaje_callback, log_callback):
        self.on_message = mensaje_callback
        self.log = log_callback
        self.running = False
        self.current_config = {}
        self._stop_event = threading.Event()
        self._manual_stop_event = threading.Event()

        self.twitch_socket = None
        self.kick_ws = None
        self.yt_chat = None

        self._restarting_lock = threading.Lock()
        self._last_restart_time = 0

    def start(self, config):
        if self.running:
            return
        self._manual_stop_event.clear()
        self._stop_event.clear()
        self.running = True
        if config:
            self.current_config = dict(config)

        twitch_channel = str(self.current_config.get("twitch_channel") or "").strip().lower()
        if twitch_channel:
            threading.Thread(
                target=self._run_twitch,
                args=(twitch_channel,),
                daemon=True,
            ).start()

        kick_room_id = str(self.current_config.get("kick_chatroom_id") or "").strip()
        if kick_room_id:
            threading.Thread(
                target=self._run_kick,
                args=(kick_room_id,),
                daemon=True,
            ).start()

        yt_target = str(self.current_config.get("youtube_video_id") or "").strip()
        if yt_target:
            threading.Thread(
                target=self._run_youtube,
                args=(yt_target,),
                daemon=True,
            ).start()

    def stop(self):
        self._manual_stop_event.set()
        self.running = False
        self._stop_event.set()
        self._cerrar_sockets()

    def _cerrar_sockets(self):
        if self.twitch_socket:
            try:
                self.twitch_socket.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                self.twitch_socket.close()
            except Exception:
                pass
            self.twitch_socket = None

        if self.kick_ws:
            try:
                self.kick_ws.close()
            except Exception:
                pass
            self.kick_ws = None

        if self.yt_chat:
            try:
                self.yt_chat.terminate()
            except Exception:
                pass
            self.yt_chat = None

    def _solicitar_reinicio_global(self, origen, razon="Desconexión"):
        if not self.running or self._manual_stop_event.is_set():
            return

        with self._restarting_lock:
            ahora = time.time()
            if ahora - self._last_restart_time < 5.0:
                return
            self._last_restart_time = ahora

            self.log("Sistema", f"Corte detectado en [{origen}] ({razon}). Reiniciando servicios en 3s...")
            self.running = False
            self._stop_event.set()
            self._cerrar_sockets()
            cfg_snapshot = dict(self.current_config)

            def tarea_reinicio():
                if self._manual_stop_event.wait(3):
                    return
                if not self._manual_stop_event.is_set() and not self.running:
                    self.log("Sistema", "Relanzando lectores de chat sincronizados...")
                    self.start(cfg_snapshot)

            threading.Thread(target=tarea_reinicio, daemon=True).start()

    def _run_twitch(self, canal):
        s = None
        try:
            s = socket.socket()
            s.settimeout(1.0)
            self.twitch_socket = s
            s.connect(("irc.chat.twitch.tv", 6667))
            s.send(b"NICK justinfan9876\r\n")
            s.send(f"JOIN #{canal}\r\n".encode("utf-8"))
            self.log("Twitch", f"Conectado a #{canal}")

            while self.running and not self._stop_event.is_set():
                try:
                    resp = s.recv(2048).decode("utf-8", errors="ignore")
                except socket.timeout:
                    continue
                except (socket.error, OSError):
                    break

                if not resp:
                    break

                if resp.startswith("PING"):
                    try:
                        s.send(b"PONG :tmi.twitch.tv\r\n")
                    except Exception:
                        break
                    continue

                for linea in resp.splitlines():
                    match = re.search(r":(\w+)!\w+@\w+\.tmi\.twitch\.tv PRIVMSG #\w+ :(.*)", linea)
                    if match:
                        self.on_message("Twitch", match.group(1), match.group(2).strip())

            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self._solicitar_reinicio_global("Twitch", "Socket cerrado inesperadamente")

        except Exception as e:
            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self.log("Error", f"Twitch: {e}")
                self._solicitar_reinicio_global("Twitch", str(e))
        finally:
            if s:
                try:
                    s.close()
                except Exception:
                    pass
            if self.twitch_socket is s:
                self.twitch_socket = None
            self.log("Debug", "Socket Twitch cerrado.")

    def _run_kick(self, room_id):
        if not room_id:
            return

        url = "wss://ws-us2.pusher.com/app/34bf7a0ff419a2a775b9?protocol=7&client=js&version=8.4.0-rc2&flash=false"

        def enviar_sub(ws):
            ws.send(
                json.dumps(
                    {
                        "event": "pusher:subscribe",
                        "data": {"auth": "", "channel": f"chatrooms.{room_id}.v2"},
                    }
                )
            )

        def on_open(ws):
            enviar_sub(ws)

        def on_message(ws, msg):
            if not self.running or self._stop_event.is_set():
                ws.close()
                return
            try:
                if isinstance(msg, bytes):
                    msg = msg.decode("utf-8", errors="replace")

                data = json.loads(msg)
                event = data.get("event", "")

                if event == "pusher:connection_established":
                    enviar_sub(ws)
                    return
                if event == "pusher_internal:subscription_succeeded":
                    self.log("Kick", f"Suscripción activa al chatroom {room_id}")
                    return
                if event == "pusher:ping":
                    ws.send(json.dumps({"event": "pusher:pong", "data": {}}))
                    return

                if "ChatMessageEvent" in event or "message" in event:
                    raw_data = data.get("data", "{}")
                    info = json.loads(raw_data) if isinstance(raw_data, str) else raw_data
                    sender = (
                        info.get("sender", {}).get("username")
                        or info.get("user", {}).get("username")
                        or "KickUser"
                    )
                    content = info.get("content", "")
                    if content:
                        self.on_message("Kick", sender, content)
            except Exception as e:
                self.log("Error", f"Kick Parse: {e}")

        def on_error(ws, error):
            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self.log("Error", f"Kick Socket: {error}")
                self._solicitar_reinicio_global("Kick", str(error))

        def on_close(ws, close_status_code, close_msg):
            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self._solicitar_reinicio_global("Kick", "WebSocket cerrado")

        try:
            ws_app = websocket.WebSocketApp(
                url,
                on_open=on_open,
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
            )
            self.kick_ws = ws_app
            ws_app.run_forever()
        except Exception as e:
            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self._solicitar_reinicio_global("Kick", str(e))
        finally:
            if self.kick_ws is ws_app:
                self.kick_ws = None
            self.log("Debug", "WebSocket Kick cerrado.")

    def _run_youtube(self, yt_target):
        if not yt_target:
            return

        try:
            import pytchat
        except Exception as e:
            self.log("Error", f"No se pudo cargar pytchat: {e}")
            return

        try:
            v_id = None
            while self.running and not self._stop_event.is_set() and not v_id:
                try:
                    v_id = resolver_video_id_youtube(yt_target)
                    if not v_id:
                        self.log("YouTube", "Sin directo activo detectado aún. Reintentando en 12s...")
                        self._stop_event.wait(12)
                except Exception as e:
                    self.log("Error", f"YouTube resolver error: {e}")
                    self._stop_event.wait(12)

            if not self.running or self._stop_event.is_set() or not v_id:
                return

            self.yt_chat = pytchat.create(video_id=v_id, interruptable=False)
            self.log("YouTube", f"Conectado a video {v_id}")

            inicio_timestamp = time.time() * 1000
            primer_ciclo = True

            while self.running and not self._stop_event.is_set() and self.yt_chat and self.yt_chat.is_alive():
                for c in self.yt_chat.get().sync_items():
                    if primer_ciclo:
                        continue
                    if getattr(c, "timestamp", 0) >= inicio_timestamp:
                        self.on_message("YouTube", c.author.name, c.message)

                primer_ciclo = False
                self._stop_event.wait(1.0)

            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self._solicitar_reinicio_global("YouTube", "Sesión de chat finalizada o caída")

        except Exception as e:
            if self.running and not self._stop_event.is_set() and not self._manual_stop_event.is_set():
                self.log("Error", f"YouTube: {e}")
                self._solicitar_reinicio_global("YouTube", str(e))
        finally:
            if self.yt_chat:
                try:
                    self.yt_chat.terminate()
                except Exception:
                    pass
                self.yt_chat = None
            self.log("Debug", "Lector YouTube cerrado.")