# pubdoc

Check, build, preview, approve and version document projects written in MyST
Markdown, as Typst PDFs and other formats, with review and approval in
[review-builder](https://github.com/Sustenaut/review-builder). A project
is one `project.yml` naming the parts a purpose needs (a letter and a
CV), the audiences each is shaped for, the layouts each is rendered in,
its review steps and where it publishes. pubdoc owns the schema, the
build and the MyST plugins; the repository holds the content, the
configuration and the Typst templates its layouts use, so a layout change
is a change there, not a pubdoc release.

- `pub-plugin.mjs`: the `{pub}` role, which links through the
  repository's publet registry.
- `annotations.mjs`: verdict-coded note markers for fact-checks.
- `linkedin-text.mjs`: the `linkedin` exporter, a CV as plain text.
- `plain`: an example template (title, date, content), which
  `pubdoc new-project` copies into a new project as `templates/plain`.

[docs/design.md](docs/design.md) explains how each piece works and the
MyST and Typst behaviour it works around.

## Installing

<!-- pubrules:begin install -->

From PyPI:

```sh
pip install pubdocrules
```

It installs the command `pubdoc`.

<!-- pubrules:end install -->

In a repository of documents, install it as [Set up a repository](#set-up-a-repository) says.

## Requirements

- [uv](https://docs.astral.sh/uv/), which runs pubdoc's wheel.
- Node.js, for `npx`, which fetches the pinned Curvenote version, and the
  packages under it as they were on a pinned date.
- A `typst` binary on `PATH`, or a build at `~/git/typst/target/release/typst`.
  pubdoc stops with install instructions if it finds neither.
- review-builder, for `preview` and the Accept button:
  `pipx install ~/git/review-builder`.

## Set up a repository

From the repository's root, run a release once:

```bash
uvx --from pubdocrules pubdoc init
```

That writes `requirements-pubdoc.txt`, one line pinning that release's
wheel:

```
pubdocrules @ https://github.com/Sustenaut/pubdoc/releases/download/vX.Y.Z/pubdocrules-X.Y.Z-py3-none-any.whl
```

and `./pubdoc`, which names no release: it runs the one that file pins with
uvx, from the repository's root or through its path from anywhere
(`../pubdoc check`). Commit both. Builds write only into each doc's
`build/`, which ignores itself, so nothing needs adding to `.gitignore`.
To move to another release, change the line, or let pubrules's nightly move it: that line is a release wheel pin in
a requirements file, which the nightly moves to pubdoc's latest release
like any other. Running another release's `pubdoc init` the same way
still works too.

## Document projects

A project is a directory holding a `project.yml`, anywhere in a
repository: pubdoc finds every one git knows of. Its docs are the
directories beside that file; each is one use of the project (one job
application) and holds a MyST file per part:

```
<repo>/
├── pubdoc                      the launcher
├── requirements-pubdoc.txt     the pubdoc release the launcher runs
├── pubdoc.yml                  optional: every project's storage tenant and corpus
├── corpus/                     signs version publets (its .publet/ untracked)
├── publets/                    one Markdown file per linked concept
├── publets-local.json          short name -> publet id, shared by every doc
└── job-applications/           one project
    ├── project.yml
    ├── shared/base-cv/
    │   ├── cv.md               a shared part: docs start from it
    │   └── cv.research.md      ...and its research variant
    └── veriff/                 one doc
        ├── letter.md           a part, MyST Markdown
        ├── letter.research.md  replaces letter.md for the research variant
        ├── doc.yml             optional: only narrows project.yml
        ├── refs.bib            optional bibliography
        ├── versions/versions.yml  its versions: written by approve (committed)
        └── build/              everything pubdoc builds (ignores itself)
```

```yaml
# job-applications/project.yml
project: job-applications
purpose: Win software engineering roles
parts:
  letter: {required: true}
  cv: {required: true, starts-from: shared/base-cv}
  webpage: {required: false}
roles:
  contributors: [schryer]
  reviewers: [schryer]
variants:
  engineering: {audience: Hiring managers for software roles}
  research: {audience: Research and R&D groups}
layouts:
  letter-pdf: {part: letter, template: ./templates/cv-sidebar, format: pdf}
  cv-pdf: {part: cv, template: ./templates/cv-sidebar, format: pdf}
  cv-linkedin: {part: cv, exporter: linkedin, format: text}
review:
  - step: checks
    automatic: [build, links, spelling, private-info]
  - step: approval
    human: {reviewers: 1}
publish:
  - place: storage
    layouts: [letter-pdf, cv-pdf, cv-linkedin]
    readers: named
```

- `parts`: what each doc supplies. A `required` part must resolve for
  every variant of every doc whose layouts render it: a doc whose `doc.yml`
  keeps only `[cv-pdf, cv-linkedin]` needs no letter. `starts-from: shared/<name>` names a shared
  part, `shared/<name>/<part>.md`.
- `variants`: audiences. A file `<part>.<variant>.md` replaces
  `<part>.md` for that variant, in a doc or in a shared part.
- `layouts`: one part rendered by a template or by an exporter
  (`linkedin`, plain text), in a `format`: `pdf`, `text` or `html`. A
  template is a template directory of the repository, by a path relative
  to the project's directory that holds a `/` (`./templates/mine`,
  `../templates/mine`); pubdoc carries none, and refuses a bare name. It
  must be inside the repository, hold the `template.yml` Curvenote needs and
  be a Typst one (`kind: typst`); it makes a PDF. A project keeps its
  templates in its own `templates/`, which is never taken for a doc.
- `review`: ordered steps; each has automatic checkers (`build`, `links`,
  `spelling`, `private-info`), a human sign-off by a number of
  `roles.reviewers`, or both.
- `publish`: which layouts (and variants; all when left out) go to which
  place (`storage`, `pub`), for which readers: `public`, `signed-in` or
  `named`.

Checker and place names come from pubdoc's registry and are checked
against it. Of the checkers, `build`, `links` and `spelling` run (see
`review` below); `private-info` is declared but not available yet, and
neither place publishes yet. `pubdoc check` notes each that is not
available without failing. The schema ships in the
package as `src/pubdoc/schema/project.schema.json` and `doc.schema.json`.

For each variant, a part comes from the first of: the doc's
`<part>.<variant>.md`, the doc's `<part>.md`, the shared part's
`<part>.<variant>.md`, the shared part's `<part>.md`. A doc that supplies
no file of a part with `starts-from` uses the shared part as it is; a
doc's own part may also include it with MyST's
`` ```{include} ../shared/base-cv/cv.md `` ``.

A `doc.yml` can only narrow its project:

```yaml
# job-applications/globex/doc.yml
variants: [engineering]           # a subset of the project's
layouts: [letter-pdf, cv-pdf]     # a subset of the project's
publish:                          # each within one project publication
  - {place: storage, layouts: [cv-pdf], readers: named}
review:                           # every project step, in order; may add
  - {step: checks, automatic: [build, links, spelling, private-info]}
  - {step: approval, human: {reviewers: 1}}
```

It may publish to fewer places, layouts, variants and readers (`named`
is narrower than `signed-in`, which is narrower than `public`), and it may
add checkers, reviewers and steps, but never drop or loosen a project
review step.

A `doc.yml` may also give a layout the doc keeps, one a template renders,
another template for that doc alone, under the same rules as `project.yml`:
a template directory of the repository by a path holding a `/`, relative
to the doc's directory. A doc
approved long ago can keep the template it was built with while the
project moves on:

```yaml
# job-applications/veriff/doc.yml
templates: {letter-pdf: ../templates/cv-sidebar-2026-09, cv-pdf: ../templates/cv-sidebar-2026-09}
```

`frozen: true` in a `doc.yml` keeps a doc exactly as it was signed, such as
an application as it was sent:

- `review --automatic` runs only its `build` checker; its others say
  `skipped (frozen as sent)`, which counts as passed, never silently.
- `check` refuses a change to what it is made from since each variant's
  newest version (`corpus/publets/<slug>/publet.json` lists the sources by
  sha256): a file of its own directory but `doc.yml` changed, added or gone,
  or a shared part its renders read changed. `project.yml` and the shared
  parts it does not read may change; a frozen doc with no signed version is
  refused.
- `approve` makes no new version of it: remove `frozen` first.

[examples/job-applications/](examples/job-applications/) is a complete
project with two docs.

## Usage

Run from anywhere in the repository; paths are relative to where you are:

```bash
./pubdoc check [path]                                   # every project.yml and doc.yml below path
./pubdoc list [path]                                    # the projects and their docs
./pubdoc build <project>/<doc>                          # every variant x layout of a doc
./pubdoc build <project>                                # ...of each of its docs
./pubdoc build --all                                    # every doc here, reporting each that fails
./pubdoc build <project>/<doc> --variant V --layout L   # one render
./pubdoc preview <project>/<doc> [variant] [layout] [--port N]
./pubdoc approve <project>/<doc> [--variant V]          # sign a version: renders to storage
./pubdoc versions <project>/<doc>                       # its versions, newest first
./pubdoc fetch <project>/<doc> [N] [--layout L]         # download a version's renders, checked
./pubdoc verify [path] [--remote]                       # versions.yml against the signed publets
./pubdoc compare a.pdf b.pdf                            # the same document? pages, text, pixels
./pubdoc open <project>/<doc> [--port N]                # a live Curvenote site of it
./pubdoc variants <project>/<doc>                       # its variants, as doc.yml narrows them
./pubdoc new-project <path> [--purpose "..."]           # a project.yml and a first doc
./pubdoc linkedin <file.md>                             # a CV as plain text for LinkedIn
./pubdoc review --automatic [doc...]                    # run the docs' automatic review steps
./pubdoc candidate [doc...] [--since COMMIT] --yes      # on main: drafts and gates for reviewers
```

`pubdoc --help` lists them, and `pubdoc --describe` prints each as JSON with what it takes,
what it writes and who it is for. An LLM may run any but these:

- `approve`, `corpus init` and `preview` are a person's: they sign with the person's key, or make
  it. `preview` counts because its page has an Accept button that runs `approve`.
- `open` is a person's, as it serves until it is stopped; `build` gives the same pages as files.
- `candidate` is for the docs workflow on main alone, and is left out of the help.

`approve`, `corpus init` and `candidate` show their plan and ask once before they change anything.
`--yes` is the yes where there is no terminal, and `--dry-run` stops after the plan. `init` and
`new-project` take `--check`, which writes nothing and ends with 1 when they would.

`fetch`, `verify --remote` and `approve` read storage with your own sign-in. Once it has ended they
open its page in a browser, but only from a terminal: anywhere else they end with 77, and
`integrations storage-token` (or `engine-token`, for the gates) at a terminal signs you in.
`approve --sign-in` opens the page without one; it is for Accept, whose person is there.

| Exit code | What it says |
|---|---|
| 1 | no: a doc does not check, build, review or verify, two PDFs differ, the gates given do not approve the doc, or `--check` found something to write |
| 2 | the command line is wrong: no such doc, variant, layout or checker, or not a date |
| 65 | a project.yml, doc.yml or pubdoc.yml is wrong where the command needs it (`check` itself answers 1) |
| 66 | no project, file or version there |
| 69 | a tool is missing (typst, node, pub, poppler, review-builder), or storage or the engine refused or did not answer (`verify --remote` counts a render it can't read as a problem, and answers 1) |
| 77 | a yes or a sign-in was needed, or whoever asks may not approve |

Results go to stdout; what Curvenote, typst and pubsec say goes to stderr.

`review --automatic` runs every checker a doc's review steps name (in
`project.yml`, and any a `doc.yml` adds), each once, for the docs named, or
every doc here. Each checker prints its name, its version, and `passed`,
`failed` or `skipped` with what it found. `build` builds every variant and
layout the doc keeps and fails on a build error, or on a tool's warning of a
missing font or an unresolved reference: the render would not be what its
sources ask for. `links` tries every https link in the doc's sources (its
Markdown parts and their `refs.bib`) through integrations' `web.links`, and
fails on one that does not answer, or on a `{pub}` role naming no publet in
the repository's `publets-local.json`; an http link is noted, not tried.
`spelling` runs codespell (through integrations' `local.tools`) over the
doc's Markdown parts and fails on what it finds; `<project>/words.txt`,
one word a line, lists the project's own words it leaves alone. Without
codespell installed, `spelling` is skipped. A checker pubdoc declares but cannot run yet is `skipped`,
never `passed`, and its doc is not checked. `review` exits non-zero unless
every doc passed, so CI can run it on every pull request.

Three options shape a run for where it runs. `--only CHECKER` runs just that
checker of each doc's (repeat for more): a nightly job's `--only links`.
`--advisory CHECKER` says that checker's findings as notes and counts it
`passed (advisory)`: a pull request's `--advisory links`, whose answer depends
on the world (a host down or refusing a datacenter's address), not on the
change. `--json-file FILE` also writes each result as a JSON line (doc, checker,
version, status, findings, notes, advisory, when, pubdoc's version): a fact
for a history kept elsewhere, such as observability's. A fact is the checker's
own verdict: an advisory checker that found something is `failed` there, with
its findings, and `advisory` true.

`--egress NODE` sends links' requests out through NODE, the home node the
project has attached, through integrations' `net.exit`, so a host that refuses a
datacenter's address is asked from that node's. A nightly passes the node its
project names, or an empty NODE when none is attached. When links can't go
through it, links is `unchecked`, which blocks nothing: its notes say `no
egress attached`, or `exit unavailable:` and the reason (the node is offline,
or isn't the exit in use). Its {pub} roles are still read. Which node is the
project's own configuration, not pubdoc's: pubdoc never talks to Tailscale.

`check` validates each `project.yml` and `doc.yml` against the schema,
then every name they refer to: a layout's part, template, exporter and
format, each publication's layouts, variants and place, each review step's
checkers and reviewer count, each `starts-from`, each doc's required parts
for each of its variants, variant overrides that name no variant, and that
each `doc.yml` only narrows. It prints every problem as `path: what is
wrong` and exits non-zero if there is one. It finds projects with `git
ls-files` (tracked and untracked, not ignored), so it works in any
repository; outside a git work tree it searches the disk. `build` checks
the project first and refuses one with problems.

`build` renders with the fonts pubdoc carries alone, never the machine's
(`src/pubdoc/fonts/README.md`), so a render is the same wherever it is made;
`build --date YYYY-MM-DD` gives the doc the date templates print (unless a
part sets its own) and stamps its PDFs with it, as `approve` does with the
approval date. `build` writes `<doc>/build/<variant>/<layout>.<ext>`: `.pdf` for a
template layout (its Typst source in `<variant>/<layout>/main.typ`), `.txt` for the
LinkedIn exporter. `build --all` goes on past a doc that fails, prints
`built N of M docs` (naming the ones that failed) and exits non-zero if
any did.

`preview` acts on one PDF render; leave out the variant and layout when
the doc has only one. It writes review-builder's configuration into
`<doc>/build/review-builder.yaml` and runs it there; its Accept button runs
`approve --yes --sign-in` for that variant: pressing it is the yes.

## Candidates

`pubdoc candidate` is what the docs workflow runs on main after a merge (or
by hand there, for a named doc), never on a pull request. For each doc a
change since `--since COMMIT` touches (its own files, a shared part it starts
from, or its project.yml), or each doc named, and that is not frozen, it:

- runs the doc's automatic checkers, as `review --automatic` does;
- builds each variant, its PDFs stamped with the day's date;
- writes each render, and the checkers' findings beside them, to the
  project's drafts tenant (`storage.drafts` in project.yml or pubdoc.yml,
  such as `documents-drafts`), never kept, so the tenant's expiry removes
  them;
- opens a gate on the convergence engine's approvals page for each reviewer
  the doc's human steps need, for each variant, for the team-realm group
  `docs-reviewers`, waiting 168 hours (pubdoc.yml's `engine` block changes
  the url, group and hours).

A gate's plan is JSON naming only identities and SHA-256s (`pubdoc-candidate/1`:
project, doc, variant, commit, each render's layout, name, sha256 and address,
each checker's status, and the findings' sha256 and address), so the bytes a
reviewer opens are the bytes named, and the plan's SHA-256 is the candidate's
id. `--json-file FILE` writes the candidates, their plans and gate ids. Both writes
go with the job's own GitHub OIDC token (the job needs `id-token: write`): one
for storage, which takes drafts from the docs workflow on main alone, and one
for the engine. `$PUBDOC_DRAFTS_TOKEN` and `$PUBDOC_ENGINE_TOKEN` stand in for
them.

## Versions

Where the repository makes candidates (its pubdoc.yml names `storage.drafts`), a doc
with a human review step is approved only on its reviewers' sign-off:
`pubdoc approve <project>/<doc> --gate ID [--gate ID ...]`, each a gate its candidate
opened (the candidate run names them, as does the engine's approvals page). approve
reads each gate with your own engine token (`integrations engine-token`'s, from the
sign-in's client `convergence-cli`), and refuses unless:

- every gate is of the configured group, its plan is the one its SHA-256 names, and
  is a candidate of this doc, and none was declined;
- the gates given for each variant are of one candidate, and as many distinct
  reviewers (by realm subject id; any member may decide any gate) approved it as the
  doc's human steps need;
- the doc has not changed since the commit its candidate was made from.

It then fetches the drafts the reviewers saw (with your storage token), each checked
against the plan's SHA-256, and signs those bytes; a rebuild here only cross-checks
them, and says so when it differs. The version publet gains a `review-<step>` claim
for each review step: the checkers as the candidate's plan says each ended, and each
decision as the engine returned it (gate, plan SHA-256, decision, subject, email,
group, decided at) with its SHA-256. The email is kept in the signed claim alone: what
approve prints names reviewers by subject. After signing it deletes the drafts
(`--keep-drafts` leaves them); a delete that fails is a warning, as the tenant's expiry
removes them. A doc with no human step, or a repository that names no drafts tenant,
is approved as before, and `--gate` is refused there.

A version of a doc is a signed publet, one lineage per doc and variant
(slug `doc.<project>.<doc>.<variant>`), so each approval supersedes the one
before. Its renders are in storage, by their SHA-256; git holds the signed
objects and an index:

- `pubdoc approve <project>/<doc>` refuses uncommitted changes to the
  project or the corpus, and anyone the project's `roles.reviewers` does
  not name (the approver is `$PUBDOC_APPROVER`, else the GitHub login `gh`
  is signed in as). It builds every layout of each variant, each PDF
  stamped with the approval date (typst's `--creation-timestamp`, midnight
  UTC), so the same sources and tools rebuild the same bytes; uploads every
  render to the storage tenant; writes the version publet's source into
  `corpus/publets/<slug>/publet.json`; has `pub build` and `pub publish`
  sign it into `corpus/objects/`; and records the version in
  `<doc>/versions/versions.yml`. Commit both. `--date` and
  `--rebuilt-from COMMIT` record a version rebuilt from an earlier commit's
  sources, to replace a PDF approved before versions existed. The version
  publet's `created` is when it was approved, the signer's claim of when it
  signed; the doc's date is the approval date in its claims and
  `versions.yml`. `$PUB_CREATED` pins `created`, as it pins the dates pub
  gives its signatures.
- The publet's claims: `#identity` (doc, variant, version, approval date
  and approver, pubdoc release, commit), `#sources` (every file it was
  built from, by path and SHA-256) and `#renders` (layout, format, SHA-256,
  size and address of each render).
- `pubdoc versions` lists them; `pubdoc fetch` downloads a render and
  refuses it unless its SHA-256 is the recorded one.
- `pubdoc verify` has `pub` check the corpus (every generation, publet and
  claim signed by its key, every object its hash, and every `corpus.lock`
  row an object a generation holds), checks each versions.yml says what its
  signed claims say, and, with `--remote`, that storage still holds every
  render with its checksum. Run it in CI.
- `pubdoc compare a.pdf b.pdf` says whether two PDFs are the same
  document: page count, text (pdftotext) and each page's pixels
  (pdftoppm, 72 dpi). Use it to check a rebuild against an older PDF.

Where they go comes from the project's `project.yml`, else the
repository's `pubdoc.yml`:

```yaml
# pubdoc.yml, at the repository's root
storage: {tenant: documents}                    # url: https://storage.sustenaut.eu
corpus: {path: corpus, key: pub:sha2-256:...}   # path from the root; key: the one verify trusts

# <project>/project.yml overrides either
storage: {tenant: publet-design}
corpus: {path: corpus}                          # from the project: <project>/corpus
```

Storage takes `$PUBDOC_STORAGE_TOKEN`, else `$GITHUB_TOKEN`, else your
signed-in storage token: the session `integrations storage-token` keeps,
which pubdoc refreshes itself. The first time, and a day after signing in,
it opens the team sign-in in a browser, from a terminal (Usage). Your account needs the tenant's
storage role (for documents, `storage-documents`). `$GITHUB_TOKEN` goes once
storage stops taking GitHub tokens. Signing and
verifying need publet's `pub` 0.6 to 0.10 (`cargo install --locked --git
https://github.com/Sustenaut/publet --tag v0.10.0 publet-cli`, or the static
`pub` each release attaches). A key pub 0.6 or later makes is
ML-DSA-87, named by sha2-384; one made earlier stays Ed25519, named by
sha2-256, and `corpus.key` takes either. Comparing
needs poppler.

