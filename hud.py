"""Louie's HUD: a floating, always-on-top window. Started by app.py (menu: Show HUD)."""
import json
import sys
from pathlib import Path

import webview

import config


HUD_MODE_FILE = Path.home() / "Library" / "Application Support" / "Louie" / "hud_mode.txt"


def _mode():
    """'notch', 'float' or 'orb', as last picked in Louie's menu; config.HUD_NOTCH until then."""
    try:
        m = HUD_MODE_FILE.read_text().strip()
        return m if m in ("notch", "orb") else "float"
    except OSError:
        return getattr(config, "HUD_MODE", "notch" if getattr(config, "HUD_NOTCH", False) else "float")


ORB = _mode() == "orb"       # a small orb instead of Louie; it stays where you put it
NOTCH = _mode() == "notch"   # small Louie hiding in the camera notch, or free-floating
RIGHT_PAD = 200     # room on Louie's right for the typing box
FULL = (570, 280)   # Louie on the right, room on his left for his speech bubble
CHAT = (320, 70)     # notch mode: just the typing box, opened by clicking Louie
MINI = (100, 135)    # minimized: Louie at half size, no bubble
POS_FILE = Path.home() / "Library" / "Application Support" / "Louie" / "hud_position.json"


def load_position():
    """Where you last dragged Louie (Cocoa coordinates of his top-left corner), if it's still on a screen."""
    try:
        from AppKit import NSScreen, NSPointInRect
        p = json.loads(POS_FILE.read_text())
        x, top = float(p["x"]), float(p["top"])
        if any(NSPointInRect((x + 40, top - 40), s.frame()) for s in NSScreen.screens()):
            return x, top
    except Exception:
        pass
    return None


def notch_spot(w, h):
    """Top-left (Cocoa) for a w x h window so mini Louie hangs just under the camera notch, centred."""
    from AppKit import NSScreen
    s = NSScreen.screens()[0]
    f = s.frame()
    try:
        left, right = s.auxiliaryTopLeftArea(), s.auxiliaryTopRightArea()
        cx = (left.origin.x + left.size.width + right.origin.x) / 2      # middle of the notch
        notch_bottom = left.origin.y
    except Exception:                                                   # no notch: top centre under the menu bar
        cx = f.origin.x + f.size.width / 2
        notch_bottom = s.visibleFrame().origin.y + s.visibleFrame().size.height
    # in mini size his hat starts ~37 px below the window top: tuck the tip of it up into the notch
    return cx - w / 2 + 3, notch_bottom + 30


def keep_on_screen(ns):
    """If Louie's window hangs off the screens (e.g. a monitor was unplugged), slide him back into view
    on the screen that shows most of him. Returns True if he was moved."""
    try:
        from AppKit import NSScreen
        f = ns.frame()
        x, y, w, h = f.origin.x, f.origin.y, f.size.width, f.size.height

        def overlap(v):
            ox = max(0, min(x + w, v.origin.x + v.size.width) - max(x, v.origin.x))
            oy = max(0, min(y + h, v.origin.y + v.size.height) - max(y, v.origin.y))
            return ox * oy
        screens = [s.visibleFrame() for s in NSScreen.screens()]
        v = max(screens, key=overlap)
        if overlap(v) == 0:
            v = screens[0]                       # nowhere at all: bring him to the main screen
        pad = RIGHT_PAD if w > MINI[0] else 0   # the typing-box room may hang off the right edge
        nx = min(max(x, v.origin.x), v.origin.x + v.size.width - (w - pad))
        ny = min(max(y, v.origin.y), v.origin.y + v.size.height - h)
        if abs(nx - x) > 0.5 or abs(ny - y) > 0.5:
            ns.setFrameOrigin_((nx, ny))
            return True
    except Exception:
        pass
    return False


placed = False   # set once Louie has been put in his spot; moves before that aren't yours


flying = False   # while he flies around on his own, his spot isn't saved


def save_position(ns_window):
    if not placed or flying or NOTCH:
        return
    try:
        f = ns_window.frame()
        POS_FILE.write_text(json.dumps({"x": f.origin.x, "top": f.origin.y + f.size.height}))
    except Exception:
        pass


