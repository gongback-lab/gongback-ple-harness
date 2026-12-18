# Structural engineering knowledge pack

Covers steel and concrete member design, diaphragms, lateral load paths,
connection checks, shoring / frame-extension methods, roof deck and foundation
interface checks. Reference codes: IBC / ASCE 7, AISC 360, ACI 318, NDS.

## Loads and combinations

- Dead D: self-weight of steel 77 kN/m³ (490 pcf), normal-weight concrete
  24 kN/m³ (150 pcf), superimposed dead from finishes/equipment schedules.
- Live L: use the occupancy values in the task or IBC Table 1607.1. Roof live
  L_r = 20 psf (0.96 kPa) reduced for slope and tributary area (ASCE 7 §26.8).
- Wind W: ASCE 7 Chapter 27/28. Velocity pressure q_z = 0.00256 K_z K_zt K_d
  V² (psf, V in mph) = 0.613 K_z K_zt K_d V² (Pa, V in m/s). Directional
  procedure: p = q G C_p - q_i (G C_pi). Internal pressure on enclosed
  buildings ±0.18 (G C_pi for W only) unless the task specifies.
- Seismic E: E_h = ρ Q_E; for ASD use 0.7E. Base shear V = C_s W, with
  C_s = S_DS / (R/I_e), capped by S_D1 / (T (R/I_e)) and lower bounds.
  Diaphragm shear F_px = (Σ F_i / Σ w_i) w_px (ASCE 7 §12.10.1.1). Ω_0
  amplifies overstrength-sensitive elements (collectors, chords, collectors,
  discontinuous walls).
- LRFD combinations (ASCE 7 §2.3.1): 1.4D; 1.2D+1.6L+0.5(L_r or S or R);
  1.2D+1.6(L_r or S or R)+(L or 0.5W); 1.2D+1.0W+L+0.5(L_r or S or R);
  1.2D+1.0E+L+0.2S; 0.9D+1.0W; 0.9D+1.0E.
- ASD combinations (§2.4.1): D; D+L; D+0.6W; D+0.7E; 0.6D+0.6W; 0.6D+0.7E.
  Always report the controlling combination and its demand.

## Steel (AISC 360-16)

- Yielding F_y (common): A992 W shapes 50 ksi (345 MPa); A36 36 ksi (250 MPa);
  A572 Gr.50 50 ksi; E = 29,000 ksi (200 GPa); G = 11,200 ksi (77 GPa).
- Tension yielding φ_t F_y A_g (φ_t = 0.90, Ω = 1.67); rupture φ_t F_u A_e
  (φ = 0.75, Ω = 2.00). Shear lag U = 1 - x̄/L for connections.
- Compact flexure: M_p = F_y Z_x; φ_b = 0.90 (LRFD), Ω_b = 1.67 (ASD).
  L_p = 1.76 r_y sqrt(E/F_y), L_r from flange properties; check L_b against
  them for LTB; C_b applies to the plateau when moment gradient allows.
- Shear: V_n = 0.6 F_y A_w C_v, φ_v = 1.00 (LRFD) / Ω_v = 1.50 (ASD).
  A_w = d t_w; C_v = 1.0 for h/t_w <= 2.24 sqrt(E/F_y).
- Compression: P_n = F_cr A_g; F_e = π² E / (KL/r)²; F_cr = 0.658^(F_y/F_e)
  F_y for F_y/F_e <= 2.25 else 0.877 F_e; φ_c = 0.90 / Ω_c = 1.67.
- Deflection service limits: floors L/360 live, L/240 total depending on
  attachment; roof L/240 live, L/180 total; check the task's stated limit.
- Bolts: nominal shear per bolt F_nv A_b; bearing/tear-out at plate
  (Rn = 1.2 l_c t F_u <= 2.4 d t F_u); slip-critical if specified. A325 /
  A490 sizes in 1/16 inch increments (e.g. 7/8 in d bolt hole 15/16 in plus
  1/16 in for standard holes).
- Welds: fillet nominal strength 0.60 F_EXX (match electrode: E70 → 70 ksi),
  directional strength increase (1.0 + 0.5 sin^1.5 θ); minimum weld sizes by
  thicker part thickness; check base-metal shear.

## Concrete (ACI 318-19)

