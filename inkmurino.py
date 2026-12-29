#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Простейшая stop motion студия на GTK3 + OpenCV."""

import os
import platform
import sys
import time
import threading

import gi
import cv2

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk, GLib, GdkPixbuf

# Насколько велика область предпросмотра
PREVIEW_W, PREVIEW_H = 640, 480

# На Windows бэкенд MSMF часто подвешивает cap.read(),
# поэтому просим DirectShow; на других системах — поведение по умолчанию
BACKEND = cv2.CAP_DSHOW if sys.platform == "win32" else 0


def list_cameras():
    """Возвращает список пар (индекс_в_opencv, название_камеры)."""
    system = platform.system()

    # --- Windows: имена через DirectShow (нужен пакет pygrabber) ---
    if system == "Windows":
        try:
            from pygrabber.dshow_graph import FilterGraph
            names = FilterGraph().get_input_devices()
            return [(i, n.strip() or f"Камера {i}")
                    for i, n in enumerate(names)]
        except Exception:
            return [(i, f"Камера {i}") for i in range(5)]

    # --- Linux: имена из sysfs ---
    if system == "Linux":
        base = "/sys/class/video4linux"
        try:
            devices = []
            for dev in sorted(os.listdir(base)):
                num = int(dev.replace("video", ""))
                try:
                    with open(os.path.join(base, dev, "name"),
                              encoding="utf-8") as f:
                        name = f.read().strip()
                except OSError:
                    name = f"Камера {num}"
                devices.append((num, name))
            if devices:
                return devices
        except OSError:
            pass
        return [(i, f"Камера {i}") for i in range(5)]

    # --- macOS: имена через AVFoundation (нужен пакет pyobjc) ---
    if system == "Darwin":
        try:
            from AVFoundation import AVCaptureDevice, AVMediaTypeVideo
            devices = AVCaptureDevice.devicesWithMediaType_(AVMediaTypeVideo)
            return [(i, str(d.localizedName()))
                    for i, d in enumerate(devices)]
        except Exception:
            return [(i, f"Камера {i}") for i in range(5)]

    return [(i, f"Камера {i}") for i in range(5)]


def frame_to_pixbuf(frame):
    """numpy-кадр (BGR) -> GdkPixbuf для Gtk.Image"""
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    return GdkPixbuf.Pixbuf.new_from_data(
        rgb.tobytes(),
        GdkPixbuf.Colorspace.RGB,
        False,        # без альфа-канала
        8,            # бит на канал
        w, h,         # размер
        w * 3,        # шаг строки: 3 байта на пиксель
    )


class CameraWorker(threading.Thread):
    """Читает кадры с камеры в отдельном потоке.

    cap.read() может блокироваться на несколько секунд (драйверы,
    занятая камера), поэтому его нельзя вызывать из GTK-цикла:
    иначе окно «висит» и не реагирует на клики.
    """

    def __init__(self, index, resolution):
        super().__init__(daemon=True)
        self.lock = threading.Lock()
        self.running = True
        self.wanted_index = index
        self.wanted_res = resolution
        self.cap = None
        self.current = None       # что сейчас реально открыто (index, res)
        self.frame = None         # последний прочитанный кадр

    def run(self):
        self._open(self.wanted_index, self.wanted_res)
        while self.running:
            with self.lock:
                idx, res = self.wanted_index, self.wanted_res
            if self.current != (idx, res):
                self._open(idx, res)

            if self.cap and self.cap.isOpened():
                ok, frame = self.cap.read()
                if ok:
                    with self.lock:
                        self.frame = frame
            else:
                time.sleep(0.05)

    def _open(self, index, res):
        if self.cap:
            self.cap.release()
        cap = cv2.VideoCapture(index, BACKEND)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, res[0])
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, res[1])
        self.cap = cap
        self.current = (index, res)
        with self.lock:
            self.frame = None

    # ---- управление из GUI-потока ----

    def set_camera(self, index, resolution):
        with self.lock:
            self.wanted_index = index
            self.wanted_res = resolution

    def latest(self):
        with self.lock:
            return None if self.frame is None else self.frame.copy()

    def stop(self):
        self.running = False
        if self.cap:
            self.cap.release()


class StopMotionApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="InkMurino")
        self.set_default_size(PREVIEW_W + 320, PREVIEW_H + 80)
        self.connect("destroy", self.on_destroy)

        self.frames = []          # список кадров (numpy BGR)
        self.playing = False
        self.play_index = 0
        self.showing_camera = True
        self.tick_id = None
        self.last_tick = time.monotonic()   # время предыдущего тика
        self.acc = 0.0                      # накопленное «несыгранное» время
        self.worker = None                  # создаётся ниже, после списка камер

        main = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.add(main)

        # --- левая часть: предпросмотр + кнопки ---
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        main.pack_start(left, True, True, 0)

        self.preview = Gtk.Image()
        self.preview.set_size_request(PREVIEW_W, PREVIEW_H)
        left.pack_start(self.preview, True, True, 0)

        controls = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        left.pack_start(controls, False, False, 0)

        # выбор камеры — по реальным названиям
        self.cam_combo = Gtk.ComboBoxText()
        self.cam_names = {}       # позиция в списке -> индекс для OpenCV
        self.cam_combo.connect("changed", self.on_cam_changed)
        controls.pack_start(Gtk.Label(label="Камера:"), False, False, 0)
        controls.pack_start(self.cam_combo, False, False, 0)

        refresh_btn = Gtk.Button(label="⟳")
        refresh_btn.connect("clicked", self.on_refresh_cams)
        controls.pack_start(refresh_btn, False, False, 0)

        # разрешение
        self.res_combo = Gtk.ComboBoxText()
        for w, h in [(320, 240), (640, 480), (800, 600), (1280, 720)]:
            self.res_combo.append_text(f"{w}x{h}")
        self.res_combo.set_active(1)
        self.res_combo.connect("changed", self.on_res_changed)
        controls.pack_start(Gtk.Label(label="Разрешение:"), False, False, 0)
        controls.pack_start(self.res_combo, False, False, 0)

        # частота кадров
        self.fps_spin = Gtk.SpinButton.new_with_range(1, 60, 1)
        self.fps_spin.set_value(12)
        controls.pack_start(Gtk.Label(label="Кадр/с:"), False, False, 0)
        controls.pack_start(self.fps_spin, False, False, 0)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        left.pack_start(buttons, False, False, 0)

        shutter = Gtk.Button(label="📷")
        shutter.connect("clicked", self.on_shutter)
        buttons.pack_start(shutter, False, False, 0)

        self.view_btn = Gtk.Button(label="Показать кадр")
        self.view_btn.connect("clicked", self.on_toggle_view)
        buttons.pack_start(self.view_btn, False, False, 0)

        self.play_btn = Gtk.Button(label="▶")
        self.play_btn.connect("clicked", self.on_play)
        buttons.pack_start(self.play_btn, False, False, 0)

        export = Gtk.Button(label="Экспорт в AVI")
        export.connect("clicked", self.on_export)
        buttons.pack_start(export, False, False, 0)

        # --- правая часть: список кадров ---
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        main.pack_start(right, False, False, 0)

        right.pack_start(Gtk.Label(label="Кадры:"), False, False, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_size_request(300, PREVIEW_H + 60)
        right.pack_start(scroll, True, True, 0)

        self.store = Gtk.ListStore(int)          # номер кадра
        self.tree = Gtk.TreeView(model=self.store)
        renderer = Gtk.CellRendererText()
        col = Gtk.TreeViewColumn("Кадр", renderer, text=0)
        self.tree.append_column(col)
        self.tree.connect("cursor-changed", self.on_frame_selected)
        scroll.add(self.tree)

        del_btn = Gtk.Button(label="Удалить кадр")
        del_btn.connect("clicked", self.on_delete_frame)
        right.pack_start(del_btn, False, False, 0)

        self.fill_camera_list()   # заполняем список камер

        # камера теперь живёт в отдельном потоке
        self.worker = CameraWorker(self.cam_combo_index(),
                                   self.current_resolution())
        self.worker.start()

        self.tick_id = GLib.timeout_add(33, self.tick)
        self.show_all()

    # ---------- список камер ----------

    def fill_camera_list(self):
        """Заполняет комбобокс реальными названиями камер."""
        self.cam_combo.handler_block_by_func(self.on_cam_changed)
        self.cam_combo.remove_all()
        self.cam_names.clear()

        for pos, (idx, name) in enumerate(list_cameras()):
            self.cam_combo.append_text(name)
            self.cam_names[pos] = idx

        if len(self.cam_names) > 0:
            self.cam_combo.set_active(0)
        self.cam_combo.handler_unblock_by_func(self.on_cam_changed)

    def cam_combo_index(self):
        """Индекс устройства для OpenCV по выбранной позиции."""
        pos = self.cam_combo.get_active()
        return self.cam_names.get(pos, 0)

    def on_refresh_cams(self, btn):
        self.fill_camera_list()
        self.worker.set_camera(self.cam_combo_index(),
                               self.current_resolution())

    # ---------- камера и живой предпросмотр ----------

    def current_resolution(self):
        txt = self.res_combo.get_active_text() or "640x480"
        w, h = txt.split("x")
        return int(w), int(h)

    def on_cam_changed(self, combo):
        if self.worker is None:
            return
        self.worker.set_camera(self.cam_combo_index(),
                               self.current_resolution())

    def on_res_changed(self, combo):
        if self.worker is None:
            return
        self.worker.set_camera(self.cam_combo_index(),
                               self.current_resolution())

    def tick(self):
        """Живой предпросмотр (и кадры анимации при плее)."""
        now = time.monotonic()
        dt = now - self.last_tick
        self.last_tick = now

        if self.playing:
            self.play_tick(dt)
            return True

        if self.showing_camera and self.worker:
            frame = self.worker.latest()
            if frame is not None:
                self.update_preview(frame)
        return True

    def update_preview(self, frame):
        pix = frame_to_pixbuf(frame)
        self.preview.set_from_pixbuf(pix)

    # ---------- кадры ----------

    def on_shutter(self, btn):
        if self.worker is None:
            return
        frame = self.worker.latest()
        if frame is not None:
            self.frames.append(frame)
            self.store.append([len(self.frames)])
            self.tree.set_cursor(len(self.frames) - 1)

    def on_frame_selected(self, tree):
        if self.showing_camera:
            return
        model, row = tree.get_selection().get_selected()
        if row is None:
            return
        idx = model[row][0] - 1
        if 0 <= idx < len(self.frames):
            self.showing_camera = False
            self.update_preview(self.frames[idx])

    def on_delete_frame(self, btn):
        model, row = self.tree.get_selection().get_selected()
        if row is not None:
            idx = model[row][0] - 1
            del self.frames[idx]
            self.store.clear()
            for i in range(len(self.frames)):
                self.store.append([i + 1])
            if self.showing_camera:
                return
            if self.frames:
                # показать ближайший существующий кадр
                pos = min(idx, len(self.frames) - 1)
                self.update_preview(self.frames[pos])

    def on_toggle_view(self, btn):
        self.showing_camera = not self.showing_camera
        self.view_btn.set_label("Показать камеру" if not self.showing_camera
                                else "Показать кадр")
        if not self.showing_camera:
            model, row = self.tree.get_selection().get_selected()
            if row is not None:
                idx = model[row][0] - 1
                if 0 <= idx < len(self.frames):
                    self.update_preview(self.frames[idx])

    # ---------- плей ----------

    def on_play(self, btn):
        if not self.frames:
            return
        self.playing = not self.playing
        self.play_index = 0
        self.acc = 0.0
        self.last_tick = time.monotonic()
        self.play_btn.set_label("⏹" if self.playing else "▶")

    def play_tick(self, dt):
        """Продвигает анимацию ровно на столько кадров,
        сколько «прошло» реального времени с прошлого тика."""
        step = 1.0 / self.fps_spin.get_value()   # длительность одного кадра
        self.acc += dt
        while self.acc >= step:
            self.acc -= step
            self.play_index = (self.play_index + 1) % len(self.frames)
        self.update_preview(self.frames[self.play_index])

    # ---------- экспорт ----------

    def on_export(self, btn):
        if not self.frames:
            return
        dialog = Gtk.FileChooserDialog(
            title="Рендер анимации в InkMurino",
            parent=self,
            action=Gtk.FileChooserAction.SAVE,
        )
        dialog.add_buttons(
            Gtk.STOCK_CANCEL, Gtk.ResponseType.CANCEL,
            Gtk.STOCK_SAVE, Gtk.ResponseType.OK,
        )
        dialog.set_do_overwrite_confirmation(True)

        filt = Gtk.FileFilter()
        filt.set_name("AVI видео (*.avi)")
        filt.add_pattern("*.avi")
        dialog.add_filter(filt)

        dialog.set_current_name(f"inkmurino_{time.strftime('%H%M%S')}.avi")

        response = dialog.run()
        if response == Gtk.ResponseType.OK:
            path = dialog.get_filename()
            dialog.destroy()
            if not path.lower().endswith(".avi"):
                path += ".avi"
            self._write_avi(path)
        else:
            dialog.destroy()

    def _write_avi(self, name):
        w, h = self.frames[0].shape[1], self.frames[0].shape[0]
        writer = cv2.VideoWriter(
            name,
            cv2.VideoWriter_fourcc(*"MJPG"),
            self.fps_spin.get_value(),
            (w, h),
        )
        for f in self.frames:
            writer.write(f)
        writer.release()

    # ---------- завершение ----------

    def on_destroy(self, *args):
        if self.tick_id:
            GLib.source_remove(self.tick_id)
        if self.worker:
            self.worker.stop()
        Gtk.main_quit()


if __name__ == "__main__":
    StopMotionApp()
    Gtk.main()