class Api:
    def __init__(self):
        self.window = None
        self.busy = False

    def set_busy(self, on):
        """The page tells us when Louie is listening, thinking or talking (then he stays put)."""
        self.busy = bool(on)

    def hide(self):
        self.window.destroy()

    def set_chat(self, on):
        """Notch mode: open or close the small typing box under the notch. Returns False when not in notch mode."""
        if not NOTCH:
            return False
        from PyObjCTools import AppHelper
        win = self.window
        w, h = CHAT if on else MINI
        win.resize(w, h)

        def place():
            ns = win.native
            if on:                                   # the typing box goes just under the menu bar, clear of the camera
                from AppKit import NSScreen
                s_ = NSScreen.screens()[0]
                vis = s_.visibleFrame()
                cx = notch_spot(w, h)[0] + w / 2
                ns.setFrameTopLeftPoint_((cx - w / 2, vis.origin.y + vis.size.height - 8))
            else:
                ns.setFrameTopLeftPoint_(notch_spot(w, h))
            if on:                                   # borderless: make it key so you can type into it
                from AppKit import NSApplication
                NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
                ns.makeKeyAndOrderFront_(None)
        AppHelper.callAfter(place)
        return True

    def set_mini(self, on):
        """Shrink Louie to half size (or back), keeping the top-right corner (where he is) in place."""
        w, h = MINI if on else FULL
        win = self.window
        top = win.y
        right = win.x + win.width - (0 if win.width <= MINI[0] else RIGHT_PAD)   # Louie's right edge
        win.resize(w, h)
        win.move(right - w + (0 if on else RIGHT_PAD), top)
        if NOTCH and on:
            from PyObjCTools import AppHelper

            def put():
                ns = win.native
                ns.setFrameTopLeftPoint_(notch_spot(ns.frame().size.width, ns.frame().size.height))
            AppHelper.callAfter(put)


def hud_position(w, h):
    """Top-right corner of the main display (the one with the menu bar), or None to let macOS choose.
    config.HUD_SCREEN: "main" (default) or "" for no fixed spot."""
    if getattr(config, "HUD_SCREEN", "main") != "main":
        return None, None
    try:
        from AppKit import NSScreen
        screen = NSScreen.screens()[0]  # screens()[0] is always the menu-bar display
        frame, vis = screen.frame(), screen.visibleFrame()
        menubar = frame.size.height - (vis.origin.y + vis.size.height)
        # tuck the office into the corner: its right wall touches the screen edge,
        # its roof sits just under the menu bar (the drawing reaches the right edge of the window and has ~12 px of empty space on top)
        return int(frame.origin.x + frame.size.width - w - 105), int(menubar + 2)  # just left of the desktop icons
    except Exception:
        return None, None


def idle_seconds():
    """Seconds since the last mouse or keyboard input."""
    try:
        import Quartz
        return Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateCombinedSessionState, Quartz.kCGAnyInputEventType)
    except Exception:
        return 0.0


