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

use anyhow::{Context, Result};
use cranelift_codegen::isa;
use cranelift_codegen::settings;
use cranelift_codegen::settings::Configurable;
use cranelift_module::Module;
use cranelift_object::{ObjectBuilder, ObjectModule};
use cranelift_reader::parse_functions;
use std::fs;
use std::path::PathBuf;
use std::sync::Arc;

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
    for func in functions {
        let raw = func.name.to_string();
        let name = raw.strip_prefix('%').unwrap_or(&raw).to_string();
        let mut ctx = cranelift_codegen::Context::for_function(func);
        let id = module
            .declare_function(&name, cranelift_module::Linkage::Export, &ctx.func.signature)
            .with_context(|| format!("declaring {name}"))?;
        module
            .define_function(id, &mut ctx)
            .with_context(|| format!("compiling {name}: {}", ctx.func))?;
    }

    let product = module.finish();
    let bytes = product.emit().context("emitting object")?;
    fs::write(&output, bytes).with_context(|| format!("writing {}", output.display()))?;
    Ok(())
}
