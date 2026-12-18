# Civil engineering knowledge pack

Covers geotechnical settlement and bearing, earthwork and compaction, site
grading and drainage, hydrology / spillway checks, quantity takeoff and
engineer's estimates, and site IFC/BIM models. Reference codes: IBC Chapter
18, ASCE 7, AASHTO, NRCS NEH, local stormwater manuals.

## Geotechnical: bearing capacity and settlement

- Soil unit weight: typical γ = 18-20 kN/m³ (115-125 pcf) moist, saturated
  19-21 kN/m³; effective stress σ' = σ - u. Water table lowers the effective
  surcharge: use γ' = γ_sat - γ_w (γ_w = 9.81 kN/m³ = 62.4 pcf).
- Allowable bearing capacity from provided geotechnical report values; if
  deriving: Terzaghi / Vesic general bearing capacity
  q_ult = c N_c s_c + q N_q s_q + 0.5 γ B N_γ s_γ,
  with shape/ depth correction factors and FS typically 3 for settlement
  controlled spread footings (or as specified).
- Ignore any bearing contribution the task says to ignore (e.g. when the
  load is applied before backfill or the soil is clay).
- Elastic settlement under a footing: ΔH = q B (1 - ν²) I_w / E_s, with
  influence factor I_w from L/B ratio and depth. Consolidation settlement of
  a normally consolidated clay layer: S_c = C_c H / (1 + e_0) * log10((σ'_0 +
  Δσ) / σ'_0); over-consolidated: use C_r until the preconsolidation stress
  σ'_p, then C_c.
- Use the vertical stress distribution the task gives (2:1 method
  Δσ = q B L / ((B + z)(L + z)) or Boussinesq chart). Compute incremental
  stress layer by layer at the layer midpoints.
- Check both total and differential settlement against the task's limits,
  and check time rate if consolidation coefficient c_v is given
  (T_v = c_v t / H_dr²; U vs T_v table 50% -> 0.197, 90% -> 0.848).
- Total settlement = elastic + consolidation + secondary if given.
- Aggregate pier / ground improvement: use the task's design equations and
  area replacement ratio a_s = A_pier / A_tributary; stress concentration and
  settlement reduction factors as given.
- Compute total load = structural column load + footing self weight (and soil
  above when relevant) and compare footing size -> contact pressure <= q_allow.
  Check eccentricity e = M/P <= B/6 to avoid uplift.

## Earthwork and compaction

- Soil phase relations: γ = (1 + w) γ_d / (1 + w), dry unit weight
  γ_d = γ_w G_s / (1 + e); w = M_w / M_s. Zero-air-void line:
  γ_d,max(air voids 0) = G_s γ_w / (1 + w G_s).
- Proctor test: dry density vs moisture content; optimum moisture w_opt and
  γ_d,max from the peak. Relative compaction RC = γ_d,target / γ_d,max
  (typically 95% under building slabs, 90-95% under pavements per spec).
- Fill quantity: volume from existing ground surface to finish grade,
  shrink/swell factor: compacted volume = loose volume / (1 + swell), etc.
  Use the survey grid method: V = Σ cell area * average depth (or Prismoidal).
- Lift thickness and equipment passes: check number of lifts = fill depth /
  compacted lift thickness; acceptance criteria from the task.
- Cut/fill balance: total cut = total fill (plus or minus import/haul). Report
  volumes in m³ (bcy = yd³ bank; lcy = loosened; ccy = compacted).

## Site design, grading, drainage, landscape

- Spot elevations: finish grade must meet minimum slope requirements (e.g.
  2% paved drainage, 1% minimum, 5% ADA max cross slope on accessible routes,
  33% max walk slope unless stairs). Check flow paths from every high point
  to a drain or outfall; ponding must not trap water against the building.
- Rational method: Q = C i A, with C the runoff coefficient (e.g. roof 0.90,
  asphalt 0.90, lawn 0.25-0.35, gravel 0.50), i intensity in in/hr (or mm/hr)
  and A in acres (or ha — convert; 1 cfs = 0.02832 m³/s). Tc controls i via
  the provided IDF curve or table.
- Manning's equation: V = (1/n) R^(2/3) S^(1/2) (SI n and R in m), Q = V A.
  n values: concrete pipe 0.013, CMP 0.024, grass channel 0.030-0.035,
  natural stream 0.035-0.05. R = A/P (do not use hydraulic depth for
  irregular sections; compute P wetted perimeter properly).
- Pipe capacity: compare Q full-flow (A = πD²/4, R = D/4) and check velocity
  (0.6-3 m/s typical; 1.2-1.8 m/s desirable), HGL/EGL if profile data given.
- Detention: storage volume from inflow-storage vs outflow via Modified
  Rational or routing; orifice outlet Q = C_d A sqrt(2 g h); weir
  Q = C_w L H^1.5 (C_w ~ 3.0 US / 1.7 SI). Emergency spillway: check that
  the spillway conveys the required flow (Q = C L H^(3/2) or broad-crested
  weir) at the allowed head; freeboard >= the required value.
- Stormwater quality volume: WQv = 0.05 in × impervious area (varies by
  jurisdiction; use the manual the task names).
- Landscape / street trees: follow the task's local standards (tree pit
  size, soil volume, clearances to utilities/sight lines, species list).
  Revise the sheet exactly as instructed (identify the superseded sheet, list
  the affected plan notes, hold the revision cloud and title block data).
- Site IFC model: build a valid IFC4 hierarchy — IFCPROJECT -> IFCSITE ->
  IFCBUILDING -> IFCBUILDINGSTOREY -> IFCSPACE, with IFCSITE placement,
  IfcRectangleProfileDef/ IfcExtrudedAreaSolid for pads, building elements
  with explicit coordinates in one consistent unit (IfcSIUnit METRE) and
  check that areas/volumes/clearances meet the site constraints. Re-open the
  file with IfcOpenShell and confirm geometry and counts.

## Quantity takeoff and estimate check

- Break the estimate into WBS lines (CSI MasterFormat divisions if the task
  uses them, e.g. 26 = Electrical, 31 = Earthwork, 03 = Concrete). Each line
  needs quantity, unit, unit cost, extensions, and totals.
- Quantity rules: apply waste/overlap factors only when stated; count from
  drawings/schedules line by line; use the stated unit conventions (e.g.
  linear feet of conduit, each of devices, cubic yards of concrete).
- Lump-sum vs unit price; add taxes/freight/escalation only if the task
  states them. Contingency and markups (overhead + profit) as given.
- Check arithmetic: Σ(quantity × unit cost) per section, Σ sections = total.
  In spreadsheets keep formulas and recalculate; compare against an
  independent recomputation in Python.
- Engineer's estimate check: compare the contractor bid vs the estimate,
  reconcile scope differences, flag unbalanced bid items and document the
  recommended adjustment with justification.

## Verification checklist for this discipline

1. Units: psf/ksf/kPa, ft/in/m, lbf/kip/kN, lbm/kg, gpm/cfs/m³/s. Convert
   consistently and label results.
2. Mass / volume / flow balance: cut = fill ± haul; runoff in = out; layout
   area sums to the site area.
3. Bearing pressure <= allowable and eccentricity within the middle third;
   drain flow slopes keep water moving away from structures.
4. Recompute settlement layer by layer and verify the influence depth
   (typically to Δσ = 10% of applied stress or Boussinesq rule).
5. Every sheet/file in the deliverable set exists at the demanded path;
   spreadsheet formulas recalc to the stated totals; IFC opens cleanly and
   contains the requested entities.
6. State assumptions (soil parameters, unit weight, runoff C, IDF source)
   explicitly in the memo/report.