def fly_around(api):
    """When nothing happens on the desktop for a while, Louie flies around the main screen.
    As soon as you touch the mouse or keyboard (or he has something to say), he glides to a stop and stays
    wherever he is; that becomes his new spot.
    Runs on the main thread from a 60 fps timer, so the window glides instead of stepping."""
    import math
    import random
    import threading
    import time
    import AppKit
    from AppKit import NSScreen
    global flying

    after = getattr(config, "HUD_FLY_AFTER_S", 90)
    if not after:
        return
    CRUISE = getattr(config, "HUD_FLY_SPEED", 420)   # points per second while flying around
    HOME_SPEED = 1600                                 # on the way back to his spot
    st = {"pos": None, "vel": [0.0, 0.0], "last": time.monotonic(), "idle": 0.0, "idle_at": 0.0,
          "vx_for_page": 0.0, "pt": 0.0, "rate": 1.0, "ramp": 0.0, "start": None, "path": None,
          "pause_until": 0.0, "next_pause": 0.0}

    def make_path():
        """A random, endlessly flowing curve over the main screen (sums of slow sine waves)."""
        vis = NSScreen.screens()[0].visibleFrame()
        f = api.window.native.frame()
        x0, y0 = vis.origin.x, vis.origin.y
        w, h = vis.size.width - f.size.width, vis.size.height - f.size.height
        k = CRUISE / 420.0
        rnd = lambda: random.uniform(0, 2 * math.pi)
        fx = [0.21 * k * random.uniform(0.85, 1.15), 0.53 * k * random.uniform(0.85, 1.15)]
        fy = [0.29 * k * random.uniform(0.85, 1.15), 0.67 * k * random.uniform(0.85, 1.15)]
        px, py = [rnd(), rnd()], [rnd(), rnd()]

        def at(t):
            ux = 0.68 * math.sin(fx[0] * t + px[0]) + 0.32 * math.sin(fx[1] * t + px[1])
            uy = 0.68 * math.sin(fy[0] * t + py[0]) + 0.32 * math.sin(fy[1] * t + py[1])
            return [x0 + w * (0.5 + 0.47 * ux), y0 + h * (0.5 + 0.45 * uy)]
        return at

    def smoothstep(a):
        a = max(0.0, min(1.0, a))
        return a * a * (3 - 2 * a)

    def notch_tick(ns, now, dt):
        """Tucked up inside the notch (just above the top of the screen) until the mouse goes to the notch
        or you talk to him; then he slides down, and back up a moment after."""
        from AppKit import NSEvent
        f = ns.frame()
        w, h = f.size.width, f.size.height
        if w > MINI[0] + 1:                               # not shrunk yet: wait
            return
        hx, home_top = notch_spot(w, h)
        hidden_top = home_top + h + 6
        if "ny" not in st:
            st["ny"], st["out_until"] = hidden_top, now + 3.0     # say hello once at start-up
        s = NSScreen.screens()[0]
        try:
            left, right = s.auxiliaryTopLeftArea(), s.auxiliaryTopRightArea()
            nx0, nx1, ny0 = left.origin.x + left.size.width - 30, right.origin.x + 30, left.origin.y - 8
        except Exception:
            nx0, nx1, ny0 = hx - 30, hx + w + 30, s.frame().size.height - 40
        m = NSEvent.mouseLocation()
        at_notch = nx0 <= m.x <= nx1 and m.y >= ny0
        over_him = st["ny"] < hidden_top - 10 and f.origin.x <= m.x <= f.origin.x + w and f.origin.y <= m.y <= f.origin.y + h
        if api.busy:
            st["out_until"] = max(st["out_until"], now + 2.5)
        elif at_notch or over_him:
            st["out_until"] = max(st["out_until"], now + 1.2)
        out = now < st["out_until"]
        target = home_top if out else hidden_top
        k = 1 - math.exp(-(11.0 if out else 6.0) * dt)    # pops out quickly, tucks away a little slower
        st["ny"] += (target - st["ny"]) * k
        if abs(target - st["ny"]) < 0.3:
            st["ny"] = target
        ns.setFrameTopLeftPoint_((hx, st["ny"]))

    def tick(*_):
        global flying
        now = time.monotonic()
        dt = min(0.05, now - st["last"])
        st["last"] = now
        try:
            if now - st["idle_at"] > 0.25:                # reading the idle time 4x a second is plenty
                st["idle"], st["idle_at"] = idle_seconds(), now
            wants = placed and not ORB and not api.busy and after <= st["idle"] < 30 * 60
            ns = api.window.native
            if NOTCH:
                notch_tick(ns, now, dt)                   # hides in the notch; peeks out for the mouse or a chat
                return
            if not flying:
                if now - st.get("screen_check", 0) > 2:   # screens changed? keep him in view
                    st["screen_check"] = now
                    if keep_on_screen(ns):
                        save_position(ns)
                if wants:
                    f = ns.frame()
                    st["pos"] = [f.origin.x, f.origin.y]
                    st["start"] = list(st["pos"])
                    st["vel"], st["pt"], st["ramp"], st["rate"] = [0.0, 0.0], 0.0, 0.0, 1.0
                    st["path"] = make_path()
                    st["next_pause"] = now + random.uniform(8, 16)
                    flying = True
                return
            pos, vel = st["pos"], st["vel"]
            if wants:
                # now and then drift to a gentle hover, then carry on (path time slows, never jumps)
                if now > st["next_pause"]:
                    st["pause_until"] = now + random.uniform(1.5, 3.0)
                    st["next_pause"] = st["pause_until"] + random.uniform(8, 16)
                goal_rate = 0.0 if now < st["pause_until"] else 1.0
                st["rate"] += (goal_rate - st["rate"]) * (1 - math.exp(-1.8 * dt))
                st["pt"] += dt * st["rate"]
                st["ramp"] = min(1.0, st["ramp"] + dt / 2.5)   # blend from where he was onto the path
                p = st["path"](st["pt"])
                b = smoothstep(st["ramp"])
                tx = st["start"][0] + (p[0] - st["start"][0]) * b
                ty = st["start"][1] + (p[1] - st["start"][1]) * b
                # critically damped spring towards the moving point: no overshoot, no corners
                wn = 3.2
                ax = wn * wn * (tx - pos[0]) - 2 * wn * vel[0]
                ay = wn * wn * (ty - pos[1]) - 2 * wn * vel[1]
                vel[0] += ax * dt; vel[1] += ay * dt
            else:
                d = math.exp(-7.0 * dt)                   # you're back: glide to a stop right here
                vel[0] *= d; vel[1] *= d
            pos[0] += vel[0] * dt; pos[1] += vel[1] * dt
            ns.setFrameOrigin_((pos[0], pos[1]))
            st["vx_for_page"] = vel[0]
            if not wants and math.hypot(*vel) < 8:        # came to a stop: stay here
                st["vel"] = [0.0, 0.0]
                st["vx_for_page"] = 0.0
                flying = False
                save_position(ns)                         # remember this spot for next time
        except Exception:
            flying = False

    def page_updates():
        """Tell the page how fast he's flying (for leaning and the jets), off the main thread."""
        sent = None
        while True:
            time.sleep(0.05)
            msg = (round(st["vx_for_page"] / 5) * 5, flying)
            if msg != sent:
                sent = msg
                try:
                    api.window.evaluate_js(f"setFlight({msg[0]}, {1 if msg[1] else 0})")
                except Exception:
                    pass

    # Move in step with the screen's refresh (display link) so there's no judder; fall back to a timer.
    try:
        import objc
        from Foundation import NSObject

        class _Ticker(NSObject):
            def step_(self, link):
                tick()

        ticker = _Ticker.alloc().init()
        link = NSScreen.screens()[0].displayLinkWithTarget_selector_(ticker, "step:")
        link.addToRunLoop_forMode_(AppKit.NSRunLoop.mainRunLoop(), AppKit.NSRunLoopCommonModes)
        st["timer"] = (ticker, link)                      # keep them alive
        log_line("flying in sync with the display")
    except Exception as e:
        log_line(f"display link unavailable ({e}); using a 60 fps timer")
        timer = AppKit.NSTimer.timerWithTimeInterval_repeats_block_(1 / 60, True, tick)
        AppKit.NSRunLoop.mainRunLoop().addTimer_forMode_(timer, AppKit.NSRunLoopCommonModes)
        st["timer"] = timer                               # keep it alive
    threading.Thread(target=page_updates, daemon=True).start()


