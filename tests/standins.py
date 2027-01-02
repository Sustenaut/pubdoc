"""Stand-ins for what pubdoc's versions drive: publet's `pub`, storage's
file routes, and poppler's pdfinfo, pdftotext and pdftoppm.

The `pub` stand-in keeps a corpus the way pub does, as far as pubdoc sees
it: publish writes each claim of a publet's source as an object named by
its SHA-384, and a doc naming them, each with a sig object (here, a digest
of its target under the key), records them in corpus.lock with the corpus's
key, and signs a generation listing what it added. corpus status, run with
the corpus as a parent, checks the generations alone, as pub does; read
refuses an object that does not hash to its name, and says whether its
author signed it. publish refuses without .publet/signing.key, as pub does.
"""

from __future__ import annotations

import base64
import hashlib
import json
import threading
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PUB = r'''#!PYTHON
import base64, hashlib, json, os, sys
from pathlib import Path

with open(os.environ["PUBDOC_TEST_LOG"], "a") as log:
    log.write(f"pub|{os.getcwd()}|{' '.join(sys.argv[1:])}\n")

VERSION = os.environ.get("PUBDOC_TEST_PUB_VERSION", "pub 0.10.0")
HASHES = {"sha2-256": hashlib.sha256, "sha2-384": hashlib.sha384}

def cid(data, alg=None):
    alg = alg or "sha2-384"
    return f"pub:{alg}:" + base64.b32encode(HASHES[alg](data).digest()).decode().lower().rstrip("=")

def alg_of(name):
    """The hash a name (a CID, or an object's file name) says it is by."""
    return name.replace("_", ":").split(":")[1]

def holds(name, data):
    """Whether `data` hashes to `name`, by the algorithm the name gives."""
    return file_of(cid(data, alg_of(name))) == file_of(name.replace("_", ":").removesuffix(".cbor"))

def key_object(secret):
    """A key's object, as pub makes it: from the secret's public half (here
    its hash), never the secret; the key is this object's identifier."""
    return json.dumps({"type": "key", "pubkey": hashlib.sha256(secret).hexdigest()}).encode()


def key_of(secret):
    return cid(key_object(secret))


def file_of(c):
    return c.replace(":", "_") + ".cbor"

def signature(key, target):
    return hashlib.sha256((key + target).encode()).hexdigest()

def load(objects, c):
    path = objects / file_of(c)
    if not path.is_file():
        sys.exit(f"not in {objects}: {c}")
    data = path.read_bytes()
    if not holds(c, data):
        sys.exit(f"{path} does not hash to its name")
    return json.loads(data)

def status(objects, c, obj):
    """Whether `obj`'s author signed it, as `pub read` says it."""
    if obj["type"] in ("sig", "key"):
        return "not-applicable"
    values = [s["body"]["value"] for s in (json.loads(p.read_bytes()) for p in objects.glob("*.cbor"))
              if s["type"] == "sig" and s["body"]["target"] == c and s["author"] == obj["author"]]
    if not values:
        return "missing"
    return "verified" if signature(obj["author"], c) in values else "invalid"

args = sys.argv[1:]
here = Path.cwd()

def set_author(value):
    (here / ".publet").mkdir(exist_ok=True)
    (here / ".publet" / "config").write_text(f"author={value}\n")

if args == ["--version"]:
    print(VERSION)
elif args == ["init"]:
    set_author("pub:sha2-256:placeholder")
elif args == ["corpus", "init"]:
    (here / "corpus.json").write_text('{"name": "corpus", "label": "corpus", "bound": 67108864, "parents": []}\n')
    set_author("pub:sha2-256:placeholder")
elif args[:2] == ["sign", "--generate-key"]:
    key = here / ".publet" / "signing.key"
    if key.exists():
        sys.exit(f"{key} already exists")
    key.write_text("mldsa87:" + os.urandom(32).hex() + "\n")
    set_author(key_of(key.read_bytes()))
    print(f"key      {key_of(key.read_bytes())}")
elif args[:2] == ["sign", "--restore-key"]:
    key = here / ".publet" / "signing.key"
    if not key.is_file():
        sys.exit("nothing to restore")
    made = key_of(key.read_bytes())
    expect = next((a.split("=", 1)[1] for a in args if a.startswith("--expect=")), None)
    committed = expect and (here / "objects" / file_of(expect)).is_file()
    if not committed and not any(a.startswith("--created=") for a in args):
        sys.exit("--created is required: the instant the key was made at")
    for arg in args:
        if arg.startswith("--expect=") and arg.split("=", 1)[1] != made:
            sys.exit(f"the secret is the key {made}, not {arg.split('=', 1)[1]}; nothing was changed")
    set_author(made)
    print(f"key      {made}")
elif args[:1] == ["build"]:
    for source in sorted(here.glob("publets/*/publet.json")):
        if "tag" not in json.loads(source.read_text()):
            sys.exit(f"{source}: `tag` is required")
    print("drafts built")
elif args[:1] == ["publish"]:
    key_file = here / ".publet" / "signing.key"
    if not key_file.is_file():
        sys.exit(f"no signing key at {key_file}")
    key = key_of(key_file.read_bytes())
    lock_path = here / "corpus.lock"
    lock = json.loads(lock_path.read_text()) if lock_path.is_file() else {"corpus": {"key": key}, "publets": []}
    slug = args[1]
    source = json.loads((here / "publets" / slug / "publet.json").read_text())
    objects = here / "objects"
    objects.mkdir(exist_ok=True)
    added = []

    def write(kind, body, signed=True):
        data = json.dumps({"author": key, "body": body, "type": kind}, sort_keys=True).encode()
        (objects / file_of(cid(data))).write_bytes(data)
        added.append(cid(data))
        if signed and not (kind.startswith("claim.") and os.environ.get("PUBDOC_TEST_PUB_UNSIGNED")):
            write("sig", {"target": cid(data), "value": signature(key, cid(data))}, signed=False)
        return cid(data)

    # As pub does at a corpus's first publish: its key object is committed.
    (objects / file_of(key)).write_bytes(key_object(key_file.read_bytes()))
    rows = [r for r in lock["publets"] if r["slug"].split("#")[0] != slug]
    claims = {name: write("claim.prose", claim) for name, claim in source["claims"].items()}
    doc = write("doc", {"title": source["tag"], "sections": [{"items": [{"ref": c}]} for c in claims.values()]})
    rows += [{"slug": f"{slug}#{name}", "cid": c} for name, c in claims.items()]
    rows.append({"slug": slug, "tag": source["tag"], "cid": doc})
    before = lock["corpus"].get("generation", {})
    index = before.get("index", -1) + 1
    generation = write("generation", {"added": list(added), "parent": before.get("cid"), "index": index})
    lock["corpus"] = {"key": key, "generation": {"index": index, "cid": generation}}
    lock["publets"] = rows
    lock_path.write_text(json.dumps(lock, indent=2))
    print(f"published {slug}")
elif args[:1] == ["read"]:
    target = args[-1]
    obj = load(here / "objects", target)
    print(json.dumps({"cid": target, "mode": None, "object": obj,
                      "signature": status(here / "objects", target, obj)}))
elif args[:2] == ["corpus", "status"]:
    parent = Path(json.loads((here / "corpus.json").read_text())["parents"][0]["path"])
    record = json.loads((parent / "corpus.lock").read_text())["corpus"]["generation"]["cid"]
    while record:
        generation = load(parent / "objects", record)
        if status(parent / "objects", record, generation) != "verified":
            sys.exit(f"parent: the signature of generation {record} does not verify")
        record = generation["body"]["parent"]
    print("verify  not built yet")
else:
    sys.exit(f"the pub stand-in does not do: {' '.join(args)}")
'''