A corpus is set up once, by its key's owner, with

```bash
./pubdoc corpus init [PROJECT] --bitwarden-project ID --backup-name NAME
```

which makes the corpus and its key with `pub` (`pub corpus init`, `pub sign
--generate-key --principal=human`), names the key as `corpus.key` in
`pubdoc.yml` (or in the project's `project.yml`, when it names its own
corpus), declares the key file in `pubrules.json`'s `signing_keys` under NAME
in the Bitwarden project ID (needed only while it is not declared), puts the
store in `.gitignore`, and backs the key up with `pubsec signing-key backup`
(pubsec's pinned wheel, checked by its sha256), which asks for a Bitwarden
token. Run again, it changes nothing. On another machine, where the config
already trusts a key this one lacks, it refuses to make another and points
to `pubsec signing-key restore NAME`; once that has put the key file back,
`pubdoc corpus init` rebuilds the store around it (`pub sign --restore-key`,
pub 0.4.1 and later) and checks it is the key `corpus.key` names. Once the
corpus has published, its key object is committed in `objects/` and is the
key. Before that, the key object is rebuilt from the secret and the instant
the key was made at: `--key-created INSTANT`, or pub 0.4's
`2026-09-16T00:00:00Z` when not given. Commit the corpus's `corpus.json`
and the config naming its key.

## Links with `{pub}`

Every link in a document goes through the `{pub}` role:
``{pub}`python` `` looks up `python` in `publets-local.json`, gets an id,
and links to the publet with that id in `publets/`:

```markdown
---
id: 6
url: https://www.python.org
text: Python
---

One-paragraph synopsis, used as the link's hover title on the web.
```

Add a publet by writing a new file with the next unused id and adding
`"<short-name>": <id>` to `publets-local.json`. A trailing `+` gives the
plural: ``{pub}`llm+` `` renders "LLMs".

## Developing

```bash
make venv          # hash-locked environment, this checkout installed editable
make functional    # the Gherkin suite in tests/features/
```

The suite runs pubdoc against stand-ins for npx and typst, so it needs
neither. pubdoc's own dependencies (pubcli, pubint, PyYAML and jsonschema) are
ranges in `pyproject.toml`, as a package's are, and pinned with hashes for
the suite in `tests/requirements.lock`. SonarQube Cloud reads no lock in that
format, so `pubrules.json` turns off its "no lock file beside
pyproject.toml" rule (`text:S8565`) for that one file in the CI scan, as
pubrules does. To try a change on a real document repository, build the wheel
(`make wheel`) and run it there with `uvx --from dist/pubdocrules-*.whl pubdoc build <name>`.

A template or plugin change reaches a repository only when that
repository moves to a release that has it. Rebuild every doc there
(`./pubdoc build --all`) and compare the generated `build/*/*/main.typ` before
committing the move.

### Releasing

With [pubrel](https://github.com/Sustenaut/pubrel), like the other
Sustenaut packages. A pull request that changes `src/` or `pyproject.toml`
records what it changes (`pubrel add fixed "…"`, or `internal` for no
release), and CI checks it. To release, run `pubrel prepare` on an
up-to-date main in a checkout holding the release key (`corpus/.publet`,
gitignored): it sets `version` in `pyproject.toml`, signs the release and
opens its pull request. Merging that tags `vX.Y.Z` and makes the release,
and `wheel.yml` then attaches `pubdocrules-X.Y.Z-py3-none-any.whl` and uploads it to PyPI as pubdocrules.

## Versioning

<!-- pubrules:begin versioning -->

pubrel works out each release's version from what changed since the last one. From 1.0, a change that breaks what users rely on raises the major version, an addition the minor version and a fix the patch version. Below 1.0 each moves one place: at `0.y.z`, a break raises `y`, and anything else raises `z`.

What each release changed is in [`CHANGELOG.md`](https://github.com/Sustenaut/pubdoc/blob/main/CHANGELOG.md).

<!-- pubrules:end versioning -->

## Minimum Python version

<!-- pubrules:begin minimum -->

The oldest Python version it runs on is `requires-python` in [`pyproject.toml`](https://github.com/Sustenaut/pubdoc/blob/main/pyproject.toml).

<!-- pubrules:end minimum -->

## Security

<!-- pubrules:begin security -->

Please report a vulnerability [privately](https://github.com/Sustenaut/pubdoc/security/advisories/new), not in a public issue. [`SECURITY.md`](https://github.com/Sustenaut/pubdoc/blob/main/SECURITY.md) says what is checked, and what it doesn't protect against.

<!-- pubrules:end security -->

## Licence

<!-- pubrules:begin licence -->

Licensed under Apache-2.0: see [`LICENSE`](https://github.com/Sustenaut/pubdoc/blob/main/LICENSE).

<!-- pubrules:end licence -->

The fonts in `src/pubdoc/fonts/` keep their own licences, beside them.
