# ansiblemod: the compile-native ansible module verdict

The outreach doc called this "the one genuinely new opening": ansible
modules are self-contained scripts shipped to managed nodes, and "needs
python3 on the target" is ansible's single biggest operational pain. The
question: can pyscriptc-compiled static-binary modules run on python-less
targets? **Yes - proven end-to-end: the compiled modules answer the ansible
wire contract correctly inside a python-less busybox container, including a
full provisioning chain (mkdir + config write + readback).**

## The receipt

Three reference modules (ping, file, copy) compile first-try with zero
fences (one honest substrate gap, below) and answer the wire contract:

```
$ docker run --rm -v /modules:/modules busybox /modules/am-ping.bin /modules/args.json
{"changed": false, "msg": "pong-from-pythonless", "failed": false}
```

```
$ am-file.bin mkdir.json && am-copy.bin copy.json   # inside busybox
{"changed": true, "msg": "directory created", "failed": false}
{"changed": true, "msg": "content written", "failed": false}
```

Idempotency is correct: unchanged re-runs answer `changed: false`, which
is the semantic ansible's reporting keys off. The file writes land on the
target filesystem exactly as the interpreted twin writes them.

## Why the wire contract is the whole game

The module contract, read off ansible-core 2.21's module_utils/basic.py:
the controller writes the module's arguments as JSON into a file whose
path arrives as argv[1]; the module answers one JSON object on stdout
(`changed`/`msg`/`failed` plus module keys) and exits. Nothing in that
contract requires the AnsibleModule framework - the framework is
convenience for interpreted modules (argument_spec validation, check-mode,
the selinux/owner fleet), not part of the wire. And typed_loads/typed_dumps
make the contract itself typed: each module declares its args as a
dataclass, the harness emits the Result model. This is the closed-world
rule working exactly as designed: the wire is data, never code.

## The product shape this enables

- Author the module once in the both-worlds shape: debug interpreted on
  CPython (the controller can even execute it directly on python-ful
  targets - ansible runs any executable as a module, not just python).
- Compile to a static binary per module; scp or image-copy onto
  python-less targets (containers, minimal appliances, busybox).
- The controller side needs no ansible at all for the direct shape - the
  modules are just executables with a JSON wire; but they are equally
  consumable by real ansible, which ships modules to targets and executes
  them whatever their binary shape.

## What v1 covers (honest scope)

ping, file (present/absent/directory), copy (inline content) - the shapes
minimal-image provisioning actually starts with. The migration surface of
real ansible modules: mode/owner/selinux on file ops, src-copy of large
binaries (controller-side transfer is a different shape), the service/
package/user fleet (each a subprocess composition over the target's own
tools - which is exactly what compiled subprocess exists for).

## The one substrate gap found

`os.rmdir`/`os.removedirs`/`shutil.rmtree` are not in the lowered os
subset - filed as #1909. File removal compiles fine (os.remove); directory
removal fences. The module answers honestly rather than half-completing.
Everything else the modules needed - listdir/makedirs/isdir/remove, typed
parse/dump, argv reading - compiled first-try with zero fences.
