import json
import re
import socket
import threading
import time
import websocket


class ChatReaderManager:
    def __init__(self, mensaje_callback, log_callback):
        self.on_message = mensaje_callback
        self.log = log_callback
        self.running = False
        self.current_config = {}

        self.twitch_socket = None
        self.kick_ws = None
        self.yt_chat = None

        self._restarting_lock = threading.Lock()
        self._last_restart_time = 0

    def start(self, config):
        self.running = True
        self.current_config = config

        if config.get("twitch_channel"):
            threading.Thread(
                target=self._run_twitch,
                args=(config["twitch_channel"],),
                daemon=True,
            ).start()
        if config.get("kick_chatroom_id"):
            threading.Thread(
                target=self._run_kick,
                args=(str(config["kick_chatroom_id"]).strip(),),
                daemon=True,
            ).start()
        if config.get("youtube_video_id"):
            threading.Thread(
                target=self._run_youtube,
                args=(config["youtube_video_id"].strip(),),
                daemon=True,
            ).start()

    def stop(self):
        self.running = False
        self._cerrar_sockets()

    def _cerrar_sockets(self):
        if self.twitch_socket:
            try:
                self.twitch_socket.shutdown(socket.SHUT_RDWR)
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
        if not self.running:
            return

        with self._restarting_lock:
            ahora = time.time()
            if ahora - self._last_restart_time < 5.0:
                return
            self._last_restart_time = ahora

            self.log("Sistema", f"Corte detectado en [{origen}] ({razon}). Reiniciando servicios en 3s...")
            self._cerrar_sockets()

            def tarea_reinicio():
                time.sleep(3)
                if self.running:
                    self.log("Sistema", "Relanzando lectores de chat sincronizados...")
                    self.start(self.current_config)

            threading.Thread(target=tarea_reinicio, daemon=True).start()

    def _run_twitch(self, canal):
        s = None
        try:
            s = socket.socket()
            s.settimeout(1.0)
            self.twitch_socket = s
            s.connect(("irc.chat.twitch.tv", 6667))
            s.send(f"NICK justinfan9876\r\n".encode("utf-8"))
            s.send(f"JOIN #{canal}\r\n".encode("utf-8"))
            self.log("Twitch", f"Conectado a #{canal}")

            while self.running:
                try:
                    resp = s.recv(2048).decode("utf-8", errors="ignore")
                except socket.timeout:
                    continue
                except (socket.error, OSError):
                    break

                if not resp:
                    break

                if resp.startswith("PING"):
                    s.send("PONG :tmi.twitch.tv\r\n".encode("utf-8"))
                    continue

                match = re.search(r":(\w+)!\w+@\w+\.tmi\.twitch\.tv PRIVMSG #\w+ :(.*)", resp)
                if match:
                    self.on_message("Twitch", match.group(1), match.group(2).strip())

            if self.running:
                self._solicitar_reinicio_global("Twitch", "Socket cerrado inesperadamente")

        except Exception as e:
            if self.running:
                self.log("Error", f"Twitch: {e}")
                self._solicitar_reinicio_global("Twitch", str(e))
        finally:
            if s:
                try:
                    s.close()
                except Exception:
                    pass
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
            if not self.running:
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
            if self.running:
                self.log("Error", f"Kick Socket: {error}")
                self._solicitar_reinicio_global("Kick", str(error))

        def on_close(ws, close_status_code, close_msg):
            if self.running:
                self._solicitar_reinicio_global("Kick", "WebSocket cerrado")

        try:
            self.kick_ws = websocket.WebSocketApp(
                url,
                on_open=on_open,
                on_message=on_message,
                on_error=on_error,
                on_close=on_close,
            )
            self.kick_ws.run_forever()
        except Exception as e:
            if self.running:
                self._solicitar_reinicio_global("Kick", str(e))
        finally:
            self.kick_ws = None
            self.log("Debug", "WebSocket Kick cerrado.")

    def _run_youtube(self, v_id):
        if not v_id:
            return

        try:
            import pytchat
        except Exception as e:
            self.log("Error", f"No se pudo cargar pytchat: {e}")
            return

        try:
            self.yt_chat = pytchat.create(video_id=v_id, interruptable=False)
            self.log("YouTube", f"Conectado a video {v_id}")

            inicio_timestamp = time.time() * 1000
            primer_ciclo = True

            while self.running and self.yt_chat and self.yt_chat.is_alive():
                for c in self.yt_chat.get().sync_items():
                    if primer_ciclo:
                        continue
                    if getattr(c, "timestamp", 0) >= inicio_timestamp:
                        self.on_message("YouTube", c.author.name, c.message)

                primer_ciclo = False
                time.sleep(1)

            if self.running:
                self._solicitar_reinicio_global("YouTube", "Sesión de chat finalizada o caída")

        except Exception as e:
            if self.running:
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