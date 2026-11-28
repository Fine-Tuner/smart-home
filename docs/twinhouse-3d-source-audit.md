# Twin House O5: source audit for a conditional 3D comparison

Audit date: 2026-11-17. This note records evidence from the original Fraunhofer specification, dimensioned drawings, channel list and published measurement workbooks. It does not certify the numerical implementation or report simulation results.

The dataset supports a three-dimensional model of the ground floor and attic, followed by comparison with five indoor concentration measurements. It does **not** supply a measured three-dimensional concentration or velocity field. In particular, bedroom, bathroom, hallway, doorway, stair and Child2 concentrations are unobserved. Calling the resulting comparison whole-house refers to the computational domain, not measurement coverage in every room. The basement exists but is outside the experimental air bodies in Table 12. [S1, pp. 30, 52; S2]

## Primary sources and local copies

| ID | Original source | Local file used |
| --- | --- | --- |
| S1 | Kersken and Strachan, *Twin House Experiment, IEA EBC Annex 71: Modelling Specification*, v1.0, 27 April 2020; [official PDF](https://fordatis.fraunhofer.de/bitstream/fordatis/161.2/2/01_Experimental%20specification%20BESmodVAL_annex71_final_v1_0.pdf) | `data/twinhouse/raw/twinhouse-spec.pdf` |
| S2 | `02_Additional Documents.zip/Geometry/Plans_TwinHouses.pdf`, three dimensioned sheets | `data/twinhouse/raw/Plans_TwinHouses.pdf` |
| S3 | `02_Additional Documents.zip/Geometry/04_RoofStructure Model.pdf` | `.cache/multiroom-research/additional/02_Additional Documents/Geometry/04_RoofStructure Model.pdf` |
| S4 | `02_Additional Documents.zip/Instrumentation/Measurement Channel List.xlsx`, sheet `MainExperiment_Blind` | `data/twinhouse/raw/Measurement Channel List.xlsx` |
| S5 | `04_Data_Extended_Experiment.zip/TracerGas/CONCENTRATION_10Min.xlsx` | `data/twinhouse/raw/CONCENTRATION_10Min.xlsx` |
| S6 | `04_Data_Extended_Experiment.zip/Experiment2 - open/Twin_house_O5_exp2_full1_10min.xlsx` | `data/twinhouse/raw/Twin_house_O5_exp2_full1_10min.xlsx` |
| S7 | `04_Data_Extended_Experiment.zip/Experiment2 - open/Twin_house_O5_exp2_full2_10min.xlsx` | `.cache/multiroom-research/extended/04_Data_Extended_Experiment/Experiment2 - open/Twin_house_O5_exp2_full2_10min.xlsx` |
| S8 | `04_Data_Extended_Experiment.zip/TracerGas/CONCENTRATION_60Min.xlsx` and `TracerEnd/ACRend.xlsx`, `ACRend_60Min.xlsx` | Under `.cache/multiroom-research/extended/04_Data_Extended_Experiment/` |

S2–S8 are published with the [Fraunhofer repository record](https://fordatis.fraunhofer.de/handle/fordatis/161.2), DOI [10.24406/fordatis/76.2](https://doi.org/10.24406/fordatis/76.2), under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Use the authors, dataset DOI and license when redistributing source or adapted data. The repository marks `fordatis.rawdata=false`; “published measurement data” is more accurate than “unprocessed raw sensor logs.” Page numbers below are one-based PDF pages. Spreadsheet rows are one-based Excel rows including headers.

## Injection, timing and measurement conditions

**Confirmed by the specification.** CO2 is injected into Child1; SF6 into the living room. Six sampling locations are shared by the gases: kitchen, living at two altitudes, Child1, dining and the supply duct. `O5_CO2_dosing_flow` is explicitly a boolean injection signal. The specification explicitly says the equivalent SF6 flag is unavailable. Synthetic occupants do not provide an additional CO2 source, because CO2 is reserved for the tracer experiment. [S1, §3.15.4 p. 41; §5.3 p. 52, Fig. 37]

The channel list contains `Gas_Dosing_CO2` and `Gas_Dosing_SF6`, both in kg, described as gas dosing quantities. They are metadata entries, **not evidence that a usable rate/quantity time series is present**. Neither S6 nor S7 contains these channels; S6 provides the boolean only. No confirmed numeric CO2/SF6 release rate, complete injection duration or nozzle geometry was located in the examined publication files. A boolean value of one must not be interpreted as 1 kg/s, 1 L/min or any other source rate. [S4, rows 127–128; S6/S7 headers]

All data are specified in fixed Central European **Winter** Time, UTC+1, including summer dates. The site is at 680 m elevation. The published 10-minute gas workbook contains unique timestamps at 600-second spacing from 2019-03-18 18:10 to 2019-06-19 17:10. The experiment is described as beginning on March 11, so the published file does not cover the full stated tracer campaign. [S1, §3.1 p. 11, §5.3 p. 52; S5]

Instrumentation generally records at 1 second and stores 1-minute means. The publication supplies 10/60-minute series, and the terminal tracer discussion explicitly calls its gas values 10-minute means. The specification does not establish, for the gas export, whether the timestamp labels the start, centre or end of each averaging interval, nor provide individual sampling-line response delays or the sampling sequence. Treating a gas row as an instantaneous field snapshot or comparing it to one instantaneous CFD probe is an observation-model approximation. A simulation result should state its averaging convention. [S1, §3.2.2 p. 13, §5.1 pp. 50–51, §6.3 p. 58; S5/S8]

A direct export-consistency check provides a narrower confirmed relationship: each numeric hourly gas value at `t` equals the mean of the six 10-minute values at `t−50, t−40, …, t` minutes. Across 25,356 numeric channel/timestamp comparisons, maximum absolute difference was 6.82×10⁻¹². Thus the hourly export is right-labelled relative to the 10-minute export. This does not independently establish the original 10-minute bin bounds or instrument response delay. [Calculation from S5/S8]

The gas instrument is an Innova PD 1412 PW. Reported dynamic ranges are SF6 0.006–600 ppm and CO2 0.06–6000 ppm; these ranges are **not measurement uncertainty estimates**. The five gas channels are not listed with calibrated XYZ coordinates or channel-specific uncertainties in S4. The naming `living_010`/`living_110`, together with Fig. 37’s two altitudes and the temperature-channel naming convention, suggests heights of 0.10/1.10 m. That interpretation is plausible but should be labelled a channel-name inference; setting all other gas probes to 1.10 m remains an assumption. [S1, §3.15.6 p. 42, Fig. 37 p. 52; S4/S5]

### A reproducible time-alignment warning

The original files themselves contain the following discrepancy; it does not require a fitted model to observe it:

| Fixed-CET label on 2019-03-29 | Child1 CO2, ppm (S5) | CO2 dosing flag (S6) |
| --- | ---: | ---: |
| 13:00 | 779.8225 | 0 |
| 13:10 | 1620.9467 | 0 |
| 13:20 | 2462.0709 | 0 |
| 13:30 | 3414.7929 | 0 |
| 13:40 | 3619.4674 | 0 |
| 13:50 | 4097.5739 | 0 |
| 14:00 | 3147.7516 | 1 |

Sources: S5 rows 1555–1561 and S6 rows 1556–1562, joined by timestamp rather than row number. A rise under an off flag does not alone prove an ongoing source: redistribution, unresolved initial conditions, timing and instrumentation could contribute. However, a large source-room rise followed by a flagged injection after the peak makes source-free claims based solely on this flag unsafe. The implementation team's daily lag scan found a roughly one-hour change in relative alignment near the end of March. That is **an inference**, not proof of a daylight-saving error or a documented correction. The official specification's version table lists only v1.0, and no primary-source clock correction was found in the inspected record/specification. Do not silently shift either time axis.

S6 starts with two different rows labelled 2019-03-18 18:10. S7 instead starts 18:10, 18:20. Shared temperature values are not always identical at a nominally equal timestamp; for example kitchen temperature at the selected start is 22.6°C in S6 and 22.7°C in S7. Preserve source file identity and join by timestamp; do not infer row correspondence or apply an undocumented repair. [S6 rows 2–3, 2064; S7 rows 2–3, 2063]

## Preselected conditional CO2 comparison

The already-selected first holdout event, **2019-04-02 01:40–02:40 fixed CET**, avoids retroactively choosing a window for good CFD agreement. It begins 30 minutes after the first zero flag at 01:10. The CO2 peak occurs at 01:20, illustrating that even this later period has a response/averaging delay. During the selected window the flag remains zero and all five indoor CO2 series decrease. This supports a **conditional post-injection decay comparison**, not a fully identified release-and-mixing experiment. [S5 rows 2060–2069; S6 rows 2061–2070]

| Quantity | 01:40 | 02:40 |
| --- | ---: | ---: |
| Kitchen CO2, ppm | 851.0651 | 807.5740 |
| Living low CO2, ppm | 1031.0059 | 771.2426 |
| Living high CO2, ppm | 1016.1539 | 761.2426 |
| Child1 CO2, ppm | 1404.7633 | 846.0947 |
| Dining CO2, ppm | 1015.0888 | 831.2722 |
| Supply CO2, ppm | 557.6982 | 551.6864 |

The supply concentration varies during the event; it is a measured boundary condition, not zero and not a universal 400 ppm. Initialising a spatial field from these five room samples is an explicit assumption; assigning measured samples to whole rooms introduces a room-mixing assumption before CFD begins. Do not include the prescribed initial sample in an accuracy metric as an independent prediction. There is no measured initial concentration for the closed sleeping room or Child2. [S5]

The kitchen door and Child1 window are both zero throughout the event. S4 explicitly maps zero to closed and one to open for **these two channels**. The attic channel is one, but its binary mapping is not documented in S4. The User3 phase text explicitly says the trapdoor was opened, and Table 17 agrees; use that phase evidence to specify an open hatch. User3 runs from March 22 10:30 to April 25 10:30. All ordinary internal doors are open except the sleeping door (closed, not sealed) and the scheduled kitchen door. [S4 rows 51, 90; S6; S1, §3.4.1 p. 20, Table 17 pp. 46–47, §4.6 p. 49]

### Ventilation and thermal boundary evidence

| Boundary | Published flow throughout event, m³/h | Supply temperature at 01:40, °C |
| --- | ---: | ---: |
| Living supply | 100 | 11.4 |
| Child1 supply | 50 | 8.3 |
| Child2 supply | 50 except 49 at 02:30 | 7.8 |
| Bathroom exhaust | 46 | — |
| Dining exhaust | 54 | — |
| Child1 exhaust | 51 | — |
| Child2 exhaust | 49 | — |

These are **standard** volumetric flow rates at 20°C and 1013.25 hPa, not necessarily the actual inlet volumetric flow. The prescribed conversion to mass flow is `m_dot = Q_standard × 1.204 kg/m³`. A CFD incompressible volume-flux boundary needs an explicitly chosen local/reference density, rather than silently reusing standard flow as actual flow. S4 lists ±3.5 m³/h uncertainty for these flow channels. The documented disc valves establish measured totals but not CFD diffuser diameter, precise XYZ, exit direction/profile or turbulence conditions. [S1, §3.8 p. 29; S4 rows 191, 196, 198, 200, 202, 206, 213; S6]

Measured 1.10-m room-air temperatures at 01:40 from S6 are: living 21.5, kitchen 22.6, dining 21.7, bath 21.4, sleeping 21.6, corridor 21.7, doorway 21.4, Child1 20.9, Child2 20.9 and stair 20.9°C. Cold supply jets therefore have approximately 10–13°C temperature differences from room air. An isothermal calculation omits substantial measured thermal forcing. A buoyant calculation using measured inlet temperatures is better motivated, but room-air temperatures are **not wall surface temperatures**. [S6 row 2064]

S7 has only two clearly identified indoor surface-temperature channels: `o5_wallW_livingNh_STi` and `o5_wallW_livingSouth_STi`, on the west living-room wall north/south of the window. At 01:40 they are 21.6/21.8°C; their seven-row means over 01:40–02:40 are 21.4857/21.7143°C. No complete per-room floor, wall and ceiling temperature field was found. `o5_roofS_child1_Ste` is **external roof-tile** temperature (−1.6°C at 01:40); `wallW_*_Tint` is the brick/insulation interface, not an indoor boundary. Per-room `*_110_Trad` channels do not determine every enclosing surface. Prescribing each room's air temperature to its walls is a documented thermal-boundary proxy, not measured surface forcing. [S7 row 2063 and rows 2063–2069; S4 rows 141, 218–219, 222–223]

S7 also contains room-air temperatures at 0.10, 1.10 and 1.70 m and 0.10 m below the ceiling, which could later test thermal stratification. At 01:40 Child1 has 20.0/20.9/21.9°C at the first three heights. Using these values to prescribe temperatures and then presenting the same values as independent thermal validation would be circular. [S1, §5.1 p. 51; S7]

### Limited measured velocity check is available

S7 contains `o5_door_airSpeed_10`, `o5_door_airSpeed_110` and `o5_door_airSpeed_170`. S4 locates these in the living–corridor door at 0.10, 1.10 and 1.70 m above the floor, identifies a unidirectional Ahlborn/Schildknecht FVA605TA1 O (ThermoAir6) anemometer and lists an accuracy/uncertainty entry of 0.05 m/s. They are one measurement per minute rather than 1-minute means before publication aggregation. Exact lateral positions and sensor axes were not located. These support a limited three-height doorway airspeed check, not a complete velocity-vector field or resolved signed inter-room flux. [S4 rows 123–125; S1 §5.1 p. 51]

| April 2 fixed CET | 0.10 m, m/s | 1.10 m, m/s | 1.70 m, m/s |
| --- | ---: | ---: | ---: |
| 01:40 | 0.20 | 0.13 | 0.13 |
| 01:50 | 0.19 | 0.12 | 0.13 |
| 02:00 | 0.19 | 0.11 | 0.14 |
| 02:10 | 0.18 | 0.11 | 0.14 |
| 02:20 | 0.19 | 0.12 | 0.14 |
| 02:30 | 0.18 | 0.12 | 0.14 |
| 02:40 | 0.18 | 0.13 | 0.14 |

Source: S7 rows 2063–2069. Seven-row means are 0.18714, 0.12000 and 0.13714 m/s. If a model probe is placed at the door centre, that lateral position is assumed. Comparing speed magnitude or door-normal speed requires declaring the observation interpretation because the measurement-axis orientation is not given.

## Dimensioned geometry and unresolved details

The following coordinate system is a reconstruction convention: origin at the inner northwest ground-floor corner, x east, y south, z up, all metres. Rectangular ranges are derived from the dimension chains in S2, not supplied CAD coordinates. The inner footprint is **9.36 × 9.36 m**; outer dimensions shown are 10.242 × 10.296 m. Ground clear height is 2.60 m. [S2 sheets 1–3]

| Ground room | x range | y range | Labelled floor area, m² |
| --- | --- | --- | ---: |
| Kitchen | 0–2.835 | 0–2.625 | 7.44 |
| Doorway | 2.980–5.205 | 0–2.625 | 5.84 |
| Living | 0–5.205 | 2.895–9.360 | 33.65 |
| Sleeping | 5.475–9.360 | 0–2.880 | 11.19 |
| Hall/corridor | 5.475–7.125 | 3.025–6.335 | 5.46 |
| Bathroom | 7.270–9.360 | 3.025–6.335 | 6.92 |
| Dining | 5.475–9.360 | 6.480–9.360 | 11.19 |

Main ground partitions are 0.270 m; thin partitions are 0.145 m. Attic partitions are 0.210 m. The attic Child2 rectangle is x=5.445–9.360, y=0–9.360 (36.64 m²). The stair is x=2.325–5.235, y=0–4.440 (12.92 m²). Child1 is the L-shaped remainder: x=0–2.115, y=0–4.650 plus x=0–5.235, y=4.650–9.360 (34.50 m²). The attic plan's 2.91 m AFFL marker is a level annotation, not proof of a room height on its own. The section separately labels the interior ridge height 2.91 m. [S2 sheets 2–3]

| Element | Confirmed evidence | Reconstruction issue |
| --- | --- | --- |
| Internal door | Text: width 0.95 m, height 2.00 m, 0.04 m thick; bottom gap about 0.002 m, base slots taped. | Plan opening labels are 0.935 × 1.95 m. Leaf versus clear opening is a plausible distinction, not confirmed. Lateral offsets are mostly schematic. [S1 p. 20; S2] |
| Trapdoor | 1.39 × 0.57 m; 0.04/0.02-m leaves; 0.345-m air layer between leaves, rubber seals. | Position shown at southwest of stair room, but exact offset and stair steps/rails are not fully dimensioned. [S1 p. 20; S2 sheet 2] |
| Floor separation | Section: 2.60-m clear ground room, 0.22-m slab, 0.10-m attic buildup. | These imply about 2.92 m finished-floor separation; attic plan labels 2.91 m AFFL. State chosen rounding/convention. [S2 sheets 2–3] |
| Roof | Pitched north/south, ridge east/west; 30°; section interior ridge 2.91 m. | Full 9.36-m span with those values implies 0.208-m eave/knee height. Supplemental roof detail instead labels 441 mm at the inner eave. [S2 sheet 3; S3] |
| Ventilation and gas probes | Schematics identify which room and approximate location. | No verified numerical XYZ, diffuser opening size/profile or gas-source nozzle geometry. [S1 Figs. 6–7, 18–19, 37] |
| Columns/furnishings | Four ground columns are acknowledged and drawn in Fig. 10. | Omitting them, equipment, radiator/convector bodies, ducts and stair treads is a simplification. [S1 p. 18] |

The roof discrepancy matters to tracer dilution. Integrating `h(y)=0.20800074 + tan(30°) × min(y,9.36−y)` over the reconstructed attic room rectangles gives **130.27 m³**, excluding door openings. Using a 0.441-m knee gives **149.86 m³**, with a 3.143-m ridge. The specification Table 12 gives **151.72 m³**. Thus the three quantities—section ridge, supplemental knee and published attic volume—do not define one unambiguous model under this reconstruction. These are audit calculations, not alternative measured volumes. Retain the chosen geometry and report its volume difference; do not adjust it to improve the concentration fit without an independent rationale.

For reference, S1 Table 12 gives Ground 164.00 m³ (living/corridor/bath/dining/doorway), Kitchen 19.34, Sleeping 29.09 and Attic 151.72, total 364.15 m³. Figure 37 is only schematic and even has different attic area labels from S2; use the dimensioned drawing for geometry and Fig. 37 for instrumentation topology. [S1 p. 30, p. 52; S2]

## Terminal SF6 decay: clearer release protocol, different flow problem

S1 §3.2.2 explicitly describes injections on **June 18 07:00 and June 19 09:20**, observed until June 19 17:00, after the Extended Experiment. Mechanical ventilation was off and its external openings sealed; all doors and the trapdoor were opened, and four mixing fans were installed across both floors. This is the strongest published source-and-decay protocol. However, Table 17's generic sleeping-door row still says closed in the tracer phase, conflicting with the specific “all doors” description. [S1 pp. 13, 46–47, 50]

The source end time/rate/amount, mixing-fan flow rates and exact positions, complete leakage distribution and initial three-dimensional field are not given. The authors explain that high apparent air-change rates immediately after injection reflect redistribution; after filtering those peaks they report about 0.04 h⁻¹. `TracerEnd/ACRend.xlsx` contains derived decay rates, not another concentration measurement. Using that fitted 0.04 h⁻¹ as the model leakage input and then calling a successful decay independent infiltration validation would be circular. [S1 §3.2.2 pp. 13–14; S8]

A post-peak conditional SF6 test remains possible, but it does not remove the unknown fan-driven velocity field or leak placement. It is therefore not automatically a better first 3D flow benchmark than the preselected mechanically ventilated April 2 case.

## Defensible reporting boundary

Report the new result separately from the existing four-zone model as a **conditional 3D CFD concentration comparison**, with the doorway airspeed check if implemented. State the solved momentum/thermal/scalar equations, mesh and conservation checks; measured flow and supply-temperature inputs; assumed diffuser/probe locations and initial field; closed-door leakage treatment; roof-volume discrepancy; source-free and timestamp assumptions; and temporal averaging convention. Do not claim a validated full 3D velocity field, successful injection prediction, or concentrations validated in every room.

With only sparse gas and doorway-air-speed measurements, discrepancies can arise from source timing, initialization, room geometry, unresolved diffusers, thermal boundaries and numerical/model choices. Concentration agreement alone cannot uniquely identify which is responsible. Keep original timestamps and a preselected case; use later independent cases and declared sensitivity studies to assess generalization rather than tuning the first case to its observations.
