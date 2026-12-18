# Electrical engineering knowledge pack

Covers power distribution design, cable sizing and voltage drop, ampacity
adjustment, fault current and protection coordination, solar interconnection
and witness testing, backfeed / energization procedures, and specification
review. Reference codes: NEC (NFPA 70), KEC, IEEE 141 (Red Book), IEEE 242
(Buff Book), NEMA, UL 1741 / IEEE 1547 for inverters.

## Loads and service sizing

- Loads: VA = V × I (single phase), VA = √3 × V_LL × I (three phase),
  W = VA × PF, kVA = kW / PF. Motor horsepower → FLA from NEC Table 430.250
  (or 430.248 single phase).
- Continuous load: branch circuit and feeder conductors sized at 125% of
  continuous load (NEC 210.19 / 215.2); overcurrent device 125% unless listed
  for 100% (NEC 210.20). Non-continuous at 100%.
- Service / feeder sizing: sum of loads × demand factors from NEC Article
  220 (Table 220.42 lighting demand, 220.56 kitchen equipment, etc.). Optional
  method 220.82/220.87 for dwellings. Use the exact demand factors in the
  task data; do not apply unrequested demand reduction.
- Transformer: kVA rating >= calculated load (with spare capacity if asked);
  full load current = kVA × 1000 / (√3 × V_LL). Inrush and impedance from
  nameplate if given.

## Conductor sizing and ampacity (NEC Chapter 3, Table 310.16)

- Allowable ampacities: copper 75 °C column for equipment 100 A and over
  (110.14(C)); keep the table values the task provides (e.g. 14 AWG 15/20 A,
  12 AWG 20/25 A, 10 AWG 30/35 A, 8 AWG 40/50 A, 6 AWG 55/65 A, 4 AWG 70/85 A,
  3 AWG 85/100 A, 2 AWG 95/115 A, 1 AWG 110/130 A, 1/0 125/150 A,
  2/0 145/175 A, 3/0 165/200 A, 4/0 195/230 A, 250 kcmil 215/255 A,
  300 240/285, 350 260/310, 400 280/335, 500 320/380, 600 355/420,
  750 400/475, 1000 445/545).
- Correction factors: ambient temperature (Table 310.15(B)(1)): 30 °C base;
  36-40 °C 0.88, 41-45 0.82, 46-50 0.75, 51-55 0.67; 26-30 1.00; 21-25 1.04.
  Adjustment for more than 3 current-carrying conductors in a raceway or
  cable (Table 310.15(C)(1)): 4-6 80%, 7-9 70%, 10-20 50%, 21-30 45%,
  31-40 40%, 41+ 35%.
- Adjustment math: apply both factors to the table ampacity; the adjusted
  ampacity must be >= the load current. Starting point for the conductor size.
  (Check whether the 125% continuous load applies to the overcurrent device
  or the conductor; NEC 210.19(A)(1) requires conductor ampacity >= 125% of
  continuous load, and the adjusted ampacity check uses the load.)
- NEC 240.4 overcurrent protection: the next standard size (240.6: 15, 20,
  25, 30, 35, 40, 45, 50, 60, 70, 80, 90, 100, 110, 125, 150, 175, 200,
  225, 250, 300, 350, 400, 450, 500...) is allowed when the conductor
  ampacity falls between sizes (not for multi-outlet receptacles etc.).
- Paralleling conductors: 1/0 AWG and larger only (310.10(G)); divide load
  and ampacity by the number of sets, check combined neutral/ground sizing.
- Neutral: for nonlinear loads (data centers, LED, VFD) count the neutral
  as a current-carrying conductor; size for the harmonic current given.
- EGC: Table 250.122 based on overcurrent device rating (e.g. 60 A → 10 AWG
  Cu, 100 A → 8 AWG, 200 A → 6 AWG, 400 A → 3 AWG, 600 A → 1 AWG).
  Grounding electrode conductor Table 250.66.

## Voltage drop

- Single phase: VD = 2 × I × L × R / 1000 (V, R in Ω per 1000 ft) using the
  conductor's effective R (AC resistance at 75 °C, include reactance X if
  given: Z = R cos φ + X sin φ per phase; for three phase VD = √3 × I × L ×
  (R cos φ + X sin φ) / 1000).
- For three-phase with line-to-line voltage: VD% = √3 I L R / V_LL × 100.
- Limits typically: branch circuit 3%, feeder 2%, total 5% (NEC 210.19
  informational note 4 / 215.2 note 2). Use the task's stated limit.
- Series impedance for parallel sets: divide R and X by the number of sets.
- AC resistance rises with temperature: R_AC at 75 °C from the table; if the
  task gives only R at 20 °C, scale with the temperature coefficient
  (copper α = 0.00393 /°C): R_T = R_20 (1 + α (T - 20)).
