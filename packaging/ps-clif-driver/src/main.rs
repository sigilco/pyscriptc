//! ps-clif-driver: reads CLIF text, writes an object file.
//!
//! The pyscriptc dev-tier backend emits CLIF text (SSA-native, straight off
//! the MIR) and this shim compiles it to a `.o` for the system linker — the
//! piece cranelift does not ship as a binary. Usage:
//!
//!     ps-clif-driver <input.clif> -o <output.o> [--triple <triple>]
//!
//! The triple defaults to the host. Functions must carry their signatures in
//! the CLIF text; the driver validates before compiling.
//!
//! Cross-references: cranelift's text parser reads `%name` references as
//! test-case names, which the object backend cannot relocate. The driver
//! rewrites every `%name` reference — call targets both inside and outside
//! the file — into the module's user-external-name space (`u0:N`, the
//! module-level function index) after declaring every name: definitions in
//! file order as Export, the rest as Import. The emitter does not need to
//! know the numbering; it writes `%name` everywhere.

use anyhow::{Context, Result};
use cranelift_codegen::ir::{ExternalName, UserExternalName};
use cranelift_codegen::isa;
use cranelift_codegen::settings;
use cranelift_codegen::settings::Configurable;
use cranelift_module::{FuncId, Module};
use cranelift_object::{ObjectBuilder, ObjectModule};
use cranelift_reader::parse_functions;
use std::collections::HashMap;
use std::fs;
use std::path::PathBuf;

fn extern_refs(func: &cranelift_codegen::ir::Function) -> Vec<String> {
    // The `%name` references of one parsed function, in FuncRef order.
    let mut out = Vec::new();
    for (_, data) in func.dfg.ext_funcs.iter() {
        if let ExternalName::TestCase(tc) = &data.name {
            let raw = tc.to_string();
            out.push(raw.strip_prefix('%').unwrap_or(&raw).to_string());
        }
    }
    out
}

fn main() -> Result<()> {
    let args: Vec<String> = std::env::args().collect();
    let mut input: Option<PathBuf> = None;
    let mut output: Option<PathBuf> = None;
    let mut triple: Option<String> = None;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "-o" => {
                i += 1;
                output = Some(PathBuf::from(&args[i]));
            }
            "--triple" => {
                i += 1;
                triple = Some(args[i].clone());
            }
            other if input.is_none() && !other.starts_with('-') => {
                input = Some(PathBuf::from(other));
            }
            other => anyhow::bail!("unknown argument: {other}"),
        }
        i += 1;
    }
    let input = input.context("usage: ps-clif-driver <input.clif> -o <output.o> [--triple T]")?;
    let output = output.context("missing -o <output.o>")?;

    let text = fs::read_to_string(&input).with_context(|| format!("reading {}", input.display()))?;

    let triple = match triple {
        Some(t) => t.parse().context("parsing --triple")?,
        None => target_lexicon::Triple::host(),
    };
    let mut flag_builder = settings::builder();
    flag_builder.set("opt_level", "none")?;
    let flags = settings::Flags::new(flag_builder);
    let isa_builder = isa::lookup(triple.clone()).context("no cranelift target for triple")?;
    let isa = isa_builder.finish(flags)?;

    let mut module = ObjectModule::new(
        ObjectBuilder::new(isa, "psclif", cranelift_module::default_libcall_names())
            .context("object builder")?,
    );

    let functions = parse_functions(&text).context("parsing CLIF")?;

    // Pass 1: declare every definition in file order, so the module index
    // space is stable before any reference is rewritten.
    let mut ids: HashMap<String, FuncId> = HashMap::new();
    let mut order: Vec<String> = Vec::new();
    for func in &functions {
        let raw = func.name.to_string();
        let name = raw.strip_prefix('%').unwrap_or(&raw).to_string();
        let id = module
            .declare_function(&name, cranelift_module::Linkage::Export, &func.signature)
            .with_context(|| format!("declaring {name}"))?;
        ids.insert(name.clone(), id);
        order.push(name);
    }

    // Pass 2: declare the referenced-but-undefined names as imports, in
    // first-appearance order across the file's functions.
    for func in &functions {
        for name in extern_refs(func) {
            if ids.contains_key(&name) {
                continue;
            }
            // The import's signature: the one the first referencing
            // declaration carries. Every reference to one runtime symbol
            // shares one signature in the emitter's output, so first wins.
            for (_, data) in func.dfg.ext_funcs.iter() {
                if let ExternalName::TestCase(tc) = &data.name {
                    let raw = tc.to_string();
                    if raw.strip_prefix('%').unwrap_or(&raw) == name {
                        let sig = &func.dfg.signatures[data.signature];
                        let id = module
                            .declare_function(&name, cranelift_module::Linkage::Import, sig)
                            .with_context(|| format!("declaring import {name}"))?;
                        ids.insert(name.clone(), id);
                        break;
                    }
                }
            }
        }
    }

    // Pass 3: rewrite every test-case reference into the module's user
    // external-name space and define.
    for func in functions {
        let raw = func.name.to_string();
        let name = raw.strip_prefix('%').unwrap_or(&raw).to_string();
        let mut ctx = cranelift_codegen::Context::for_function(func);
        let keys: Vec<_> = ctx.func.dfg.ext_funcs.iter().map(|(k, _)| k).collect();
        for key in keys {
            let target = {
                let data = &ctx.func.dfg.ext_funcs[key];
                match &data.name {
                    ExternalName::TestCase(tc) => {
                        let raw = tc.to_string();
                        let plain = raw.strip_prefix('%').unwrap_or(&raw).to_string();
                        Some(plain)
                    }
                    _ => None,
                }
            };
            if let Some(plain) = target {
                let id = *ids
                    .get(&plain)
                    .with_context(|| format!("undeclared reference %{plain}"))?;
                let uref = ctx.func.declare_imported_user_function(UserExternalName {
                    namespace: 0,
                    index: id.as_u32(),
                });
                ctx.func.dfg.ext_funcs[key].name = ExternalName::user(uref);
                ctx.func.dfg.ext_funcs[key].colocated = true;
            }
        }
        let id = ids[&name];
        module
            .define_function(id, &mut ctx)
            .with_context(|| format!("compiling {name}: {}", ctx.func))?;
    }

    let product = module.finish();
    let bytes = product.emit().context("emitting object")?;
    fs::write(&output, bytes).with_context(|| format!("writing {}", output.display()))?;
    Ok(())
}
