---
name: multisim-copilot
description: Builds NI Multisim 14 circuit files (.ms14) that open in Multisim, from a schematic picture, a description or an electronics exercise, with real Multisim parts and SPICE models (European BC547B, BD139, 1N4148 or American 2N3904, 2N2222A, 1N4001), and explains circuits. Use when the user asks to draw, build or generate a Multisim circuit or .ms14 file, sends a schematic to rebuild in Multisim, or gives an electronics exercise to build — in any language.
---

# Multisim Copilot

The engine is the `multisim_copilot` package in this skill folder (`<SKILL_DIR>`). Run it from there:
```bash
cd <SKILL_DIR> && python3 -m multisim_copilot kinds          # part kinds + pin names
cd <SKILL_DIR> && python3 -m multisim_copilot find BC54       # search real part names (semiconductors, op-amps)
cd <SKILL_DIR> && python3 -m multisim_copilot build circuit.json /mnt/user-data/outputs/name.ms14
```
`build` writes the `.ms14` and prints a report (every pin's grid cell, every net) plus the path of a preview
PNG in the temp folder. Look at that PNG yourself; never send it to the user.
The parts database unpacks itself on first use (~10 s).

## Workflow
1. **List the circuit**: parts with values, supply, nets, what the user wants to see. From a picture: every part,
   every connection, where each part sits.
2. **Choose parts.** Kinds: resistor, capacitor, inductor, potentiometer, dc_power, ac_voltage, ac_power,
   pulse_voltage, vcc, ground, bjt_npn, bjt_pnp, nmos, pmos, jfet_n, diode, led, opamp (741), opamp_virtual,
   transformer. A real transistor/diode type goes in `"part"`.
   Parts the user names stay as named. Parts you choose: **European by default**, American if the user asks:

   | Role | European | American |
   |---|---|---|
   | small npn / pnp | BC547B / BC557B | 2N3904 / 2N3906 |
   | npn / pnp 1 A | BC337 / BC327 | 2N2222A / 2N2907A |
   | medium npn / pnp | BD139 / BD140 | TIP31C / TIP32C |
   | n-JFET | BF256A | 2N5484, J201 |
   | small n-MOSFET | BS170 | 2N7000 |
   | op-amp | TL072CP, LM358N | 741 (default) |
   | diode / zener | 1N4148, 1N4007 / BZX55C5V1 | 1N914, 1N4001 / 1N4733A |

   Check a name exists with `find` before using it.
3. **Write circuit.json**:
   ```json
   {"title": "divider",
    "parts": [{"ref": "V1", "kind": "dc_power", "at": [6, 12], "value": 12},
              {"ref": "R1", "kind": "resistor", "at": [16, 6], "rot": 90, "value": "10k"},
              {"ref": "Q1", "kind": "bjt_npn", "at": [24, 12], "part": "BC547B"},
              {"ref": "GND", "kind": "ground", "at": [6, 22]}],
    "wires": [["V1.1", "R1.1"], ["R1.2", "Q1.B"], ["Q1.E", "GND.1", "V1.2"]]}
   ```
   `at` = grid cell (x right, y down; the circuit is centered on the sheet), `rot` 0/90/180/270, `value` "10k" /
   "100n" / 12; sources (ac_voltage, ac_power, pulse_voltage): `value` = volts
   only, plus `freq`, `offset`, `phase` fields (`{"value": "1", "freq": "1k"}`). Never `"1V 1kHz"` in `value`. Pins: sources `1` (+) `2`;
   BJT `C B E`; FET `D G S`; diode/LED `A K`; op-amp `IN+ IN- OUT VS+ VS-`. A wire with 3+ pins chains them.
   Layout like a textbook: input left, output right, supply on top, ground bottom, 4+ cells between parts.
   **Frequency response / Bode plot / AC analysis**: name the input and output nets (`"nets": {"in": "V1.1",
   "out": "C1.1"}`) and add `"analyses": [{"type": "ac", "start": "1", "stop": "1M", "points": 100,
   "scale": "db", "plot": ["V(out)/V(in)"], "title": "..."}]` (sweep dec/oct/lin, scale db/log/lin/oct). Pick
   start/stop about 2 decades around the cut-off or resonance. Needs an AC source. Example:
   `examples/ffu_bode.json`. Tell the user: open the file, press Run (F5), the Grapher shows the Bode plot.
   **Signal over time** (what a scope shows): `{"type": "tran", "plot": ["V(in)", "V(out)"]}`
   (5 periods of the source; `"stop": "20m"` for another length). **DC bias / operating point** (transistor labs, Q-point):
   `{"type": "op", "plot": ["V(base)", "V(coll)-V(emit)", "I(V1)"]}`. Several analyses in one list run
   in order. `I()` works on voltage sources only.
   Net names are written on the wires. If the user wants a clean drawing, add `"show_nets": false` (plots still work).
4. **Build**. A bad value or parts/labels on top of each other stop the build with an error naming the part:
   fix the spec and build again. Then **look at the preview PNG** and read the report (it lists every value
   written). Fix every WARNING line. Wires across part bodies, or nets that differ from
   your list → move parts, change `rot`, build again. Up to 3 rounds.
5. **Deliver**: the `.ms14` (SendUserFile / present it), one line on what it is and what to check in Multisim.

## Explain / exercise
- **Explain a circuit**: say what it is for, the signal path, each part's job, key formulas with the circuit's values.
- **Exercise** ("find I_C and V_CE"): solve by hand step by step (formula → numbers → result with units), build the
  circuit with the given values, tell the user which value to read in Multisim to check.

## Limits (0.1 base)
- Values: resistor, capacitor, inductor, potentiometer, dc_power, vcc, ac and pulse sources (value, freq, offset, phase). Others keep
  their defaults: tell the user to double-click and set them in Multisim.
- Analyses: AC sweep, transient, DC operating point. No instruments yet: tell the user where to put a multimeter / oscilloscope.
- Symbols are ANSI style. The file has not been checked by Multisim: ask the user to report problems.
