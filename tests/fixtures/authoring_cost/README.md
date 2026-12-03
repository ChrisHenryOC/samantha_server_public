# Authoring-cost fixtures

These are authoring-cost experiment fixtures, not corpus fixtures. They are not part
of the replay corpus under `tests/fixtures/scenarios/`.

They were written blind to both authoring methods, before either started:
the author worked only from the rule statements below, without reading the
rule specs, the Jev criteria, or the authoring probe.

Each rule slug has two disjoint sets:

- `score/`: the 20-fixture held-out scoring control (10 true, 10 false).
- `fit/`: a separate 12-fixture fitting set (6 true, 6 false) that an
  author may consult.

Each set's `labels.json` maps fixture id to the expected rule outcome.
Labels follow the rule statements' text strictly.

## Rule statements

All three read an `order_received` event at ACCESSIONING. Field names are
the fixture's `event_data` keys. String comparisons are case-insensitive and
ignore surrounding whitespace (the engine's trim-and-casefold). "Absent"
means the key is missing or its value is null.

### R1 trivial: `pap-smear` (new blacklist value)

Add `pap_smear` to ACC-004's cytology-class specimen blacklist. The rule is
TRUE when `specimen_type` is one of: fna, fine_needle_aspiration, cytology,
cytospin, cell_block, bone_marrow_aspirate, body_fluid, touch_prep,
direct_smear, thinprep, surepath, brushing, washing, swab, **pap_smear**.
FALSE for any other value, including absent, and near-misses that are not
exact list members after trim/casefold (e.g. `pap smear` with a space,
`pap_smear_slide`, `core_biopsy`, `excision`).

### R2 numeric: `decal-window` (second fixation window, decalcified specimens)

A decalcified specimen tolerates less formalin time. The rule is TRUE when
all hold:

- `decalcified` is boolean `true`, and
- `fixation_time_hours` is recorded (not absent), and
- `fixation_time_hours` is below 6 or above 48 (6 and 48 themselves are in
  window, so FALSE).

FALSE otherwise, including: `decalcified` false or absent; fixation absent;
fixation in [6, 48]. The fixative and ordered tests do not matter.

### R3 compositional: `her2-core-short` (HER2 on a short-fixed core biopsy)

HER2 ordered on a core biopsy with short fixation requires pathologist
review. The rule is TRUE when all hold:

- `ordered_tests` contains `HER2` (list membership, exact element after
  trim/casefold; `HER2/neu FISH` or `ER` alone do not count), and
- `specimen_type` is `core_biopsy`, and
- `fixation_time_hours` is recorded and strictly below 8 (8 itself is
  FALSE).

FALSE otherwise, including absent fixation, other specimen types
(`excision`, `core biopsy` with a space is not `core_biopsy`), and HER2 not
ordered.
