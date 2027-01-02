"""`pubdoc corpus init`: the corpus a repository's (or a project's) versions
are signed in, and its key, made once and backed up; or rebuilt around a
key put back from its backup.

    pubdoc corpus init [PROJECT] [--bitwarden-project ID] [--backup-name NAME] [--no-backup]

The corpus is the one the settings name (settings.py): a project's own when
its project.yml names one, else the repository's. Each step is done only
when it is not done yet, so running it again changes nothing:

1. With no key on this machine and no corpus.key in the config: `pub corpus
   init` makes the corpus (corpus.json, and the store .publet/), `pub sign
   --generate-key --principal=human` its key, and corpus.key in the config
   (pubdoc.yml, or the project's project.yml when it names its own corpus)
   then names the key `pubdoc verify` trusts.
2. With corpus.key in the config and no key on this machine: it stops. The
   key is restored with `pubsec signing-key restore`, never made again, or
   the key the config trusts would sign nothing.
3. With a key on this machine and no store around it (one just restored):
   `pub sign --restore-key` rebuilds the store's key object from it, and it
   must come out as the key corpus.key names. Once the corpus has published,
   its key object is committed in objects/ and is the key; before that the
   object is rebuilt from the secret and the instant the key was made at,
   --key-created (pub 0.4's 2026-09-16T00:00:00Z when not given).
4. pubrules.json's signing_keys declares the key file, under NAME in the
   Bitwarden project ID, where it does not yet (both are needed only then),
   and .gitignore keeps the store out of git.
5. `pubsec signing-key backup` backs every declared key up, asking for a
   Bitwarden token at a hidden prompt: pubsec's pinned wheel, fetched and
   checked against its sha256 first (uvx does not check a URL's #sha256=).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from pubcli import BadData, Unavailable, UsageError

from . import projects, settings, versions
from .errors import Stopped

PUBSEC_WHEEL = "https://github.com/Sustenaut/pubsec/releases/download/v0.3.1/pubsec-0.3.1-py3-none-any.whl"
PUBSEC_SHA256 = "e1f5fd270a6af71821a8b41287987ae18ba3af19bb9858c2003a9301805ae967"
STORE = ".publet"
KEY_FILE = "signing.key"
RULES = "pubrules.json"
# A key's name: sha2-256 for one pub 0.5 or earlier made (Ed25519), sha2-384
# for one pub 0.6 and later make (ML-DSA-87).
KEY_NAME = re.compile(r"^pub:sha2-(256|384):[a-z2-7]+$")
# When pub 0.4 and earlier dated every key made without --created.
LEGACY_CREATED = "2026-09-16T00:00:00Z"


class CorpusError(Stopped):
    pass


def author(corpus: Path) -> str | None:
    config = corpus / STORE / "config"
    if not config.is_file():
        return None
    for line in config.read_text(encoding="utf-8").splitlines():
        if line.startswith("author="):
            return line.split("=", 1)[1].strip()
    return None


def config_file(root: Path, project: projects.Project | None) -> Path:
    """Where corpus.key belongs: the project's project.yml when it names its
    own corpus, else the repository's pubdoc.yml."""
    if project and "corpus" in project.config:
        return project.file
    return root / settings.ROOT_FILE


def inside(root: Path, file: Path) -> str:
    """`file`, resolved, refused unless it lies in the repository at `root`:
    corpus init writes nothing anywhere else, and reads and writes the path
    this returns, never the one it was given."""
    base = os.path.realpath(root)
    target = os.path.realpath(file)
    if not target.startswith(base + os.sep):
        raise CorpusError(f"{file} is outside the repository at {root}; nothing written", BadData)
    return target


def _read(target: str) -> str:
    if not os.path.isfile(target):
        return ""
    with open(target, encoding="utf-8") as f:
        return f.read()


def _write(target: str, text: str) -> None:
    with open(target, "w", encoding="utf-8") as f:
        f.write(text)


def write_key(root: Path, file: Path, corpus_path: str, key: str) -> None:
    """Name `key` as corpus.key in `file`, keeping its other lines (comments
    included): a `corpus:` line in flow style gains or changes its key; a
    file without one gains one."""
    target = inside(root, file)
    text = _read(target)
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if line.startswith("corpus:"):
            body = line[len("corpus:"):].strip()
            if not (body.startswith("{") and body.endswith("}")):
                raise CorpusError(f"{projects.shown(file)}: its corpus: is not one line, "
                                  f"{{path: ..}}; add key: {key} to it yourself")
            fields = [f.strip() for f in body[1:-1].split(",") if f.strip() and not f.strip().startswith("key:")]
            lines[i] = f"corpus: {{{', '.join([*fields, f'key: {key}'])}}}"
            break
    else:
        lines.append(f"corpus: {{path: {corpus_path}, key: {key}}}")
    _write(target, "\n".join(lines) + "\n")