- Solve for the minimum circular mil / mm²: A_min = 2 K I L / VD_allow
  (single phase) or √3 K I L / VD_allow (three phase), K = resistivity
  in Ω·cmil/ft (12.9 for copper, 21.2 aluminum). Then round up to the next
  standard size and verify with the actual table values.
- Check voltage drop at both the full-load and starting current for motors
  (starting VD <= 15% at the motor terminals unless stated).

## Short circuit and protection coordination

- Per-unit or MVA method: I_sc (3φ symmetric rms) = V_LL / (√3 × Z_total),
  where Z_total = source impedance + transformer + cable.
- Transformer impedance from nameplate %Z: Z_t (Ω) = %Z/100 × V_LL² / kVA
  (×1000 for kVA→VA); X/R ratio gives R and X.
  Source impedance from utility fault MVA: Z_s = V_LL² / S_sc (Ω), 3φ.
- Cable impedance: R and X per length × (1/n) for parallel runs.
- Fault at a bus: combine series impedances (Z = R + jX); 1φ and line-line
  faults use symmetrical component impedances if the task gives sequences.
- Breaker interrupting rating >= available fault current; check series rating
  only if listed. Selective coordination: time-current curves (TCC); a
  downstream device should clear before the upstream's short-time pickup.
  State the coordination margin (typically 0.1-0.2 s or a 2:1 ratio).
- Ground fault protection for solidly grounded 3φ 4-wire services > 1000 A
  (NEC 230.95), GFP settings and zone selective interlocking if given.
- Arc flash: incident energy requires the IEEE 1584 equations and the task's
  parameters (working distance, clearing time, electrode config). Do not
  invent IEEE 1584 constants; if the task supplies a simplified calculator
  or data table, use that.

## Solar PV and interconnection

- Array: DC power = module rating × count × bifacial/soiling/DC-to-AC
  corrections as stated. Inverter AC rating; DC/AC ratio (ILR); production
  estimate = capacity × capacity factor or specific yield × PVWatts-style
  losses if given.
- NEC Article 690: 125% of I_sc for conductor sizing (690.8), 156% factor to
  continuous output current for the inverter output circuit, OCPD rating
  (690.9). Rapid shutdown (690.12), disconnect requirements, labeling.
- Interconnection (IEEE 1547 / UL 1741): 15% of service rating or 100%...
  use the task's interconnection rule; check the feeder and busbar rating
  with the 120% rule (NEC 705.12(B)(3)(2)): main OCPD + PV OCPD <= 1.2 ×
  busbar rating.
- Voltage rise: ΔV = I_pv × (R + jX) along the secondary/service conductor;
  compare against the utility limit (often 2-3% on the service).
- Review memo structure: application completeness, single-line diagram,
  relaying/protection settings, witness test requirements, applicable code
  editions, conditions of approval, follow-up actions.
- Witness test package: test scope per UL 1741/IEEE 1547, anti-islanding
  trip settings, ride-through categories, commissioning checklist, schedule,
  roles and sign-off sheets.

## Backfeed and energization

- Backfeed plan: identify every source (utility, generator, UPS, PV, UPS
  battery), lockout/tagout boundaries, isolation points, and the step order.
  Check phase rotation, grounding, and the presence of potential transformers
  on the backfed bus.
- Energization reply/letter: acknowledge receipt, state the equipment and
  circuits to be energized, confirm inspection/test records complete, list
  prerequisites and hold points, and the effective date. Be precise with
  identifiers and instrument transformer ratios.

## Specifications and submittals (Division 26 etc.)

- Review the specification sections for conflicts with the drawings:
  list section number, article, conflicting requirement, recommended
  resolution, and responsibility. Check submittal requirements, testing
  (factory/field), warranties, and code edition.
- Equipment schedules: verify the schedule against the one-line diagram,
  tags, ratings, interrupting capacities, and spare capacity.

## Verification checklist for this discipline

1. Every current has a path: load -> OCPD -> conductor -> load; check the
   ampacity chain (adjusted table ampacity >= load, OCPD <= conductor
   protection limits).
2. Voltage drop percentage recomputed from the chosen conductor; under
   the limit.
3. Fault current >= breaker interrupting rating checked at the worst bus;
   coordination margin stated.
4. Units: A, V, VA, W, kVA, kW, kWh, Ω, %; three-phase √3 factor applied
   consistently (never mix line and phase voltages).
5. Solar: DC/AC, 125%/156% factors, 120% busbar rule, voltage rise.
6. Deliverable formats: spesifikasi/schedule/submission zip with exact file
   names and a summary memo that cites the governing code sections.
