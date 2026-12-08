---
name: pyscriptc-compile-shape
description: Decide how a Python app should use pyscriptc - compile-native, extension-module offload into a CPython host, or honest refusal. Use when asked to compile, migrate, or speed up a Python application with pyscriptc.
metadata:
  internal: true
---

# The compile-shape decision

Three shapes cover the compatibility spectrum. Pick in this order:

## 1. compile-native - the whole app compiles

For greenfield services and scripts written in the lowered subset. Single
static binary, no Python runtime, 3x FastAPI throughput on the validated
JSON service shape. The tell: the app is JSON-in-JSON-out business logic,
validation, transformation - the mass-market service shape.

## 2. extension-module offload - the hot path compiles

For existing CPython apps that must keep their ecosystem (FastAPI/uvicorn,
Django, anything asyncio or ORM). pyscriptc's extension mode compiles the
hot paths - validation, serialization, compute - into a native CPython
extension the unmodified app imports. The user keeps uvicorn and every
package; pyscriptc accelerates the load-bearing blocks. Reach for this
whenever the app depends on libraries in the NEVER column of the
ecosystem-map skill but has hot validation/serialization/compute paths.

## 3. stay-CPython - the honest no

Say no plainly when the value IS the dynamic ecosystem: boto3-scale API
surfaces, asyncio-native apps, ORM-heavy apps, metaprogramming frameworks.
Do not promise migration paths that require reimplementing those ecosystems
- that is the perryTS antipattern and it never lands.

## The rule

Never reimplement a top library's full surface. The compile-native answers
cover the mass-market case with a small strictly-typed surface a coding
agent can read and tweak whole, plus documented escape hatches (raw bodies,
bytes params) for the rest. If a user needs the missing 10%, prefer
extension-offload over growing the compile-native surface.
