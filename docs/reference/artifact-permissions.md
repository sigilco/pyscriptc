# Artifact permissions

`pyscriptc build` can bake a permission policy into the compiled artifact (issue #1686 layer 1). The runtime enforces it at the IO intrinsics and raises `PermissionError` outside policy:

```
pyscriptc compile agent.py --emit bin -o agent \
    --strict \
    --allow-read ./data \
    --allow-write ./data/out \
    --allow-net api.example.com:443 \
    --deny-exec
```

| flag | shape | effect |
| ---- | ----- | ------ |
| `--allow-read PATH` | repeatable | opens for read outside every allowed root raise |
| `--allow-write PATH` | repeatable | opens for write outside every allowed root raise |
| `--allow-net HOST[:PORT]` | repeatable | connects to any other host or port raise |
| `--deny-exec` | | every subprocess spawn raises |

Enforcement is per-dimension opt-in: a dimension with no rule stays open, so `--deny-exec` alone constrains nothing else. A compile with no flags produces exactly the artifact it always did - the manifest unit is never written and the checks cost nothing.

## What this is, and what it is not

The enforcement is a genuine chokepoint for everything the compiled program itself does, because the lowered subset is closed: there is no ctypes, no eval, no dlopen, no inline assembly, and no way to express a raw syscall the compiler did not generate. Compile-time proof, not a promise - under `--strict` each of those refuses the compile (`eval`/`exec` are PS2002, `ctypes.CDLL` and dynamic `import_module` are PS2001). The only IO the process can perform flows through the runtime's own intrinsics, which is where the checks live.

It is **not** a hostile-code boundary, and selling it as one would be dishonest:

- The policy is embedded by the author, so it is self-attested. It protects the invoker against accidents and overreach in compiled-in dependencies, and it makes the artifact's intended capability surface inspectable. An author who means harm simply compiles without the flags.
- To isolate an artifact you do not trust, use the kernel sandbox: landlock/seatbelt through a supervisor like nono or bubblewrap, or the WASI capability model for the wasm targets. Embedded policy is defense-in-depth on top of that, not a replacement.

## The island plane is outside the chokepoint

The checks cover the runtime intrinsics only. Island-routed units execute inside embedded CPython, whose IO does not cross those intrinsics, so an artifact carrying island content is only partially enforced. The compile prints a note naming this when it happens. `--strict` closes the hole by refusing island content outright; a fully enforced artifact is a strict native artifact.

## Semantics

- **Paths** canonicalize at check time: `realpath` when the path resolves (symlinks folded), the textual absolute spelling otherwise. A root matches itself and everything under it; `--allow-read /` allows every read. The not-yet-created write target cannot resolve symlinks, so a symlink-aware attacker-level gap remains for write targets inside allowed roots - one more reason this layer is defense-in-depth.
- **Network** rules match the connect host case-insensitively, with the port when the rule carries one. There is no wildcard or CIDR spelling yet.
- **Exec** covers `subprocess` in every form, `os.system`, and the async spawn. The spawn is refused before the fork.
- The policy dimension a compile does not flag stays open. Denial inside the artifact raises `PermissionError` with the canonicalized path or the host in the message.

## Inspecting the policy

The manifest is embedded as data and stays readable without running the artifact: `strings agent | grep -E '^(read|write|net|exec)='` prints the rules. A wrapper or attestor can therefore inspect policy before invocation, which is what makes the self-attested surface useful in practice.

## Wired and unwired surface

The file surface is wired at every user-directed IO operation in the runtime: builtin `open` (and `pathlib`, which delegates to it), `os.open`, the `pathlib` read/write bytes spellings, `mkdir`/`makedirs`/`rmdir`/`unlink`/`rename` in both the os and pathlib spellings, the whole `shutil` copy/move/rmtree machinery (copyfile, copytree, move and its copy fallback, the recursive remove), archive reads and extraction writes, the zipfile/tarfile type probes, and dotenv loading. The network surface is `socket.connect`, the plaintext HTTP client's connect, and the curl transport - which connects inside libcurl, so its check happens at the URL layer with host:port granularity before the request is performed (the conservative extraction fails closed: a URL it cannot read is denied whenever a net policy exists). The exec surface is every subprocess spawn in every spelling plus `os.system`.

Residual surface deliberately unwired in this layer: metadata operations that do not open file content (`chmod`, `utime`, `symlink`/`hardlink` creation, truncate-through-os), and the runtime's own internal scratch machinery (tempfile probes, `/dev/urandom` seeding), which is not user-directed IO. These are tracked on the issue. The wasm targets enforce differently: the WASI capability model denies everything not preopened by the host runtime, which is strictly stronger than this layer - these flags are the native-target story.
