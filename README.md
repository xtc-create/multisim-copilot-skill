# Multisim Copilot (Claude skill)

A Claude skill that turns a **schematic picture, a description or a homework exercise** into a real NI Multisim
file (`.ms14`) you can open and run.

No setup: upload one zip to Claude and you're done. A parts database with 20,000+ real transistors, diodes and
op-amps (with their SPICE models) is already inside.

<p align="center"><img src="docs/ce_amp.png" width="45%"> <img src="docs/rc_lowpass.png" width="45%"></p>

> **Early version (0.1).** Basic circuits work: parts, values, wires, ground, named nets and ready analyses
> (AC sweep, transient, DC operating point). Instruments (multimeter, scope, Bode plotter) aren't in yet.
> Always open the file in Multisim and check it.

## Install
**claude.ai:** download [`multisim-copilot.zip`](multisim-copilot.zip) → Settings → Capabilities → Skills →
upload it. That's it.

**Claude Code:** copy the `multisim-copilot/` folder into `~/.claude/skills/` (or your project's
`.claude/skills/`).

## Try it
Start a new chat and say something like:
- *"Build this circuit in Multisim"* + a photo of the schematic from your book
- *"Make an LED circuit for 9 V with the right resistor"*
- *"Common-emitter amplifier with a BC547B, 12 V supply, find I_C and V_CE and build it"*
- *"RC low-pass with a 100 Hz cut-off, with the Bode plot ready"*: you get the file with an AC sweep inside,
  so in Multisim you just press Run (F5)
- *"BC547B amplifier, show me the DC bias point and the output signal"*: operating point + transient in one file

Claude picks the parts, writes the circuit, checks a preview image of it and gives you the `.ms14` file.

## European or American parts
If you don't name a part, Claude uses European ones (BC547B, BC557B, BD139, 1N4148). Say "American parts" and you
get 2N3904, 2N3906, TIP31C, 1N4001 instead. Parts you name are always used exactly as named.

## How it works (short version)
A `.ms14` is compressed XML. The skill has its own code that reads and writes that format (in
`multisim-copilot/multisim_copilot/`). Each part is copied from a template Multisim itself saved, gets your
values and the real model from the parts database, and wires are drawn pin to pin, leaving each pin outward and
staying off other parts. Claude also gets a hidden preview image and a report of all pins and nets, so it can fix
its own layout before giving you the file. You only get the `.ms14`.

You can use the engine without Claude too:
```bash
cd multisim-copilot
python3 -m multisim_copilot build examples/rc_lowpass.json rc.ms14     # makes rc.ms14 + prints a report
```
The JSON format is explained in [`multisim-copilot/SKILL.md`](multisim-copilot/SKILL.md).

## Want it to use your own Multisim?
[multisim-copilot](https://github.com/xtc-create/multisim-copilot) is the same engine as an MCP server. It reads
the parts from *your* Multisim install (all 57,000+ parts) and works with Claude desktop, ChatGPT desktop, Cursor
and VS Code.

## What's next
- [x] Analyses saved in the file: AC sweep (Bode plot), transient, DC operating point
- [ ] Instruments (multimeter, scope, Bode plotter, function generator)
- [ ] European (IEC) symbols
- [ ] Automatic layout
- [ ] ngspice check before saving

## License
Code: MIT. The part templates and the parts database come from NI Multisim. NI Multisim is a trademark of
National Instruments / Emerson, and this project isn't made by or connected to NI.
