import math
import random
import sys
import ctypes

# CYBER EYE — pixelated, glitchy eye that LOOKS at your cursor anywhere on the desktop.
# Controls: move mouse ANYWHERE on screen = look, hold LMB ANYWHERE = blink,
#           G = glitch on/off, F = fullscreen, ESC = quit.
# Global cursor/click tracking: native on Windows (ctypes). On Linux/macOS: `pip install pynput`.

IS_WIN = sys.platform.startswith("win")
if IS_WIN:
    try:
        ctypes.windll.user32.SetProcessDPIAware()   # real pixel coordinates (no DPI scaling mismatch)
    except Exception:
        pass

import pygame

pygame.init()
pygame.display.set_caption("CYBER EYE // global mouse tracking")
W, H = 1000, 650
screen = pygame.display.set_mode((W, H), pygame.RESIZABLE)
clock = pygame.time.Clock()

try:
    DESK_W, DESK_H = pygame.display.get_desktop_sizes()[0]
except Exception:
    _i = pygame.display.Info()
    DESK_W, DESK_H = _i.current_w, _i.current_h


# ----------------------------------------------------------------- global input
class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


_pynput = None
_pynput_down = {"v": False}
if IS_WIN:
    _u32 = ctypes.windll.user32
    _u32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(_POINT)]
else:
    try:
        from pynput import mouse as _pm
        _pynput = _pm.Controller()

        def _on_click(x, y, button, pressed):
            if button == _pm.Button.left:
                _pynput_down["v"] = pressed

        _pm.Listener(on_click=_on_click).start()
    except Exception:
        _pynput = None


def global_mouse():
    """Cursor position in desktop coordinates, or None if unavailable."""
    if IS_WIN:
        pt = _POINT()
        _u32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y
    if _pynput is not None:
        return _pynput.position
    return None


def global_lmb():
    if IS_WIN:
        return bool(_u32.GetAsyncKeyState(0x01) & 0x8000)
    if _pynput is not None:
        return _pynput_down["v"]
    return False


def window_origin():
    """Top-left of the window's client area in desktop coordinates."""
    try:
        if IS_WIN:
            hwnd = pygame.display.get_wm_info()["window"]
            pt = _POINT(0, 0)
            _u32.ClientToScreen(hwnd, ctypes.byref(pt))
            return pt.x, pt.y
        from pygame._sdl2.video import Window
        return Window.from_display_module().position
    except Exception:
        return None


# ----------------------------------------------------------------- state
PIX = 3                      # pixelation factor (bigger = chunkier)
BLACK = (5, 6, 10)

glitch_on = True
fullscreen = False
held_local = False
was_held = False
auto_blink_t = 0.0
next_auto = random.uniform(2.5, 6.0)
blink = 0.0
gx = gy = 0.0                # smoothed gaze
jx = jy = 0.0                # micro-saccade (current)
jtx = jty = 0.0              # micro-saccade (target)
next_jit = 0.5
glitch_level = 0.0
next_burst = random.uniform(1.5, 4.0)
t_all = 0.0
static = {}


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


