import datetime
import os
import random
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox
import tkinter.font as tkfont
import unicodedata
import customtkinter as ctk
from PIL import Image, ImageSequence, ImageTk

from chat_readers import ChatReaderManager
import config_manager as cm
from tts_engine import TTSEngine
from updater import consultar_ultima_version, descargar_y_aplicar_actualizacion
from version import APP_VERSION
from web_server import DEFAULT_WEB_PORT, LocalChatWebServer

PLATFORM_COLORS = {
    "Twitch": "#a970ff",
    "Kick": "#53fc18",
    "YouTube": "#ff4e4e",
    "Sistema": "#3b8ed0",
    "TTS": "#f59f00",
    "Debug": "#868e96",
    "Error": "#ff5555",
}

BASE_THEMES = {
    "Obsidian Dark": {
        "bg": "#121212",
        "panel": "#1a1a1a",
        "card": "#242424",
        "text": "#ffffff",
        "accent": "#1f6aa5",
        "accent_secondary": "#144870",
    },
    "Synthwave Neon": {
        "bg": "#0f051d",
        "panel": "#1a0b2e",
        "card": "#281245",
        "text": "#f3e8ff",
        "accent": "#b026ff",
        "accent_secondary": "#7216a6",
    },
    "Matrix Hacker": {
        "bg": "#050d08",
        "panel": "#0c1a10",
        "card": "#13281a",
        "text": "#a3e635",
        "accent": "#2b8a3e",
        "accent_secondary": "#1c5a28",
    },
    "Rose Pastel": {
        "bg": "#1f1318",
        "panel": "#2d1b23",
        "card": "#3f2631",
        "text": "#fce7f3",
        "accent": "#d63384",
        "accent_secondary": "#99215d",
    },
    "Deep Midnight": {
        "bg": "#080c16",
        "panel": "#0f172a",
        "card": "#1e293b",
        "text": "#e2e8f0",
        "accent": "#38bdf8",
        "accent_secondary": "#0284c7",
    },
}

CHAT_FIXED_BG = "#1e1e1e"
URL_REGEX = re.compile(
    r"(https?://\S+|www\.\S+|\b[a-zA-Z0-9.-]+\.[a-zA-Z]{2,6}/\S*)",
    re.IGNORECASE,
)


def sanitizar_texto_zalgo(texto):
    if not texto:
        return ""
    descompuesto = unicodedata.normalize("NFD", texto)
    limpio = []
    for c in descompuesto:
        cat = unicodedata.category(c)
        if cat != "Mn" or c in ("\u0303", "\u0301", "\u0300", "\u0308"):
            limpio.append(c)
    texto_filtrado = "".join(limpio)
    return unicodedata.normalize("NFC", texto_filtrado).strip()


def oscurecer_color(hex_color, factor=0.65):
    hex_color = hex_color.lstrip("#")
    r, g, b = tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))
    r = max(0, min(255, int(r * factor)))
    g = max(0, min(255, int(g * factor)))
    b = max(0, min(255, int(b * factor)))
    return f"#{r:02x}{g:02x}{b:02x}"


