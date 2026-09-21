"""
The /static mount: scripts, the stylesheet and the vendored libraries.

Starlette sends each file with an ETag and a Last-Modified date but no
Cache-Control, which leaves the browser to guess how long its copy stays fresh
- and the usual guess is a tenth of the file's age, so a script untouched for
three weeks is reused for two days without asking. A script changed in the
meantime goes unseen until a hard refresh, and the page runs the old one: the
first sign of it here was the company switcher dropping the period it had just
been taught to carry.

`no-cache` is not "don't cache". The browser keeps its copy and asks before
each use; the ETag answers, and a file that has not changed costs a 304 with
no body. For a tool served from this machine that is nothing, and a changed
file is picked up on the next load.
"""

from fastapi.staticfiles import StaticFiles


class RevalidatedStaticFiles(StaticFiles):
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response
