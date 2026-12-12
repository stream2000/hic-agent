---
title: Examples
status: current
source: "scripts/docs/quickstart_figures.py; a session of Claude Code on the example maps; a session of Claude Code on ten published RPE Hi-C maps"
---

# Examples

Each section is one thing you might ask, as it went in a real session with Claude Code: what was said, what the
agent did, the figure, how to read it, and what HiCAgent pointed out. The first uses the
[example maps](your-data.md#example-data); the others, ten published Hi-C maps of human RPE-1 cells (three controls,
knockdowns of RAD21, NIPBL and CTCF; Nakato et al. 2023, Nat Commun 14:5647). Each caption says what its figure was
computed on: these were first looks of a few minutes a call.

/// details | About these sessions and figures

The RPE maps come from the lab's CustardPy pipeline: three controls and knockdowns of RAD21 (three), NIPBL (two) and
CTCF (two), each knockdown made beside a control of the same batch. The figures are the sessions' own: the same
drawing code on the same tables, sized for this page. The names in brackets are the analyses the agent ran; you do
not need them to ask. The genome-wide versions are the same calls without the restriction, and take from tens of
minutes to an hour on ten whole maps.

///

## What changed between treatment and control

```text
Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed.
```

The agent registered the two maps, ran the composite analyses of compartments and of TAD boundaries, called loops on
both maps and read them on both, and measured contact decay; it ran the compartment analysis at equal depth because
the maps differ 3.8× in depth. Of the figures on the session's page:

<figure markdown>
![Pile-up of 858 loops in the untreated and the IAA map, and their log2 ratio](img/quickstart/walk-loops.png)
<figcaption markdown>The 858 loops called on either example map (chr1 and chr12, 10 kb), piled up on each map over its
own expected, and the log2 ratio. The centre loses half its enrichment without cohesin (2.93 → 1.46); the blue cross
in the ratio is the loops' stripes fading with it.</figcaption>
</figure>

**What HiCAgent pointed out:** one map per condition, so the numbers are differences between two maps, not tested;
boundaries called on the untreated map and read on it favour that map. **Next:** "How does contact frequency fall with
distance in the two? Show me the curves." (its figure is in the [Quick start](quickstart.md#s-4-ask-a-follow-up)).

To read a particular reference layout, make `compartment_baseline` on the reference samples alone.
Give that result as `track=` to `compartment_strength` across conditions. The table pairs strength on
that layout with `strength_own` at full depth. An own E1 track in a registered time series can add
`strength_pooled`. In the compartment queries, `depth_draws=1` matches the reference and primary condition
per chromosome for own and held-out strength. Compare `strength_heldout_equal_depth` with
`strength_heldout`. The all-map target appears beside the pair target. Other conditions stay at full depth.

With replicates, compare retention among starting A or B bins by mean E1 sign with retention among
unanimous starts. Mixed outcomes lower unanimous retention. The switch count requires agreement on both
sides. Read the r range for each chromosome and the lowest pair.

## Libraries and replicates

```text
I have Hi-C of RPE cells (hg38) with cohesin-related knockdowns, processed with CustardPy. The output folders
are in <CustardPyResults>/Cooler_hg38/. I want to work with ten of them: Control_1, Control_3, Control_4,
Rad21KD_1, Rad21KD_2, Rad21KD_3, NIPBLKD_1, NIPBLKD_2, CTCFKD_1, CTCFKD_2. Each replicate is an independent
siRNA experiment, made alongside a control of the same batch: Rad21KD_1/2/3 with Control_1/3/4, NIPBLKD_1/2
and CTCFKD_1/2 with Control_1 and Control_4. Please don't copy or change anything in those folders.
Does any library look off (depth, duplicates, cis/trans), and do the replicates agree? I'd like a clustered
similarity heatmap of all ten maps.
```

The agent registered the ten maps where they are, as biological replicates; the registration found, beside each map,
the pipeline's QC and its loop calls. It printed the samples, their conditions and replicates for you to check, and
wrote the batch and the paired control of each sample into the registration. Then it read the pipeline QC
(`library_batches`), the depth of each map (`map_depth`) and the similarity of every pair (`replicate_scc`).

/// details | The pipeline QC of the ten maps