class PolySpeechApp(ctk.CTk):

    def __init__(self):
        super().__init__()
        self.title(f"PolySpeech v{APP_VERSION}")
        self.geometry("1100x840")
        ctk.set_appearance_mode("dark")

        self.protocol("WM_DELETE_WINDOW", self._on_close)

        self.config_data = cm.cargar_config()
        self.logs_dir = cm.asegurar_carpeta_logs(self.config_data)
        self.users_data = cm.cargar_usuarios()

        self.all_themes = BASE_THEMES.copy()
        custom_saved = self.config_data.get("custom_themes", {})
        self.all_themes.update(custom_saved)

        self.current_theme_name = self.config_data.get("theme_name", "Deep Midnight")
        if self.current_theme_name not in self.all_themes:
            self.current_theme_name = "Deep Midnight"
        self.theme = self.all_themes[self.current_theme_name].copy()

        self.usuario_seleccionado = None
        self.theme_window = None
        self.user_spam_tracker = {}
        self._hot_save_job = None
        self._remote_url_visible = False
        self._remote_token_visible = False

        self.media_frames = []
        self.media_frame_idx = 0
        self.media_anim_job = None
        self.is_animated = False

        self.chat_bg_img_raw = None
        self.chat_bg_photo = None
        self.chat_messages = []
        self.bg_canvas_id = None

        self.chat_font_plat = tkfont.Font(family="Consolas", size=12, weight="bold")
        self.chat_font_body = tkfont.Font(family="Segoe UI", size=11, weight="normal")

        self.chat_rendered_rows = []
        self.sel_anchor = None
        self.sel_cursor = None

        self.tts = TTSEngine(log_func=self.log_diagnostico)
        self.tts.set_muted(not self.config_data.get("tts_enabled", True))

        self.web_server = LocalChatWebServer(
            port=self.config_data.get("web_port", DEFAULT_WEB_PORT),
            log_func=self.log_diagnostico,
        )

        self.readers = ChatReaderManager(
            mensaje_callback=self.procesar_mensaje,
            log_callback=self.log_diagnostico,
        )

        self.crear_interfaz()
        self.aplicar_tema_global(self.current_theme_name)
        self.cargar_media(self.config_data.get("media_path", cm.DEFAULT_MEDIA))
        self.cargar_chat_bg(self.config_data.get("chat_bg_path", ""))
        self.log_diagnostico("Sistema", f"PolySpeech v{APP_VERSION} iniciado.")
        if self.config_data.get("remote_chat_enabled", False):
            self.web_server.start()
        self._refrescar_estado_remoto()

        threading.Thread(target=self.tts.worker_loop, daemon=True).start()

    def _on_close(self):
        if self._hot_save_job is not None:
            try:
                self.after_cancel(self._hot_save_job)
            except Exception:
                pass
            self._hot_save_job = None
        self.guardar_config(silencioso=True)
        if self.readers.running:
            self.readers.stop()
        if hasattr(self, "web_server") and self.web_server.running:
            self.web_server.stop()
        self.destroy()

    def _on_canvas_mousewheel(self, event):
        try:
            self.chat_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
            self._posicionar_fondo_fijo()
        except Exception:
            pass

    def _on_scrollbar_move(self, *args):
        try:
            self.chat_canvas.yview(*args)
            self._posicionar_fondo_fijo()
        except Exception:
            pass

    def _posicionar_fondo_fijo(self):
        if hasattr(self, "bg_canvas_id") and self.bg_canvas_id:
            try:
                x = self.chat_canvas.canvasx(0)
                y = self.chat_canvas.canvasy(0)
                self.chat_canvas.coords(self.bg_canvas_id, x, y)
            except Exception:
                pass

    def _copiar_al_portapapeles(self, texto):
        if not texto:
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(texto)
            self.update_idletasks()
            self.log_diagnostico("Sistema", "Texto copiado al portapapeles.")
        except Exception as e:
            self.log_diagnostico("Error", f"No se pudo copiar al portapapeles: {e}")

    def _toggle_remote_server(self):
        if not hasattr(self, "switch_remote_server"):
            return
        activo = bool(self.switch_remote_server.get())
        self.config_data["remote_chat_enabled"] = activo
        cm.guardar_config(self.config_data)
        if activo:
            self.web_server.start()
        else:
            self.web_server.stop()
        self._refrescar_estado_remoto()

    def _toggle_remote_url_visibility(self):
        self._remote_url_visible = not self._remote_url_visible
        self._refrescar_estado_remoto()

    def _copiar_url_remota(self):
        if not self.web_server.running:
            messagebox.showwarning("Chat Remoto", "El servidor de chat remoto está detenido.")
            return
        self._copiar_al_portapapeles(self.web_server.get_url())

    def _toggle_remote_token_visibility(self):
        self._remote_token_visible = not self._remote_token_visible
        self._refrescar_estado_remoto()

    def _copiar_token_remoto(self):
        token = self.web_server.get_token() if hasattr(self.web_server, "get_token") else ""
        if not self.web_server.running or not token:
            messagebox.showwarning("Chat Remoto", "El servidor de chat remoto está detenido.")
            return
        self._copiar_al_portapapeles(token)

    def _refrescar_estado_remoto(self):
        if not hasattr(self, "lbl_remote_status"):
            return
        if self.web_server.running:
            token = self.web_server.get_token() if hasattr(self.web_server, "get_token") else ""
            self.lbl_remote_status.configure(text="Estado: Activo", text_color="#53fc18")
            if self._remote_url_visible:
                self.lbl_remote_url.configure(text=self.web_server.get_url())
                self.btn_toggle_remote_url.configure(text="Ocultar URL")
            else:
                self.lbl_remote_url.configure(text="••••••••••••••••••••••")
                self.btn_toggle_remote_url.configure(text="Mostrar URL")

            if hasattr(self, "lbl_remote_token"):
                if self._remote_token_visible and token:
                    self.lbl_remote_token.configure(text=token)
                    self.btn_toggle_remote_token.configure(text="Ocultar Token")
                else:
                    self.lbl_remote_token.configure(text="••••••" if token else "No disponible")
                    self.btn_toggle_remote_token.configure(text="Mostrar Token")
        else:
            self.lbl_remote_status.configure(text="Estado: Detenido", text_color="#ff5555")
            self.lbl_remote_url.configure(text="No disponible")
            self.btn_toggle_remote_url.configure(text="Mostrar URL")
            if hasattr(self, "lbl_remote_token"):
                self.lbl_remote_token.configure(text="No disponible")
                self.btn_toggle_remote_token.configure(text="Mostrar Token")

    def _extraer_urls(self, texto):
        if not texto:
            return []
        return [match.group(0).rstrip(".,);!?]") for match in URL_REGEX.finditer(texto)]

    def _envolver_texto_en_lineas(self, texto, font_obj, max_width):
        if not texto:
            return [(0, 0, "")]

        lineas = []
        n = len(texto)
        i = 0

        while i < n:
            if texto[i] == "\n":
                lineas.append((i, i, ""))
                i += 1
                continue

            j = i
            ultimo_espacio = -1
            while j < n and texto[j] != "\n":
                if texto[j].isspace():
                    ultimo_espacio = j
                sub = texto[i : j + 1]
                if font_obj.measure(sub) > max_width and j > i:
                    break
                j += 1

            if j < n and texto[j] != "\n" and font_obj.measure(texto[i : j + 1]) > max_width:
                if ultimo_espacio > i:
                    fin_linea = ultimo_espacio
                    siguiente_inicio = ultimo_espacio + 1
                else:
                    fin_linea = j
                    siguiente_inicio = j
            else:
                fin_linea = j
                siguiente_inicio = j + 1 if (j < n and texto[j] == "\n") else j

            lineas.append((i, fin_linea, texto[i:fin_linea]))
            i = siguiente_inicio

        return lineas if lineas else [(0, 0, "")]

    def _char_idx_en_linea(self, texto_linea, start_char, x_base, cx, font_obj):
        if cx <= x_base or not texto_linea:
            return start_char

        rel_x = cx - x_base
        mejor_offset = 0
        mejor_dist = abs(rel_x)

        for k in range(1, len(texto_linea) + 1):
            w_sub = font_obj.measure(texto_linea[:k])
            dist = abs(rel_x - w_sub)
            if dist <= mejor_dist:
                mejor_dist = dist
                mejor_offset = k
            elif w_sub > rel_x:
                break

        return start_char + mejor_offset

    def _hit_test_chat(self, event):
        if not self.chat_rendered_rows:
            return None

        cx = self.chat_canvas.canvasx(event.x)
        cy = self.chat_canvas.canvasy(event.y)

        for m_idx, row in enumerate(self.chat_rendered_rows):
            for vline in row["visual_lines"]:
                if vline["y1"] <= cy <= vline["y2"]:
                    c_idx = self._char_idx_en_linea(
                        vline["text"], vline["start_char"], vline["x1"], cx, self.chat_font_body
                    )
                    return (m_idx, c_idx)

        if cy < self.chat_rendered_rows[0]["y1"]:
            return (0, 0)
        if cy > self.chat_rendered_rows[-1]["y2"]:
            last_idx = len(self.chat_rendered_rows) - 1
            return (last_idx, len(self.chat_rendered_rows[last_idx]["body_text"]))

        for m_idx, row in enumerate(self.chat_rendered_rows):
            if row["y1"] <= cy <= row["y2"]:
                last_vl = row["visual_lines"][-1]
                c_idx = self._char_idx_en_linea(
                    last_vl["text"], last_vl["start_char"], last_vl["x1"], cx, self.chat_font_body
                )
                return (m_idx, c_idx)

        return None

    def _normalizar_rango_seleccion(self):
        if self.sel_anchor is None or self.sel_cursor is None:
            return None
        if self.sel_anchor <= self.sel_cursor:
            return (self.sel_anchor, self.sel_cursor)
        return (self.sel_cursor, self.sel_anchor)

    def _obtener_texto_seleccionado(self):
        rango = self._normalizar_rango_seleccion()
        if not rango or not self.chat_rendered_rows:
            return ""
        (m1, c1), (m2, c2) = rango
        if (m1, c1) == (m2, c2):
            return ""

        m1 = max(0, min(m1, len(self.chat_rendered_rows) - 1))
        m2 = max(0, min(m2, len(self.chat_rendered_rows) - 1))

        if m1 == m2:
            body = self.chat_rendered_rows[m1]["body_text"]
            return body[max(0, c1) : min(len(body), c2)]

        partes = []
        for idx in range(m1, m2 + 1):
            row = self.chat_rendered_rows[idx]
            body = row["body_text"]
            if idx == m1:
                partes.append(body[max(0, c1) :])
            elif idx == m2:
                partes.append(body[: min(len(body), c2)])
            else:
                partes.append(body)
        return "\n".join(partes)

    def _dibujar_resaltado_seleccion(self):
        self.chat_canvas.delete("sel_highlight")
        rango = self._normalizar_rango_seleccion()
        if not rango or not self.chat_rendered_rows:
            return
        (m1, c1), (m2, c2) = rango
        if (m1, c1) == (m2, c2):
            return

        m1 = max(0, min(m1, len(self.chat_rendered_rows) - 1))
        m2 = max(0, min(m2, len(self.chat_rendered_rows) - 1))

        for m_idx in range(m1, m2 + 1):
            row = self.chat_rendered_rows[m_idx]
            body_len = len(row["body_text"])
            if body_len == 0:
                continue

            inicio = max(0, min(body_len, c1 if m_idx == m1 else 0))
            fin = max(0, min(body_len, c2 if m_idx == m2 else body_len))
            if fin <= inicio:
                continue

            for vline in row["visual_lines"]:
                v_start = vline["start_char"]
                v_end = vline["end_char"]
                seg_ini = max(inicio, v_start)
                seg_fin = min(fin, v_end)
                if seg_fin <= seg_ini:
                    continue

                texto_vl = vline["text"]
                rel_ini = seg_ini - v_start
                rel_fin = seg_fin - v_start

                rx1 = vline["x1"] + self.chat_font_body.measure(texto_vl[:rel_ini])
                rx2 = vline["x1"] + self.chat_font_body.measure(texto_vl[:rel_fin])
                if rx2 <= rx1:
                    rx2 = rx1 + 2

                rect_id = self.chat_canvas.create_rectangle(
                    rx1,
                    vline["y1"],
                    rx2,
                    vline["y2"],
                    fill="#1f6aa5",
                    outline="",
                    tags="sel_highlight",
                )
                self.chat_canvas.tag_lower(rect_id, row["msg_id"])

    def _on_chat_press(self, event):
        self.chat_canvas.focus_set()
        pos = self._hit_test_chat(event)
        if pos is None:
            self.sel_anchor = None
            self.sel_cursor = None
            self.chat_canvas.delete("sel_highlight")
            return
        self.sel_anchor = pos
        self.sel_cursor = pos
        self.chat_canvas.delete("sel_highlight")

    def _on_chat_drag(self, event):
        if self.sel_anchor is None:
            return
        pos = self._hit_test_chat(event)
        if pos is not None:
            self.sel_cursor = pos
            self._dibujar_resaltado_seleccion()

    def _on_chat_release(self, event):
        if self.sel_anchor is None:
            return
        pos = self._hit_test_chat(event)
        if pos is not None:
            self.sel_cursor = pos
            self._dibujar_resaltado_seleccion()

    def _on_chat_double_click(self, event):
        pos = self._hit_test_chat(event)
        if pos is None:
            return
        m_idx, c_idx = pos
        texto = self.chat_rendered_rows[m_idx]["body_text"]
        if not texto:
            return

        c_idx = max(0, min(c_idx, len(texto) - 1))
        if texto[c_idx].isspace():
            return

        ini = c_idx
        while ini > 0 and not texto[ini - 1].isspace():
            ini -= 1
        fin = c_idx
        while fin < len(texto) and not texto[fin].isspace():
            fin += 1

        self.sel_anchor = (m_idx, ini)
        self.sel_cursor = (m_idx, fin)
        self._dibujar_resaltado_seleccion()

    def _copiar_seleccion_chat(self, event=None):
        texto = self._obtener_texto_seleccionado()
        if texto:
            self._copiar_al_portapapeles(texto)
            return "break"

    def _on_chat_right_click(self, event):
        seleccion = self._obtener_texto_seleccionado()
        pos = self._hit_test_chat(event)
        texto_linea = ""
        if pos is not None:
            texto_linea = self.chat_rendered_rows[pos[0]]["full_text"]

        urls = self._extraer_urls(seleccion or texto_linea)

        menu = tk.Menu(
            self,
            tearoff=0,
            bg="#242424",
            fg="#ffffff",
            activebackground="#1f6aa5",
            activeforeground="#ffffff",
        )
        if seleccion:
            menu.add_command(
                label="Copiar selección",
                command=lambda s=seleccion: self._copiar_al_portapapeles(s),
            )
        if texto_linea:
            menu.add_command(
                label="Copiar mensaje completo",
                command=lambda l=texto_linea: self._copiar_al_portapapeles(l),
            )
        for idx, url in enumerate(urls, start=1):
            etiqueta = f"Copiar enlace #{idx}" if len(urls) > 1 else "Copiar enlace"
            menu.add_command(
                label=etiqueta,
                command=lambda link=url: self._copiar_al_portapapeles(link),
            )

        if menu.index("end") is None:
            return

        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def log_chat(self, origen, usuario, mensaje):
        try:
            self.after(0, self._append_chat, origen, usuario, mensaje)
        except Exception:
            pass

    def _append_chat(self, origen, usuario, mensaje):
        self.chat_messages.append((origen, usuario, mensaje))
        if len(self.chat_messages) > 100:
            self.chat_messages.pop(0)
        if hasattr(self, "web_server") and self.web_server.running:
            self.web_server.add_message(origen, usuario, mensaje)
        self.sel_anchor = None
        self.sel_cursor = None
        self.redibujar_chat_canvas()

    def log_diagnostico(self, etiqueta, mensaje):
        try:
            self.after(0, self._append_diag, etiqueta, mensaje)
        except Exception:
            pass

    def _append_diag(self, etiqueta, mensaje):
        t_str = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        self.diag_box.configure(state="normal")
        color = PLATFORM_COLORS.get(etiqueta, "#ffffff")
        if etiqueta not in self.diag_box._textbox.tag_names():
            self.diag_box._textbox.tag_config(etiqueta, foreground=color, font=("Consolas", 11, "bold"))
        self.diag_box._textbox.insert("end", f"[{t_str}] ")
        self.diag_box._textbox.insert("end", f"[{etiqueta}] ", etiqueta)
        self.diag_box._textbox.insert("end", f"{mensaje}\n")
        self.diag_box.see("end")
        self.diag_box.configure(state="disabled")

    def cargar_chat_bg(self, ruta):
        if not ruta or not os.path.exists(ruta):
            self.chat_bg_img_raw = None
            self.redibujar_chat_canvas()
            return
        try:
            img = Image.open(ruta).convert("RGBA")
            self.chat_bg_img_raw = img
            self.config_data["chat_bg_path"] = ruta
            cm.guardar_config(self.config_data)
            self.redibujar_chat_canvas()
            self.log_diagnostico("Sistema", f"Fondo de chat cargado: {os.path.basename(ruta)}")
        except Exception as e:
            self.log_diagnostico("Error", f"Fondo chat error: {e}")

    def seleccionar_chat_bg(self):
        tipos = [("Imágenes", "*.png;*.jpg;*.jpeg;*.webp"), ("Todos", "*.*")]
        ruta = filedialog.askopenfilename(filetypes=tipos)
        if ruta:
            self.cargar_chat_bg(ruta)

    def quitar_chat_bg(self):
        self.chat_bg_img_raw = None
        self.config_data["chat_bg_path"] = ""
        cm.guardar_config(self.config_data)
        self.redibujar_chat_canvas()
        self.log_diagnostico("Sistema", "Fondo de chat restaurado a gris.")

    def hex_a_rgb(self, hex_code):
        hex_code = hex_code.lstrip("#")
        return tuple(int(hex_code[i : i + 2], 16) for i in (0, 2, 4))

    def redibujar_chat_canvas(self, event=None):
        w = self.chat_canvas.winfo_width()
        h = self.chat_canvas.winfo_height()

        if w < 10 or h < 10:
            return

        bg_rgb = self.hex_a_rgb(CHAT_FIXED_BG)
        self.chat_canvas.delete("all")
        self.bg_canvas_id = None
        self.chat_rendered_rows.clear()

        if self.chat_bg_img_raw:
            try:
                bg_copy = self.chat_bg_img_raw.copy()
                bg_copy.thumbnail((w, h), Image.Resampling.LANCZOS)

                overlay = Image.new("RGBA", (w, h), (*bg_rgb, 255))
                offset_x = (w - bg_copy.width) // 2
                offset_y = (h - bg_copy.height) // 2

                _, _, _, a = bg_copy.split()
                a = a.point(lambda p: int(p * 0.25))
                bg_copy.putalpha(a)

                overlay.paste(bg_copy, (offset_x, offset_y), bg_copy)
                self.chat_bg_photo = ImageTk.PhotoImage(overlay)
                self.bg_canvas_id = self.chat_canvas.create_image(0, 0, anchor="nw", image=self.chat_bg_photo)
            except Exception:
                self.chat_canvas.configure(bg=CHAT_FIXED_BG)
        else:
            self.chat_canvas.configure(bg=CHAT_FIXED_BG)

        y_cursor = 15
        x_left = 15
        ancho_util = max(150, w - 40)
        line_height = max(18, self.chat_font_body.metrics("linespace"))

        for origen, usuario, mensaje in self.chat_messages:
            p_color = PLATFORM_COLORS.get(origen, "#ffffff")
            tag_text = f"[{origen}] "
            body_text = f"{usuario}: {mensaje}"
            full_text = f"{tag_text}{body_text}"

            tag_id = self.chat_canvas.create_text(
                x_left, y_cursor, anchor="nw", text=tag_text, fill=p_color, font=self.chat_font_plat
            )
            tag_width_px = self.chat_font_plat.measure(tag_text)
            msg_x = x_left + tag_width_px + 4
            msg_width = max(100, ancho_util - (tag_width_px + 4))

            lineas_envueltas = self._envolver_texto_en_lineas(body_text, self.chat_font_body, msg_width)
            texto_render = "\n".join(vl[2] for vl in lineas_envueltas)

            msg_id = self.chat_canvas.create_text(
                msg_x,
                y_cursor,
                anchor="nw",
                text=texto_render,
                fill="#ffffff",
                font=self.chat_font_body,
            )

            visual_lines = []
            for idx_vl, (s_char, e_char, vl_str) in enumerate(lineas_envueltas):
                vy1 = y_cursor + idx_vl * line_height
                vy2 = vy1 + line_height
                visual_lines.append(
                    {
                        "start_char": s_char,
                        "end_char": e_char,
                        "text": vl_str,
                        "x1": msg_x,
                        "y1": vy1,
                        "y2": vy2,
                    }
                )

            y1 = y_cursor
            y2 = y_cursor + len(visual_lines) * line_height

            self.chat_rendered_rows.append(
                {
                    "tag_id": tag_id,
                    "msg_id": msg_id,
                    "msg_x": msg_x,
                    "msg_y": y_cursor,
                    "y1": y1,
                    "y2": y2 + 4,
                    "prefix_text": tag_text,
                    "body_text": body_text,
                    "full_text": full_text,
                    "visual_lines": visual_lines,
                }
            )

            y_cursor += max(24, (y2 - y1) + 6)

        self.chat_canvas.configure(scrollregion=(0, 0, w, max(h, y_cursor + 15)))
        if self.chat_messages:
            try:
                self.chat_canvas.yview_moveto(1.0)
            except Exception:
                pass
        self._posicionar_fondo_fijo()
        self._dibujar_resaltado_seleccion()

    def cambiar_tema_completo(self, nombre_tema):
        if nombre_tema in self.all_themes:
            self.aplicar_tema_global(nombre_tema)

    def aplicar_tema_global(self, nombre_tema):
        self.current_theme_name = nombre_tema
        self.theme = self.all_themes[nombre_tema].copy()

        primary_accent = self.theme.get("accent", "#1f6aa5")
        secondary_accent = self.theme.get("accent_secondary", oscurecer_color(primary_accent, 0.7))

        self.config_data["theme_name"] = nombre_tema
        self.config_data["accent_color"] = primary_accent
        cm.guardar_config(self.config_data)

        self.configure(fg_color=self.theme["bg"])
        self.tabview.configure(
            fg_color=self.theme["panel"],
            segmented_button_selected_color=primary_accent,
            segmented_button_fg_color=secondary_accent,
        )

        self.btn_save_conn.configure(fg_color=primary_accent)
        self.btn_add_banned.configure(fg_color=primary_accent)
        self.btn_save_user.configure(fg_color=primary_accent)
        self.btn_personalizar.configure(fg_color=primary_accent)
        self.btn_export_log.configure(fg_color=secondary_accent)
        self.btn_check_update.configure(fg_color=primary_accent)
        if hasattr(self, "btn_copy_remote_url"):
            self.btn_copy_remote_url.configure(fg_color=primary_accent)
        if hasattr(self, "btn_toggle_remote_url"):
            self.btn_toggle_remote_url.configure(fg_color=secondary_accent)
        if hasattr(self, "btn_copy_remote_token"):
            self.btn_copy_remote_token.configure(fg_color=primary_accent)
        if hasattr(self, "btn_toggle_remote_token"):
            self.btn_toggle_remote_token.configure(fg_color=secondary_accent)

        if hasattr(self, "slider_media_speed"):
            self.slider_media_speed.configure(progress_color=primary_accent, button_color=primary_accent)

        if hasattr(self, "btn_test_send"):
            self.btn_test_send.configure(fg_color=primary_accent)

        self.diag_box.configure(fg_color=self.theme["card"], text_color=self.theme.get("text", "#ffffff"))
        self.frame_media_container.configure(fg_color=self.theme["card"])

        self.redibujar_chat_canvas()
        self.log_diagnostico("Sistema", f"Tema aplicado: '{nombre_tema}'")

    def abrir_ventana_personalizar(self):
        if self.theme_window is not None and self.theme_window.winfo_exists():
            self.theme_window.lift()
            return

        self.theme_window = ctk.CTkToplevel(self)
        self.theme_window.title("Editor de Temas Personalizados")
        self.theme_window.geometry("450x460")
        self.theme_window.resizable(False, False)
        self.theme_window.attributes("-topmost", True)

        temp_colors = {
            "bg": self.theme.get("bg", "#121212"),
            "panel": self.theme.get("panel", "#1a1a1a"),
            "accent": self.theme.get("accent", "#1f6aa5"),
        }

        f = ctk.CTkFrame(self.theme_window, fg_color="transparent")
        f.pack(fill="both", expand=True, padx=20, pady=20)

        ctk.CTkLabel(f, text="Crear Nuevo Tema", font=("Arial", 16, "bold")).pack(pady=(0, 15))

        ctk.CTkLabel(f, text="Nombre del Tema:").pack(anchor="w")
        entry_name = ctk.CTkEntry(f, placeholder_text="Ej: Cyber Neon", width=380)
        entry_name.pack(pady=(2, 15))

        f_row1 = ctk.CTkFrame(f, fg_color="transparent")
        f_row1.pack(fill="x", pady=5)
        ctk.CTkLabel(f_row1, text="Color de Fondo (Ventana):").pack(side="left")
        lbl_bg_preview = ctk.CTkLabel(f_row1, text="  ■  ", font=("Arial", 18), text_color=temp_colors["bg"])
        lbl_bg_preview.pack(side="right", padx=5)

        def pick_bg():
            c = colorchooser.askcolor(initialcolor=temp_colors["bg"])[1]
            if c:
                temp_colors["bg"] = c
                lbl_bg_preview.configure(text_color=c)

        ctk.CTkButton(f_row1, text="Elegir", width=80, command=pick_bg).pack(side="right")

        f_row2 = ctk.CTkFrame(f, fg_color="transparent")
        f_row2.pack(fill="x", pady=5)
        ctk.CTkLabel(f_row2, text="Color de Paneles y Pestañas:").pack(side="left")
        lbl_panel_preview = ctk.CTkLabel(f_row2, text="  ■  ", font=("Arial", 18), text_color=temp_colors["panel"])
        lbl_panel_preview.pack(side="right", padx=5)

        def pick_panel():
            c = colorchooser.askcolor(initialcolor=temp_colors["panel"])[1]
            if c:
                temp_colors["panel"] = c
                lbl_panel_preview.configure(text_color=c)

        ctk.CTkButton(f_row2, text="Elegir", width=80, command=pick_panel).pack(side="right")

        f_row3 = ctk.CTkFrame(f, fg_color="transparent")
        f_row3.pack(fill="x", pady=5)
        ctk.CTkLabel(f_row3, text="Color de Botones y Acento:").pack(side="left")
        lbl_accent_preview = ctk.CTkLabel(f_row3, text="  ■  ", font=("Arial", 18), text_color=temp_colors["accent"])
        lbl_accent_preview.pack(side="right", padx=5)

        def pick_accent():
            c = colorchooser.askcolor(initialcolor=temp_colors["accent"])[1]
            if c:
                temp_colors["accent"] = c
                lbl_accent_preview.configure(text_color=c)

        ctk.CTkButton(f_row3, text="Elegir", width=80, command=pick_accent).pack(side="right")

        def guardar_nuevo_tema():
            nombre = entry_name.get().strip()
            if not nombre:
                messagebox.showwarning("Atención", "Escribe un nombre para tu tema.")
                return

            accent_sec = oscurecer_color(temp_colors["accent"], 0.7)
            card_col = oscurecer_color(temp_colors["panel"], 1.25)

            nuevo_tema = {
                "bg": temp_colors["bg"],
                "panel": temp_colors["panel"],
                "card": card_col,
                "text": "#ffffff",
                "accent": temp_colors["accent"],
                "accent_secondary": accent_sec,
            }

            self.all_themes[nombre] = nuevo_tema
            custom_dict = self.config_data.get("custom_themes", {})
            custom_dict[nombre] = nuevo_tema
            self.config_data["custom_themes"] = custom_dict
            cm.guardar_config(self.config_data)

            self.combo_themes.configure(values=list(self.all_themes.keys()))
            self.combo_themes.set(nombre)
            self.aplicar_tema_global(nombre)

            messagebox.showinfo("Éxito", f"Tema '{nombre}' guardado y activado.")
            self.theme_window.destroy()

        ctk.CTkButton(f, text="Guardar y Aplicar Tema", fg_color="#2b8a3e", command=guardar_nuevo_tema).pack(
            pady=25, fill="x"
        )

    def enviar_mensaje_simulado(self):
        plataforma = self.combo_test_platform.get().strip() or "Twitch"
        usuario = self.entry_test_user.get().strip() or "Tester"
        mensaje = self.entry_test_msg.get().strip()

        if not mensaje:
            return

        self.procesar_mensaje(plataforma, usuario, mensaje)
        self.entry_test_msg.delete(0, "end")

    def _asignar_voz_aleatoria_personalidad(self):
        if self.tts.voice_names:
            return random.choice(self.tts.voice_names), random.randint(-2, 2)
        return "Por Defecto", 0

    def procesar_mensaje(self, origen, usuario, mensaje):
        mensaje_limpio = mensaje.strip()
        prefix = str(self.config_data.get("command_prefix", "!s") or "!s").strip().lower()

        self.log_diagnostico("Mensaje Recibido", f"[{origen}] {usuario}: '{mensaje_limpio}'")

        u_key = usuario.lower()
        users_dirty = False

        if u_key not in self.users_data:
            assigned_voice = "Por Defecto"
            assigned_rate = 0
            if self.config_data.get("enable_personality_voice"):
                assigned_voice, assigned_rate = self._asignar_voz_aleatoria_personalidad()

            self.users_data[u_key] = {
                "nombre": usuario,
                "alias": "",
                "plataforma": origen,
                "mensajes": 1,
                "grupo": "Regular",
                "voice": assigned_voice,
                "rate": assigned_rate,
                "volume": 100,
                "muted": False,
            }
            users_dirty = True
            self.after(0, self.actualizar_lista_usuarios)
        else:
            u_entry = self.users_data[u_key]
            u_entry["mensajes"] = u_entry.get("mensajes", 0) + 1
            if not u_entry.get("plataforma"):
                u_entry["plataforma"] = origen
            if not u_entry.get("nombre"):
                u_entry["nombre"] = usuario
            u_entry.setdefault("muted", False)

            if self.config_data.get("enable_personality_voice") and (
                not u_entry.get("voice") or u_entry.get("voice") == "Por Defecto"
            ):
                voz_rand, rate_rand = self._asignar_voz_aleatoria_personalidad()
                if voz_rand != "Por Defecto":
                    u_entry["voice"] = voz_rand
                    u_entry["rate"] = rate_rand

            users_dirty = True

        if users_dirty:
            cm.guardar_usuarios(self.users_data)

        u_data = self.users_data.get(u_key, {})
        display_name = u_data.get("alias") or usuario

        self.log_chat(origen, display_name, mensaje_limpio)

        if bool(u_data.get("muted", False)):
            self.log_diagnostico("TTS", f"Usuario '{display_name}' muteado. Mensaje omitido en voz.")
            return

        if not mensaje_limpio.lower().startswith(f"{prefix} ") and mensaje_limpio.lower() != prefix:
            return

        contenido_crudo = mensaje_limpio[len(prefix) :].strip()
        if not contenido_crudo:
            return

        tenia_link = bool(URL_REGEX.search(contenido_crudo))
        contenido_sin_link = URL_REGEX.sub("", contenido_crudo).strip()

        contenido = sanitizar_texto_zalgo(contenido_sin_link if contenido_sin_link else contenido_crudo)
        if not contenido and not tenia_link:
            return

        grupo = u_data.get("grupo", "Regular")
        if grupo == "Blacklist":
            return

        ahora = time.time()
        track = self.user_spam_tracker.get(
            u_key, {"last_text": "", "count": 1, "last_time": 0, "blocked_until": 0}
        )

        if grupo != "Whitelist" and ahora < track["blocked_until"]:
            return

        texto_comparacion = contenido_crudo.lower()
        if texto_comparacion == track["last_text"].lower():
            delta = ahora - track["last_time"]
            if delta < 3.0:
                track["count"] += 1
                penalizacion = 5.0 if track["count"] >= 3 else 3.0
                track["blocked_until"] = ahora + penalizacion
                track["last_time"] = ahora
                self.user_spam_tracker[u_key] = track
                return
            else:
                track["count"] = 1
        else:
            track["last_text"] = texto_comparacion
            track["count"] = 1

        track["last_time"] = ahora
        self.user_spam_tracker[u_key] = track

        banned_words = self.config_data.get("banned_words", [])
        contenido_lower = (contenido_crudo if not contenido else contenido).lower()
        for banned in banned_words:
            if banned and banned in contenido_lower:
                self.log_diagnostico("Sistema", f"Mensaje filtrado por palabra prohibida: '{banned}'")
                return

        try:
            limit = max(1, int(self.config_data.get("char_limit", 200)))
        except (TypeError, ValueError):
            limit = 200
        if len(contenido) > limit:
            contenido = contenido[:limit] + "..."

        st_name = str(self.config_data.get("streamer_name") or "").strip()
        st_pron = str(self.config_data.get("streamer_pronunciation") or "").strip()
        if st_name and st_pron:
            patron_st = re.compile(re.escape(st_name), re.IGNORECASE)
            contenido = patron_st.sub(st_pron, contenido)

        if grupo == "Text only":
            return

        voz = u_data.get("voice")
        if not voz or voz == "Por Defecto":
            voz = self.config_data.get("voice_name")

        rate = u_data.get("rate", self.config_data.get("voice_rate", 0))
        vol = u_data.get("volume", self.config_data.get("voice_volume", 100))

        formato = str(self.config_data.get("speech_format") or "$user$ dijo $msg$")
        if contenido and contenido_sin_link:
            frase = formato.replace("$user$", display_name).replace("$msg$", contenido)
            self.tts.encolar(frase, voz, rate, vol)

        if tenia_link:
            def avisar_adjunto():
                time.sleep(0.5)
                frase_link = f"{display_name} adjunta un link"
                self.tts.encolar(frase_link, voz, rate, vol)

            threading.Thread(target=avisar_adjunto, daemon=True).start()

    def toggle_services(self):
        if not self.readers.running:
            self.guardar_config(silencioso=False)
            self.btn_toggle.configure(text="Detener Servicios", fg_color="#c92a2a")
            self.log_diagnostico("Sistema", "Iniciando lectores...")
            self.readers.start(self.config_data)
        else:
            self.readers.stop()
            self.btn_toggle.configure(text="Iniciar Servicios", fg_color="#2b8a3e")
            self.log_diagnostico("Sistema", "Servicios detenidos.")

    def toggle_tts_mute(self):
        muted = not self.switch_tts_enable.get()
        self.config_data["tts_enabled"] = bool(self.switch_tts_enable.get())
        self.tts.set_muted(muted)
        cm.guardar_config(self.config_data)
        self.log_diagnostico("Sistema", f"Voz {'silenciada' if muted else 'activa'}")

    def callar_voz(self):
        count = self.tts.limpiar_cola()
        self.log_diagnostico("TTS", f"Cola vaciada. Mensajes descartados: {count}")

    def _programar_guardado_en_caliente(self, *_):
        self._sincronizar_config_en_memoria(actualizar_media=True)
        if self._hot_save_job is not None:
            try:
                self.after_cancel(self._hot_save_job)
            except Exception:
                pass
        self._hot_save_job = self.after(120, lambda: self.guardar_config(silencioso=True))

    def _sincronizar_config_en_memoria(self, actualizar_media=False):
        if not hasattr(self, "entry_twitch"):
            return

        self.config_data["twitch_channel"] = self.entry_twitch.get().strip().lower()
        self.config_data["kick_chatroom_id"] = self.entry_kick.get().strip()
        self.config_data["youtube_video_id"] = self.entry_yt.get().strip()

        if hasattr(self, "entry_prefix"):
            prefijo_raw = self.entry_prefix.get().strip()
            if prefijo_raw:
                self.config_data["command_prefix"] = prefijo_raw
        else:
            self.config_data["command_prefix"] = str(self.config_data.get("command_prefix") or "!s").strip() or "!s"

        formato_raw = self.entry_format.get()
        if formato_raw.strip():
            self.config_data["speech_format"] = formato_raw.strip()

        limite_raw = self.entry_limit.get().strip()
        if limite_raw:
            try:
                self.config_data["char_limit"] = max(1, int(limite_raw))
            except ValueError:
                pass

        self.config_data["voice_name"] = self.combo_voices.get()
        self.config_data["enable_personality_voice"] = bool(self.check_personality.get())
        self.config_data["streamer_name"] = self.entry_streamer_name.get().strip()
        self.config_data["streamer_pronunciation"] = self.entry_streamer_pron.get().strip()
        self.config_data["show_media"] = bool(self.check_show_media.get())
        if hasattr(self, "slider_media_speed"):
            self.config_data["media_speed"] = round(float(self.slider_media_speed.get()), 2)
        self.config_data["tts_enabled"] = bool(self.switch_tts_enable.get())
        self.tts.set_muted(not self.config_data["tts_enabled"])

        if actualizar_media:
            self.mostrar_media()

    def guardar_config(self, silencioso=False):
        self._hot_save_job = None
        if not hasattr(self, "entry_twitch"):
            return

        self._sincronizar_config_en_memoria(actualizar_media=False)
        if hasattr(self, "entry_prefix") and not self.entry_prefix.get().strip():
            self.config_data["command_prefix"] = "!s"
        elif not str(self.config_data.get("command_prefix") or "").strip():
            self.config_data["command_prefix"] = "!s"
        if not self.entry_format.get().strip():
            self.config_data["speech_format"] = "$user$ dijo $msg$"
        if not self.entry_limit.get().strip():
            self.config_data["char_limit"] = 200

        cm.guardar_config(self.config_data)
        self.mostrar_media()

        if not silencioso:
            self.log_diagnostico("Sistema", "Configuración guardada y aplicada en caliente.")

    def cargar_media(self, ruta_archivo):
        if self.media_anim_job:
            self.after_cancel(self.media_anim_job)
            self.media_anim_job = None

        self.media_frames = []
        self.media_frame_idx = 0
        self.is_animated = False

        if not os.path.exists(ruta_archivo):
            self.lbl_media.configure(image=None, text="Selecciona imagen o GIF")
            return

        try:
            pil_img = Image.open(ruta_archivo)
            max_ancho, max_alto = 280, 500
            orig_w, orig_h = pil_img.size
            ratio = min(max_ancho / orig_w, max_alto / orig_h)
            nuevo_ancho = max(1, int(orig_w * ratio))
            nuevo_alto = max(1, int(orig_h * ratio))

            total_frames = getattr(pil_img, "n_frames", 1)
            if total_frames > 1:
                self.is_animated = True
                for frame in ImageSequence.Iterator(pil_img):
                    duracion_ms = max(20, int(frame.info.get("duration", 100) or 100))
                    f_resized = frame.copy().convert("RGBA").resize(
                        (nuevo_ancho, nuevo_alto), Image.Resampling.LANCZOS
                    )
                    ctk_img = ctk.CTkImage(
                        light_image=f_resized, dark_image=f_resized, size=(nuevo_ancho, nuevo_alto)
                    )
                    self.media_frames.append((ctk_img, duracion_ms))
            else:
                self.is_animated = False
                f_resized = pil_img.convert("RGBA").resize((nuevo_ancho, nuevo_alto), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(
                    light_image=f_resized, dark_image=f_resized, size=(nuevo_ancho, nuevo_alto)
                )
                self.media_frames.append((ctk_img, 100))

            self.lbl_media.configure(text="")
            self.mostrar_media()
        except Exception as e:
            self.lbl_media.configure(image=None, text=f"Error media:\n{e}")

    def mostrar_media(self):
        if self.media_anim_job:
            self.after_cancel(self.media_anim_job)
            self.media_anim_job = None

        if not self.config_data.get("show_media", True):
            self.lbl_media.configure(image=None)
            return

        if self.media_frames:
            idx = self.media_frame_idx % len(self.media_frames)
            ctk_img, duracion_ms = self.media_frames[idx]
            self.lbl_media.configure(image=ctk_img)

            if self.is_animated and len(self.media_frames) > 1:
                velocidad = max(0.25, min(3.0, float(self.config_data.get("media_speed", 1.0) or 1.0)))
                delay = max(15, int(duracion_ms / velocidad))
                self.media_frame_idx = (idx + 1) % len(self.media_frames)
                self.media_anim_job = self.after(delay, self.mostrar_media)

    def seleccionar_media(self):
        tipos = [("Multimedia", "*.gif;*.png;*.jpg;*.jpeg;*.webp"), ("Todos", "*.*")]
        ruta = filedialog.askopenfilename(filetypes=tipos)
        if ruta:
            self.config_data["media_path"] = ruta
            cm.guardar_config(self.config_data)
            self.cargar_media(ruta)

    def exportar_log(self):
        contenido = self.diag_box.get("1.0", "end").strip()
        if not contenido:
            return
        carpeta_logs = cm.asegurar_carpeta_logs(self.config_data)
        nombre_archivo = f"log_{datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.txt"
        ruta_completa = os.path.join(carpeta_logs, nombre_archivo)
        with open(ruta_completa, "w", encoding="utf-8") as f:
            f.write(contenido)
        messagebox.showinfo("Exportar Log", f"Archivo generado:\n{ruta_completa}")

    def buscar_actualizacion(self):
        if hasattr(self, "btn_check_update"):
            self.btn_check_update.configure(state="disabled", text="Buscando...")
        self.log_diagnostico("Sistema", f"Buscando actualizaciones (versión actual: {APP_VERSION})...")
        threading.Thread(target=self._worker_buscar_actualizacion, daemon=True).start()

    def _worker_buscar_actualizacion(self):
        resultado = consultar_ultima_version()
        self.after(0, self._mostrar_resultado_actualizacion, resultado)

    def _mostrar_resultado_actualizacion(self, resultado: dict):
        if hasattr(self, "btn_check_update"):
            self.btn_check_update.configure(state="normal", text="Buscar Actualización")

        if not resultado.get("ok"):
            err = resultado.get("error", "Error desconocido")
            self.log_diagnostico("Sistema", err)
            messagebox.showinfo("Actualizaciones", err)
            return

        actual = resultado.get("version_actual")
        remota = resultado.get("version_remota")

        if not resultado.get("hay_actualizacion"):
            msg = f"Ya tienes la última versión instalada ({actual})."
            self.log_diagnostico("Sistema", msg)
            messagebox.showinfo("Actualizaciones", msg)
            return

        zip_url = resultado.get("zip_url")
        notas = resultado.get("notas") or "Sin notas adicionales."
        if not zip_url:
            msg = f"Hay una nueva versión disponible ({remota}, actual {actual}), pero el release aún no tiene un .zip adjunto."
            self.log_diagnostico("Sistema", msg)
            messagebox.showinfo("Nueva Versión", f"{msg}\n\nNotas:\n{notas}")
            return

        confirmar = messagebox.askyesno(
            "Actualización Disponible",
            f"Versión actual: {actual}\nNueva versión: {remota}\n\n¿Deseas descargar e instalar ahora?\n\nNotas:\n{notas}",
        )
        if confirmar:
            if hasattr(self, "btn_check_update"):
                self.btn_check_update.configure(state="disabled", text="Actualizando...")
            threading.Thread(target=self._worker_aplicar_actualizacion, args=(zip_url,), daemon=True).start()

    def _worker_aplicar_actualizacion(self, zip_url: str):
        ok, mensaje = descargar_y_aplicar_actualizacion(zip_url, log_func=self.log_diagnostico)
        self.after(0, self._tras_aplicar_actualizacion, ok, mensaje)

    def _tras_aplicar_actualizacion(self, ok: bool, mensaje: str):
        if hasattr(self, "btn_check_update"):
            self.btn_check_update.configure(state="normal", text="Buscar Actualización")
        self.log_diagnostico("Sistema", mensaje)
        messagebox.showinfo("Actualización", mensaje)
        if ok and getattr(sys, "frozen", False):
            self._on_close()

    def crear_interfaz(self):
        self.tabview = ctk.CTkTabview(self)
        self.tabview.pack(fill="both", expand=True, padx=10, pady=5)

        self.tab_general = self.tabview.add("Chat & Media")
        self.tab_connections = self.tabview.add("Conexiones")
        self.tab_users = self.tabview.add("Usuarios & Grupos")
        self.tab_settings = self.tabview.add("Formato & Personalización")
        self.tab_remote = self.tabview.add("Chat Remoto")
        self.tab_banned = self.tabview.add("Moderación")
        self.tab_diag = self.tabview.add("Diagnóstico & Logs")

        frame_controls_p1 = ctk.CTkFrame(self.tab_general, fg_color="transparent")
        frame_controls_p1.pack(fill="x", padx=10, pady=5)

        self.btn_toggle = ctk.CTkButton(
            frame_controls_p1, text="Iniciar Servicios", fg_color="#2b8a3e", command=self.toggle_services
        )
        self.btn_toggle.pack(side="left", padx=5)

        self.btn_mute = ctk.CTkButton(
            frame_controls_p1, text="🛑 Callar / Limpiar", fg_color="#c92a2a", command=self.callar_voz
        )
        self.btn_mute.pack(side="left", padx=5)

        self.switch_tts_enable = ctk.CTkSwitch(frame_controls_p1, text="Voz Activa", command=self.toggle_tts_mute)
        if self.config_data.get("tts_enabled", True):
            self.switch_tts_enable.select()
        else:
            self.switch_tts_enable.deselect()
        self.switch_tts_enable.pack(side="left", padx=10)

        ctk.CTkButton(
            frame_controls_p1, text="Cambiar Media", fg_color="#495057", width=110, command=self.seleccionar_media
        ).pack(side="right", padx=5)
        ctk.CTkButton(
            frame_controls_p1,
            text="✖",
            fg_color="#495057",
            hover_color="#c92a2a",
            width=30,
            command=self.quitar_chat_bg,
        ).pack(side="right", padx=(0, 2))
        ctk.CTkButton(
            frame_controls_p1, text="Fondo Chat", fg_color="#495057", width=100, command=self.seleccionar_chat_bg
        ).pack(side="right", padx=2)

        frame_split = ctk.CTkFrame(self.tab_general, fg_color="transparent")
        frame_split.pack(fill="both", expand=True, padx=10, pady=5)

        frame_chat_scroll_wrap = ctk.CTkFrame(frame_split, fg_color="transparent")
        frame_chat_scroll_wrap.pack(side="left", fill="both", expand=True, padx=(0, 5))

        self.chat_canvas = tk.Canvas(
            frame_chat_scroll_wrap, bg=CHAT_FIXED_BG, highlightthickness=0, cursor="ibeam", takefocus=1
        )
        self.chat_canvas.pack(side="left", fill="both", expand=True)

        self.chat_scrollbar = ctk.CTkScrollbar(frame_chat_scroll_wrap, command=self._on_scrollbar_move)
        self.chat_scrollbar.pack(side="right", fill="y")

        self.chat_canvas.configure(yscrollcommand=self.chat_scrollbar.set)
        self.chat_canvas.bind("<Configure>", self.redibujar_chat_canvas)
        self.chat_canvas.bind("<MouseWheel>", self._on_canvas_mousewheel)
        self.chat_canvas.bind("<ButtonPress-1>", self._on_chat_press)
        self.chat_canvas.bind("<B1-Motion>", self._on_chat_drag)
        self.chat_canvas.bind("<ButtonRelease-1>", self._on_chat_release)
        self.chat_canvas.bind("<Double-Button-1>", self._on_chat_double_click)
        self.chat_canvas.bind("<Button-3>", self._on_chat_right_click)
        self.chat_canvas.bind("<Control-c>", self._copiar_seleccion_chat)
        self.chat_canvas.bind("<Control-C>", self._copiar_seleccion_chat)

        self.frame_media_container = ctk.CTkFrame(frame_split, width=300)
        self.frame_media_container.pack(side="right", fill="both", padx=(5, 0))
        self.frame_media_container.pack_propagate(False)

        self.lbl_media = ctk.CTkLabel(self.frame_media_container, text="", image=None)
        self.lbl_media.pack(expand=True, fill="both", padx=5, pady=5)

        frame_test_bar = ctk.CTkFrame(self.tab_general, fg_color="transparent")
        frame_test_bar.pack(fill="x", padx=10, pady=(5, 5))

        self.combo_test_platform = ctk.CTkComboBox(frame_test_bar, values=["Twitch", "Kick", "YouTube"], width=110)
        self.combo_test_platform.set("Twitch")
        self.combo_test_platform.pack(side="left", padx=(0, 5))

        self.entry_test_user = ctk.CTkEntry(frame_test_bar, placeholder_text="Usuario", width=120)
        self.entry_test_user.insert(0, "Poly_107")
        self.entry_test_user.pack(side="left", padx=5)

        self.entry_test_msg = ctk.CTkEntry(
            frame_test_bar, placeholder_text="Escribe un mensaje de prueba (ej: !s hola mundo)...", width=500
        )
        self.entry_test_msg.pack(side="left", fill="x", expand=True, padx=5)
        self.entry_test_msg.bind("<Return>", lambda e: self.enviar_mensaje_simulado())

        self.btn_test_send = ctk.CTkButton(
            frame_test_bar, text="Probar Chat", width=110, command=self.enviar_mensaje_simulado
        )
        self.btn_test_send.pack(side="right", padx=(5, 0))

        frame_conn_box = ctk.CTkFrame(self.tab_connections)
        frame_conn_box.pack(fill="x", padx=15, pady=15)

        ctk.CTkLabel(frame_conn_box, text="Canales de Transmisión", font=("Arial", 15, "bold")).grid(
            row=0, column=0, columnspan=2, pady=10, padx=15, sticky="w"
        )

        ctk.CTkLabel(frame_conn_box, text="Twitch Canal:", text_color=PLATFORM_COLORS["Twitch"]).grid(
            row=1, column=0, padx=15, pady=8, sticky="e"
        )
        self.entry_twitch = ctk.CTkEntry(frame_conn_box, width=280)
        self.entry_twitch.insert(0, self.config_data.get("twitch_channel", ""))
        self.entry_twitch.grid(row=1, column=1, pady=8, sticky="w")
        self.entry_twitch.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        ctk.CTkLabel(frame_conn_box, text="Kick Room ID:", text_color=PLATFORM_COLORS["Kick"]).grid(
            row=2, column=0, padx=15, pady=8, sticky="e"
        )
        self.entry_kick = ctk.CTkEntry(frame_conn_box, width=280)
        self.entry_kick.insert(0, self.config_data.get("kick_chatroom_id", ""))
        self.entry_kick.grid(row=2, column=1, pady=8, sticky="w")
        self.entry_kick.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        ctk.CTkLabel(frame_conn_box, text="YouTube @ o URL:", text_color=PLATFORM_COLORS["YouTube"]).grid(
            row=3, column=0, padx=15, pady=8, sticky="e"
        )
        self.entry_yt = ctk.CTkEntry(
            frame_conn_box,
            width=280,
            placeholder_text="@canal, URL del directo o Video ID",
        )
        self.entry_yt.insert(0, self.config_data.get("youtube_video_id", ""))
        self.entry_yt.grid(row=3, column=1, pady=8, sticky="w")
        self.entry_yt.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        self.btn_save_conn = ctk.CTkButton(
            frame_conn_box, text="Guardar Conexiones", command=lambda: self.guardar_config(silencioso=False)
        )
        self.btn_save_conn.grid(row=5, column=0, columnspan=2, pady=15)

        frame_u = ctk.CTkFrame(self.tab_users)
        frame_u.pack(fill="both", expand=True, padx=10, pady=10)

        frame_ulist = ctk.CTkFrame(frame_u, width=330)
        frame_ulist.pack(side="left", fill="both", expand=True, padx=5, pady=5)

        frame_usearch = ctk.CTkFrame(frame_ulist, fg_color="transparent")
        frame_usearch.pack(fill="x", padx=5, pady=(5, 2))

        self.entry_search_user = ctk.CTkEntry(frame_usearch, placeholder_text="Buscar usuario, alias o plataforma...")
        self.entry_search_user.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.entry_search_user.bind("<KeyRelease>", lambda e: self.actualizar_lista_usuarios())

        ctk.CTkButton(
            frame_usearch,
            text="✖",
            width=32,
            fg_color="#3a3a3a",
            hover_color="#c92a2a",
            command=self.limpiar_busqueda_usuarios,
        ).pack(side="right")

        self.scroll_users = ctk.CTkScrollableFrame(frame_ulist)
        self.scroll_users.pack(fill="both", expand=True, padx=5, pady=5)

        frame_uedit = ctk.CTkFrame(frame_u, width=380)
        frame_uedit.pack(side="right", fill="both", expand=True, padx=5, pady=5)

        self.lbl_selected_user = ctk.CTkLabel(frame_uedit, text="Ninguno", font=("Arial", 12, "bold"))
        self.lbl_selected_user.grid(row=0, column=1, pady=5, sticky="w")
        ctk.CTkLabel(frame_uedit, text="Usuario:").grid(row=0, column=0, padx=10, pady=5, sticky="e")

        self.entry_user_alias = ctk.CTkEntry(frame_uedit, width=180)
        self.entry_user_alias.grid(row=1, column=1, pady=5, sticky="w")
        self.entry_user_alias.bind("<KeyRelease>", lambda e: self.guardar_ajustes_usuario(silencioso=True))
        ctk.CTkLabel(frame_uedit, text="Alias:").grid(row=1, column=0, padx=10, pady=5, sticky="e")

        self.combo_user_group = ctk.CTkComboBox(
            frame_uedit,
            values=["Regular", "Whitelist", "Blacklist", "Text only"],
            width=180,
            command=lambda _: self.guardar_ajustes_usuario(silencioso=True),
        )
        self.combo_user_group.grid(row=2, column=1, pady=5, sticky="w")
        ctk.CTkLabel(frame_uedit, text="Grupo:").grid(row=2, column=0, padx=10, pady=5, sticky="e")

        self.combo_user_voice = ctk.CTkComboBox(
            frame_uedit,
            values=["Por Defecto"] + self.tts.voice_names,
            width=180,
            command=lambda _: self.guardar_ajustes_usuario(silencioso=True),
        )
        self.combo_user_voice.grid(row=3, column=1, pady=5, sticky="w")
        ctk.CTkLabel(frame_uedit, text="Voz:").grid(row=3, column=0, padx=10, pady=5, sticky="e")

        self.slider_user_rate = ctk.CTkSlider(
            frame_uedit,
            from_=-10,
            to=10,
            number_of_steps=20,
            command=lambda _: self.guardar_ajustes_usuario(silencioso=True),
        )
        self.slider_user_rate.grid(row=4, column=1, pady=5, sticky="w")
        ctk.CTkLabel(frame_uedit, text="Velocidad (-10 a 10):").grid(row=4, column=0, padx=10, pady=5, sticky="e")

        self.slider_user_vol = ctk.CTkSlider(
            frame_uedit,
            from_=0,
            to=100,
            number_of_steps=10,
            command=lambda _: self.guardar_ajustes_usuario(silencioso=True),
        )
        self.slider_user_vol.grid(row=5, column=1, pady=5, sticky="w")
        ctk.CTkLabel(frame_uedit, text="Volumen (0-100):").grid(row=5, column=0, padx=10, pady=5, sticky="e")

        frame_u_actions = ctk.CTkFrame(frame_uedit, fg_color="transparent")
        frame_u_actions.grid(row=6, column=0, columnspan=2, pady=15)

        self.btn_toggle_user_mute = ctk.CTkButton(
            frame_u_actions,
            text="Mutear Usuario",
            fg_color="#862e9c",
            hover_color="#5f3dc4",
            width=145,
            command=self.alternar_mute_usuario_seleccionado,
        )
        self.btn_toggle_user_mute.pack(side="left", padx=5)

        self.btn_save_user = ctk.CTkButton(
            frame_u_actions,
            text="Guardar Usuario",
            width=145,
            command=lambda: self.guardar_ajustes_usuario(silencioso=False),
        )
        self.btn_save_user.pack(side="left", padx=5)

        self._actualizar_estado_boton_mute()
        self.actualizar_lista_usuarios()

        frame_s = ctk.CTkFrame(self.tab_settings)
        frame_s.pack(fill="x", padx=10, pady=10)

        ctk.CTkLabel(frame_s, text="Tema de Aplicación:").grid(row=0, column=0, padx=10, pady=5, sticky="e")
        frame_theme_ctrl = ctk.CTkFrame(frame_s, fg_color="transparent")
        frame_theme_ctrl.grid(row=0, column=1, pady=5, sticky="w")

        self.combo_themes = ctk.CTkComboBox(
            frame_theme_ctrl, values=list(self.all_themes.keys()), command=self.cambiar_tema_completo, width=180
        )
        self.combo_themes.set(self.current_theme_name)
        self.combo_themes.pack(side="left", padx=(0, 5))

        self.btn_personalizar = ctk.CTkButton(
            frame_theme_ctrl, text="Personalizar", width=120, command=self.abrir_ventana_personalizar
        )
        self.btn_personalizar.pack(side="left")

        ctk.CTkLabel(frame_s, text="Voz Principal:").grid(row=1, column=0, padx=10, pady=5, sticky="e")
        self.combo_voices = ctk.CTkComboBox(
            frame_s,
            values=self.tts.voice_names,
            width=380,
            command=self._programar_guardado_en_caliente,
        )
        if self.config_data.get("voice_name") in self.tts.voice_names:
            self.combo_voices.set(self.config_data["voice_name"])
        elif self.tts.voice_names:
            self.combo_voices.set(self.tts.voice_names[0])
        self.combo_voices.grid(row=1, column=1, pady=5, sticky="w")

        self.check_personality = ctk.CTkCheckBox(
            frame_s,
            text="Personality Voice (Asigna voz aleatoria a espectadores nuevos)",
            command=self._programar_guardado_en_caliente,
        )
        if self.config_data.get("enable_personality_voice"):
            self.check_personality.select()
        self.check_personality.grid(row=2, column=1, pady=5, sticky="w")

        self.check_show_media = ctk.CTkCheckBox(
            frame_s,
            text="Mostrar imagen / GIF en panel derecho",
            command=self._programar_guardado_en_caliente,
        )
        if self.config_data.get("show_media", True):
            self.check_show_media.select()
        self.check_show_media.grid(row=3, column=1, pady=5, sticky="w")

        ctk.CTkLabel(frame_s, text="Velocidad GIF:").grid(row=4, column=0, padx=10, pady=5, sticky="e")
        frame_media_speed = ctk.CTkFrame(frame_s, fg_color="transparent")
        frame_media_speed.grid(row=4, column=1, pady=5, sticky="w")

        velocidad_inicial = max(0.25, min(3.0, float(self.config_data.get("media_speed", 1.0) or 1.0)))
        self.lbl_media_speed_val = ctk.CTkLabel(
            frame_media_speed, text=f"{velocidad_inicial:.2f}x", width=55, font=("Consolas", 12, "bold")
        )

        def _on_media_speed_change(valor):
            vel = round(float(valor), 2)
            self.lbl_media_speed_val.configure(text=f"{vel:.2f}x")
            self.config_data["media_speed"] = vel
            self._programar_guardado_en_caliente()

        self.slider_media_speed = ctk.CTkSlider(
            frame_media_speed,
            from_=0.25,
            to=3.0,
            number_of_steps=55,
            width=220,
            command=_on_media_speed_change,
        )
        self.slider_media_speed.set(velocidad_inicial)
        self.slider_media_speed.pack(side="left", padx=(0, 8))
        self.lbl_media_speed_val.pack(side="left")

        ctk.CTkLabel(frame_s, text="Tu Nombre:").grid(row=5, column=0, padx=10, pady=5, sticky="e")
        self.entry_streamer_name = ctk.CTkEntry(frame_s, width=220)
        self.entry_streamer_name.insert(0, self.config_data.get("streamer_name", ""))
        self.entry_streamer_name.grid(row=5, column=1, pady=5, sticky="w")
        self.entry_streamer_name.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        ctk.CTkLabel(frame_s, text="Pronunciación:").grid(row=6, column=0, padx=10, pady=5, sticky="e")
        self.entry_streamer_pron = ctk.CTkEntry(frame_s, width=220)
        self.entry_streamer_pron.insert(0, self.config_data.get("streamer_pronunciation", ""))
        self.entry_streamer_pron.grid(row=6, column=1, pady=5, sticky="w")
        self.entry_streamer_pron.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        ctk.CTkLabel(frame_s, text="Formato:").grid(row=7, column=0, padx=10, pady=5, sticky="e")
        self.entry_format = ctk.CTkEntry(frame_s, width=380)
        self.entry_format.insert(0, self.config_data.get("speech_format", "$user$ dijo $msg$"))
        self.entry_format.grid(row=7, column=1, pady=5, sticky="w")
        self.entry_format.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        ctk.CTkLabel(frame_s, text="Límite Caracteres:").grid(row=8, column=0, padx=10, pady=5, sticky="e")
        self.entry_limit = ctk.CTkEntry(frame_s, width=80)
        self.entry_limit.insert(0, str(self.config_data.get("char_limit", 200)))
        self.entry_limit.grid(row=8, column=1, pady=5, sticky="w")
        self.entry_limit.bind("<KeyRelease>", self._programar_guardado_en_caliente)

        frame_remote_box = ctk.CTkFrame(self.tab_remote)
        frame_remote_box.pack(fill="x", padx=15, pady=15)

        ctk.CTkLabel(frame_remote_box, text="Acceso desde Red Local", font=("Arial", 15, "bold")).grid(
            row=0, column=0, columnspan=3, pady=(10, 4), padx=15, sticky="w"
        )
        ctk.CTkLabel(
            frame_remote_box,
            text="Abre el chat en otro dispositivo de tu misma red. La dirección y el token permanecen ocultos por defecto.",
            text_color="#9aa0a6",
        ).grid(row=1, column=0, columnspan=3, pady=(0, 10), padx=15, sticky="w")

        self.switch_remote_server = ctk.CTkSwitch(
            frame_remote_box, text="Servidor Remoto Activo", command=self._toggle_remote_server
        )
        if self.config_data.get("remote_chat_enabled", False):
            self.switch_remote_server.select()
        else:
            self.switch_remote_server.deselect()
        self.switch_remote_server.grid(row=2, column=0, padx=15, pady=8, sticky="w")

        self.lbl_remote_status = ctk.CTkLabel(
            frame_remote_box, text="Estado: Detenido", font=("Consolas", 12, "bold")
        )
        self.lbl_remote_status.grid(row=2, column=1, padx=15, pady=8, sticky="w")

        ctk.CTkLabel(frame_remote_box, text="Dirección Local:").grid(row=3, column=0, padx=15, pady=8, sticky="e")
        self.lbl_remote_url = ctk.CTkLabel(
            frame_remote_box, text="••••••••••••••••••••••", font=("Consolas", 12, "bold")
        )
        self.lbl_remote_url.grid(row=3, column=1, padx=15, pady=8, sticky="w")

        frame_remote_btns = ctk.CTkFrame(frame_remote_box, fg_color="transparent")
        frame_remote_btns.grid(row=3, column=2, padx=15, pady=8, sticky="e")

        self.btn_toggle_remote_url = ctk.CTkButton(
            frame_remote_btns, text="Mostrar URL", width=115, command=self._toggle_remote_url_visibility
        )
        self.btn_toggle_remote_url.pack(side="left", padx=(0, 6))

        self.btn_copy_remote_url = ctk.CTkButton(
            frame_remote_btns, text="Copiar URL", width=115, command=self._copiar_url_remota
        )
        self.btn_copy_remote_url.pack(side="left")

        ctk.CTkLabel(frame_remote_box, text="Token:").grid(row=4, column=0, padx=15, pady=8, sticky="e")
        self.lbl_remote_token = ctk.CTkLabel(
            frame_remote_box, text="No disponible", font=("Consolas", 12, "bold")
        )
        self.lbl_remote_token.grid(row=4, column=1, padx=15, pady=8, sticky="w")

        frame_token_btns = ctk.CTkFrame(frame_remote_box, fg_color="transparent")
        frame_token_btns.grid(row=4, column=2, padx=15, pady=8, sticky="e")

        self.btn_toggle_remote_token = ctk.CTkButton(
            frame_token_btns, text="Mostrar Token", width=115, command=self._toggle_remote_token_visibility
        )
        self.btn_toggle_remote_token.pack(side="left", padx=(0, 6))

        self.btn_copy_remote_token = ctk.CTkButton(
            frame_token_btns, text="Copiar Token", width=115, command=self._copiar_token_remoto
        )
        self.btn_copy_remote_token.pack(side="left")

        frame_banned_tab = ctk.CTkFrame(self.tab_banned, fg_color="transparent")
        frame_banned_tab.pack(fill="both", expand=True, padx=10, pady=10)

        ctk.CTkLabel(
            frame_banned_tab, text="Términos Bloqueados (Enter para añadir)", font=("Arial", 14, "bold")
        ).pack(anchor="w", padx=10, pady=5)

        f_bin = ctk.CTkFrame(frame_banned_tab, fg_color="transparent")
        f_bin.pack(fill="x", padx=10, pady=5)

        self.entry_new_banned = ctk.CTkEntry(f_bin, placeholder_text="Escribe término y presiona Enter...", width=320)
        self.entry_new_banned.pack(side="left", padx=5)
        self.entry_new_banned.bind("<Return>", lambda e: self.agregar_termino())

        self.btn_add_banned = ctk.CTkButton(f_bin, text="Añadir", command=self.agregar_termino)
        self.btn_add_banned.pack(side="left", padx=5)

        self.scroll_banned = ctk.CTkScrollableFrame(frame_banned_tab, height=520)
        self.scroll_banned.pack(fill="both", expand=True, padx=10, pady=5)
        self.actualizar_lista_banned()

        f_tdiag = ctk.CTkFrame(self.tab_diag, fg_color="transparent")
        f_tdiag.pack(fill="x", padx=10, pady=5)
        ctk.CTkLabel(f_tdiag, text="Consola de Diagnóstico Interno", font=("Arial", 14, "bold")).pack(
            side="left", padx=5
        )
        self.btn_export_log = ctk.CTkButton(f_tdiag, text="Exportar Log (.txt)", command=self.exportar_log)
        self.btn_export_log.pack(side="right", padx=5)

        self.btn_check_update = ctk.CTkButton(
            f_tdiag, text="Buscar Actualización", command=self.buscar_actualizacion
        )
        self.btn_check_update.pack(side="right", padx=5)

        self.diag_box = ctk.CTkTextbox(self.tab_diag, height=520, font=("Consolas", 11))
        self.diag_box.pack(fill="both", expand=True, padx=10, pady=5)
        self.diag_box.configure(state="disabled")

    def limpiar_busqueda_usuarios(self):
        if hasattr(self, "entry_search_user"):
            self.entry_search_user.delete(0, "end")
            self.actualizar_lista_usuarios()

    def _actualizar_estado_boton_mute(self):
        if not hasattr(self, "btn_toggle_user_mute"):
            return
        if not self.usuario_seleccionado or self.usuario_seleccionado not in self.users_data:
            self.btn_toggle_user_mute.configure(
                text="Mutear Usuario", fg_color="#495057", hover_color="#343a40", state="disabled"
            )
            return

        esta_muteado = bool(self.users_data[self.usuario_seleccionado].get("muted", False))
        self.btn_toggle_user_mute.configure(state="normal")
        if esta_muteado:
            self.btn_toggle_user_mute.configure(
                text="Desmutear Usuario", fg_color="#2b8a3e", hover_color="#237032"
            )
        else:
            self.btn_toggle_user_mute.configure(
                text="Mutear Usuario", fg_color="#c92a2a", hover_color="#a61e1e"
            )

    def actualizar_lista_usuarios(self):
        for w in self.scroll_users.winfo_children():
            w.destroy()

        filtro = ""
        if hasattr(self, "entry_search_user"):
            filtro = self.entry_search_user.get().strip().lower()

        for k, info in self.users_data.items():
            if not isinstance(info, dict):
                continue

            nombre = str(info.get("nombre", k))
            alias = str(info.get("alias", ""))
            plataforma = str(info.get("plataforma", "?"))
            esta_muteado = bool(info.get("muted", False))

            if filtro:
                coincide = (
                    filtro in k.lower()
                    or filtro in nombre.lower()
                    or filtro in alias.lower()
                    or filtro in plataforma.lower()
                )
                if not coincide:
                    continue

            prefijo_mute = "🔇 " if esta_muteado else ""
            texto_alias = f" ({alias})" if alias else ""
            es_seleccionado = k == self.usuario_seleccionado
            color_boton = "#1f6aa5" if es_seleccionado else ("#3b2329" if esta_muteado else "#2b2b2b")

            btn = ctk.CTkButton(
                self.scroll_users,
                text=f"{prefijo_mute}[{plataforma}] {nombre}{texto_alias}",
                fg_color=color_boton,
                hover_color="#3a3a3a",
                anchor="w",
                command=lambda key=k: self.cargar_usuario_editor(key),
            )
            btn.pack(fill="x", pady=2)

    def cargar_usuario_editor(self, k):
        if k not in self.users_data:
            return
        self.usuario_seleccionado = k
        d = self.users_data[k]
        d.setdefault("muted", False)

        nombre = d.get("nombre", k)
        plataforma = d.get("plataforma", "?")
        estado_txt = " [MUTE]" if d.get("muted") else ""
        self.lbl_selected_user.configure(text=f"{nombre} ({plataforma}){estado_txt}")

        self.entry_user_alias.delete(0, "end")
        self.entry_user_alias.insert(0, d.get("alias", ""))
        self.combo_user_group.set(d.get("grupo", "Regular"))
        self.combo_user_voice.set(d.get("voice", "Por Defecto"))
        self.slider_user_rate.set(d.get("rate", 0))
        self.slider_user_vol.set(d.get("volume", 100))

        self._actualizar_estado_boton_mute()
        self.actualizar_lista_usuarios()

    def alternar_mute_usuario_seleccionado(self):
        if not self.usuario_seleccionado or self.usuario_seleccionado not in self.users_data:
            return
        d = self.users_data[self.usuario_seleccionado]
        nuevo_estado = not bool(d.get("muted", False))
        d["muted"] = nuevo_estado
        cm.guardar_usuarios(self.users_data)

        nombre = d.get("nombre", self.usuario_seleccionado)
        plataforma = d.get("plataforma", "?")
        estado_txt = " [MUTE]" if nuevo_estado else ""
        self.lbl_selected_user.configure(text=f"{nombre} ({plataforma}){estado_txt}")
        self._actualizar_estado_boton_mute()
        self.actualizar_lista_usuarios()
        self.log_diagnostico("Sistema", f"Usuario '{nombre}' {'muteado' if nuevo_estado else 'desmuteado'} en caliente.")

    def guardar_ajustes_usuario(self, silencioso=False):
        if not self.usuario_seleccionado or self.usuario_seleccionado not in self.users_data:
            return
        d = self.users_data[self.usuario_seleccionado]
        d["alias"] = self.entry_user_alias.get().strip()
        d["grupo"] = self.combo_user_group.get()
        d["voice"] = self.combo_user_voice.get()
        d["rate"] = int(self.slider_user_rate.get())
        d["volume"] = int(self.slider_user_vol.get())
        d.setdefault("muted", False)
        cm.guardar_usuarios(self.users_data)
        self.actualizar_lista_usuarios()
        if not silencioso:
            self.log_diagnostico("Sistema", f"Ajustes guardados para {d.get('nombre', self.usuario_seleccionado)}")

    def actualizar_lista_banned(self):
        for w in self.scroll_banned.winfo_children():
            w.destroy()
        for word in self.config_data.get("banned_words", []):
            f = ctk.CTkFrame(self.scroll_banned, fg_color="#242424")
            f.pack(fill="x", pady=2, padx=5)
            ctk.CTkLabel(f, text=word, font=("Consolas", 12)).pack(side="left", padx=10)
            ctk.CTkButton(
                f, text="X", width=30, height=22, fg_color="#c92a2a", command=lambda w=word: self.eliminar_termino(w)
            ).pack(side="right", padx=5, pady=2)

    def agregar_termino(self):
        w = self.entry_new_banned.get().strip().lower()
        if not w:
            return
        banned = self.config_data.get("banned_words", [])
        if w not in banned:
            banned.append(w)
            self.config_data["banned_words"] = banned
            cm.guardar_config(self.config_data)
            self.entry_new_banned.delete(0, "end")
            self.actualizar_lista_banned()

    def eliminar_termino(self, w):
        banned = self.config_data.get("banned_words", [])
        if w in banned:
            banned.remove(w)
            self.config_data["banned_words"] = banned
            cm.guardar_config(self.config_data)
            self.actualizar_lista_banned()


if __name__ == "__main__":
    app = PolySpeechApp()
    app.mainloop()