def declared(root: Path, key_path: str, name: str | None, project_id: str | None) -> str:
    """The Bitwarden name pubrules.json's signing_keys gives the key at `key_path`, or `name`,
    which it is to be declared as in the project `project_id`. It writes nothing."""
    config = json.loads(_read(inside(root, root / RULES)))
    for entry in config.get("signing_keys") or []:
        if entry.get("path") == key_path:
            return entry["bitwarden"]["name"]
    if not (name and project_id):
        raise CorpusError(f"{RULES} does not declare {key_path} in signing_keys: give --bitwarden-project "
                          "(the Bitwarden project's id) and --backup-name (the secret's name) to declare it", UsageError)
    return name


def declare(root: Path, key_path: str, name: str | None, project_id: str | None) -> str:
    """The key's Bitwarden name, declaring the key when it is not declared yet."""
    name = declared(root, key_path, name, project_id)
    rules = inside(root, root / RULES)
    text = _read(rules)
    config = json.loads(text)
    if any(entry.get("path") == key_path for entry in config.get("signing_keys") or []):
        return name
    entry = json.dumps({"path": key_path, "bitwarden": {"project": {"id": project_id}, "name": name}})
    if '"signing_keys": [' in text:
        text = text.replace('"signing_keys": [', f'"signing_keys": [\n    {entry},', 1)
    else:
        config["signing_keys"] = [json.loads(entry)]
        text = json.dumps(config, indent=2) + "\n"
    json.loads(text)  # still JSON
    _write(rules, text)
    return name


def ignore(root: Path, store: str) -> bool:
    gitignore = inside(root, root / ".gitignore")
    text = _read(gitignore)
    line = f"/{store}/"
    if line in text.splitlines():
        return False
    gap = "" if not text or text.endswith("\n") else "\n"
    _write(gitignore, f"{text}{gap}# A corpus's signing key and store: only on the approver's machine.\n"
                      f"{line}\n")
    return True


def restore_args(corpus: Path, trusted: str | None, key_created: str | None) -> list[str]:
    """`pub sign --restore-key`'s arguments. A corpus commits its key object
    in objects/ at its first publish: with it, `--expect` is all pub needs.
    Before that the key object is rebuilt from the secret and the settings
    it was made with, its creation instant included, which pub 0.5 no longer
    assumes: `key_created`, else pub 0.4's fixed one."""
    committed = trusted and (corpus / "objects" / f"{trusted.replace(':', '_')}.cbor").is_file()
    if committed:
        return ["sign", "--restore-key", f"--expect={trusted}"]
    args = ["sign", "--restore-key", "--principal=human", f"--created={key_created or LEGACY_CREATED}"]
    if trusted:
        args.append(f"--expect={trusted}")
    return args


def pubsec(root: Path, *args: str, ask: bool = True) -> int:
    """Run pubsec's pinned wheel, checked by its sha256; $PUBDOC_PUBSEC names
    another pubsec to run instead. What it says goes to stderr. It asks for a Bitwarden token on
    the terminal; that release has no --no-input, so without `ask` it gets no terminal."""
    way: dict[str, Any] = {"cwd": root, "stdout": sys.stderr}
    if not ask:
        way |= {"stdin": subprocess.DEVNULL, "start_new_session": True}
    if os.environ.get("PUBDOC_PUBSEC"):
        return subprocess.call([os.environ["PUBDOC_PUBSEC"], *args], **way)
    uvx = shutil.which("uvx")
    if not uvx:
        raise CorpusError("pubsec runs with uv: curl -LsSf https://astral.sh/uv/install.sh | sh", Unavailable)
    with tempfile.TemporaryDirectory(prefix="pubdoc-pubsec-") as scratch:
        wheel = Path(scratch) / PUBSEC_WHEEL.rsplit("/", 1)[1]
        try:
            with urllib.request.urlopen(PUBSEC_WHEEL, timeout=120) as answer:
                wheel.write_bytes(answer.read())
        except OSError as e:
            raise CorpusError(f"pubsec's wheel was not fetched, so the key is not backed up yet: {e}", Unavailable) from None
        if hashlib.sha256(wheel.read_bytes()).hexdigest() != PUBSEC_SHA256:
            raise CorpusError(f"{wheel.name} is not the pubsec wheel pubdoc pins")
        return subprocess.call([uvx, "--from", str(wheel), "pubsec", *args], **way)


def never_again(root: Path, file: Path, key_file: Path, trusted: str | None) -> None:
    """Stop where `file` already trusts a key this machine lacks: it is restored, not made anew."""
    if trusted:
        name = declared(root, os.path.relpath(key_file, root), None, None) if (root / RULES).is_file() else None
        raise CorpusError(
            f"{projects.shown(file)} trusts {trusted}, and {projects.shown(key_file)} is not on this "
            f"machine: restore it, never make another: pubsec signing-key restore {name or '<its name>'}, "
            "then run this again")


