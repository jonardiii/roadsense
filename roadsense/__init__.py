"""So the website also starts from the top folder (D:\\roadsense-web), not only from its own folder (web):

    python -m flask --app roadsense run        (from D:\\roadsense-web, or from D:\\roadsense-web\\web)

The website itself lives in web\\roadsense. This stand-in only points Python there, so it is the very same website,
with the same database and files (web\\instance), whichever folder it is started from. For everyday use,
web\\run_website.bat (or python web\\serve.py) is still the way: it starts the proper server (Waitress)."""
import os as _os

_REAL = _os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "web", "roadsense")
if not _os.path.isfile(_os.path.join(_REAL, "__init__.py")):
    raise ImportError("RoadSense's website was not found in " + _REAL)

# this package's parts are the real ones, and Flask finds the real templates, static files and instance folder
__path__ = [_REAL]
__file__ = _os.path.join(_REAL, "__init__.py")
if __spec__ is not None:
    __spec__.origin = __file__
    if __spec__.submodule_search_locations is not None:
        __spec__.submodule_search_locations[:] = [_REAL]

with open(__file__, encoding="utf-8") as _f:
    exec(compile(_f.read(), __file__, "exec"))
