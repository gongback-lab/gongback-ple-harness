# Mechanical engineering knowledge pack

Covers MEP routing and clash-free coordination, HVAC and cooling-water
systems, pumping and friction head, heat rejection and life-cycle cost,
cooling-water flush / water treatment plans, device and equipment takeoff,
and mechanical review memos. Reference codes and handbooks: ASHRAE
Fundamentals/90.1/62.1, SMACNA, ASME B31, ASHRAE Handbook (HVAC Systems and
Equipment), Hydraulic Institute.

## Fluid mechanics and pumping

- Continuity: Q = A V; mass balance Σ Q_in = Σ Q_out. Convert: 1 m³/s =
  15,850 gpm; 1 gpm = 0.06309 L/s = 6.309e-5 m³/s; 1 ft³/s = 448.8 gpm.
- Velocity guidelines (design): chilled/cooling water 4-8 ft/s (1.2-2.4 m/s),
  suction 3-5 ft/s (0.9-1.5 m/s), domestic water 4-8 ft/s, steam > 4,000
  ft/min. Check against the task's stated limits.
- Reynolds number Re = ρ V D / μ = V D / ν; laminar < 2,300, turbulent > 4,000.
- Darcy-Weisbach: h_f = f (L/D) V²/(2g); Colebrook / Swamee-Jain for f:
  f = 0.25 / [log10(ε/(3.7D) + 5.74/Re^0.9)]². Or Hazen-Williams (water):
  h_f = 4.52 L Q^1.852 / (C^1.852 d^4.8704) (SI, h in m, L in m, Q m³/s,
  d m); C = 100-150 (new steel 130-140, copper 140-150, PVC 150).
- Minor losses: h_m = K V²/(2g); K from fittings (elbow 0.3-0.9, tee 0.3-1.5,
  check valve 2.0-2.5, gate valve 0.15, sudden expansion
  (1 - A1/A2)²). Valve C_v: Q(gpm) = C_v sqrt(ΔP(psi) / SG).
- Pump head H = static head + friction + velocity head + equipment losses.
  Hydraulic power P_h = ρ g Q H (W) = Q(gpm) × H(ft) × SG / 3960 (hp).
  Shaft/brake horsepower = P_h / η_pump; motor input = P_shaft / η_motor.
- Affinity laws: Q ∝ N, H ∝ N², P ∝ N³; with impeller diameter trimmed:
  Q ∝ D, H ∝ D², P ∝ D³. Pump curve intersection: operating point where
  pump curve = system curve H_sys = H_static + K Q².
- NPSH: NPSH_a = (P_atm - P_v)/ρg + z_surface - z_pump - h_f,suction
  (subtract for suction lift; add when flooded). NPSH_a >= NPSH_r + margin
  (typically 1-3 ft or as stated) to avoid cavitation. P_v of water: 0.43 psia
  at 70 °F, 0.95 psia at 100 °F, 2.34 psi at 140 °F, 5.99 psi at 180 °F.
- Water hammer quick check: wave speed a ~ 3,000-4,500 ft/s; ΔP = ρ a ΔV/(g_c)
  (pressure surge); mention surge protection if task asks.

## Cooling water, heat rejection, thermal

- Heat load: Q = m_dot c_p ΔT; water c_p = 4.186 kJ/kg·K (1 Btu/lb·°F),
  ρ = 998 kg/m³ (62.3 lb/ft³ at 60 °F). Q(kW) = m_dot(kg/s) × 4.186 × ΔT(K);
  Q(tons) = gpm × ΔT(°F) / 24 (chilled water); Q(Btu/hr) = gpm × ΔT(°F) ×
  500. 1 ton refrigeration = 3.517 kW = 12,000 Btu/hr.
- Cooling tower approach = leaving water temp - entering wet-bulb; range =
  entering water - leaving water. Heat rejection = tower capacity × flow ×
  range. Evaporation loss ≈ 0.00085 × range °F × flow gpm (≈ 0.8-1% per
  10 °F of range); drift ~ 0.02% or stated; blowdown = evaporation / (cycles -
  1); make-up = evaporation + drift + blowdown. Cycles of concentration from
  chloride/SiO₂ limits (often 3-6).
- Heat rejection life-cycle cost: initial capital + energy over lifetime
  (discounted); NPV = Σ_t Cash_t / (1 + r)^t; include pump/fan energy
  (P = Q ΔP / η, fan law P ∝ rpm³), water use cost (make-up water + sewer),
  maintenance and replacement (escalation rates if given). Choose the
  option with the lowest life-cycle cost and show the crossover/average.
  Present annual cost and present worth in a table.
- Chiller efficiency: kW/ton = (kW input) / tons; COP = 3.517 / (kW/ton);
  part-load via IPLV/NPLV (formula 0.01A + 0.42B + 0.45C + 0.12D if the task
  quotes it). Data center cooling: sensible heat ratio, set points, ASHRAE
  TC 9.9 allowable envelopes if the task mentions them.
