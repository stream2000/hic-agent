# Compartment axis parameters

**Default changed (lane AXIS, 2026-11-24).** The default is `compartment_axis=e1_unless_off_axis`: E1 is the first eigenvector in
cooltools eigenvalue order (cooltools 0.7.0 `sort_metric=None`), unless its absolute Spearman ρ with the orientation track is below
`axis_floor` (0.1, the library's PC1 floor) or another vector is at least `axis_dominance` (2) times as correlated, and that vector beats it by `axis_margin` (0.1); every switch is named on the card.
The earlier default, `gc` (the largest absolute ρ among E1–E3 whatever its size, confirmed on 2026-11-21, D129; Open2C 2024 Fig. 3C
shows it with GC content, cooltools' `sort_metric=spearmanr` is off by default and its docstring warns it may report
non-informative eigenvectors), is still a named option. It picked a noise axis with a weak track (Q01: fetal chr2, 7, 18 on pig
gene density, E1 |ρ| 0.15–0.28). Use `compartment_axis=gc` for the old reading and `compartment_axis=E1` to never switch.
The CustardPy and Juicer PC1 paths and Gu’s measures use E1. The orientation table `compartment_orientation/orientation.tsv`
reports the vectors by eigenvalue rank (`abs_rho_e1`, `abs_rho_e2`, `abs_rho_e3`), the rank taken (`chosen_index`) and why
(`axis_reason`, `axis_note`); `axis_index`, `r_e1_gc`, `r_e2_gc`, `r_e1_gene_density` and `r_e2_gene_density` are gone.

**A dominated E1 is replaced too (lane AXIS2, 2026-11-24).** An E1 just above `axis_floor` could still be a noise-set axis: in the
Q01 R3 run 9Y_1 chr10 kept E1 at |ρ| 0.1174 while E2 had 0.5389 (9Y_2 chr10 switched, and chrX kept E1 at 0.24 against 0.78), so
the replicates were read on different axes and chr10's switched genes were inflated about tenfold. The rule now also takes another
vector whose |ρ| is at least `axis_dominance` (2) times E1's and beats it by `axis_margin` (0.1); `axis_reason` says
`e1_dominated_taken` and `axis_note` names it. The ratio is a library choice, set from the Q01 EC-r2 table: the fetal rows that must
stay on E1 have ratios of at most 1.54 (0.368/0.279 = 1.32, 0.341/0.222 = 1.54, 0.220/0.185 = 1.19, 0.199/0.196 = 1.02), the rows that
must switch 3.3 and more. The card also says when replicates of one condition land on different axes for a chromosome.

Remove `e1_on_mismatch` from computed compartment calls. It still governs the
sign check for supplied PC1 tracks. For computed tracks, `pc1_orientation` reports Spearman ρ, the chosen axis and
the weakest region. The computed regions remain available.

Remove `compartment_call.sort_metric` from saved calls. The `compartment_axis`
parameter chooses the ordering and both options use Spearman for phasing.
