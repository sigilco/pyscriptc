"""Class-body assignments with a runtime value (issue #732).

A class body may bind an attribute to a value the compiler computes:
`x = f()`, `x = [i for i in xs]`, `x = OTHER.name`. CPython runs the class
body once, at class creation, and the value lives in the class dictionary
for the life of the process. pyscriptc has no class dictionary: a class is
a compile-time struct of instance fields.

This module gives those attributes a runtime home. The value lowers in a
synthesized per-class initializer function, and it is stored in the
process-wide slot registry under a class-qualified key (`C.x`). Every read
of the attribute - `C.x`, `obj.x`, `self.x` - resolves through that slot,
so the value is computed once and every read sees the same object, the
identity CPython's class dictionary gives.

The closed set is deliberately small:

* the value's type must be storable in a slot (`str`, `int`, `list`,
  `dict`, `Path`, a pointer class, or a callable): the runtime registry
  holds a str, an i64, or a pointer;
* the value must lower in the initializer's own scope: a call to a lowered
  function, a container literal, a comprehension, a name bound at module
  scope, or another class's attribute;
* an annotated attribute must match its annotation.

Everything else keeps its `PS1204` fence and routes to the island tier.
"""

from __future__ import annotations

import ast
from typing import Any

from pyscriptc.errors import span_of
from pyscriptc.lower._core import Fence, _assign, _mk_type
from pyscriptc.lower._expr import _setitem_node
from pyscriptc.stdmore import PTR_CLASSES
from pyscriptc.tacc import tacc, tget, tset

# The prefix of a synthesized class-attribute initializer. The name is
# module-local: a program refuses two classes of the same name across
# modules, so the key `C.x` is unique program-wide.
INIT_PREFIX = "__clsattr_"


def _type_kind(typ: dict[str, Any]) -> str:
    """The kind tag of a type record."""
    if isinstance(typ, dict) and "kind" in typ:
        return typ["kind"]
    return _mk_type(typ).kind


def storable_slot_type(typ: dict[str, Any]) -> bool:
    """True when a value of this type can live in a runtime slot.

    The registry holds a str, an i64, a path or a pointer. A list and a
    dict are pointers to a heap object, so they keep their identity
    through the slot. A float, a bool and a tuple have no slot form, so an
    attribute of those types keeps its fence. A user-class instance is a
    heap pointer, so it rides the pointer slot.
    A tagged dynamic value (issue #1226) is a pointer to its heap cell,
    so it rides the pointer slot.
    """
    kind = _type_kind(typ)
    if kind in {"str", "int", "list", "dict", "func", "dynval"}:
        return True
    if kind == "class" and (tget(typ, "name") == "Path" or tget(typ, "name") in PTR_CLASSES):
        return True
    if kind == "class" and not tget(typ, "name", "").startswith("tuple_"):
        # A user-class instance is a heap pointer the same way a Path or a
        # PTR_CLASSES record is, so it rides the pointer slot: the registry
        # keeps the one object the class body created and every read sees
        # its identity, exactly the class dictionary's semantics. A tuple
        # lowers as a by-value struct and keeps its fence.
        return True
    return False


def attr_slot_key(class_name: str, attr: str) -> str:
    """The runtime registry key one class attribute reads and writes."""
    return f"{class_name}.{attr}"


def slot_symbol(typ: dict[str, Any]) -> str:
    """The runtime symbol that stores a value of this type in a slot."""
    kind = _type_kind(typ)
    if kind == "str":
        return "ps_global_set_str"
    if kind == "int":
        return "ps_global_set_i64"
    return "ps_global_set_ptr"


def get_symbol(typ: dict[str, Any]) -> str:
    """The runtime symbol that reads a value of this type from a slot."""
    kind = _type_kind(typ)
    if kind == "str":
        return "ps_global_get_str"
    if kind == "int":
        return "ps_global_get_i64"
    return "ps_global_get_ptr"


