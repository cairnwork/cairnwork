# Security notes

## Verifier sandbox backends

Candidate code runs confined by an OS sandbox; when no working backend exists nothing runs
(there is no unconfined fallback).

- **macOS Seatbelt** (`src/cairnwork_sandbox/seatbelt.py`): default deny. File contents are
  readable only from an allow-list (system libraries, the interpreter, the checkout), but file
  metadata (`file-read-metadata`: whether a path exists, its type, size, mode and times) is
  allowed for every path, and `sysctl-read` and `process-exec` are allowed with no path filter
  (#461); writes only to the checkout and the per-run directory; no network; credential stores
  denied last. Behaviour unchanged.
  Also allowed (#527): the read-only user-record lookup (mach service
  `com.apple.system.opendirectoryd.libinfo`), so `pwd.getpwuid` and `grp.getgrgid` work (a target
  test module that calls them at import no longer makes a correct fix UNCOMPARABLE), in every
  profile including blackbox (`allow_ipc` covers POSIX/SysV IPC only). Accepted cost: the run can
  read the real account record (owner mode: the owner's login name, full name, home and shell) and
  list local accounts and groups; Linux bwrap already exposes the same via `/etc/passwd`.
  `getpass.getuser()` still gives the pinned `cairnwork`. No file contents, no write, no network
  (DNS still fails). Guard: the rule is added only when `dscl /Search -read /` shows exactly
  `/Local/Default` for both `SearchPath:` and `CSPSearchPath:` (read at every profile build, 2 s
  timeout; a continuation line counts as other output); any other output, error or timeout
  withholds it (fail closed), and in a verifier run a `Policy.notes` entry says so (the blackbox
  run does not keep its notes). Read per profile build, so the base and candidate runs of one
  attempt could differ if the host joins a directory in between. `.membership` and `.api` stay
  denied (pinned in the sandboxed test).
  Also readable (#802): the time zone data (`/private/var/db/timezone`, where `/usr/share/zoneinfo`
  and `/etc/localtime` point; before, `zoneinfo` raised and `TZ=...; tzset()` silently gave UTC)
  and `/private/etc/hosts` (so `localhost` resolves; no other name does). A run's `USER` and
  `LOGNAME` are the constant `cairnwork` on macOS only (`getpass.getuser()` had nothing to read);
  Linux keeps the bound `/etc/passwd`. Still denied: `AF_UNIX` sockets at any path length
  (`network*`; allowing them would need a path limit, a security-owner decision) and loopback.
  Tests that need them are verified on a Linux host.
  Reading bytecode (`*.pyc`) under the write roots is denied, and so are creating a symlink with
  such a name there (Seatbelt matches a symlink by its target) and unlinking a `.pyc` there (so
  no symlink is swapped in for one by RENAME_SWAP), so bytecode the run plants for
  a protected file through `sys.pycache_prefix` is not loaded even when it is removed before the
  after-run scan (#368; probed spellings in `tests/test_seatbelt_pyc.py`). On the default
  case-insensitive APFS volume Seatbelt matches the three rules without regard to letter case, so
  a file stored as `X.PYC` (what opening `X.pyc` reads there) is covered too. They match that
  suffix only: a run that changes `importlib.machinery.BYTECODE_SUFFIXES` or other import
  machinery in its own process is the in-process case under "What a VERIFIED rests on" below.
  Writing bytecode stays allowed (except under cache paths covered by the next bullet) and an
  honest import compiles from source; a test that reads back
  a `.pyc` it wrote (py_compile output, a sourceless import from tmp) fails on macOS, and so does
  deleting or replacing a `.pyc` there (an `rmtree` of a directory holding bytecode). A `.pyc` in
  the candidate commit itself is left to the after-run scan. Linux has no such sandbox rule.
- **Checkout cache directories** (#2051): writes to existing `__pycache__` directories inside the
  checkout are denied. The verifier also rejects leftover checkout bytecode after the run. The
  run's own `TMPDIR` and `HOME` and the directories beside the checkout keep every write, so
  `tmp_path` caches still work. On macOS, Seatbelt's path rule denies writes to cache directories
  created during the run too; it also refuses to unlink (rename away) the checkout and each of its
  ancestors. Hard links and symlinks into a cache directory are refused. A symlink in the checkout
  that is named `__pycache__` (any case), sits in a cache directory, points into one, or leaves the
  checkout for a writable root (or an ancestor of one, such as `..` or `/`; only a target inside the checkout is exempt) makes every run fail as a checkout change,
  collection included (#2077): the denial covers real cache directories in the checkout only, so
  bytecode written through such a link would land in a writable one. Moving a subdirectory out
  and back, or a directory built beside the checkout in, is not refused; the after-run scan marks
  the checkout changed. On Linux, bwrap read-only-binds each `__pycache__` directory present when
  the policy is built (a rename keeps the mount). A cache directory created later can be written,
  but leftover bytecode causes the run to fail. Bytecode written and removed before the post-run
  checks is outside this guarantee.
  The denial does not cover the other shapes, which a test author must handle: a child pytest
  writes `.pytest_cache` into its rootdir (pass `-p no:cacheprovider`, or run it in `tmp_path`);
  a child with a fresh environment and no `TMPDIR` cannot write the system temp directory, so
  `tempfile` falls back to the working directory, the checkout (pass `TMPDIR`, `HOME` and
  `PATH` explicitly from the parent's values). Prerequisite for a test that starts a child Python:
  it must not need to write anywhere under the checkout.
- **Bytecode hook, both platforms** (`src/cairnwork/bytecode_hook.py`, #276): the verifier's pytest
  process refuses to load bytecode from files. The trusted report plugin starts with a PEP 578
  audit hook, installed before any conftest, test module or candidate code runs: it refuses opening
  a `.pyc` (any letter case) for reading and unmarshalling a code object. That covers the import
  system's bytecode loaders (cached and sourceless imports, zipimport) and pytest's assertion-rewrite
  cache, whatever the file is called and whenever it is removed. It also refuses the object-graph
  walks and memory files that would reach the hook itself. Frozen standard-library modules are
  imported before the hook is installed, each from the interpreter's own frozen table or the plugin
  fails (Python 3.13 and later unmarshal them on the same path). The plugin
  probes the hook and fails to load (no verdict record, so the run fails) when it is not live or
  the interpreter is older than 3.9; the run also sets `PYTHON_DISABLE_REMOTE_DEBUG=1`. This is a
  higher hurdle, not a boundary: code in the same process may, from Python 3.13 on, still change
  the hook's arguments at its entry; ctypes or native code can rewrite memory; and code the
  candidate builds or unmarshals explicitly in its own process is not covered (with `sys.modules`
  and import hooks, #303). The hook guards the pytest process only: a forked child keeps it, a child
  Python that a test starts does not (no child produces the verdict). Honest code it refuses
  (measured in #276's PR): reading back a `.pyc`, unmarshalling a code object, `gc.get_objects`,
  `gc.get_referrers` and `gc.get_referents` (leak and reference-cycle checks;
  `hypothesis.register_random` and `deterministic_PRNG` outside `@given`, typeguard's
  `check_argument_types()`/`check_return_type()`), `sys._current_frames` (pytest-timeout's dump on a timeout), `io.FileIO` given a path object, and
  opening a file named `mem`. Coverage, debuggers and `sys.settrace` are not affected.
  On Linux, when Yama's `ptrace_scope` is 0 (or cannot be read), a child of the run could write
  the pytest process's memory, and the run's notes say so (`bytecode hook: ptrace_scope 0`, read
  outside the sandbox; the verdict is unchanged).
- **Declared test data is not executed, narrowly** (`src/cairnwork/data_exec_hook.py`, #850,
  rule `exec-refuse-v1`): when a run declares test data files (none does yet: the producer is a
  later step), the per-run plugin adds a second audit hook that refuses the `exec` and
  `function.__new__` events for a code object whose file name names a declared path (import,
  `runpy`, `exec`/`eval` of a code object, `types.FunctionType`), and `subprocess.Popen`, `os.exec`
  and `os.posix_spawn` when the program or an argv entry names one. "Names" is a text match on the
  last parts of the normalised name (separators, `.`, `..` and letter case folded), so a collision
  only refuses more. The refusal is a `BaseException` and is latched inside the hook: a run with
  a recorded refusal is never a pass, even when the test caught it (unless code in the run
  deliberately clears the latch, below), and such a base run is UNCOMPARABLE
  `DATA_EXEC_REFUSED`. The hook is probed at install; a hook that does not refuse means no record.
  The claim is only "not run in-process through import, runpy, eval/exec of a code object or
  FunctionType, under its own name". Not covered: the file's text executed under another name,
  C-level eval, and a child that gets the file without naming it in argv (`python -` with the text
  piped in); the bytecode hook's and the reporter's residuals apply. The latch is in-process
  state: code in the run can reach it (through `gc`, or a caught refusal's traceback frames) and
  clear it, and the guard on setting the hook's attributes only stops accidental replacement. This
  gives no new power: the test commit is trusted, and candidate code already runs in-process and
  can change test outcomes or exec the file's text under another name. Honest code it refuses with
  data declared: an argv entry that is a path object rather than text.
- **Linux bubblewrap** (`src/cairnwork_sandbox/bwrap.py`): a read-only bind of the whole root,
  read-write binds for the write roots only, every namespace unshared (no network), all
  capabilities dropped, nested user namespaces disabled. `/run`, `/tmp`, `/var/tmp` (and `/var/run` where
  it is its own directory, not a link to `/run`) are private to each run: an empty tmpfs, made
  read-only last, with only what a run needs put back — the trees' top-level symlinks that
  resolve inside the trees, recreated at the canonical path that was checked (a link leading
  anywhere else, such as Rancher Desktop's `/var/run/docker.sock -> ~/.rd/docker.sock` or NixOS
  `/run/current-system -> /nix/store/...`, is not recreated; NixOS is #469), and each top-level
  `/etc` symlink to a regular file under `/run` or `/var/run` (`/etc/resolv.conf ->
  /run/systemd/resolve/stub-resolv.conf`; under the dedicated account only one it may reach; a file
  its owner swaps between the policy build and the run start is bound as it then is; a link into
  `/tmp` or `/var/tmp` is not put back, since any local user may own and swap a file there), and the
  run's own read and write roots under `/tmp` or `/var/tmp` (production runs live under the required
  `--state` directory; only tests put them in `/tmp`, under pytest's temp directory): a read root read-only (a read root
  absent when the policy is built is skipped), a write root writable (bwrap's `--remount-ro` does
  not recurse into a bind under the tree; Linux CI writes the run's `TMPDIR` and work directory
  under `/tmp`; `/var/tmp` is a private tree since #471 step 2b) (#391, `src/cairnwork_sandbox/bwrap_private.py`). Refused (`SandboxError`): a read
  or write root that is a whole tree or lies inside `/run` or `/var/run` (no caller puts one there,
  and binding it would bring host content back), a write root that holds a tree (it would cover it),
  and trees whose real paths overlap, such as `/tmp` linked into `/run` (a root under `/tmp` or `/var/tmp` would
  then be bound into `/run`; `/var/run` linked to `/run` itself is one tree). **Behaviour change:**
  a run no longer sees the host's `/tmp` or `/var/tmp`: a test that reads a host file under either
  outside its own roots now gets `ENOENT` (macOS Seatbelt already denies those reads), and it writes temporary files
  in its `TMPDIR` (`tmp_path`, `tempfile`) as before.
  The masked set (all under `$HOME` unless an absolute path is given):
    - **Credential directories** emptied with a tmpfs: `.ssh`, `.aws`, `.gnupg`, `.config`,
      `.docker`, `.kube`, `.claude`, `.codex`, `.gemini`, `.nexus`, `.local/state`,
      `.local/share/keyrings`, `.terraform.d`.
    - **Credential files** replaced with `/dev/null`: `.netrc`, `.git-credentials`, `.npmrc`,
      `.pypirc`, `.pgpass`, `.my.cnf`, `.vault-token`, `.Xauthority`.
      The mount follows what the path really is, not its name: a directory gets the tmpfs and
      anything else `/dev/null` (a `.netrc` directory or an `.ssh` file no longer fails the run at
      mount, #378). A mask that would cover a read root (the interpreter, the run's guard files)
      makes the policy refuse with the root named, linked or not (#378).
      A credential path that is, or runs through, a symlink is masked at its real target, inside
      or outside `$HOME` on the launching-account path; under the dedicated account a target
      inside or outside `$HOME` is masked when the account may reach it (an outside target is read
      through its own path even from a `0700` home, #358). The account mounts with its own uid and
      groups, so a directory on the way counts as enterable on `o+x`, on `g+x` when its group holds
      any user other than the directory's owner (a home given group `cairnwork` is masked; a
      user-private group, as on the usual `0750` home, is not), or on any POSIX ACL or error
      reading one (`bwrap_reach`). A target behind a directory this rule says the account cannot
      enter is not masked, because a mount over it would fail the run; it stays readable only
      where the rule is wrong for the host. A dangling link, or one whose target
      is a system root, `$HOME`, an ancestor of it or of a write root, makes the policy refuse
      (#341); under the dedicated account only for a link it selects, so a dangling link whose
      target's parent the account cannot reach, or that sits in a home the account cannot enter
      and points inside it, is ignored. Residual (#353): a mask holds one filesystem object, so a
      host that re-points a credential link, replaces or renames a masked file or directory, or
      creates a credential path or socket tree during a run leaves the secret readable for the
      rest of it. This is detected after the run, not prevented: the run is not counted and raises
      `CREDENTIAL_MASK_CHANGED` (a retry is safe; a base run is UNCOMPARABLE), by comparing the
      masked objects and the policy rebuilt from the same inputs. A rebuilt policy that differs
      only outside the mask list (tree or `/etc` links) raises `SANDBOX_POLICY_CHANGED` instead:
      same handling, but the masks held. For files this is detection
      only: a read already done inside the run is not undone, and a change undone before the check
      is not seen. A host tool that rewrites a masked path by replacement fails the run.
      A link found *inside* a credential directory (`~/.aws/credentials -> /srv/x/cred`, up to
      three levels deep) has its real target masked too when that target leaves the directory,
      by the same rule and the same reach rule under the dedicated account (#377): the
      directory's tmpfs hides the link, not the target, which stays readable at its own path.
      Targets under the package-managed prefixes `/usr`, `/nix/store`, `/gnu/store` and `/snap`
      are public content and are left alone (`~/.config/tz -> /usr/share/zoneinfo`, systemd
      user units); the exemption covers all of `/usr`, so a private file reached through
      `/usr/local` stays readable (known residual); a link to a directory under `/etc` is
      refused (a file there is masked). A target whose existence cannot be checked (a
      permission error, not ENOENT or ENOTDIR) is refused; a dangling target under a read or
      write root of the run is refused; any other dangling target is skipped and counted in the
      policy notes. Residual (the #353 kind): the policy binds the whole host root read-only, so a
      skipped target outside the private trees created while the run is in progress (say a daemon's
      socket under `/var/lib`) is readable, a socket connectable, at its own path; one under `/tmp`,
      `/var/tmp`, `/run` or `/var/run` falls under the claim in **Pathname sockets** below. Each credential
      directory is scanned without following links, three levels deep (`.config/a/b/c`, where
      credential links live), up to 50,000 entries; past that, or when a directory cannot be read,
      the policy is refused rather than leave a link unscanned.
      Residual: deeper levels are not scanned (counted in the policy notes), so a link below
      them leaves its target readable. Each real target is masked once.
      Known over-refusals (fail closed, #423), by backend. bwrap: a link target in a credential
      directory may also contain parentheses, a colon and non-ASCII letters, marks and digits;
      control, format, separator (Z), private-use and surrogate characters, quotes, backslash and
      newlines are still refused, and the credential path itself and the run roots keep the strict
      policy path whitelist `^/[A-Za-z0-9 _./+@~-]*$`. Seatbelt keeps the strict whitelist for
      every path, so non-ASCII, colon and parenthesis paths still refuse the run there. Both
      backends: a root-owned 0700 subdirectory in a credential directory refuses the run; owner
      mode refuses a link target it cannot stat; a credential subdirectory that is renamed, swapped
      for a link or retyped during the link scan restarts the scan (up to 3 passes; the scan is
      depth first, opens each child by descriptor without following a link and checks it by device
      and inode, #1314/#1354); one that disappears or moved out of the tree, or, within the scan depth, a
      subdirectory on another device (a mount point), refuses the run (fail closed, not skipped).
      Residual: the deepest level is counted, not opened, so its device is not compared; a
      same-device bind mount is not recognised, and a link added after its directory was listed is
      not covered (a one-pass scan cannot see it, as on main). Outside
      directories a link points to are scanned too, with at most 64 scan roots in all (#427; more
      refuse the run). Residual: two-hop masking is not yet confirmed on real bwrap.
    - **Socket trees**: `/tmp/.X11-unix` (an X server lets a process inject input and run commands
      outside the sandbox), `/run/user` (the systemd user bus and session agents) and `/run/libvirt`
      (every libvirt daemon socket) are hidden by the private `/tmp` and `/run` (subject to the two
      exceptions under **Pathname sockets**).
    - **Root-equivalent daemon sockets** replaced with `/dev/null` at their real path: Docker,
      Podman, containerd, the system D-Bus, LXD and Incus (a read-only bind does not stop
      `connect()` to a pathname `AF_UNIX` socket, and the network namespace covers only abstract
      sockets). The ones listed under `/run` and `/var/run` stay on the list although the private
      `/run` hides those paths: the name there may be a link to a socket outside `/run`
      (Rancher Desktop, Colima), and that real target is what gets masked.
      On the dedicated-account path (`mask_home_credentials=False`) a socket whose real path the
      account cannot enter by the `bwrap_reach` rule is not masked (#482): the account cannot
      connect to it, and a bind there would fail the run with EPERM. Instead the first directory
      on its path the account cannot enter is hidden by an empty read-only tmpfs (#1472), so a
      mode change after the check cannot open the socket. It stays unmasked only when no such
      directory can be named (a link or stat error) or when that directory is or holds a read or
      write root. The mount uses bubblewrap's --perms; a bubblewrap too old to accept it fails the run closed, and the minimum version is not checked.

  Only paths that exist are masked. Write roots that are `/`, a system or temp directory, `$HOME`
  or an ancestor of `$HOME` are refused.

  POSIX semaphores are allowed so multiprocessing-based test suites can be verified. macOS: names
  matching `^/mp-` only; if `sandbox-exec` definitely rejects the regex form the rule widens to all
  semaphore names, and if the probe is inconclusive (timeout, failure) no semaphore rule is emitted
  and semaphores stay denied. Linux: `/dev/shm` is a fresh private tmpfs (writable, so in-sandbox
  shared-memory objects work but never reach the host) capped at 64 MiB, and it is mounted ONLY
  when the installed bwrap supports `--size`; without that support `/dev/shm` is not mounted at all
  (reason `BWRAP_TMPFS_SIZE_UNSUPPORTED`, carried as `Policy.notes` and shown in the run reason as
  `(shm withheld: ...)`; not part of `profile.sb`, so no bound digest changes) and multiprocessing targets stay unverifiable (fail
  closed) rather than getting an uncapped tmpfs. Mach IPC and host shared memory remain denied.

  **The blackbox run gets no named IPC (#311).** A declared blackbox check (#303) runs with
  `allow_ipc=False`: on macOS its profile has no semaphore rule, so deny-by-default refuses IPC (the
  trailing `(deny ipc*)` only states it) and the run can neither create nor open a named POSIX
  semaphore (any name, `/mp-` included), POSIX shared memory, or an existing SysV semaphore, segment
  or queue. A declared function that needs these (`multiprocessing` locks, queues or shared memory)
  therefore always fails its check on macOS (`MISMATCH`): declare such code through a function that
  does not start them. Within one verify the blackbox also runs
  before the verifiers and P2P, the first run of the candidate there, so nothing a pytest phase of
  the same verify learnt from the tests can be waiting for it. Linux bwrap needs no option: every
  run has its own IPC namespace (`--unshare-all`) and a fresh `/dev`, so named IPC never outlives
  or leaves a run.

  **What stays open on macOS: whether a name exists, and file access times.** These namespaces are global to the host,
  across users. Opening an absent semaphore name fails with `ENOENT` before the sandbox is asked,
  a present one with `EPERM`, and creating a new SysV object (`semget`/`shmget`/`msgget` with
  `IPC_CREAT`) is not mediated by Seatbelt at all, after which its key answers `EEXIST`. So a run
  can still learn which names or keys exist. Candidate code in an *earlier* verify on the same host
  (owner mode or account) can leave names that encode what it saw in that verify's tests, and a
  later blackbox run can read them back bit by bit. No Seatbelt rule we tried closes this (a
  `syscall-unix` number filter had no effect on these calls on macOS 27, and `_ctypes` and
  `_multiprocessing` are built into the interpreter). A second channel of the same kind: reading a
  file updates its access time on APFS, and files every run may read (the interpreter's, the
  system's) can be read by one run and `stat`-ed by a later one. Until these are closed: on macOS,
  do not let a declaration's answers, or the logic that produces them, appear in the deferred or
  visible tests of any earlier run on that host, whatever the channel. "Earlier run" means any
  earlier `cairnwork-verify` (owner mode or account) and any earlier pipeline attempt, whose
  verifier profile still allows `/mp-` semaphores with their contents. Linux bwrap is not affected
  by the IPC channel. `tests/test_sandbox_ipc.py` pins the IPC residual (#316).

  **Deployment note:** a verifier write root or state directory must not live under a masked path
  (a masked credential dir such as `~/.config` or `~/.local/state`) or inside `/run` or `/var/run`
  (refused). The tmpfs is applied after the write binds, so
  inside the sandbox the directory is replaced by an empty tmpfs: any state already there is hidden
  from the run, and anything written there is discarded when the run ends. (The tmpfs is itself
  writable, so a single run that writes and reads back within itself still sees its own data — the
  loss is of *pre-existing* and *persisted* state, not an in-run write.) Put Cairnwork's state under
  a dedicated location such as `/var/lib/cairnwork` (or `$XDG_STATE_HOME` set outside the masked
  trees), not under a masked directory. The same holds on macOS, where Seatbelt denies the masked
  home paths (`seatbelt.CREDENTIAL_HOME_PATHS`). Without a verifier account, `cairnwork-verify run`
  refuses a state directory or run root under a masked home path (`STATE_UNDER_SANDBOX_MASK`,
  naming the path and the prefix) before it consumes the deferred tests (#324; on Linux a masked
  path reached through a symlink, relative or absolute, is masked at its real target, so a state
  under the target is refused too, #339, #341); with an account
  every sandboxed run lives under the account's own run root, never under the state.

### The test commit is trusted input (#843)

The deferred test commit is trusted input. Its code (tests, helpers, fixtures, an allowed
`conftest.py`) runs in the verifier's process without the candidate tamper scan, with whatever
authority that process has inside the verifier run's OS sandbox (see "Verifier sandbox
backends"), so whoever controls the test commit controls the verdict. The threat model
is the trusted author, not the worker. What keeps a worker from choosing or changing the test
commit: the trusted actor gate on the Issue, single use, a parent that must be the base, and the
real-directory and overlay checks. The private 0700 store and the canonical rebuild help only
under the conditions listed in "hidden from the worker only when all three hold" (a separate
worker account and `test_source: "bundle"`); under the default `"auto"` a commit the store does
not hold is fetched from `origin`. A compromised author account is outside what the verifier
defends. The static test-commit checks (conftest allowlist, module plugins, archives) are
hygiene against accidents, not a boundary against a hostile author.
The scope filter refuses, as it does a `.pth`, a metadata directory (`*.dist-info`, `*.egg-info`)
or an `.egg-link` in the test commit, so a `pytest11` entry point cannot ride in with the tests (#843).

### What a VERIFIED rests on (#303)

**Boundary.** Cairnwork guarantees tamper resistance only for acceptance observations that are
obtained across an isolation boundary and judged independently by a trusted process. A PASS from
an arbitrary pytest test that runs in the same process as the candidate's code carries no such
guarantee: candidate code imported by the test can change what the test reads or compares
(`sys.modules`, import hooks, `sys.path`, an `__eq__` that always holds), and no pytest-level rule
in that process can rule it out.

A new file named like a standard-library module is refused on its own, without a path signal in
the changed files, unless its directory has an `__init__.py` (or a compiled package marker) and no configuration (including `pytest.toml`, `.pytest.toml`, `.pytest.ini`, `[tool.pytest]` and an `addopts` that overrides `pythonpath`; an unreadable or wrongly shaped config, or a `pythonpath` or `addopts` value with shell quotes, backslashes or blanks other than space, tab, CR and LF, counts as naming any directory), startup file or source edit can make that directory a search root (Issue #1829). A repo-root `__init__.py` does not exempt a depth-0 file. A directory made a root only by the
verifier command or the environment outside the repository remains a residual for a run-time
module-origin check.

Today the only protected observation is a declared blackbox check (`cairnwork-verify --blackbox`,
#303): the owner holds the answers, the candidate's function runs in the sandbox under the verifier
account with the inputs only, and the owner compares. Core's definition of VERIFIED is unchanged,
so a verdict can still be VERIFIED on same-process tests alone. It is never silent about it: every
`cairnwork-verify run` result (`status` VERIFIED, FAILED, REFUSED or UNCOMPARABLE) has
`protection`, the level of the verifier ids Core was asked to require (`cairnwork/protection.py`).
An error output (`{"error": ...}`: a usage error, a task refused before it ran, an internal error)
has no `protection`, and no verdict either. `verdict` repeats the level next to the word, `VERIFIED
same_process_only` for a same-process pass (any other status is repeated as is), so a reader of one field
is not misled; `status`, `verified` and the exit code are unchanged:

- `"blackbox"`: every required observation is a declared blackbox check;
- `"partial"`: some are, the rest (pytest verifiers, P2P) are same-process;
- `"same_process_only"`: none are;
- `""`: Core was never asked (refused or uncomparable).

On macOS the protected levels are `"blackbox_macos"` and `"partial_macos"`: protected, with the
macOS cross-run IPC residual above (#316), so a lower grade than the same level on Linux bwrap. A
minimum without the suffix (`"partial"`, `"blackbox"`) accepts only the Linux grade; one with it
accepts either.

A receipt with deferred tests (v0.2) records the level in its binding (docs/ATTESTATION.md). The
receiver checks it against the signed Core request (the ids show the level without the host grade;
the `_macos` suffix is the producer's statement), and a level above `"same_process_only"` must
come with the declaration's `blackbox_commitment` in the binding (`PROTECTION_UNCOMMITTED`
otherwise). So the `blackbox:*` ids stand for a declaration, not for the signer's naming alone: a
receiver that pins `blackbox_commitment` (computed from its own copy of the declaration) knows
which one. Without that pin the commitment is itself only the signer's value. The commitment does
not say which checks Core required, so a policy that pins it also pins `blackbox_checks`, the check
ids `blackbox-commitment` prints with it (#312): the request's `blackbox:*` ids must be exactly
those, each observed only as PASS (`BLACKBOX_CHECKS_MISSING`). Under either policy shape a
`blackbox:*` id named twice in the request, or observed without being required, refuses too (#373:
the current producer builds both from one declaration, so either is an inconsistent request;
several PASS observations of one required id are still accepted). With any policy or none, an
observation of any id Core did not require that is not PASS refuses (`UNREQUIRED_OBSERVATION_FAILED`,
#413: a FAIL the receiver was not asked about is still evidence that something failed; no producer
sends one); a v0.1 receipt refuses it the same way (#430). The receiver must copy both
fields unchanged: a hand-shortened `blackbox_checks` accepts receipts that skip the dropped checks,
and nothing here can tell without the declaration. A policy written before #312 pins
the commitment alone and is accepted with a weaker check: at least one `blackbox:*` id, each PASS.
Such a receiver still accepts a receipt whose Core request left out a declared check or named one
the declaration lacks; its `assurance.blackbox_checks` is `unpinned`, so regenerate the policy
(`not_checked` means no id check ran: no policy, or no non-empty commitment pin).
In full mode, `assurance.test_scope=signer_choice` likewise means the policy did not pin `test_roots`,
so the receiver did not re-derive the producer's test scope.
Compatibility (#1478, after #1375): a full-mode receiver that pins `test_roots` re-runs the producer's
test-commit scope check, which now refuses a case-only variant of a base path or of another added path. A receipt
signed earlier, on a case-sensitive checkout, for a test commit that carries such variants is therefore refused
with `TEST_SOURCE_MISMATCH` (`test commit scope: TEST_COMMIT_SCOPE: ... only in case ...`). This only tightens; it
needs no migration, since such a receipt is exactly the one the refusal exists for, and a producer re-signs after
renaming the variant.
What Core required is read from the contract, so both receipt versions also refuse a request whose
contract and plan require different ids, whose plan or evidence names another contract, change set
or plan, or whose `predicate.verifier_observations` differs from its observations
(`RECEIPT_INCONSISTENT`, #440): Core refuses such a request.
This guards against a producer bug; a lying signer can write the right ids. Even with these pins,
that the checks really ran as blackbox runs remains the signer's claim, like every verifier run
(`assurance.verifier_runs` is `signer_claim`). A v0.1 receipt (no deferred tests) has no binding and carries no label: its level is
`protection.level(required_verifier_ids, macos=False)` over the signed request, the coverage
without a host grade, and nothing in the receipt ties those ids to a declaration. Cairnwork's own notary, reading a record whose binding states no usable grade, takes the lower grade instead (`protection.level(..., macos=True)` on any reading host, #709): the producing host is unknown, so it never words a record above what that host may have earned. That level only words the PR body and the done comment; strict mode and the attest receiver use their own levels.

The opt-in v0.2 receiver key `require_protection_gate` checks that the signed Core request included
the strict protection gate, that its observation matches the binding's claimed level and policy
minimum, and that required blackbox observations are not marked low-entropy. It does not verify
the answers: entropy, the host grade (`_macos`), runner/profile hashes and account remain the
signer's claims. Two known C10 residual cases remain: a candidate that detects the runner module
name in `sys.modules`, or detects that `pytest` is absent from `sys.modules`, can answer differently
in the runner.

**Strict mode** (off by default): `cairnwork-verify run --require-protection` asks for at least
`"partial_macos"`, so a protected run passes on either host (without `--blackbox` it is refused
before anything runs, error `UNPROTECTED`; so is a declaration whose check fails the entropy rule,
errors `BLACKBOX_LOW_ENTROPY` / `BLACKBOX_TOO_FEW_CASES`), and the Python API takes any protected level as the
minimum (`require_protection="partial"` for the Linux grade). Core is then asked for one more
observation, `protection`, which passes only when the level is met, so an unprotected run is not
VERIFIED (`protection: VERIFICATION_INCOMPLETE: UNPROTECTED [...]` in the reason). A receiver asks
for the same with its policy's `protection` key (`UNPROTECTED`). Verifier ids `blackbox:*` and
`protection` are reserved for this. The entropy refusal is made by `cairnwork-verify` only; the
Python API `verify_candidate(require_protection=...)` does not run it. It is broader than the
receiver's `;low-entropy` mark: answers such as `0`, `1`, `-1`, `""` and `[]` also count as
guessable.

### The dedicated verifier account (Linux P4, Issue #84)

**Run adversarial or untrusted third-party code on Linux only under the dedicated verifier
account.** It is now available: `scripts/setup_verifier_user_linux.sh` creates an unprivileged
`cairnwork-verifier` user (the counterpart of the macOS `setup_verifier_user.sh`), and with it
the readable set inside the sandbox is that account's, which owns nothing. Unlike the macOS
Seatbelt allow-list this is still a whole-root read bind, so it closes the read-isolation gap
below only for the owner's files that their own permissions keep private (`0600`/`0700`); a
world-readable file is readable whatever the account (see the note after the trade-off). The CI
job `test-linux-verifier-account` proves it on a real runner.

The shared root (`/var/lib/cairnwork`) is group-readable by the verifier (that is how the
account reads its Python and each run's inputs), so **keep owner secrets out of it** — it is for
verifier inputs and the account's interpreter, never credentials. The per-run verifier log stays
owner-only (`0600`). The installer refuses to adopt a pre-existing `cairnwork-verifier` name that
maps to root or the owner, has a login shell, or carries extra group memberships.

Under the dedicated account the owner-home credential masks (the `--tmpfs`/`/dev/null` list that
the launching-account path applies) are applied to the paths that account can reach (#93, #358,
#377; the reach rule is under "Credential files" above): the sandbox runs as a uid that cannot
enter the owner's `0700` home, so a mount there would fail and nothing there can leak, while a
named credential path it can reach (in a loosened `0755` home, or the outside target of a link)
is masked. Beyond the named list this relies on the owner's secrets having ordinary private
permissions (`0600`/`0700`): a **world-readable** secret that is not on the list (e.g. a `0644`
token under a `0755` home) stays readable by the verifier — as it already is by every local
process — so the account is not a substitute for keeping the owner's credentials private.

### Trade-off without the dedicated account (the launching-account fallback)

Without the account, the bwrap sandbox runs as the account that launches it, for code that is
your own or already semi-trusted. **Everything that account can read is then readable inside the
sandbox**; only the named credential list above is masked, so this is not complete read
isolation (unlike Seatbelt's allow-list). A candidate can therefore read an unlisted plaintext
secret the account owns and copy it into the retained verifier log, so **never hand a raw
verifier log to a worker or a model** (`src/cairnwork/verifiers.py` says the same). For the
same reason a result's `failure_evidence` (#1105) keeps a log tail and node ids only when the run
used the dedicated account (masked and capped; otherwise only a count of failed tests and
collection errors); the output's `pytest_output` (#1555) is the end of that same tail, so it
follows the same rule (null otherwise; `pytest_exit_code` is only an integer), and all of it is
candidate-controlled text to treat as untrusted. Other users'
`0700` home directories are protected by ordinary POSIX permissions.

Two consequences of the whole-root read-only bind are mitigated, not fully closed, in either
mode (launching account or dedicated account):

- **Pathname sockets.** A read-only bind does not stop `connect()` to an `AF_UNIX` pathname socket,
  and the network namespace covers only abstract sockets. A reachable privileged local socket hands
  the candidate the host — the container daemons (Docker/Podman/containerd), the system D-Bus, and
  the **systemd user bus** under `/run/user/<uid>` (a `systemd-run --user` there starts a process
  *outside* the sandbox) — and an unprivileged one can still carry data out (journald keeps what it
  is sent and may forward it off the host). The dedicated account does not close this by itself: on
  Linux CI a run reached journald, systemd's notify and varlink sockets, snapd and uuidd under
  `/run` in both modes, and in owner mode the launching account's own sockets under `/tmp` (#391).
  So every run gets the private, read-only `/run`, `/tmp` and `/var/tmp` described above (`/var/tmp` since #471 step 2b). The claim, in full:
  from a Linux run, in owner or account mode, no host pathname socket under `/run`, `/var/run`,
  `/tmp` or `/var/tmp` is connectable, including one the host creates while the run is in progress (the tmpfs
  lives in the run's own mount namespace), with two exceptions. (1) Inside the run's own read and
  write roots that lie under `/tmp` or `/var/tmp`, which the caller chooses and which are bound back as they are:
  the run's work and private directories and the interpreter's prefixes (Cairnwork puts runs under
  the required `--state` directory; only tests put them under pytest's temp directory in `/tmp`).
  (2) A regular file under `/run` or `/var/run` that a top-level `/etc` link names
  (`/etc/resolv.conf`), which its owner could replace with a socket between the policy check and the
  mount. This is not a claim that a Linux run has no host IPC channel: a pathname socket elsewhere —
  under `/var/lib` (sssd's pipes, databases), a home, `/srv` — stays connectable
  whenever the running account may connect to it, and the witness does not walk those paths (#471).
  `tests/test_run_isolation_witness.py` (every socket the host has under the private trees, outside
  the run's own root) and `tests/test_tmp_isolation_witness.py` (sockets planted under `/tmp` before
  the run and after the policy is built) check the claim on real bwrap in CI. An agent socket an
  operator put at an open path is reachable by a candidate that guesses it (scrubbing
  `SSH_AUTH_SOCK` from the environment hides the usual pointer but not the path itself).
  What the private `/run` and `/tmp` change for a run (besides host `/tmp` files, above): a user
  known only through systemd-userdb (a `DynamicUser`) no longer resolves inside it (the nscd and
  userdb sockets are gone, so glibc falls back to `/etc/passwd`); NixOS `/run/wrappers` (setuid
  `sudo`, `ping`) is not put back (setuid is inert under bwrap's `no_new_privs` anyway); and a
  `/run` link leading out of the tree is not recreated: Debian's `/run/shm -> /dev/shm` (`/dev/shm`
  itself is there) and NixOS `/run/current-system`, so on NixOS commands found only through
  `/run/current-system/sw/bin` are missing inside a run (#469). Multiprocessing is unaffected: its
  semaphores and shared memory live in the run's own `/dev/shm`, its sockets in `TMPDIR` (Linux CI
  runs a multiprocessing child from a test that also writes through `tmp_path` and `tempfile`).
- So "writes and network are confined" holds for ordinary filesystem writes and IP networking; a
  filesystem socket outside the private trees, or within the two exceptions under **Pathname
  sockets** above, is the residual. **Run genuinely adversarial third-party code only under the
  dedicated account**, not the launching account: the whole-root read bind means the deny-list
  cannot be proven complete, and without the account its own files and sockets are the trust
  boundary.

CI on `ubuntu-24.04` lifts the AppArmor `apparmor_restrict_unprivileged_userns` restriction
with sysctl; an end user's machine needs an AppArmor profile that grants `userns` to bwrap.

### Processes that escape the run's group

A candidate test can spawn a child that leaves the run's process group (`start_new_session`),
trying to outlive the verdict and do work after it. Both backends stop that, by different means:

- **Seatbelt** cannot reap an escaped session, so `confined.py` sweeps the host process table
  for a process carrying the run token (`CAIRNWORK_VERIFIER_RUN`) outside the run's group, kills
  it, and counts it as a survivor — **a surviving escapee fails the run**, so a worker that
  leaves a process behind gets no passing verdict.
- **bwrap** runs inside an unshared PID namespace (`--unshare-all` implies `--unshare-pid`),
  where bwrap itself is init (PID 1) and the verifier its child. `confined.py` SIGKILLs the
  whole bwrap process group after the verifier exits; killing bwrap (PID 1) tears the namespace
  down and the kernel SIGKILLs every process still in it — the escapee included, since a
  `setsid` child stays in the same PID namespace (leaving one needs `CAP_SYS_ADMIN`, which
  `--cap-drop ALL` + `--disable-userns` deny). So the escapee is already dead before
  `_sweep_survivors` runs — nothing is left to sweep and the run may pass. Containment is by
  construction, not detected after the fact; it simply does not surface as a failed run. Making
  bwrap also fail the run for symmetry is the P3 reaper follow-up, not a security gap.

The invariant both enforce is that the escapee does no work. The witness test
(`test_a_process_that_leaves_the_group_is_contained`) asserts its marker stays absent; note
that because the marker path is outside the write roots, on bwrap the read-only root alone
already forbids the write, so that assertion does not by itself exercise the PID-namespace kill
(the separate write-outside and no-network witnesses, plus the reasoning above, cover it). A
dedicated witness that proves the kill directly is a P3 follow-up.

### Recovery's sweep by working directory (#301, #310, #420)

macOS withholds the environment of Apple platform binaries (`/bin/sh`, `/bin/sleep`), so recovery
cannot see the attempt marker on them. `proc_cwd.kill_withheld_in` SIGKILLs a process of the owner
whose environment is withheld and whose working directory is inside one of the dead attempt's run
directories (`attempt_dirs`). Three residuals remain (#436); each has its own bound:

- **A platform binary with one real environment entry is taken for withheld.** On a macOS that
  does show platform binaries' environments, such a process inside a run directory is killed.
  Bound: run directories are Cairnwork scratch. Pinned with fakes by
  `tests/test_proc_cwd_residuals.py`, which also shows it goes no further: not outside the run
  directories, not for an ordinary program, an unreadable signing status or two entries. The
  `proc_cwd.py` module docstring records the same kind of case for a legitimately empty
  environment: it is tied only by its directory too, Cairnwork's own parent shell included.
- **PID reuse.** `os.kill` takes a number: macOS has no pidfd to bind the kill to the process
  checked. A process that took the pid before the first start-time read is the one whose start
  time, environment and directory are checked, so it is killed only if it passes those checks
  itself (the first residual above). The kill can reach a process other than the one checked only
  if the pid was reused after the first start-time read: between the two reads, by a process whose
  start time is equal to the microsecond (`_started` compares seconds and microseconds), or after
  the second read, before `os.kill` (no wait in between). Either way the kill runs as the owner,
  so it reaches only a process of the owner's uid: Cairnwork never runs this sweep as root
  (recovery runs in the caller's own process, `cairnwork-route recover`, and no sudo step of
  Cairnwork runs it; an operator who starts recovery as root lifts this bound). macOS hands out
  pids in turn up to 99,999 before wrapping, so reuse within either window is unlikely in practice.
- **Directory checks are by path.** Recovery resolves the run directories to realpaths when it
  lists them, `kill_withheld_in` uses those realpaths as given and never resolves them again (#578: a
  directory the run later swaps for a symlink cannot move the sweep elsewhere; `confirm_gone`
  looks again after `CONFIRM_WAIT` with the same list), and a process's directory is resolved when it is checked; a
  run directory moved or replaced between those reads and the kill is not covered. Bound: only the
  owner can replace a top-level run directory. The owner's run roots belong to the owner, and a
  dedicated account's `runs/` is `chown $OWNER`, mode `2750` (`scripts/setup_verifier_user.sh`).

The takeover (`supersede`) sweeps the same way, only for processes that began after the attempt was
journaled: for the attempt's clone, `<state>/runs/<attempt>`, named by path because the run has
normally removed it, and for its other run directories that are still there. A process that left
those directories is not found. A run root that cannot be listed or searched, even once while the
directories are looked for, is "not looked for": `recover` reports the sweep as unavailable,
`supersede` refuses and `cairnwork-verify cleanup` keeps the attempt. The same holds for the
verifier account's run root, for `supersede` and `cleanup` when that account is configured but
cannot be loaded, and for `recover` and `cleanup` on macOS when no birth time of the directories
can be read.

So that a later sweep still has them, `recover` (for a task it marks FAILED) and
`cairnwork-verify cleanup` keep the run directories under `<state>/runs` while the processes are not
shown gone, emptied: files, links and `.git` are deleted, only the other directories stay. What
could not be deleted is named (`FILES_NOT_REMOVED`, `files-not-removed`), also when `recover` cannot
read the verdict and leaves the task in flight. In a run root that cannot be listed nothing is
emptied: it is named `run-root-unsearchable` instead. Under the verifier account's run root the
account first deletes what it made, directories included, and the owner's directories stay emptied:
a process whose working directory was inside a directory the account made may no longer be found by
it. The check before the next run as that account may remove a kept private run directory earlier.
Directory names stay readable until the takeover or
the next clean cleanup removes them; what the takeover cannot remove it names in `leftovers`.

Testing rule: no live probe or mutant of `proc_cwd` on a real host (a mutant that dropped the
directory check killed every process of the user). Read the code, use a VM or sandbox, or fake the
process table and readers inside `tmp_path`.

## What the worker can reach (hidden-test confidentiality)

The sandbox above confines candidate code while it is verified. The worker that writes the
candidate does not run in it: `src/cairnwork/workers/agy.py` starts agy with agy's own
`--sandbox`, which is not a security boundary (docs/DRILLS.md), on the owner's account or, with
`agy_run_as_user`, on a worker account. Cairnwork does not cut the worker's network either (a
hosted model needs it). The deferred tests (`deferred_tests.py`) stay hidden from the worker only
when all three of these hold:

1. **A separate worker account.** The private store `<state>/deferred-tests/` is closed only by
   the state directory's mode 0700 under the account that runs Cairnwork (`deferred_store.py`).
   A worker on that same account (no `agy_run_as_user`) can read it.
2. **`test_source: "bundle"`.** Only then must a test commit come from the store. Under the
   default `"auto"` a commit the store does not hold is fetched from `origin`, so a test commit
   pushed to the target repository can be fetched from there by a networked worker too.
3. **Tasks that are not public upstream.** If a task's tests or its fix exist in a public
   repository, nothing in Cairnwork stops a networked worker from finding them.

When one of these does not hold, the tests still judge the candidate, but a VERIFIED verdict no
longer shows that the worker fixed the task without having seen them.
