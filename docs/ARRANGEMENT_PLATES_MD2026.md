# Arrangement plates on MD 2026.1.149 (FV2.1 Mia, T-pose) — measured

`pattern_api.SetArrangement` / `SetArrangementPosition(i, X, Y, Z)` place a pattern on a
plate surface around a body part. The catalog names (`GetArrangementList`) do not tell
you the plate geometry, and several plates are not what their names suggest. These were
measured by placing 60×40 mm probe pieces and exporting the garment OBJ (metres, Y-up
export re-imported Z-up; −y is the avatar's front, +x is the wearer's left).

Apply the position only after a shape re-apply: set `SetArrangementShapeStyle` to the
other style and back, otherwise the new X/Y/Z is stored but not realised.

## Body (all `Body_*` points share one cylinder)

| X | meaning |
|---|---------|
| 50 | centre front |
| increasing (60, 75) | toward the wearer's **left** (75 ≈ left side) |
| 0 / 100 | centre back |

`Body_Back_Center_*` with X=50 lands on the **front**; the point name only seeds the
default X. Y is height: Y=0 → z≈0.96 m, Y=100 → z≈1.54 m (≈5.8 mm per unit). Z is the
radial distance in mm.

## Skirt (`Leg_Skirt_*`)

Another cylinder, but **X increases toward the wearer's right**: X=0 front, 25 right
side, 50 back, 75 left side. Y=80 ≈ z 0.90 m.

## Arm (`Arm_*_L/R`)

Y runs along the arm: Y=0 ≈ wrist, Y=100 ≈ shoulder. X wraps around the arm: 50 = top
(T-pose), 25 = front, 75 = back, 0/100 = underside. With `Curved`, the pattern's **x axis
wraps around the arm and its y axis runs along it** — draft sleeves with length on y; do
not rotate them by 90°.

## Leg (`Leg_Front_L/R`, `Leg_Back_*`)

Y=0 → z≈0.156 m, Y=100 → z≈1.006 m (≈8.5 mm per unit). Around the leg the angle is
≈ −15° + 3.6°·X from +x (X=85 front, 25 back, 50 inner, 0 outer for the left leg); the
radius is ≈ 7.5 mm + 1.9 mm·Z from the plate axis, so large Z reaches the toes.
Negative Y is **ignored** (the default position is used), so nothing can be placed
below z≈0.15 m from a plate.

## Ankle (`Ankle_*`) and wrist

All `Ankle_*` points collapse to one axis with ~zero radius: every X gives the same
point, and a `Curved` piece wraps onto a near-zero radius and degenerates to a line.
Use `Leg_Front_*` at Y=0 instead. `Wrist_Front_*` works for cuffs; a `Curved` cuff on an
`Arm_*` plate with small Z also degenerated.

## Neck / head

`Neck_Collar` X=50 is the **back** of the neck. `Head` X=50 faces forward.

## Not available through the API

`import_api.ImportOBJW` with `ImportObjectType` 2 or 3 returns `False` (no
"load as garment"); type 1 creates a trim. Garments must be authored as patterns.