| Sample | Batch | Valid pairs | Duplicates | Cis |
|---|---|---:|---:|---:|
| Control_1 | B1 | 344 M | 2.6% | 85.5% |
| Control_3 | B3 | 294 M | 11.3% | 78.8% |
| Control_4 | B4 | 262 M | 4.8% | 79.7% |
| Rad21KD_1 | B1 | 319 M | 2.7% | 82.9% |
| Rad21KD_2 | B3 | 295 M | 12.6% | 78.1% |
| Rad21KD_3 | B4 | 262 M | 4.0% | 77.9% |
| NIPBLKD_1 | B1 | 311 M | 2.4% | 78.3% |
| NIPBLKD_2 | B4 | 266 M | 4.8% | 73.7% |
| CTCFKD_1 | B1 | 331 M | 2.4% | 86.1% |
| CTCFKD_2 | B4 | 274 M | 5.0% | 80.5% |

///

<figure markdown>
![Clustered HiCRep similarity of the ten maps](img/quickstart/replicates-scc.png)
<figcaption markdown>HiCRep SCC of every pair of maps at 500 kb over the autosomes, each map drawn down to the depth
of the smallest (6 minutes for the ten maps); clustered on 1 − SCC. Replicates of each condition join first; the two
sides of the tree are the controls with the CTCF knockdown, and the RAD21 with the NIPBL knockdown.</figcaption>
</figure>

How to read it: a map that joins another condition's branch, or joins the tree after all the others, is the one to
check; none does here. Two pairs stand out at 0.99 (Control_3 with Control_4, Rad21KD_2 with Rad21KD_3), so batches 3 and 4 behave as one. At 500 kb
the similarity follows compartments and large-scale structure; it does not see domains and loops, where a CTCF
knockdown acts.

**What HiCAgent pointed out:** batch 3 has 11–13% duplicates against 2–5% elsewhere, and batch 1 a higher cis
share in every condition: a library batch, which is why each sample's batch is in the registration and comparisons
pair a knockdown with its own control. **Next:** the 100 kb similarity on all ten maps (about 45 minutes).

## A region with its tracks

```text
Show me chr21:24-32 Mb in all four conditions, with the insulation and compartment tracks under the maps
and the ratio to control. Use one replicate per condition, the batch-1 set.
```

The agent drew the region from the four batch-1 maps (`contact_map`, `contact_map_ratio`), each at its own depth,
and computed the insulation and compartment (E1) tracks of chr21 (`insulation_track`, `compartment_eigenvector`).

<figure markdown>
![chr21:24-32 Mb in the four batch-1 maps, with insulation and E1 tracks under them](img/quickstart/region-tracks.png)
<figcaption markdown>chr21:24–32 Mb at 25 kb, one map per condition from batch 1 (balanced contacts, each map at its
own depth), with the insulation and E1 tracks of the same four maps under them. Without RAD21 or NIPBL the domains
along the diagonal fade and the insulation dips (domain borders) at 26.8 and 29 Mb become shallow; without CTCF the
domains mostly stay and the border at 26.8 Mb weakens; the E1 track, the compartments, barely moves. One map per
condition: these are differences between these four maps.</figcaption>
</figure>

Map call 12 picked up 25 kb insulation from call 5 and 100 kb E1 from call 4 for the four maps shown.
For tracks added later in that session, run `hic figure render region_tracks 12`. Naming the track calls
explicitly gives them precedence for their measures. The report keeps its saved figure.

How to read it: a domain border is a dip of the insulation track under a corner of a triangle; a compartment change
is a stretch where E1 changes sign in one condition. The session's page also draws each knockdown over the control,
on observed and on observed over expected contacts.

**What HiCAgent pointed out:** one map per condition, so this is a difference between these four maps. Drawing
all ten maps pooled by condition merges and rebalances each condition's whole map first (about an hour for four
conditions); one map per condition needs neither. **Next:** "Which boundaries depend on cohesin and which on CTCF,
genome-wide?" (`boundary_comparison`).

## Boundaries, domains and intervals

`boundary_comparison` uses a 500,000 bp insulation window by default. Compare single-replicate misses
with misses within the same condition. Sharing between all-replicate consensuses has a different denominator.
Pooled TADCompare shares describe the pooled maps. Use `tadcompare=pooled+units` for a same-condition
range when the design supports it.

