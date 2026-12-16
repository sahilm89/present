---
title: A deck written in markdown
theme: white
motion: off
---

{.title-slide}

# A deck written in markdown

Compiled into index.html by shared/tools/md_deck.py

Note: This deck is written in slides.md, and the server compiles it into index.html whenever it changes. Press M to edit it in the browser; the changes go back into slides.md. [The syntax is in the header of shared/tools/md_deck.py.]

---

## Group B is higher than group A on average

![Mean value per group, with its samples](figures/means.png){width=1100}

Means: [A]{.a} {{numbers:mean.a|f2}}, [B]{.b} {{numbers:mean.b|f2}}; {{numbers:n.per_group|d}} samples per group (dots)
{.key}

Note: Each bar is the mean of one group, and the dots are its samples. B is higher than A by {{numbers:diff|f2}} on average. [Figure: scripts/figures/means.py; numbers: scripts/export.py; both from data/raw.csv. In edit mode, select the figure and press C: its script opens beside the slide; change it, press Cmd+Enter, and the figure redraws in place.]

---

## Every number here comes from data/numbers.json

- Difference of the means: {{numbers:diff|s2}} {.fragment}
- Samples above zero: {{numbers:frac_above|pct}} {.fragment}
{.big}

Note: Click: the difference between the two means. Click: the share of all samples above zero. [Each number is bound to data/numbers.json; shared/tools/check_numbers.py fails on a number typed by hand, and on a data file whose script or source changed since it was written.]
