"""Loopback OpenAI-compatible embedding fixture with inspectable HTTP receipts."""

from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
from threading import Thread


@contextmanager
def local_embedding_server():
    records = []
    control = {"dimension": 8, "status": 200}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/__test/requests":
                self.reply(200, records)
            else:
                self.reply(404, {})

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            texts = data.get("input", [])
            records.append({
                "path": self.path, "model": data.get("model"),
                "input_count": len(texts), "dimensions": data.get("dimensions"),
            })
            if control["status"] != 200:
                self.reply(control["status"], {"error": {"message": "Controlled test failure"}})
                return
            dimension = control["dimension"]
            self.reply(200, {
                "model": data["model"],
                "data": [
                    {
                        "index": index,
                        "embedding": [
                            (byte + 1) / 256
                            for byte in hashlib.shake_128(text.encode()).digest(dimension)
                        ],
                    }
                    for index, text in enumerate(texts)
                ],
                "usage": {"prompt_tokens": len(texts), "total_tokens": len(texts)},
            })

        def reply(self, status, body):
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_args):
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/v1/embeddings", records, control
        finally:
            server.shutdown()
            worker.join()
