"""Louie's full-screen view. Started by app.py (menu: Full screen view, or "Louie, go full screen")."""
import os
import sys

import webview


class Api:
    def __init__(self):
        self._window = None

    def close(self):
        os._exit(0)      # end at once: after a plain window close the process can linger, and little Louie stays hidden

    def toggle_fullscreen(self):
        self._window.toggle_fullscreen()


def dress_up():
    """In the Dock: his own name and orb instead of Python's."""
    try:
        from pathlib import Path
        from AppKit import NSApplication, NSImage
        from PyObjCTools import AppHelper
        icon = Path(__file__).with_name("Louie.app") / "Contents" / "Resources" / "Louie.icns"

        def go():
            image = NSImage.alloc().initWithContentsOfFile_(str(icon))
            if image:
                NSApplication.sharedApplication().setApplicationIconImage_(image)
        AppHelper.callAfter(go)
    except Exception as e:
        print("Dock icon unchanged:", e)


def main():
    try:
        from Foundation import NSBundle
        NSBundle.mainBundle().infoDictionary()["CFBundleName"] = "Louie"
    except Exception:
        pass
    api = Api()
    api._window = webview.create_window("Louie", sys.argv[1], js_api=api, width=1280, height=800,
                                        min_size=(720, 480), fullscreen=True, background_color="#070b16")
    api._window.events.closed += lambda *a: os._exit(0)   # closed with Cmd+W or the red button
    webview.start(dress_up)


if __name__ == "__main__":
    main()
