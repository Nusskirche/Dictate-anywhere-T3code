"""The floating bubble. Looks like T3 Code's voice pill, and stays above every normal window."""
import ctypes
import math
import time
from ctypes import wintypes as w
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

import win

user32 = win.user32
gdi32 = ctypes.WinDLL("gdi32")

FILL, TEXT, RED = (14, 14, 15), (241, 243, 247), (255, 82, 82)
BARS = 29        # T3: 112 px wide, a 2 px bar every 4 px
SMOOTH = 4       # shapes are drawn this much larger, then scaled down
MARGIN = 8       # room around the pill for its shadow
PIN_SECONDS = 0.25


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", w.DWORD), ("biWidth", w.LONG), ("biHeight", w.LONG), ("biPlanes", w.WORD),
                ("biBitCount", w.WORD), ("biCompression", w.DWORD), ("biSizeImage", w.DWORD),
                ("biXPelsPerMeter", w.LONG), ("biYPelsPerMeter", w.LONG), ("biClrUsed", w.DWORD),
                ("biClrImportant", w.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte),
                ("format", ctypes.c_ubyte)]


user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.GetDC.argtypes = [w.HWND]
user32.GetDC.restype = w.HDC
user32.ReleaseDC.argtypes = [w.HWND, w.HDC]
user32.UpdateLayeredWindow.argtypes = [w.HWND, w.HDC, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE), w.HDC,
                                       ctypes.POINTER(w.POINT), w.DWORD, ctypes.POINTER(BLENDFUNCTION), w.DWORD]