# ----------------------------------------------------------------- static assets
def build_static(sw, sh):
    lw, lh = max(1, sw // PIX), max(1, sh // PIX)
    cx, cy = lw / 2, lh / 2
    rx, ry = lw * 0.38, lh * 0.27
    rnd = random.Random(7)

    scl = pygame.Surface((lw, lh))
    scl.fill((196, 198, 204))
    for _ in range(int(lw * lh * 0.22)):
        x, y = rnd.randrange(lw), rnd.randrange(lh)
        d = clamp(abs(x - cx) / rx, 0, 1) ** 2
        r = rnd.random()
        if r < d * 0.55:
            col = rnd.choice([(70, 12, 24), (120, 20, 34), (45, 45, 52)])
        elif r < 0.8:
            col = (245, 245, 248)
        else:
            col = (150, 152, 160)
        scl.set_at((x, y), col)
    for _ in range(26):
        side = rnd.choice([-1, 1])
        if rnd.random() < 0.65:
            x, y = cx + side * rx * rnd.uniform(0.75, 0.98), cy + rnd.uniform(-0.1, 0.1) * ry
        else:
            x, y = cx + side * rx * rnd.uniform(0.2, 0.7), cy + rnd.choice([-1, 1]) * ry * rnd.uniform(0.5, 0.8)
        ang = math.atan2(cy - y, cx - x) + rnd.uniform(-0.5, 0.5)
        for _ in range(rnd.randint(8, 22)):
            nx, ny = x + math.cos(ang) * 3, y + math.sin(ang) * 3
            pygame.draw.line(scl, (200, 25, 48), (x, y), (nx, ny), 1)
            x, y = nx, ny
            ang += rnd.uniform(-0.45, 0.45)
            if abs(x - cx) < rx * 0.42:
                break

    # iris wedges (fractions of iris radius) — drawn per-frame with 3D foreshortening
    R = int(ry * 0.80)
    palette = [(228, 32, 58), (245, 150, 160), (150, 14, 32), (255, 80, 98), (240, 215, 218), (200, 20, 44)]
    wedges = []
    n = 120
    for i in range(n):
        a0 = i * math.tau / n
        a1 = (i + 0.7) * math.tau / n
        col = palette[i % 2] if rnd.random() < 0.6 else rnd.choice(palette)
        wedges.append((a0, a1, rnd.uniform(0.28, 0.40), rnd.uniform(0.82, 0.93), col))

    glow = pygame.Surface((lw, lh), pygame.SRCALPHA)
    for k in range(10, 0, -1):
        pygame.draw.ellipse(glow, (130, 0, 28, 5),
                            (cx - rx * (0.9 + k * 0.05), cy - ry * (1.0 + k * 0.12),
                             2 * rx * (0.9 + k * 0.05), 2 * ry * (1.0 + k * 0.12)))

    # eyeball volume: dark vignette toward the lids/corners
    shade = pygame.Surface((lw, lh), pygame.SRCALPHA)
    steps = 22
    for i in range(steps):
        t = i / (steps - 1)
        sx, sy = rx * (1.08 - 0.72 * t), ry * (1.3 - 0.95 * t)
        pygame.draw.ellipse(shade, (25, 0, 10, int(165 * (1 - t) ** 2.2)),
                            (cx - sx, cy - sy, 2 * sx, 2 * sy))

    # shadow cast by the upper lid
    hh = max(2, int(ry * 0.75))
    lidsh = pygame.Surface((lw, hh), pygame.SRCALPHA)
    for j in range(hh):
        pygame.draw.line(lidsh, (15, 0, 8, int(150 * (1 - j / hh) ** 2)), (0, j), (lw, j))

    scan = pygame.Surface((sw, sh), pygame.SRCALPHA)
    for y in range(0, sh, 3):
        pygame.draw.line(scan, (0, 0, 0, 55), (0, y), (sw, y))

    static.clear()
    static.update(size=(sw, sh), lw=lw, lh=lh, scl=scl, R=R, wedges=wedges,
                  glow=glow, shade=shade, lidsh=lidsh, scan=scan)


# ----------------------------------------------------------------- eye drawing
def outline(cx, cy, rx, ry, o_up, o_lo, n=70):
    pts = []
    for i in range(n + 1):
        t = i / n
        pts.append((cx - rx + 2 * rx * t, cy - ry * o_up * math.sin(math.pi * t) ** 0.72))
    for i in range(n, -1, -1):
        t = i / n
        pts.append((cx - rx + 2 * rx * t, cy + ry * 0.78 * o_lo * math.sin(math.pi * t) ** 0.72))
    return pts


def draw_eye(low, gaze_x, gaze_y, blink_v, t):
    lw, lh, R = static["lw"], static["lh"], static["R"]
    cx, cy = lw / 2, lh / 2
    rx, ry = lw * 0.38, lh * 0.27

    # the whole eyeball drifts a little toward what it looks at (parallax)
    ecx = cx + gaze_x * lw * 0.018
    ecy = cy + gaze_y * lh * 0.022

    o = max(0.03, 1.0 - blink_v)
    o_up = max(0.03, o * (1 - 0.16 * gaze_y))     # upper lid follows the gaze down/up
    o_lo = max(0.03, o * (1 + 0.06 * gaze_y))

    low.fill(BLACK)
    low.blit(static["glow"], (0, 0))

    layer = pygame.Surface((lw, lh))
    layer.fill((196, 198, 204))
    layer.blit(static["scl"], (int(ecx - cx), int(ecy - cy)))

    # ---- 3D: iris sits on a sphere. Position = sphere projection, shape = foreshortened.
    yaw, pitch = gaze_x * 0.85, gaze_y * 0.70
    ix = ecx + math.sin(yaw) * rx * 0.55
    iy = ecy + math.sin(pitch) * ry * 0.50
    cosA = clamp(math.cos(yaw) * math.cos(pitch), 0.5, 1.0)
    sinA = math.sqrt(1 - cosA * cosA)
    phi = math.atan2(math.sin(pitch), math.sin(yaw)) if (abs(yaw) + abs(pitch)) > 1e-4 else 0.0
    cp, sp = math.cos(phi), math.sin(phi)

    def tf(x, y):
        x *= cosA                                  # squash along the gaze direction
        return (ix + x * cp - y * sp, iy + x * sp + y * cp)

    def circ(r, ox=0.0, n=30):
        return [tf(ox + r * math.cos(k * math.tau / n), r * math.sin(k * math.tau / n)) for k in range(n)]

    # dark rings on the sclera around the iris
    for rad, wd in ((1.22, 3), (1.42, 2)):
        for base in (0.0, math.pi):
            pts = []
            for k in range(14):
                a = base - 0.9 + 1.8 * k / 13
                b = a - phi
                pts.append(tf(R * rad * math.cos(b), R * rad * math.sin(b)))
            pygame.draw.lines(layer, (20, 12, 16), False, pts, wd)

    pygame.draw.polygon(layer, (30, 0, 8), circ(R))                       # limbal disc
    for a0, a1, fin, fout, col in static["wedges"]:
        r1, r2 = R * fin, R * fout
        pygame.draw.polygon(layer, col, [tf(math.cos(a0) * r1, math.sin(a0) * r1),
                                         tf(math.cos(a0) * r2, math.sin(a0) * r2),
                                         tf(math.cos(a1) * r2, math.sin(a1) * r2),
                                         tf(math.cos(a1) * r1, math.sin(a1) * r1)])
    pygame.draw.polygon(layer, (110, 6, 24), circ(R * 0.40))              # collarette

    # pupil sits in FRONT of the iris plane -> shifts toward gaze direction (parallax)
    pr = R * (0.38 + 0.025 * math.sin(t * 2.1) + 0.06 * blink_v)
    shift = R * 0.13 * sinA
    pygame.draw.polygon(layer, (70, 6, 22), circ(pr + 1.5, shift))
    pygame.draw.polygon(layer, (0, 0, 0), circ(pr, shift))

    # ---- volume: vignette + upper-lid shadow
    layer.blit(static["shade"], (int(ecx - cx), int(ecy - cy)))
    layer.blit(static["lidsh"], (0, int(ecy - ry * o_up)))

    # ---- corneal reflection: stays (almost) put in the world, only creeps with the cornea
    hx = ecx - rx * 0.12 + (ix - ecx) * 0.55
    hy = ecy - ry * 0.30 + (iy - ecy) * 0.55
    hl = max(3, R // 6)
    pygame.draw.rect(layer, (255, 255, 255), (int(hx), int(hy), hl, hl))
    pygame.draw.rect(layer, (255, 255, 255), (int(hx) + hl, int(hy) + 1, max(1, hl // 3), hl - 2))
    pygame.draw.rect(layer, (190, 225, 240), (int(hx + hl * 2.4), int(hy + hl * 2.2), max(1, hl // 2), max(1, hl // 2)))

    # ---- clip to the eyelid silhouette
    pts = outline(ecx, ecy, rx, ry, o_up, o_lo)
    mask = pygame.Surface((lw, lh), pygame.SRCALPHA)
    pygame.draw.polygon(mask, (255, 255, 255, 255), pts)
    content = layer.convert_alpha()
    content.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    low.blit(content, (0, 0))

    n = len(pts) // 2
    pygame.draw.lines(low, (60, 14, 26), False, pts[:n], 3)
    pygame.draw.lines(low, (90, 24, 40), False, pts[n:], 2)


# ----------------------------------------------------------------- glitch
def chroma(frame, off):
    if off < 1:
        return frame
    r = frame.copy()
    r.fill((255, 0, 0), special_flags=pygame.BLEND_RGB_MULT)
    gb = frame.copy()
    gb.fill((0, 255, 255), special_flags=pygame.BLEND_RGB_MULT)
    out = pygame.Surface(frame.get_size())
    out.blit(r, (int(off), 0))
    out.blit(gb, (-int(off), 0), special_flags=pygame.BLEND_RGB_ADD)
    return out


def glitch_frame(frame, level):
    sw, sh = frame.get_size()
    for _ in range(int(2 + level * 16)):
        h = random.randint(3, int(8 + level * 70))
        y = random.randrange(max(1, sh - h))
        if random.random() > 0.35 + level:
            continue
        strip = frame.subsurface((0, y, sw, h)).copy()
        frame.blit(strip, (random.randint(-int(10 + level * 120), int(10 + level * 120)), y))
    if level > 0.45:
        for _ in range(int(level * 14)):
            bw, bh = random.randint(30, 200), random.randint(8, 60)
            sx, sy = random.randrange(max(1, sw - bw)), random.randrange(max(1, sh - bh))
            dx, dy = random.randrange(max(1, sw - bw)), random.randrange(max(1, sh - bh))
            blk = frame.subsurface((sx, sy, bw, bh)).copy()
            if random.random() < 0.5:
                blk.fill(random.choice([(255, 30, 60), (0, 220, 230), (255, 255, 255)]),
                         special_flags=pygame.BLEND_RGB_MULT)
            frame.blit(blk, (dx, dy))
    for _ in range(2 + int(level * 6)):
        y, x = random.randrange(sh), random.randrange(sw)
        w = random.randrange(max(2, sw // 12), max(3, sw // 3))
        col = random.choice([(255, 0, 45), (0, 210, 230), (255, 255, 255)])
        pygame.draw.rect(frame, col, (x, y, min(w, sw - x), random.choice([1, 1, 2])))


def draw_ui(surface, font, global_ok):
    sw, sh = surface.get_size()
    lines = [("CYBER EYE // TRACKING ACTIVE", (235, 35, 65)),
             ("MOVE MOUSE ANYWHERE : LOOK   |   HOLD LMB ANYWHERE : BLINK" if global_ok
              else "MOVE MOUSE OVER WINDOW : LOOK   |   HOLD LMB : BLINK  (pip install pynput for global)",
              (145, 150, 165)),
             ("G : GLITCH   F : FULLSCREEN   ESC : QUIT", (90, 100, 115))]
    for i, (txt, col) in enumerate(lines):
        surface.blit(font.render(txt, True, col), (22, 18 + i * 22))
    pygame.draw.rect(surface, (65, 15, 28), (18, sh - 28, sw - 36, 1))


# ----------------------------------------------------------------- main loop
font = pygame.font.SysFont("consolas", 15)
running = True
while running:
    dt = min(clock.tick(60) / 1000.0, 0.05)
    t_all += dt

    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                running = False
            elif event.key == pygame.K_g:
                glitch_on = not glitch_on
            elif event.key == pygame.K_f:
                fullscreen = not fullscreen
                screen = (pygame.display.set_mode((0, 0), pygame.FULLSCREEN) if fullscreen
                          else pygame.display.set_mode((W, H), pygame.RESIZABLE))
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            held_local = True
        elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
            held_local = False

    sw, sh = screen.get_size()
    if static.get("size") != (sw, sh):
        build_static(sw, sh)

    # ---- where is the cursor relative to the eye? (works over the WHOLE desktop)
    gm, org = global_mouse(), window_origin()
    global_ok = gm is not None and org is not None
    if global_ok:
        dx = gm[0] - (org[0] + sw / 2)
        dy = gm[1] - (org[1] + sh / 2)
        tx = math.tanh(dx / (DESK_W * 0.25))
        ty = math.tanh(dy / (DESK_H * 0.25))
    else:
        mx, my = pygame.mouse.get_pos()
        tx = clamp((mx - sw / 2) / (sw * 0.5), -1, 1)
        ty = clamp((my - sh / 2) / (sh * 0.5), -1, 1)

    # click anywhere = blink
    held = held_local or global_lmb()
    if held and not was_held:
        glitch_level = max(glitch_level, 0.7)
    was_held = held

    next_auto -= dt
    if next_auto <= 0:
        auto_blink_t = 0.16
        next_auto = random.uniform(2.5, 6.0)
    auto_blink_t = max(0.0, auto_blink_t - dt)
    target = 1.0 if (held or auto_blink_t > 0) else 0.0
    blink += (target - blink) * min(1.0, dt * 22)

    # tiny saccades make the gaze feel alive
    next_jit -= dt
    if next_jit <= 0:
        jtx, jty = random.uniform(-0.035, 0.035), random.uniform(-0.03, 0.03)
        next_jit = random.uniform(0.3, 1.1)
    jx += (jtx - jx) * min(1.0, dt * 30)
    jy += (jty - jy) * min(1.0, dt * 30)

    gx += (tx - gx) * min(1.0, dt * 14)
    gy += (ty - gy) * min(1.0, dt * 14)

    next_burst -= dt
    if next_burst <= 0:
        glitch_level = random.uniform(0.6, 1.0)
        next_burst = random.uniform(2.0, 5.0)
    glitch_level = max(0.0, glitch_level - dt * 1.4)

    low = pygame.Surface((static["lw"], static["lh"]))
    draw_eye(low, clamp(gx + jx, -1, 1), clamp(gy + jy, -1, 1), blink, t_all)
    frame = pygame.transform.scale(low, (sw, sh))

    if glitch_on:
        frame = chroma(frame, 2 + glitch_level * 16)
        glitch_frame(frame, 0.08 + glitch_level * 0.92)
    frame.blit(static["scan"], (0, 0))

    screen.blit(frame, (0, 0))
    draw_ui(screen, font, global_ok)
    pygame.display.flip()

pygame.quit()