def log_line(text):
    print(f"hud: {text}", flush=True)


def main():
    url = sys.argv[1] + ("&look=orb" if ORB else "")
    api = Api()
    x, y = hud_position(*FULL)
    api.window = webview.create_window(
        "Louie", url, js_api=api,
        width=FULL[0], height=FULL[1], min_size=MINI, x=x, y=y,
        frameless=True, easy_drag=False, transparent=True,
        on_top=config.HUD_ON_TOP, background_color="#000000", shadow=False,
    )

    def hide_from_dock():
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().setActivationPolicy_(1)  # accessory: no Dock icon
        except Exception:
            pass
        pin_everywhere()

    def pin_everywhere():
        """Keep Louie's office on every desktop and outside Stage Manager's stages."""
        try:
            from PyObjCTools import AppHelper

            def apply():
                ns = api.window.native
                # all Spaces | stationary | not in the window cycle | allowed next to full-screen apps
                ns.setCollectionBehavior_((1 << 0) | (1 << 4) | (1 << 6) | (1 << 8))
                saved = load_position()
                if NOTCH:
                    ns.setLevel_(25)                      # status-bar level: allowed up by the menu bar
                    ns.setStyleMask_(0)                   # borderless, so macOS doesn't push him below the menu bar
                    import threading           # never wait on the page from the main thread
                    threading.Thread(target=lambda: api.window.evaluate_js("setMini(true)"), daemon=True).start()
                    f = ns.frame()
                    ns.setFrameTopLeftPoint_(notch_spot(f.size.width, f.size.height))
                    ns.orderFrontRegardless()
                    return
                if saved:           # back where you last dragged him
                    ns.setFrameTopLeftPoint_(saved)
                elif x is not None:   # first time: top-right of the main display
                    from AppKit import NSScreen
                    top = NSScreen.screens()[0].frame().size.height
                    ns.setFrameTopLeftPoint_((x, top - y))
                keep_on_screen(ns)
                ns.orderFrontRegardless()
                apply.runs = getattr(apply, "runs", 0) + 1
                if apply.runs >= 2:        # from now on, moves are you dragging him: remember them
                    global placed
                    placed = True
            AppHelper.callAfter(apply)
            AppHelper.callAfter(lambda: fly_around(api))
            # macOS (Stage Manager) sometimes nudges a new window right after it appears: put him back once more
            import threading
            threading.Timer(1.5, lambda: AppHelper.callAfter(apply)).start()
        except Exception:
            pass

    api.window.events.moved += lambda *a: save_position(api.window.native)

    webview.start(hide_from_dock)


if __name__ == "__main__":
    main()
