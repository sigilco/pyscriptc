// SPDX-License-Identifier: Apache-2.0
#include "llvm/ADT/ArrayRef.h"
#include "llvm/Analysis/RuntimeLibcallInfo.h"
#include "llvm/Analysis/TargetLibraryInfo.h"
#include "llvm/CodeGen/CommandFlags.h"
#include "llvm/CodeGen/MachineModuleInfo.h"
#include "llvm/CodeGen/TargetPassConfig.h"
#include "llvm/IR/IRPrintingPasses.h"
#include "llvm/IR/LLVMContext.h"
#include "llvm/IR/LegacyPassManager.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Verifier.h"
#include "llvm/IRReader/IRReader.h"
#include "llvm/InitializePasses.h"
#include "llvm/MC/TargetRegistry.h"
#include "llvm/Pass.h"
#include "llvm/Support/CommandLine.h"
#include "llvm/Support/FileSystem.h"
#include "llvm/Support/SourceMgr.h"
#include "llvm/Support/TargetSelect.h"
#include "llvm/Support/ToolOutputFile.h"
#include "llvm/Target/TargetLoweringObjectFile.h"
#include "llvm/Target/TargetMachine.h"
#include "llvm/TargetParser/Triple.h"
#include <functional>
#include <memory>
#include <system_error>

using namespace llvm;

namespace llvm {
class PassBuilder;
}

extern "C" int
optMain(int argc, char **argv,
        ArrayRef<std::function<void(PassBuilder &)>> PassBuilderCallbacks);

static int report(Twine message) {
  errs() << "pysc-ir2obj: " << message << '\n';
  return 1;
}

int main(int argc, char **argv) {
  if (argc != 3) {
    errs() << "usage: pysc-ir2obj input.ll output.o\n";
    return 2;
  }

  const char *input = argv[1];
  const char *output = argv[2];
  const char *bitcode = "input.opt.bc";
  const char *opt_argv[] = {"pysc-opt",       "-O2",
                            "-mtriple=wasm32-wasip1", input,
                            "-o",           bitcode};
  if (int rc = optMain(6, const_cast<char **>(opt_argv), {}))
    return rc;

  PassRegistry *registry = PassRegistry::getPassRegistry();
  initializeCodeGen(*registry);
  initializeLoopStrengthReducePass(*registry);
  initializeLowerIntrinsicsPass(*registry);
  initializePostInlineEntryExitInstrumenterPass(*registry);
  initializeUnreachableBlockElimLegacyPassPass(*registry);
  initializeConstantHoistingLegacyPassPass(*registry);
  initializeScalarOpts(*registry);
  initializeVectorization(*registry);
  initializeScalarizeMaskedMemIntrinLegacyPassPass(*registry);
  initializeExpandReductionsPass(*registry);
  initializeHardwareLoopsLegacyPass(*registry);
  initializeTransformUtils(*registry);
  initializeReplaceWithVeclibLegacyPass(*registry);
  initializeScavengerTestPass(*registry);

  LLVMContext context;
  SMDiagnostic diagnostic;
  std::unique_ptr<Module> module = parseIRFile(bitcode, diagnostic, context);
  if (!module) {
    diagnostic.print("pysc-ir2obj", errs());
    return 1;
  }

  Triple triple(Triple::normalize("wasm32-wasip1"));
  module->setTargetTriple(triple);

  std::string error;
  const Target *target = TargetRegistry::lookupTarget("", triple, error);
  if (!target)
    return report(error);

  TargetOptions options = codegen::InitTargetOptionsFromCodeGenFlags(triple);
  std::unique_ptr<TargetMachine> machine(target->createTargetMachine(
      triple, "", "", options, Reloc::PIC_, std::nullopt,
      CodeGenOptLevel::Default));
  if (!machine)
    return report("could not create the wasm target machine");

  std::error_code ec;
  auto out = std::make_unique<ToolOutputFile>(output, ec, sys::fs::OF_None);
  if (ec)
    return report(ec.message());
  machine->Options.ObjectFilenameForDebug = out->outputFilename();
  machine->Options.VerifyArgABICompliance = 0;

  TargetLibraryInfoImpl tlii(module->getTargetTriple(), machine->Options.VecLib);
  if (verifyModule(*module, &errs()))
    return report("optimized module cannot be verified");
  codegen::setFunctionAttributes("", "", *module);

  legacy::PassManager passes;
  passes.add(new TargetLibraryInfoWrapperPass(tlii));
  passes.add(new RuntimeLibraryInfoWrapper(
      module->getTargetTriple(), machine->Options.ExceptionModel,
      machine->Options.FloatABIType, machine->Options.EABIVersion,
      options.MCOptions.ABIName, machine->Options.VecLib));

  raw_pwrite_stream *os = &out->os();
  SmallVector<char, 0> buffer;
  std::unique_ptr<raw_svector_ostream> buffered;
  if (!out->os().supportsSeeking()) {
    buffered = std::make_unique<raw_svector_ostream>(buffer);
    os = buffered.get();
  }

  auto *mmiwp = new MachineModuleInfoWrapperPass(machine.get());
  bool has_mc_errors = false;
  MCContext &mc_context = mmiwp->getMMI().getContext();
  mc_context.setDiagnosticHandler(
      [&](const SMDiagnostic &smd, bool, const SourceMgr &,
          std::vector<const MDNode *> &) {
        errs() << "pysc-ir2obj: error: " << smd.getMessage() << '\n';
        has_mc_errors = true;
      });

  if (machine->addPassesToEmitFile(passes, *os, nullptr,
                                   CodeGenFileType::ObjectFile, false, mmiwp))
    return report("target does not support wasm object emission");

  machine->getObjFileLowering()->Initialize(mmiwp->getMMI().getContext(),
                                            *machine);
  passes.run(*module);
  if (context.getDiagHandlerPtr() && context.getDiagHandlerPtr()->HasErrors)
    return 1;
  if (has_mc_errors)
    return 1;
  if (buffered)
    out->os() << buffer;
  out->keep();
  return 0;
}
