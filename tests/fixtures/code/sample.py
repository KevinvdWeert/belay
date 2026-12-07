import functools

TIMEOUT = 30


def route(path):
    def wrap(fn):
        return fn
    return wrap


@route("/hook")
def handler(request):
    return {"ok": True}


class Store:
    def get(self, key):
        return None
