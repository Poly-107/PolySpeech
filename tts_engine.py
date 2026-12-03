import queue
import winreg
import pythoncom
import win32com.client


class TTSEngine:
    def __init__(self, log_func=None):
        self.tts_queue = queue.Queue()
        self.muted = False
        self.log = log_func or (lambda tag, msg: None)
        self.voices_dict = self.obtener_voces()
        self.voice_names = list(self.voices_dict.keys())

    def obtener_voces(self):
        voces = {}
        rutas = [
            r"SOFTWARE\Microsoft\Speech\Voices\Tokens",
            r"SOFTWARE\Microsoft\Speech_OneCore\Voices\Tokens",
        ]
        for ruta in rutas:
            try:
                key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, ruta)
                num = winreg.QueryInfoKey(key)[0]
                for i in range(num):
                    subkey_name = winreg.EnumKey(key, i)
                    subkey = winreg.OpenKey(key, subkey_name)
                    try:
                        nombre, _ = winreg.QueryValueEx(subkey, "")
                    except Exception:
                        nombre = subkey_name
                    token_path = f"HKEY_LOCAL_MACHINE\\{ruta}\\{subkey_name}"
                    if nombre not in voces:
                        voces[nombre] = token_path
                    winreg.CloseKey(subkey)
                winreg.CloseKey(key)
            except Exception:
                continue
        return voces

    def set_muted(self, estado: bool):
        self.muted = estado

    def limpiar_cola(self):
        descartados = 0
        while not self.tts_queue.empty():
            try:
                self.tts_queue.get_nowait()
                self.tts_queue.task_done()
                descartados += 1
            except queue.Empty:
                break
        return descartados

    def encolar(self, texto, voz, rate, vol):
        self.tts_queue.put((texto, voz, rate, vol))

    def worker_loop(self):
        pythoncom.CoInitialize()
        self.log("TTS", "Hilo TTS inicializado con COM.")

        sp_voice = None
        try:
            sp_voice = win32com.client.Dispatch("SAPI.SpVoice")
            self.log("TTS", "Objeto SAPI.SpVoice listo.")
        except Exception as e:
            self.log("Error", f"No se pudo crear SAPI.SpVoice: {e}")

        while True:
            item = self.tts_queue.get()
            if item is None:
                self.log("TTS", "Señal de apagado de worker recibida.")
                break

            texto, voz_solicitada, rate, vol = item
            pendientes = self.tts_queue.qsize()

            self.log("TTS", f"Extrayendo mensaje (Restantes en cola: {pendientes}): '{texto}'")

            if self.muted:
                self.log("TTS", "Voz silenciada. Mensaje descartado.")
                self.tts_queue.task_done()
                continue

            if sp_voice is None:
                self.log("Error", "SAPI.SpVoice no está disponible.")
                self.tts_queue.task_done()
                continue

            try:
                if voz_solicitada and voz_solicitada != "Por Defecto":
                    token_path = self.voices_dict.get(voz_solicitada)
                    if token_path:
                        tokens = sp_voice.GetVoices()
                        encontrado = False
                        for i in range(tokens.Count):
                            t = tokens.Item(i)
                            if t.Id == token_path or voz_solicitada.lower() in t.GetDescription().lower():
                                sp_voice.Voice = t
                                encontrado = True
                                break
                        if encontrado:
                            self.log("Debug", f"Voz cambiada a: {voz_solicitada}")
                        else:
                            self.log("Debug", f"Token no encontrado para {voz_solicitada}, usando predeterminada.")

                r_val = float(rate)
                rate_normalizado = int((r_val - 165) / 10) if r_val > 10 else int(r_val)
                sp_voice.Rate = max(-10, min(10, rate_normalizado))

                v_val = float(vol)
                vol_normalizado = int(v_val * 100) if v_val <= 1.0 else int(v_val)
                sp_voice.Volume = max(0, min(100, vol_normalizado))

                self.log("TTS", f"Reproduciendo audio (Rate: {sp_voice.Rate}, Vol: {sp_voice.Volume})")
                sp_voice.Speak(str(texto), 0)

            except Exception as e:
                self.log("Error", f"Fallo en sp_voice.Speak: {e}")
                try:
                    del sp_voice
                    sp_voice = win32com.client.Dispatch("SAPI.SpVoice")
                    self.log("TTS", "Objeto SAPI.SpVoice reiniciado.")
                except Exception:
                    pass
            finally:
                self.tts_queue.task_done()

        pythoncom.CoUninitialize()