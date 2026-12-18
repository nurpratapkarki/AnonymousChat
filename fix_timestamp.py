from pathlib import Path
import sys


CSS = Path("app/static/css/messages.css")
JS = Path("app/static/js/messages.js")

if not CSS.is_file() or not JS.is_file():
    sys.exit("Run this from the project folder after the frontend split.")

css = CSS.read_text(encoding="utf-8")
js = JS.read_text(encoding="utf-8")

if ".time-separator" not in css or "'time-separator'" not in js:
    sys.exit("Timestamp support is not present in the frontend modules.")

print("Timestamp support is already up to date.")