def plan(project: projects.Project | None, root: Path, backup_name: str | None,
         bitwarden_project: str | None, backup: bool) -> list[str]:
    """What init would do, line by line, having stopped where init would before it writes."""
    conf = settings.of(project) if project else root_settings(root)
    corpus, file = Path(inside(root, conf.corpus)), config_file(root, project)
    key_file = corpus / STORE / KEY_FILE
    versions.require_pub()
    where, shown = projects.shown(corpus), projects.shown(key_file)
    if key_file.is_file():
        said = [f"keep the key {shown}, and make what {where} still lacks around it"]
    else:
        never_again(root, file, key_file, conf.key)
        said = [f"make the corpus {where}, where it lacks one, and its signing key {shown}",
                f"trust that key in {projects.shown(file)}"]
    if (root / RULES).is_file():
        name = declared(root, os.path.relpath(key_file, root), backup_name, bitwarden_project)
        said.append(f"declare the key in {RULES} as {name}, where it is not yet")
        if backup:
            said.append(f"back up every key {RULES} declares to Bitwarden, with pubsec signing-key backup")
            return said
    return [*said, f"the key is NOT backed up: lose {shown} and nothing can sign as it again"]


def init(project: projects.Project | None, root: Path, backup_name: str | None,
         bitwarden_project: str | None, backup: bool, key_created: str | None = None,
         ask: bool = True) -> list[str]:
    """Make or complete the corpus; what was done, line by line."""
    conf = settings.of(project) if project else root_settings(root)
    # The corpus is made, and pub run in it, only inside the repository.
    corpus, trusted = Path(inside(root, conf.corpus)), conf.key
    key_file = corpus / STORE / KEY_FILE
    key_path = os.path.relpath(key_file, root)
    file = config_file(root, project)
    done: list[str] = []
    versions.require_pub()
    if not key_file.is_file():
        never_again(root, file, key_file, trusted)
        corpus.mkdir(parents=True, exist_ok=True)
        if not (corpus / "corpus.json").is_file():
            versions.run_pub(corpus, "corpus", "init")
            done.append(f"made the corpus {projects.shown(corpus)}")
        versions.run_pub(corpus, "sign", "--generate-key", "--principal=human")
        key = author(corpus)
        if not (key and KEY_NAME.match(key)):
            raise CorpusError(f"pub made a key, and {projects.shown(corpus / STORE / 'config')} names none")
        write_key(root, file, os.path.relpath(corpus, file.parent), key)
        done.append(f"made its key {key}, trusted in {projects.shown(file)}")
    else:
        before = author(corpus)
        if not (trusted and before == trusted):
            # A key put back from its backup: the store around it is rebuilt
            # (pub init's placeholder author included), and must come out as
            # the key the config trusts.
            if not (corpus / STORE / "config").is_file():
                versions.run_pub(corpus, "init")
            args = restore_args(corpus, trusted, key_created)
            try:
                versions.run_pub(corpus, *args)
            except versions.VersionError as e:
                if "--restore-key" in str(e) and "unknown argument" in str(e):
                    raise CorpusError("rebuilding the store around a restored key needs pub 0.4.1 or later "
                                      "(pub sign --restore-key)", Unavailable) from None
                raise
        key = author(corpus)
        if key != before:
            done.append(f"rebuilt the store around {projects.shown(key_file)}: {key}")
        if not trusted:
            write_key(root, file, os.path.relpath(corpus, file.parent), key)
            done.append(f"trusted {key} in {projects.shown(file)}")
        elif key != trusted:
            raise CorpusError(f"{projects.shown(key_file)} is the key {key}, and {projects.shown(file)} "
                              f"trusts {trusted}")
    name = declare(root, key_path, backup_name, bitwarden_project) if (root / RULES).is_file() else None
    if name:
        done.append(f"{RULES} declares {key_path} as {name}")
    if ignore(root, os.path.relpath(corpus / STORE, root)):
        done.append(f"ignored {os.path.relpath(corpus / STORE, root)}/ in .gitignore")
    if backup and name:
        if pubsec(root, "signing-key", "backup", ask=ask) != 0:
            raise CorpusError("pubsec signing-key backup failed; the key is not backed up yet")
        done.append(f"backed up as {name}")
    return done


def root_settings(root: Path) -> settings.Settings:
    """The repository's own settings, from its pubdoc.yml alone."""
    base = settings.root_config(root, [])
    storage = base.get("storage", {})
    corpus = base.get("corpus", {})
    return settings.Settings(root=root, tenant=storage.get("tenant"),
                             storage_url=storage.get("url", settings.STORAGE_URL).rstrip("/"),
                             corpus=(root / corpus.get("path", "corpus")).resolve(), key=corpus.get("key"))

