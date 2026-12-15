"""A tiny local server for the studio.

  GET  /api/run?seed=N[&drafter=quick|ollama&model=...]   draft a day and repair it
  POST /api/repair   (body: a schedules JSON object)         repair a day you wrote
Everything else is the studio's static files. It listens on 127.0.0.1 only.
"""
from __future__ import annotations

import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import drafter, export, model, repair

MAX_BODY = 2_000_000


class Handler(SimpleHTTPRequestHandler):
    world = None

    def _send(self, status, payload):
        body = (payload if isinstance(payload, str) else json.dumps(payload)).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _run(self, draft, seed, source, world=None):
        world = world or self.world
        return export.to_json(export.run_payload(world, repair.repair(world, draft), seed, source))

    def do_GET(self):
        url = urlparse(self.path)
        if url.path != "/api/run":
            return super().do_GET()
        try:
            self._get_run(url)
        except Exception as e:                    # never drop the connection: the page would think we're down
            self._send(500, {"error": f"something went wrong on the server: {type(e).__name__}: {e}"})

    def _get_run(self, url):
        q = parse_qs(url.query)
        try:
            seed = int(q.get("seed", ["5"])[0])
        except ValueError:
            return self._send(400, {"error": "seed must be a whole number"})
        kind = q.get("drafter", ["quick"])[0]
        if kind not in ("quick", "ollama"):
            return self._send(400, {"error": "drafter must be quick or ollama"})
        try:
            if kind == "ollama":
                draft = drafter.ollama_draft(self.world, model=q.get("model", ["llama3.2"])[0])
            else:
                draft = drafter.quick_draft(self.world, seed=seed)
        except drafter.DrafterError as e:
            return self._send(502, {"error": str(e)})
        except model.ScheduleError as e:
            return self._send(422, {"error": f"the model's day doesn't work: {e}"})
        self._send(200, self._run(draft, seed, kind))

    def do_POST(self):
        if urlparse(self.path).path != "/api/repair":
            return self._send(404, {"error": "not found"})
        try:
            self._post_repair()
        except Exception as e:
            self._send(500, {"error": f"something went wrong on the server: {type(e).__name__}: {e}"})

    def _post_repair(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY:
            return self._send(400, {"error": f"send a schedules JSON body (up to {MAX_BODY // 1_000_000} MB)"})
        try:
            day = model.read_schedules(self.world, json.loads(self.rfile.read(length)), partial=True)
        except json.JSONDecodeError as e:
            return self._send(400, {"error": f"that file isn't valid JSON: {e}"})
        except model.ScheduleError as e:
            return self._send(400, {"error": str(e)})
        partial = len(day) < len(self.world.villagers)
        world = self.world.subset(day) if partial else self.world
        body = json.loads(self._run(day, None, "imported", world))
        if partial:
            body["partial"] = {"checked": len(day), "of": len(self.world.villagers)}
        self._send(200, body)

    def log_message(self, *args):
        pass


def make_server(port=8000, world_file=model.WORLD_FILE):
    Handler.world = model.load_world(world_file)
    return ThreadingHTTPServer(("127.0.0.1", port), partial(Handler, directory=str(export.STUDIO)))


def serve(port=8000, world_file=model.WORLD_FILE):
    httpd = make_server(port, world_file)
    print(f"NPC Schedule Studio on http://localhost:{port}  (Ctrl+C to stop)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
