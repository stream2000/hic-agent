---
title: Finding an analysis
status: current
source: "src/hicrun/catalog.py; src/hicrun/describe.py; the library's measures/ and queries/ (assets/)"
---

# Finding an analysis

The library has 78 analyses and 6 composite analyses in 8 areas, plus 4 method notes: analysis choices
settled once for every analysis (values that follow depth are compared at equal depth; a test counts independent
biological replicates; positions chosen on one contact map are read on data that did not choose them; genomic objects
are not independent). Every analysis runs a standard tool in a fixed container image and is checked against a direct run of that tool. The
[full catalog](https://hicagent.japaneast.cloudapp.azure.com/example/catalog.html) has a page for each, with its
parameters, sources and decision trees.

## The eight areas

<div class="grid cards" markdown>

-   **A/B compartments**

    E1 per map with a check of which eigenvector is the compartment track, switching between conditions, saddle
    strength, subcompartments. Composite: `compartment_comparison`, `compartment_switching`,
    `compartment_segregation`, `compartment_segment_change`.

-   **TADs and boundaries**

    Insulation and DI-HMM boundaries, boundaries read at fixed positions, TADCompare classes, domain strength.
    `boundary_comparison` reads fixed domains from `reference_boundaries` with `domain_strength` (distance-matched inside/between O/E by band and chromosome part, plus Krijger’s domain score) beside counts and sizes from re-called domains (`boundary_count_change`, `dihmm_domains`).

-   **Loops**

    Loop calls (cooltools dots, Juicer HiCCUPS), strength at a fixed loop set (O/E, APA), anchors and CTCF motif
    orientation, stripes.

-   **Contact decay**

    P(s) and its slope over distance ranges, the distal-to-local ratio, the open chromatin index.

-   **Nuclear organization**

    Cis against trans, contacts between whole chromosomes, between classes of intervals and between named regions.

-   **Map quality**

    Depth and map resolution, split halves, replicate reproducibility (HiCRep SCC, GenomeDISCO), `.hic` conversion.

-   **Contact maps**

    Maps and ratio maps of a region, virtual 4C, genome-wide differential contacts (diffHic).

-   **Association with genes and marks**

    Expression by compartment, genes near boundaries, 1D signals by class, peaks called with MACS3.
    Composite: `subcompartment_profile`.

</div>

## Search the catalog

Finding an analysis is three steps, the same ones an agent takes: list, choose, read before calling.

```console
$ hic list loops
## Chromatin loops, their anchors and stripes  [loops]
anchor_motif_orientation: CTCF motif orientation at loop anchors (convergent, tandem, divergent)
anchor_overlap: Sites at loop anchors, or loops with an anchor on intervals, with Fisher's exact test between sets
loop_anchor_pair_contacts: Contacts from fixed loop anchors to alternate distal anchors (extended loops)
loop_calls: Loop calls of each sample or each condition's pooled map (number and lengths)
loop_recovery: How far loop strength came back after a treatment is removed (per sample and per loop)
loop_retention: Loops of a fixed set that each sample calls, and its calls outside the set
loop_strength: Loop strength at a fixed loop set (centre O/E, APA P2LL, scaled contacts)
reference_loops: Fixed loop set from each condition's pooled calls or given calls (reference, union, condition-specific, loop domains)
…
```

`hic list` with no keyword prints every area. `hic describe <name>` says what an analysis answers and what it does
not, naming the one to use instead:

```console
$ hic describe compartment_comparison
compartment_comparison [query]: A/B compartments compared between conditions, both questions in one call (switching and segregation)
  Answers: How A/B compartments differ between two conditions end to end: which bins switch and whether more than the samples show between themselves (compartment_switching), and how strongly A and B segregate, with the contact change by class pair (compartment_segregation), in one call.
  Not for: One of the two questions alone (compartment_switching, compartment_segregation: fewer steps), subcompartments (subcompartment_profile), … or a gain of long-range cis contacts between conditions, which is a distance-decay reading, not a compartment one (decay_ratio: each map's cis share per distance band).
  Steps: compartment_eigenvector, compartment_baseline, compartment_split_half, e1_concordance, compartment_profiles, compartment_quartile_classes, ab_contact_ratio, compartment_strength, class_contact_change, compare
```

Before writing calls, run `hic describe --detail a b c` once, most important name first. The pages share
one budget. Run the one continuation it prints in a separate call. Parallel commands can overflow the client reply.

`hic describe <name> --detail` is the definition page: every parameter with its default, its source and the
alternatives, the decision trees and why each choice is settled that way, the method notes that apply, the limits, the call and the output
tables. `hic describe <name> --code` prints the script. Read the definition page before you change a parameter: it
says what the other value does and when to use it.

/// note | When no analysis covers a step

An agent then writes that step itself (with `hic python <script>`, or the standard tool in one of the fixed
container images) and says so in its answer. If the step comes up again, make it an analysis in the library:
[Defaults and the library](customize.md#change-the-library).

///

**Next:** [From your laptop, or as a service](serve.md).