- Air side: sensible heat Q = 1.08 × cfm × ΔT (Btu/hr, °F) or
  Q = 1.21 × L/s × ΔT (W); latent Q = 4,500 × cfm × ΔW(grain/lb); duct
  velocity 1,000-2,000 fpm; friction rate 0.08-0.15 in wg/100 ft; equal
  friction duct sizing using the provided charts or the Darcy equation with
  equivalent diameter.

## Cooling-water flush plan and water treatment

- Flush procedure: segmentation by risers/loops, isolation valves, flushing
  velocity >= design velocity (often 3-5 ft/s) or as stated, side-stream
  filtration, chemical cleaning (alkaline, biocide, dispersant), neutralizing,
  passivation; acceptance criteria: turbidity/NTU, iron, pH, conductivity,
  total suspended solids, clearance; duration and water volume estimates;
  discharge permit/neutralization requirements; sampling and sign-off sheet.
- Fill water volume: Σ pipe internal volume (π D²/4 × L) + equipment volumes;
  flush volume = multiple of system volume (e.g., 3× or per spec) if given.
- Water quality limits from the task: pH 7-9, conductivity, chloride, iron,
  silica, LSI (Langelier Saturation Index) — compute LSI if water chemistry
  given, else just use the task's limits.

## MEP routing and clash-free coordination

- Model the data hall in 3D: racks, overhead busway/fiber tray, chilled
  water supply/return pipes, supply/return air, electrical conduit, fire
  sprinkler line. Required clearances: electrical panels 36 in working
  clearance (NEC 110.26), pipe insulation thickness, ceiling grid, door
  swing. Follow the task's stated clearance matrix.
- Coordinate in the exact coordinate system and grid given (structural grid
  axes, elevation datums). Every route must be continuous from source to
  destination, within the allowed corridors, and satisfy bend radius
  (pipe elbows, cable bend radius 12× diameter etc.).
- Clash detection: check segment-segment / segment-box intersections with
  a small margin (design clearance); report zero clashes between different
  trades unless allowed. Verify constraints programmatically: bounds inside
  the room, min elevation above floor, escape path, rack aisle clearances
  (cold/hot aisle widths given).
- If asked for `output/solution.py`, the script must be self-contained,
  read the provided input files with relative paths from the task's given
  data directory, output the exact solution schema the task defines (keys,
  units, rounding, ordering), and run cleanly with `python3 solution.py`.
  Test it by running it against the sample input provided and validate the
  output against every rule stated in the prompt.
- Reference: Software/IFC coordination — verify model coordinates, units
  (mm vs m), and clash report counts.

## Device and equipment takeoff

- Count devices from the drawings/schedules (duplex receptacles, data
  outlets, cameras, APs, sensors, valves, dampers, VAV boxes, diffusers,
  pumps). Categorize by type/size; derive material quantities: conduit
  lengths from plan scale, cable/wire lengths = horizontal × (1 + slack
  %) × (1 + vertical drops); wire per conduit = 3-4 conductors typical plus
  ground. Add 10% waste only if the task allows.
- Takeoff schedule: tag, description, size/capacity, unit, quantity,
  location/level, remarks; totals per system. Cross-check totals against
  the equipment schedule and the drawings' notes. Present as a spreadsheet
  with formulas (quantity × unit cost = extension; SUM subtotals).

## Review memos and specification checks

- Disciplined memo structure: project/date/reviewer, scope, documents
  reviewed and versions, findings (numbered, with sheet/detail references),
  code basis, recommendation, limitations and missing information.
- Review checks: equipment capacity vs load, code clearances, serviceability,
  controls sequence, redundancy (N+1 if asked), noise/vibration, energy code
  compliance (ASHRAE 90.1 fan power limits, economizer thresholds).
- Fire-resistance validation memo (fire-test simulation vs test): compare
  test assembly (UL/ ASTM E119/UL 263 design, listed hourly rating), model
  geometry, material properties (thermal conductivity, moisture, specific
  heat), boundary conditions and acceptance criteria (average and maximum
  temperature rise, integrity, hose stream). Identify gaps with citations.

## Verification checklist for this discipline

1. Continuity and conservation: flow, heat, mass and pressure balances close
   within rounding tolerance.
2. Units: gpm/L/s, ft/m, psi/kPa, in/ft/mm, Btu/hr/kW/tons, °F/°C differences.
3. Recompute pump operating point, NPSH margin, pump power, and pipe
   friction from the chosen pipe size as a back-check.
4. Check everything against the task's explicit limits (velocities, noise,
   clearances, capacity, code clauses).
5. Confirm every deliverable path, schema, column name, unit and rounding
   your output file demands; run the solution script and view its output.
6. State assumptions (temperatures, density, roughness, C-value) clearly in
   the memo.