def _names_in(value: ast.expr) -> set[str]:
    """Every plain name a value expression reads, including comprehension terms."""
    return {n.id for n in ast.walk(value) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}


class ClassAttrsMixin:
    """The class-attribute runtime path: the values, the slots, the reads.

    The mixin is composed into `ClassesMixin`, so every method stays
    reachable as `self._lower_class_attrs(...)`.
    """

    def _class_attr_value_type(self, stmt: ast.stmt) -> dict[str, Any] | None:
        """The annotated type of a class-body assignment, or None.

        Only an annotated assignment has a type before the value lowers.
        An unannotated one takes the value's own type, which the value
        lowering proves.
        """
        if not isinstance(stmt, ast.AnnAssign):
            return None
        return self._annotation(stmt.annotation)

    def _class_body_names(self, node: ast.ClassDef) -> set[str]:
        """The names the class body binds.

        A class body's names are not locals: they live in the class
        dictionary. A value that reads one of them (`b = a + 1` under
        `a = f()`) would need the class dictionary's own evaluation order,
        which the compile-time class has no room for, so it fences.
        """
        names: set[str] = set()
        for stmt in node.body:
            if isinstance(stmt, ast.Assign):
                for target in stmt.targets:
                    if isinstance(target, ast.Name):
                        names.add(target.id)
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                names.add(stmt.target.id)
        return names

    def _lower_class_attrs(self, class_nodes: list[ast.ClassDef], fences: list[Fence]) -> list[dict[str, Any]]:
        """Lower every class's runtime attributes into its initializer.

        Each class with runtime attributes gets one synthesized module
        function: `__clsattr_<Class>`. Its body computes the attribute
        values in source order and stores each into the runtime slot keyed
        `C.<attr>`. The function is returned so the caller appends it to
        the module's functions and calls it at module init.

        A value that does not lower, or whose type has no slot form, keeps
        its `PS1204` fence: the class stays a fence and routes to the
        island tier.
        """
        inits: list[dict[str, Any]] = []
        for node in class_nodes:
            info = self.classes.get(node.name)
            if info is None:
                continue
            runtime_attrs = tget(info, "runtime_attrs")
            if not runtime_attrs:
                continue
            mark = len(fences)
            record = self._lower_class_attr_init(node, runtime_attrs, fences)
            if record is not None:
                inits.append(record)
                continue
            # boxed:begin
            # Issue #628: a class whose runtime attributes fence routes to
            # the island, and its fences drop with it: the island seed
            # defines the class in CPython with the real values. The
            # planner re-runs so a compiled caller of the now-island class
            # demotes with it.
            if self.fallback_definitions:
                self._boxed_island_class(node)
                del fences[mark:]
                self._boxed_replan(fences)
            # boxed:end
        return inits

    def _lower_class_attr_init(
        self,
        node: ast.ClassDef,
        runtime_attrs: list[tuple[str, ast.stmt]],
        fences: list[Fence],
    ) -> dict[str, Any] | None:
        """Lower one class's runtime attributes into its initializer function.

        The values lower in a function scope of their own: a class body has
        no locals, so a name the value reads is a module global or another
        class's attribute. The scope is a fresh one, so the value's temps
        never leak into the module.
        """
        name = f"{INIT_PREFIX}{node.name}"
        ir_name = self._ir_name(name)
        saved_function = self.function
        saved_locals = dict(self.locals)
        saved_prelude = self.prelude
        saved_temp_n = self.temp_n
        saved_globals = self.fn_globals
        saved_captures = self.captures
        saved_nonlocals = self.fn_nonlocals
        saved_opt_unwrap = dict(self.opt_unwrap)
        self.function = name
        self.locals = {}
        self.prelude = []
        self.temp_n = 0
        self.captures = {}
        self.fn_nonlocals = set()
        self.opt_unwrap = {}
        body: list[dict[str, Any]] = []
        types: dict[str, dict[str, Any]] = {}
        scope: dict[str, dict[str, Any]] = {}
        try:
            for attr, stmt in runtime_attrs:
                span = span_of(stmt, self.filename)
                value_node = stmt.value
                if value_node is None:
                    continue
                if isinstance(stmt, ast.Assign) and isinstance(stmt.targets[0], ast.Subscript):
                    # A mutation of a table the body bound earlier: the
                    # container loads through its slot (a read of the newest
                    # binding, exactly like the class-local reads), the index
                    # and the value lower in this scope, and the store writes
                    # through the reference — the attribute keeps naming the
                    # one mutated object, so no store-back.
                    target = stmt.targets[0]
                    try:
                        ctype = types.get(attr)
                        if ctype is None:
                            self.fail(stmt, "PS1204", f"a class body mutation of an unbound name {attr}")
                        container = self._class_attr_read(node.name, attr, ctype, span)
                        index = self._expr(target.slice, None)
                        value = self._expr(value_node, None)
                    except Fence as exc:
                        fences.append(exc)
                        self.caught.append(exc)
                        continue
                    body.extend(self.prelude)
                    self.prelude = []
                    body.append(_setitem_node(container, index, value, span))
                    continue
                want = self._class_attr_value_type(stmt)
                try:
                    local = self._class_body_names(node)
                    reads = sorted(_names_in(value_node))
                    derived = [used for used in reads if used in local and used in types]
                    for used in reads:
                        if used in local and used not in types:
                            self.fail(stmt, "PS1204", f"a class body value reads the class-local name {used}")
                    # A read of a class-local the body already bound resolves
                    # through the slot the earlier store wrote: the
                    # initializer runs the body's statements in order, so the
                    # load observes exactly the value the namespace held at
                    # this point. The binding stays in the scope — the
                    # initializer's locals declare it — and every later use
                    # re-loads the slot, so a reassignment of the attr in
                    # between reads the newer value.
                    for used in derived:
                        load = self._class_attr_read(node.name, used, types[used], span)
                        body.append(_assign(used, load, span))
                        tset(self.locals, used, types[used])
                    value = self._expr(value_node, want)
                    if want is not None:
                        self._expect(stmt, tacc(value, "type"), want, attr)
                    if not storable_slot_type(tacc(value, "type")):
                        self.fail(stmt, "PS1204", f"{type(stmt).__name__} in a class body is not lowered")
                    hook = self._set_name_call(node.name, attr, tacc(value, "type"), span)
                except Fence as exc:
                    fences.append(exc)
                    self.caught.append(exc)
                    continue
                key = attr_slot_key(node.name, attr)
                body.extend(self.prelude)
                self.prelude = []
                body.append(self._class_attr_store(key, value, span))
                if hook is not None:
                    body.append(hook)
                tset(types, attr, tacc(value, "type"))
                info = self.classes.get(node.name)
                if info is not None:
                    tset(info.setdefault("runtime_attr_types", {}), attr, tacc(value, "type"))
            # The initializer's own locals are the value's temps: the scope
            # the values lowered in.
            scope = dict(self.locals)
        finally:
            self.function = saved_function
            self.locals = saved_locals
            self.prelude = saved_prelude
            self.temp_n = saved_temp_n
            self.fn_globals = saved_globals
            self.captures = saved_captures
            self.fn_nonlocals = saved_nonlocals
            self.opt_unwrap = saved_opt_unwrap
        if self.caught:
            return None
        return {
            "name": ir_name,
            "params": [],
            "returnType": {"kind": "none"},
            "locals": [{"name": local, "type": typ} for local, typ in scope.items()],
            "body": body,
            "span": span_of(node, self.filename),
        }

    def _set_name_call(
        self, owner: str, attr: str, vtype: dict[str, Any], span: dict[str, Any]
    ) -> dict[str, Any] | None:
        """The `__set_name__` protocol call for one class attribute, or None.

        CPython invokes `value.__set_name__(owner, name)` on every class-body
        value that defines it, at class creation. The class initializer is
        exactly that moment: the value is read back out of its slot (the same
        object the store wrote, so identity holds) and the method is invoked
        with the owner compile-time class id, the same encoding `cls` carries
        everywhere (divergence 119). Only a method the value's own type
        defines fires; the protocol does not apply to scalar containers.
        """
        if tget(vtype, "kind") != "class":
            return None
        vcls = tget(vtype, "name", "")
        info = self.classes.get(vcls)
        if info is None:
            return None
        sig = tget(tget(info, "methods", {}), "__set_name__")
        if sig is None:
            return None
        from pyscriptc.lower import _text_ir
        from pyscriptc.lower._classes import _const_int_node, _function_call

        params = sig[0] if isinstance(sig, (list, tuple)) else []
        owner_param = params[1] if len(params) > 1 else None
        owner_kind = _type_kind(tget(owner_param, "type", {})) if isinstance(owner_param, dict) else ""
        cls_id = _const_int_node(self._class_ids.of(owner), span)
        if owner_kind == "dynval":
            # An object-typed owner receives the class id boxed into the
            # dynamic cell, the same encoding every int argument takes.
            cls_id = self._abi_call("builtins", "dyn_box", [cls_id], {"kind": "dynval"}, "ps_dyn_new_int", span)
        elif owner_kind != "int":
            # The class id is the only owner spelling pyscriptc has
            # (divergence 119); a method that annotates it otherwise has no
            # honest argument, so the attribute keeps its PS1204 fence.
            # Skipping the hook silently would bind the attribute without
            # the protocol the class body promises, a wrong-answer shape.
            self.fail(
                {"lineno": tget(span, "line", 0), "col_offset": tget(span, "col", 0)},
                "PS1204",
                f"__set_name__ on {vcls} annotates owner as {owner_kind};"
                " the only owner spelling is the class id (int or object)",
            )
            return None
        reread = self._class_attr_read(owner, attr, vtype, span)
        method_owner = tget(tget(info, "method_owner", {}), "__set_name__", vcls)
        call = _function_call(
            f"cls.{method_owner}.__set_name__",
            [reread, cls_id, _text_ir(attr, "str", span)],
            sig[1],
            span,
        )
        return {"kind": "expr", "expr": call, "span": span}

    def _descriptor_method(self, attr_type: dict[str, Any], dunder: str) -> tuple[str, str, Any] | None:
        """The (value class, method owner, signature) of the `__get__`/`__set__`
        the attribute object's own type defines, or None.

        The protocol is the class's own: a scalar container or a class
        without the dunder is not a descriptor, and the attribute keeps its
        plain slot read. A method inherited by the value's class counts —
        CPython looks the hook up on type(value) the same way.
        """
        if tget(attr_type, "kind") != "class":
            return None
        vcls = tget(attr_type, "name", "")
        info = self.classes.get(vcls)
        if info is None:
            return None
        sig = tget(info, "methods", {}).get(dunder)
        if sig is None:
            return None
        return vcls, tget(info, "method_owner", {}).get(dunder, vcls), sig

    def _descriptor_owner_arg(
        self, vcls: str, dunder: str, sig: Any, owner_class: str, span: dict[str, Any], report: ast.AST
    ) -> dict[str, Any]:
        """The objtype argument of a descriptor protocol call.

        The spelling is the `__set_name__` owner's (divergence 119): the
        compile-time class id, raw for an int annotation and boxed into the
        dynamic cell for an object one. Any other annotation has no honest
        argument, so the access fences rather than skipping the protocol
        the class body promises.
        """
        from pyscriptc.lower._classes import _const_int_node

        params = sig[0] if isinstance(sig, (list, tuple)) else []
        type_param = params[2] if len(params) > 2 else None
        type_kind = _type_kind(tget(type_param, "type", {})) if isinstance(type_param, dict) else ""
        cls_id = _const_int_node(self._class_ids.of(owner_class), span)
        if type_kind == "dynval":
            return self._abi_call("builtins", "dyn_box", [cls_id], {"kind": "dynval"}, "ps_dyn_new_int", span)
        if type_kind != "int":
            self.fail(
                report,
                "PS1204",
                f"{dunder} on {vcls} annotates objtype as {type_kind};"
                " the only owner spelling is the class id (int or object)",
            )
        return cls_id

    def _descriptor_obj_check(self, vcls: str, dunder: str, sig: Any, owner_class: str, report: ast.AST) -> None:
        """Fence unless the obj parameter accepts the accessing instance.

        The instance passes as itself, so the parameter must type as the
        owner class or one of its ancestors — the exact-owner spelling the
        closed world can check. An object annotation cannot receive a class
        instance today (PS2002), so it fences here with the honest shape.
        """
        params = sig[0] if isinstance(sig, (list, tuple)) else []
        obj_param = params[1] if len(params) > 1 else None
        ptype = tget(obj_param, "type", {}) if isinstance(obj_param, dict) else {}
        optional = bool(tget(ptype, "optional"))
        base = tget(ptype, "elem", {}) if optional else ptype
        if _type_kind(base) != "class":
            self.fail(
                report,
                "PS1204",
                f"{dunder} on {vcls} annotates obj as {_type_kind(ptype) or 'untyped'};"
                f" the instance passes as itself, so annotate it {owner_class} or {owner_class} | None",
            )
        pname = tget(base, "name", "")
        if pname == owner_class:
            return
        info = self.classes.get(owner_class) or {}
        if pname in (tget(info, "mro") or []):
            return
        self.fail(
            report,
            "PS1204",
            f"{dunder} on {vcls} annotates obj as {pname}; the instance is {owner_class}",
        )

    def _descriptor_obj_arg(self, obj: dict[str, Any], sig: Any, span: dict[str, Any]) -> dict[str, Any]:
        """The instance as the protocol method's obj parameter types it.

        An exact-owner parameter takes the instance as itself; an
        `Owner | None` one takes it boxed into the tagged optional, the
        spelling the class-level read's empty cell shares.
        """
        params = sig[0] if isinstance(sig, (list, tuple)) else []
        obj_param = params[1] if len(params) > 1 else None
        ptype = tget(obj_param, "type", {}) if isinstance(obj_param, dict) else {}
        if tget(ptype, "optional") and not tget(tacc(obj, "type"), "optional"):
            return self._opt_box(obj, ptype, span)
        return obj

    def _descriptor_null_obj(self, sig: Any, span: dict[str, Any]) -> dict[str, Any] | None:
        """The empty tagged optional of the obj parameter, when it types as
        `Owner | None` — the class-level read's instance spelling. None when
        the parameter does not accept None."""
        params = sig[0] if isinstance(sig, (list, tuple)) else []
        obj_param = params[1] if len(params) > 1 else None
        ptype = tget(obj_param, "type", {}) if isinstance(obj_param, dict) else {}
        if not tget(ptype, "optional"):
            return None
        return self._opt_box(None, ptype, span)

    def _descriptor_read(
        self,
        owner: str,
        attr: str,
        attr_type: dict[str, Any],
        obj: dict[str, Any],
        owner_class: str,
        span: dict[str, Any],
        report: ast.AST,
    ) -> dict[str, Any] | None:
        """The `__get__` dispatch of an instance read, or None when the
        attribute object is not a descriptor.

        CPython answers `obj.x` with `type(obj).x.__get__(obj, type(obj))`
        when the class attribute defines the hook. The compiled spelling is
        the static call it always is: the object is the one object the slot
        holds (identity intact), the instance passes as itself, and the
        owner spelling is the compile-time class id of the instance's own
        class — subclass reads pass the subclass id, the way CPython passes
        type(obj) rather than the definer.
        """
        found = self._descriptor_method(attr_type, "__get__")
        if found is None:
            return None
        from pyscriptc.lower._classes import _function_call

        vcls, method_owner, sig = found
        self._descriptor_obj_check(vcls, "__get__", sig, owner_class, report)
        cls_arg = self._descriptor_owner_arg(vcls, "__get__", sig, owner_class, span, report)
        reread = self._class_attr_read(owner, attr, attr_type, span)
        obj_arg = self._descriptor_obj_arg(obj, sig, span)
        return _function_call(f"cls.{method_owner}.__get__", [reread, obj_arg, cls_arg], sig[1], span)

    def _descriptor_write(
        self,
        owner: str,
        attr: str,
        attr_type: dict[str, Any],
        obj: dict[str, Any],
        value_node: ast.expr,
        owner_class: str,
        span: dict[str, Any],
        report: ast.AST,
    ) -> dict[str, Any] | None:
        """The `__set__` dispatch of an instance write, or None when the
        attribute object does not define the hook.

        `obj.x = v` answers `type(obj).x.__set__(obj, v)` in CPython. The
        write's type is the method's own value parameter, checked at the
        call site exactly like a property setter's.
        """
        found = self._descriptor_method(attr_type, "__set__")
        if found is None:
            return None
        from pyscriptc.lower._classes import _function_call

        vcls, method_owner, sig = found
        self._descriptor_obj_check(vcls, "__set__", sig, owner_class, report)
        params = sig[0] if isinstance(sig, (list, tuple)) else []
        if len(params) != 3:
            self.fail(report, "PS1204", f"__set__ on {vcls} takes (obj, value)")
        want = tacc(params[2], "type")
        value = self._expr(value_node, want)
        self._expect(report, tacc(value, "type"), want, attr)
        reread = self._class_attr_read(owner, attr, attr_type, span)
        obj_arg = self._descriptor_obj_arg(obj, sig, span)
        call = _function_call(f"cls.{method_owner}.__set__", [reread, obj_arg, value], sig[1], span)
        return {"kind": "expr", "expr": call, "span": span}

    def _class_attr_store(self, key: str, value: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The statement that stores a class attribute into its slot."""
        from pyscriptc.lower import _text_ir

        set_call = self._abi_call(
            "builtins",
            "global_set",
            [_text_ir(key, "str", span), value],
            {"kind": "none"},
            slot_symbol(tacc(value, "type")),
            span,
        )
        return {"kind": "expr", "expr": set_call, "span": span}

    def _class_attr_init_call(self, name: str, span: dict[str, Any]) -> dict[str, Any]:
        """The call that runs a class's attribute initializer at module init.

        The call rides the module's global initializer list, so it runs
        before the program's entry and before any read of the attribute.
        """
        from pyscriptc.lower._classes import _function_call

        return _function_call(name, [], {"kind": "none"}, span)

    def _class_attr_read(self, owner: str, attr: str, typ: dict[str, Any], span: dict[str, Any]) -> dict[str, Any]:
        """The read of a class attribute through its runtime slot.

        The key is the *defining* class's: a subclass inherits the
        attribute, and the slot holds one value under the name of the
        class whose body bound it.
        """
        from pyscriptc.lower import _text_ir

        key = _text_ir(attr_slot_key(owner, attr), "str", span)
        return self._abi_call(
            "builtins",
            "global_get",
            [key],
            typ,
            get_symbol(typ),
            span,
        )

    def _class_runtime_attr(self, class_name: str, attr: str) -> tuple[str, dict[str, Any]] | None:
        """The (definer, type) of a class's runtime attribute `attr`, or None.

        The lookup follows the MRO the class dictionary does: the nearest
        ancestor that defines the attribute wins, and the definer's name is
        the slot key's class part. A method defined on the class itself
        keeps precedence over an attribute of the same name, the class
        dictionary's own-name rule.
        """
        info = self.classes.get(class_name)
        if info is None:
            return None
        if tget(info, "method_owner", {}).get(attr) == class_name:
            return None
        mro = tget(info, "mro") or [class_name]
        for ancestor in mro:
            ancestor_info = self.classes.get(ancestor)
            if ancestor_info is None:
                continue
            found = (tget(ancestor_info, "runtime_attr_types") or {}).get(attr)
            if found is not None:
                return ancestor, found
        return None