For example, in four mouse ES cell maps at 50 kb, the change in inside/between O/E on 2,042 fixed domains
was −0.0357 over units (p = 0.333). Giving each map equal weight gave −2.14%. Six bands agreed with that
descriptive change. The opposite 8–16 Mb band (+0.543) held 0.021% of the weight. Check each band's map
count, which can be smaller. The map row flags disagreement with the design effect. In
`domain_rescaled_pileup`, `domain_over_flank` divides the two arithmetic means on each map.

To look up two loci in one completed `reference_boundaries` result, set `ref` to its folder.

```bash
hic measure reference_boundaries chandra_wi38 mode=lookup locus=18:58700000 reference="$ref"
hic measure reference_boundaries chandra_wi38 mode=lookup locus=chr18:58700000-67700000 reference="$ref"
```

Use zero-based positions and half-open intervals in bp. Each lookup writes its own `containing.tsv` and
shares the full tables. Without `reference=`, repeat the samples and settings in lookup mode. The first
lookup can build the reference.

- Read a negative or positive insulation `center` as fewer or more contacts across the bin than the
  chromosome baseline. `center_minus_flank` compares with the two flanks. Boundary strength measures
  minimum prominence (Li, Otsu or numeric cutoff) or delta strength at a zero crossing (`crane_delta`).
  The profile names the caller only for a boundary site table carrying the selection rule.
- For a body mean in `site_track_profile`, give `mode=scale_regions grid=site`. Use `grid=track_bins`
  with `mode=reference_point`. Its `compare_to` and `anchor_overlap`'s `against` give exact matches and
  overlaps of at least 1 bp (including exact matches). Both anchors must hit the same background loop.
- In `interval_class_contacts`, `end_background_above=0.5` shows the background when any class has
  strictly more than half its valid bins in the nearest end band. Set 0 for any positive share or 1 to hide it.
- For `oci_feature_association`, inspect changes in `paired.tsv` and `figures/oci_change.png`.
  `by_sample` correlates each sample's OCI level with the feature.

## Loops from the calls on disk

```text
Are the control loops weaker after each knockdown? Use the loops CustardPy already called on the controls
(they are in the loops/ folders), don't call new ones. Show me the pile-up, control against each knockdown.
If the whole genome is slow, a couple of chromosomes is fine; tell me what it was computed on.
```

The agent joined the HiCCUPS loops CustardPy had called on the three controls into one set of 12,600
(`reference_loops`) and read them on all ten maps (`loop_strength`) on chr1–chr3, where 3,004 of them fall.

<figure markdown>
![Loop pile-ups per condition and the log2 ratio of each knockdown to the control](img/quickstart/loop-pileup.png)
<figcaption markdown>3,004 control loops on chr1–chr3 at 10 kb, piled up on each map over its own expected, one panel
per condition (the replicates' values above it), then each knockdown over the control. The centre drops from 2.5–2.8
in the controls to 1.3–1.6 without RAD21 or NIPBL and to 1.8–1.9 without CTCF.</figcaption>
</figure>

How to read it: the centre against its surroundings is the loops' enrichment; in the ratio panels, blue at the centre
is loss at the loops themselves and a blue cross is the loops' stripes. Every panel is over its own map's expected, so
a change of contact decay with distance is already divided out.

**What HiCAgent pointed out:** the loops were called on the control maps, which favours seeing a drop; the agent
read the loops of Control_3 and of Control_4 on the batch-1 maps, where they were not selected, and the drop held
(on Control_3's loops, a stronger set: Control_1 3.27 against Rad21KD_1 1.52). With three pairs (RAD21) or two (NIPBL,
CTCF) the smallest p a paired test can give is 0.25 or 0.5, so the page reports the effect with that floor, not a
p below 0.05. **Next:** the same call on the whole genome, and split by loop length.

## Taking it away

```text
Write the methods for what we ran today, and make a page I can send to a colleague.
```

The agent ran `hic methods` on the session and wrote the methods from it and from the result pages. The draft leaves
out what the session did not use: the settings for calling loops (the loops came from CustardPy's lists), and the
calls that failed or were stopped. The page to send is the one `hic report <session> --public` makes from the
session's records, without your paths and the agent's steps; the agent points you to it.
[This session's page](https://hicagent.japaneast.cloudapp.azure.com/example/rpe-knockdowns/report.html) was made that
way.
