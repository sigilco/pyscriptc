// SPDX-License-Identifier: Apache-2.0
// Single source for the "Set up with your agent" prompt. The landing button
// copies it, and scripts/assemble.mts serves it at /agent.md and appends it
// to the llms exports. Edit the text here only; keep it a plain string with
// no backticks or template placeholders so the assembler can lift it
// verbatim.
export const AGENT_PROMPT = `Get one of my Python scripts shipping as a native binary with pyscriptc.
1. Run: uv tool install pyscriptc, then pyscriptc doctor.
2. Read https://pyscriptc.pages.dev/llms.txt before changing code.
3. Ask me which script. Run pyscriptc assess on it and show what is native, island or blocked.
4. Add type annotations where needed. Do not change behaviour.
5. pyscriptc compile SCRIPT --emit bin -o app, then pyscriptc verify SCRIPT.
6. For a blocked line, run pyscriptc explain CODE. Offer to shrink it with pyscriptc reduce. Ask before opening an issue.`;