gdi32.CreateCompatibleDC.argtypes = [w.HDC]
gdi32.CreateCompatibleDC.restype = w.HDC
gdi32.CreateDIBSection.argtypes = [w.HDC, ctypes.POINTER(BITMAPINFOHEADER), w.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
gdi32.CreateDIBSection.restype = w.HBITMAP
gdi32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
gdi32.SelectObject.restype = w.HGDIOBJ
gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
gdi32.DeleteDC.argtypes = [w.HDC]


class GhostWindow:
    """A see-through window that never takes focus or clicks. Use it from one thread."""

    def __init__(self):
        # topmost | layered | no-activate | tool window (not in Alt+Tab) | click-through
        style = 0x8 | 0x80000 | 0x08000000 | 0x80 | 0x20
        self.hwnd = user32.CreateWindowExW(style, "Static", "Write Anywhere bubble", 0x80000000,
                                           0, 0, 1, 1, None, None, None, None)
        if not self.hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.shown = False

    def paint(self, image, x, y):
        rgba = np.asarray(image, np.uint16)
        alpha = rgba[..., 3:]
        bgra = np.concatenate([rgba[..., 2::-1] * alpha // 255, alpha], axis=2).astype(np.uint8)
        width, height = image.size
        screen = user32.GetDC(None)
        memory = gdi32.CreateCompatibleDC(screen)
        header = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(memory, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        try:
            ctypes.memmove(bits, bgra.tobytes(), bgra.nbytes)
            before = gdi32.SelectObject(memory, bitmap)
            user32.UpdateLayeredWindow(self.hwnd, screen, ctypes.byref(w.POINT(x, y)),
                                       ctypes.byref(w.SIZE(width, height)), memory, ctypes.byref(w.POINT(0, 0)),
                                       0, ctypes.byref(BLENDFUNCTION(0, 0, 255, 1)), 2)
            gdi32.SelectObject(memory, before)
        finally:
            gdi32.DeleteObject(bitmap)
            gdi32.DeleteDC(memory)
            user32.ReleaseDC(None, screen)
        if not self.shown:
            user32.ShowWindow(self.hwnd, 8)  # show without activating
            self.shown = True
            self.pin()

    def pin(self):
        """Other always-on-top windows can cover ours, so move back to the front."""
        user32.SetWindowPos(self.hwnd, w.HWND(-1), 0, 0, 0, 0, 0x1 | 0x2 | 0x10)

    def hide(self):
        if self.shown:
            user32.ShowWindow(self.hwnd, 0)
            self.shown = False


@lru_cache(maxsize=4)
def font(size):
    return ImageFont.truetype("segoeui.ttf", size)


def loudness(rms):
    """T3's curve. The extra gain replaces the volume boost a browser adds to the microphone."""
    return min(1.0, max(0.0, rms) * 8) ** 0.75


def draw(mode, text, width, height, scale, levels, clock):
    """One frame. Sizes are in unscaled pixels; the pill sits MARGIN in from each edge."""
    k = scale * SMOOTH
    size = (round((width + 2 * MARGIN) * scale), round((height + 2 * MARGIN) * scale))
    big = (size[0] * SMOOTH, size[1] * SMOOTH)
    left, top = MARGIN * k, MARGIN * k
    right, bottom = big[0] - left, big[1] - top
    middle, radius = (top + bottom) / 2, (bottom - top) / 2
    down = lambda layer: layer.resize(size, Image.BOX)

    image = Image.new("RGBA", size)
    for grow, strength in ((3, 14), (2, 20), (1, 30)):  # soft shadow
        shadow = Image.new("L", big)
        ImageDraw.Draw(shadow).rounded_rectangle(
            (left - grow * k, top - (grow - 1) * k, right + grow * k, bottom + (grow + 1) * k),
            radius + grow * k, fill=strength)
        image.alpha_composite(Image.merge("RGBA", [Image.new("L", size)] * 3 + [down(shadow)]))
    outline, inside = Image.new("L", big), Image.new("L", big)
    ImageDraw.Draw(outline).rounded_rectangle((left, top, right, bottom), radius, fill=255)
    ImageDraw.Draw(inside).rounded_rectangle((left + k, top + k, right - k, bottom - k), radius - k, fill=255)
    image.paste((88, 89, 94, 255), (0, 0), down(outline))
    image.paste((*FILL, 255), (0, 0), down(inside))

    ink = Image.new("L", big)
    pen = ImageDraw.Draw(ink)
    text_x = None
    if mode in ("listening", "meeting"):
        dot = Image.new("L", big)
        ImageDraw.Draw(dot).ellipse((left + 12 * k, middle - 3.5 * k, left + 19 * k, middle + 3.5 * k), fill=255)
        image.paste((*RED, 255), (0, 0), down(dot))
    if mode == "listening":
        start, span, tall = left + 27 * k, 112 * k, 22
        for i, level in enumerate(levels):
            at = i / (BARS - 1)
            centre = max(0.0, 1 - abs(2 * at - 1))
            half = (2 + (tall - 3) * level * (0.33 + 0.67 * math.sqrt(centre))) * k / 2
            edge = min(1.0, (at + 0.03) / 0.15, (1.03 - at) / 0.15)
            x = start + at * (span - 2 * k)
            pen.rounded_rectangle((x, middle - half, x + 2 * k, middle + half), k,
                                  fill=round(255 * edge * (0.28 + 0.72 * level)))
    elif mode == "busy":
        x, r, turn = left + 20 * k, 6 * k, clock * 400 % 360
        pen.arc((x - r, middle - r, x + r, middle + r), 0, 360, fill=60, width=round(1.8 * k))
        pen.arc((x - r, middle - r, x + r, middle + r), turn, turn + 100, fill=255, width=round(1.8 * k))
        text_x = 34
    elif mode == "meeting":
        text_x = 27
    elif mode == "message":
        text_x = 16
    if text_x is not None:
        letters = Image.new("L", size)
        ImageDraw.Draw(letters).text(((MARGIN + text_x) * scale, size[1] / 2), text, font=font(round(13 * scale)),
                                     fill=255, anchor="lm")
        ink = ImageChops.lighter(down(ink), letters)
    else:
        ink = down(ink)
    # Text that is wider than a pill still growing must not spill over its edge.
    image.paste((*TEXT, 255), (0, 0), ImageChops.multiply(ink, down(inside)))
    if mode == "idle":
        image.putalpha(image.getchannel("A").point(lambda a: a * 3 // 4))
    return image


def natural_size(mode, text, scale):
    if mode == "idle":
        return 36, 9
    if mode == "listening":
        return 27 + 112 + 14, 32
    words = font(round(13 * scale)).getlength(text) / scale
    return {"busy": 34, "meeting": 27}.get(mode, 16) + words + 16, 32


class Bubble:
    def __init__(self):
        self.window = GhostWindow()
        self.mode, self.text = None, ""
        self.size = None
        self.levels = [0.0] * BARS
        self.place = None
        self.checked = 0.0
        self.painted = None
        moves = w.BOOL(True)
        user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(moves), 0)  # "Show animations in Windows"
        self.animated = bool(moves.value)

    def update(self, mode, text="", rms=0.0):
        """Call about 30 times a second. Modes: idle, listening, busy, message, meeting, or None to hide."""
        now = time.monotonic()
        if now - self.checked >= PIN_SECONDS or (mode != self.mode and mode != "idle"):
            self.checked = now
            self.place = win.bubble_place()
            if self.window.shown:
                self.window.pin()
        area, scale, full_screen, raised = self.place
        if mode is None or (mode == "idle" and full_screen):  # not on top of a film
            self.mode, self.size, self.painted = mode, None, None
            return self.window.hide()
        if mode == "listening" and self.mode != "listening":
            self.levels = [0.0] * BARS
        self.levels = [*self.levels[1:], loudness(rms)]
        self.mode, self.text = mode, text
        target = natural_size(mode, text, scale)
        if self.size is None or not self.animated:
            self.size = target
        else:
            step = lambda a, b: b if abs(b - a) < 0.6 else a + (b - a) * 0.4
            self.size = (step(self.size[0], target[0]), step(self.size[1], target[1]))
        frame = (mode, text, self.size, self.place)
        if mode in ("idle", "message", "meeting") and frame == self.painted:
            return
        self.painted = frame
        image = draw(mode, text, *self.size, scale, self.levels, now)
        left, _, right, bottom = area
        x = (left + right - image.width) // 2
        lift = 12 + (48 if raised else 0)
        self.window.paint(image, x, bottom - image.height - round((lift - MARGIN) * scale))