- f'_c common: 3000-6000 psi (21-41 MPa); E_c = 57,000 sqrt(f'_c) psi;
  λ = 1.0 normal weight; β_1 = 0.85 for f'_c <= 4000 psi, minus 0.05 per
  1000 psi above, >= 0.65.
- Flexure: a = A_s f_y / (0.85 f'_c b); M_n = A_s f_y (d - a/2); φ = 0.90 for
  tension-controlled (ε_t >= 0.005). Check minimum A_s = max(0.0018 * ...,
  3 sqrt(f'_c)/f_y b_w d) and maximum (tension-controlled limit).
- Shear: V_c = 0.17 λ sqrt(f'_c) b_w d (SI, MPa) or 2 sqrt(f'_c) b_w d (psi);
  stirrups V_s = A_v f_yt d / s; φ = 0.75; spacing limits.
- Columns: tied φ = 0.65, spiral 0.75; P_n from strain compatibility or the
  interaction curve; minimum longitudinal 1% A_g, ties per spacing rules.
- Footing contact pressure = P/A ± M c / I; keep q_max <= q_allow and no
  uplift under the specified load case.

## Diaphragms, chords, collectors (wind & seismic diaphragm shear tasks)

- Unit shear: v = V / b_d, where b_d is the diaphragm depth (plan width
  perpendicular to the load). Flexible diaphragm: V = total story shear
  distributed to tributary walls; rigid diaphragm: proportional to wall
  stiffness.
- Chords resist boundary moment: chord force = M / b_d = w L² / (8 b_d);
  check chord members and their splices/connections for the amplified load.
- Collectors: F_p = (F_i / w_i) * w_tributary, amplified by 1.2 (or Ω_0)
  where required by ASCE 7 §12.10.2; check tension/compression with buckling.
- Wood panels: nominal unit shear from the panel schedule (e.g. 7/16 in
  OSB 24/16, 10d @ 6 in edges → ~ 350 plf ASD, see SDPWS capacity tables);
  adjust for panel thickness, nail size, and boundary nailing. Reduce capacity
  by 0.75 for seismic (ASD) per SDPWS; compare to v_ASD = 0.7 v_LRFD or
  convert consistently.
- Openings: treat as boundary disruption unless the task specifies blocking/
  strapping; check drag struts around openings.
- Steel deck: SDI manuals; unbraced roof deck depth, gage, and fastener
  spacing from the manufacturer's tables; check flexural capacity M_n with
  the section properties provided in the task data. Never use a table value
  that is not provided or derivable.

## Shoring, excavation support and frame extension

- Apparent earth pressure (Peck / Terzaghi): 0.3 γ H for sand, 0.2-0.4 γ H
  for soft to medium clay, use the task's stated diagram. Strut loads from
  tributary pressure areas; vertical spacing must match the reaction diagram.
- Check strut buckling KL/r <= 200 (compression members), wales bending
  between struts, and connection capacities.
- Frame extension over an occupied floor: construction sequence governs.
  Check tower crane/hoisting loads, temporary support, composite deck
  capacity, and if asked for the 4D/constructability method: sequence steps,
  hold points, splice geometry, and temp stability at every stage.
- Shoring design verification: every strut reaction sums to the total
  lateral load; earth pressure diagram covers the full excavation depth;
  check heave / base stability and bottom seepage where soil data is given.

## Units in US structural work

- 1 kip = 1000 lbf = 4.4482 kN; 1 ksi = 6.8948 MPa; 1 psi = 6.8948 kPa;
  1 psf = 0.04788 kPa; 1 ksf = 47.88 kPa; 1 in = 25.4 mm; 1 ft = 0.3048 m.
- W-section names: AISC tables give d in inches, Z_x in in³, I_x in in⁴,
  weight plf. Keep the same system through the whole calculation.

## Verification checklist for this discipline

1. Recompute the controlling load combination and confirm it envelopes the
   others.
2. Check equilibrium of the free body (reactions sum to applied loads and
   moments).
3. Confirm the chosen section has demand <= capacity including φ/Ω, and show
   the utilisation ratio.
4. Check serviceability deflection against the task's limit.
5. Confirm the lateral load path is continuous: roof/wind load -> diaphragm
   -> chords/collectors -> walls/frames -> foundation.
6. Make sure units in the deliverable match the asked format and the
   spreadsheet formulas recalculate to the printed values.