# pubsec: logs what it was asked, and backs nothing up.
PUBSEC = """#!/bin/sh
echo "pubsec|$PWD|$*" >> "$PUBDOC_TEST_LOG"
"""

# pdfinfo, pdftotext and pdftoppm on a "PDF" that is lines of text: each
# line starting "page" is a page; its text is the rest of the line, and its
# picture a 4x1 PGM of the line's first four characters.
POPPLER = {
    "pdfinfo": 'echo "Pages: $(grep -c "^page" "$1")"\n',
    "pdftotext": 'grep "^page" "$1" | cut -d" " -f2-\n',
    "pdftoppm": ('pdf="$4"; prefix="$5"; n=0\n'
                 'grep "^page" "$pdf" | while IFS= read -r line; do n=$((n+1));'
                 ' printf "P5\\n4 1\\n255\\n%s" "$(printf %s "$line" | cut -c10-13)" > "$prefix-$n.pgm"; done\n'),
}


class Storage:
    """storage's file routes in memory: POST /<tenant>/files, GET
    /<tenant>/f/<id>/<name>, each needing the bearer token."""

    TOKEN = "test-token"

    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.kept: list[bool] = []
        self.deleted: list[str] = []
        self.requests = 0
        storage = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def authorized(self):
                storage.requests += 1
                # As storage's edge does: urllib's own agent is refused.
                if self.headers.get("User-Agent", "").startswith("Python-urllib"):
                    self.answer(403, b"error code: 1010")
                    return False
                if self.headers.get("Authorization") != f"Bearer {Storage.TOKEN}":
                    self.answer(401, {"error": "a token is needed"})
                    return False
                return True

            def answer(self, status, body):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                if not self.authorized():
                    return
                tenant = self.path.strip("/").split("/")[0]
                body = self.rfile.read(int(self.headers["Content-Length"]))
                message = BytesParser(policy=HTTP).parsebytes(
                    f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body)
                fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                          for part in message.iter_parts()}
                data, name = fields["file"], fields["name"].decode()
                ident = hashlib.sha256(data).hexdigest()
                storage.files[ident] = data
                storage.kept.append(fields.get("kept") == b"true")
                self.answer(200, {"id": ident, "name": name, "url": f"/{tenant}/f/{ident}/{name}",
                                  "type": "application/pdf", "size": len(data), "label": "",
                                  "subject": "", "kept": fields.get("kept") == b"true"})

            def do_DELETE(self):
                if not self.authorized():
                    return
                parts = self.path.strip("/").split("/")
                if len(parts) == 4 and parts[1] == "f" and parts[2] in storage.files:
                    del storage.files[parts[2]]
                    storage.deleted.append(parts[3])
                    self.answer(204, b"")
                else:
                    self.answer(404, {"error": "no such file"})

            def do_GET(self):
                if not self.authorized():
                    return
                parts = self.path.strip("/").split("/")
                if len(parts) == 4 and parts[1] == "f" and parts[2] in storage.files:
                    self.answer(200, storage.files[parts[2]])
                else:
                    self.answer(404, {"error": "no such file"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


def cid_of(data: bytes) -> str:
    return "pub:sha2-256:" + base64.b32encode(hashlib.sha256(data).digest()).decode().lower().rstrip("=")


class Engine:
    """The convergence engine's POST /requests, in memory: each gate kept with
    the bearer token it came with, answered 201 with an id."""

    TOKEN = "engine-test-token"
    # A member of the gates' group, reading one with their own token.
    READ_TOKEN = "engine-member-token"

    def __init__(self):
        self.gates: list[dict] = []
        self.decided: dict[str, dict] = {}  # by gate id: state and decided_by, as a reviewer decided it
        self.tampered: set[str] = set()
        engine = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                gate_id = self.path.removeprefix("/requests/")
                if self.headers.get("Authorization") != f"Bearer {Engine.READ_TOKEN}":
                    return self.answer(401, {"refused": "no-token"})
                number = int(gate_id.removeprefix("gate-")) if gate_id.startswith("gate-") else 0
                if not 0 < number <= len(engine.gates):
                    return self.answer(403, {"refused": "not-your-request"})
                gate, decided = engine.gates[number - 1], engine.decided.get(gate_id, {})
                text = gate["plan"] + (" " if gate_id in engine.tampered else "")
                self.answer(200, {"id": gate_id, "kind": "gate", "state": decided.get("state", "awaiting"),
                                  "group": gate["group"], "plan_sha256": hashlib.sha256(gate["plan"].encode()).hexdigest(),
                                  "plan_text": text, "decided_by": decided.get("decided_by", {}),
                                  "decided_at": "2026-12-07T10:00:00Z" if decided else ""})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path != "/requests":
                    self.answer(404, {"refused": "not-found"})
                elif self.headers.get("Authorization") != f"Bearer {Engine.TOKEN}":
                    self.answer(401, {"refused": "no-token"})
                elif len(body.get("plan", "").encode()) > 8192:
                    self.answer(413, {"refused": "plan-too-large"})
                else:
                    engine.gates.append(body)
                    self.answer(201, {"id": f"gate-{len(engine.gates)}", "kind": "gate", "state": "awaiting"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
