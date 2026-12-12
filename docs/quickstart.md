---
title: Quick start
status: current
source: "src/hicrun/register.py; src/hicrun/setup/session.py; src/hicrun/report.py; scripts/docs/quickstart_figures.py; a session of Claude Code on the example maps"
---

# Quick start

Ask your agent one question about two public Hi-C maps and get its answer, with what the answer rests on, in about
15 minutes. HiCAgent is installed on the machine that holds the maps ([Install](install.md)).

## 1. Start your agent

In a terminal on that machine, in a new folder for this project:

```sh
mkdir -p ~/my-project && cd ~/my-project
hic doctor
claude
```

`hic doctor` says what is ready and which agents have the HiCAgent skill (`hic setup agents` links it if one lacks
it); `codex --sandbox danger-full-access` works the same as `claude`.

/// details | Where the results go, long runs, what the model sees

Results and the history stay in `./hic` in this folder, one history per folder ([Reading a result page](results.md)).
For long analyses on a server you reach by ssh, start the agent inside `tmux` or `screen`. Your maps stay on the
server; the agent's model sees what the agent reads ([FAQ](faq.md)).

///

## 2. Say what you want

```text
Register the two example maps at https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_UT.mm10.mapq_30.mcool and https://hicagent.japaneast.cloudapp.azure.com/data/demo/dRAD21_IAA.mm10.mapq_30.mcool (RAD21 degron mouse ES cells, untreated UT and auxin IAA, mm10) as demo_rad21, then tell me what changes when cohesin is removed.
```

The agent registered the two maps as the dataset `demo_rad21` (`hic register` downloaded them, 0.4 GB:
[Example data](your-data.md#example-data)), found the analyses of contact decay, loops, compartments and boundaries
(`hic list`, `hic describe`) and ran them; this took 15 minutes. Its answer started with what it worked on, for you
to check, and with what limits every number:

```text
I registered both maps as demo_rad21, with conditions UT and IAA on mm10. [...]
- One map per condition. There are no replicates, so nothing can be tested statistically. Every number below is
  a difference between these two maps, not a tested difference between the conditions.
```

Then, by topic: loops about half as strong (their centre enrichment 2.93 → 1.46), fewer strong TAD boundaries
(315 → 175), compartments more
segregated in nearly the same places, and the shoulder of contact decay at a few hundred kb flattened.

/// details | What the agent ran, and the first run's downloads

It ran the compartment comparison at equal depth because the maps differ 3.8× in depth (the boundary analysis reads
at equal depth by itself). The loop strength is over the 858 loops called on either map; the boundary count is above
one strength cutoff, at equal depth, on boundaries called on the untreated map (step 5); saddle strength rose by
+0.8 to +1.1 log2 on the different compartment calls (+1.09 at equal depth), and 4.4% of bins switched. The skill lets
Claude Code run `hic` commands without its permission prompt; anything else still asks. The first time, the server
also downloads the container images and genome files the analyses need (3.3 GB, into `~/.hicagent`).

///

## 3. Look at the answer

In a second terminal in the same folder:

```sh
hic ui
```

Open `http://127.0.0.1:8765` (from a laptop, through `ssh -L 8765:127.0.0.1:8765 <host>`). Active sessions stream live
and update in place as answers and figures arrive, then switch to **Overview** when the session finishes.

<figure markdown>
![The session's Overview page: the agent's answer with inline call links, To keep in mind, and Choices](img/quickstart/walk-result-page.png)
<figcaption markdown>**1** the agent's answer, with inline call links (from `(call N)` citations) to the call list
below; **2** **To keep in mind**, each distinct problem the library found; **3** **Choices**, the analysis choices
the calls rest on and who set each. The answer is the agent's; the sections below it come from the run's records.</figcaption>
</figure>

## 4. Ask a follow-up

```text
How does contact frequency fall with distance in the two? Show me the curves.
```

<figure markdown>
![Contact frequency against distance, untreated and IAA, with the local slope beside it](img/quickstart/walk-decay.png)
<figcaption markdown>P(s) against distance and its local slope: the untreated slope peaks near 100 kb and dips near
1 Mb, the shoulder that loops make; in the IAA map it stays near −1.1.</figcaption>
</figure>

## 5. What HiCAgent pointed out

The Overview gathers each distinct problem under **To keep in mind** (**2**), and the agent carries them into its answer:

- **One map per condition**: every number is a difference between these two maps, not yet an effect of removing
  cohesin. With two or more biological replicates per condition, the same calls test between conditions.
- **Boundaries read where they were called**: called on the untreated map and read on it, which favours that map.

/// details | How small a p a test can give with few replicates

The test is exact: with two maps a side the smallest p is 1/3 (0.5 when each map is paired with its own control);
three a side give 0.1 and four 0.03 (paired: 0.25, 0.125). The page prints that floor beside the effect. For the
boundaries, the page says what removes the bias: more untreated maps, or boundaries called on other data.

///

## 6. Take it away

```text
Write the methods for what we ran today, and make a page I can send to a colleague.
```

The agent drafts the methods from the record of the run (`hic methods`) and makes the session's page without your
paths (`hic report last --public`). [Coming back and replaying](reproduce.md) covers rerunning a session.

## What else to ask

Each card is shown in full on [Examples](examples.md), from one session on ten published Hi-C maps (RPE-1 cells,
cohesin and CTCF knockdowns).

<div class="grid cards" markdown style="grid-template-columns: repeat(auto-fit, minmax(14rem, 1fr))">

-   **Check the libraries and the replicates**

    ![Clustered similarity of ten maps](img/quickstart/card-replicates.png){ style="width:100%; height:auto" }

    ```text
    Here are my CustardPy folders. Does any library look off, and do the replicates agree?
    ```

    [Libraries and replicates](examples.md#libraries-and-replicates)

-   **Look at one region**

    ![The region in the control and after RAD21 knockdown](img/quickstart/card-region.png){ style="width:100%; height:auto" }

    ```text
    Show me chr21:24-32 Mb in all conditions, with the insulation and compartment tracks under the maps.
    ```

    [A region with its tracks](examples.md#a-region-with-its-tracks)

-   **Ask whether the loops got weaker**

    ![Control loops piled up in the control and after RAD21 knockdown](img/quickstart/card-loops.png){ style="width:100%; height:auto" }

    ```text
    Are the control loops weaker after each knockdown? Use the loops already called on the controls.
    ```

    [Loops from the calls on disk](examples.md#loops-from-the-calls-on-disk)

</div>

## Now your own data

Say where the maps are (`.mcool`, `.cool` or `.hic` files, or a pipeline's folders), what each condition is, the
genome, and what you know of the replicates:

```text
My maps are in ~/data/hic (mm10): UT is untreated, IAA is after auxin, two independent replicates each.
What changes after auxin?
```

The agent registers them where they are and tells you what it read; [Your own data](your-data.md) says what to
check. From the app on your laptop instead: [From your laptop's app](serve.md#from-your-laptops-app).

Something does not work: [Troubleshooting](faq.md#troubleshooting).
